"""发送闸门：一条工人动作能不能发，逐项检查，返回放行或拒绝码。

管：会话、白名单、来源消息、锁、机主让路、对方改口或撤回、正文规则、承诺兜底、重复的话、没有依据的话、叫错人、发送时段、频率、模式、发送权限、身份声明，
任何一项读不全都算不过（fail closed）。
不管：真正的发送和记账（outbox）、草稿和通知的落库（loop 按 disposition 处理）。
"""

import os, re, unicodedata

from standin import clock as clockmod, facts, lark as larkmod, names, outbox, owner, phrases, scan, store

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
FIRST_WINDOW_S = 12 * 3600  # disclose = first 时，同一会话多久内不再重复声明
# 重复的话：和多久以内发过的比；没有内容的只说一遍，别的话一字不差的最多说 REPEAT_MAX 遍，不到 REPEAT_MIN 个字的短答不算
REPEAT_WINDOW_S, REPEAT_MAX, REPEAT_MIN = 6 * 3600, 2, 10
# 起草期间对方又说了话就重写，从那条消息进来算起、这个会话的工人跑完过 REWRITE_RUNS 次后不再等；看撤回最多从本批最新一条往前 RECALL_LOOK_S 秒
REWRITE_RUNS, RECALL_LOOK_S = 3, 3600
# 拒绝码 -> 处置：send 发、draft 存草稿、drop 丢弃记日志、notify 转通知、yield 让路、
# retry 消息退回下轮重来、redo 带原因让工人重写（次数用完转草稿）、escalate 存草稿并上报机主、
# again 撤回的不用回了，其余的下一轮连新消息一起重写（不计次、不退避）。
DISPOSITION = {
    "stopped": "draft", "not_live": "draft", "wrong_chat": "drop", "not_allowed": "notify",
    "group": "notify", "unknown_message": "drop", "already_replied": "drop", "chat_locked": "draft",
    "owner_replied": "yield", "read_failed": "retry", "text_empty": "redo", "text_too_long": "redo",
    "text_secret": "draft", "text_id": "redo", "text_path": "draft", "text_at_all": "redo",
    "text_cred_url": "draft", "text_markdown": "redo", "text_denied": "draft", "needs_owner": "escalate",
    "text_control": "redo",
    "outside_hours": "draft", "rate_limited": "draft", "approval_invalid": "drop", "missing_scope": "draft",
    "repeat_reply": "draft", "recalled": "again", "peer_more": "again", "claim_done": "draft",
    "owner_status": "draft", "wrong_name": "redo",
}
# 没有依据的话：facts 认出的种类 -> (拒绝码, 说明)
BASELESS = {
    "done": ("claim_done", "像是在说事情已经办完了、发过了，可没看到你说过，你核对了再发"),
    "status": ("owner_status", "说了你在做什么、在哪，可没看到你说过，你看过再发"),
}

class Verdict:
    def __init__(self, ok, code=None, hint="", text="", disposition="send", gone=()):
        self.ok, self.code, self.hint, self.text, self.disposition = ok, code, hint, text, disposition
        self.gone = gone  # code 是 recalled 时：哪几条撤回了

def check(db, cfg, lark, clock, batch, action, mode, approved=False, stop=False):
    """返回第一个拒绝；会话只认 batch；模式放在现读之后。approved=True 是票据路径；stop=True（run 收到退出信号）同 STOP 文件。"""
    now, chat_id = clock.now(), batch["chat_id"]
    raw = str(action.get("text") or "")
    code, hint, body = check_text(cfg, strip_disclosure(cfg, raw) if cfg.reply.disclose != "off" else raw)
    # 批准过的草稿正文一个字都不改（声明在起草时已经按当时的规则加好）
    final = raw if approved else with_disclosure(db, cfg, chat_id, body, now)
    ids = [action.get("to") or ""] + list(action.get("covers") or [])
    no = ((stop or os.path.exists(cfg.stop_path)) and ("stopped", "已停机（STOP 文件或退出信号）")
          or approved and _approval(db, batch, action)
          or _target(db, cfg, chat_id, action, approved)
          or _messages(db, batch, ids)
          or outbox.is_locked(db, chat_id) and ("chat_locked", "会话有结果不明的发送，等对账")
          or code and (code, hint)
          or cfg.reply.send_hours and not clockmod.in_span(cfg.reply.send_hours, now, cfg.standin.timezone)
          and ("outside_hours", "不在发送时段内")
          or _rate(db, cfg, chat_id, now)
          or _owner(db, cfg, lark, batch, ids, now, approved)  # 离真正发送最近；排在它后面的拒绝码要记进 owner.LOOKED
          or not approved and _repeat(db, cfg, chat_id, body, now)  # 只查库；机主已经回过的先让路，不存成草稿去打扰他
          or not approved and cfg.reply.fact_guard and BASELESS.get(facts.unfounded(body, cfg.owner.name, batch.get("grounds") or ()))
          or not approved and _name(db, cfg, batch, body)
          or not (mode == "notify" and approved) and _live(db, cfg, lark, mode, now)
          or _scopes(db, cfg, lark, now))  # 只有真要发时才核发送权限
    return Verdict(False, no[0], no[1], final, DISPOSITION[no[0]], *no[2:]) if no else Verdict(True, None, "", final, "send")

def _live(db, cfg, lark, mode, now):
    """全自动：带机器人看模式；免机器人还要口令群核对有效，过期就现核，读不到算读不全（下轮再来）。lark 为 None 时只看缓存。"""
    ok = mode == "live" and (cfg.owner.bot or owner.control_ok(db, cfg, lark, now))
    return None if ok else ("read_failed", "口令群这会儿核对不了，下轮再试") if ok is None else \
        ("not_live", "当前模式 %s 不发送" % mode if mode != "live" else "口令群核对没过，全自动不发")

def _approval(db, batch, action):
    """票据路径的最后一道核对：票据仍有效、草稿仍 open、正文哈希和票据一致。"""
    row = db.execute("SELECT a.*, d.state AS dstate FROM approvals a LEFT JOIN drafts d "
                     "ON d.id = a.draft_id WHERE a.id = ?", (batch.get("approval_id"),)).fetchone()
    if (row is None or row["state"] != "open" or row["dstate"] != "open"
            or row["text_hash"] != store.text_hash(action.get("text") or "")):
        return "approval_invalid", "批准票据无效或草稿已变"

def _target(db, cfg, chat_id, action, approved):
    claimed = action.get("chat") or action.get("chat_id")
    if not approved and claimed and claimed != chat_id:
        return "wrong_chat", "动作里的会话和批次不一致"
    row = db.execute("SELECT kind FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
    if row is None:
        return "not_allowed", "会话类型未知"
    if row["kind"] != "p2p":
        return "group", "只代回一对一私聊"
    if chat_id not in cfg.reply.allow:
        return "not_allowed", "会话不在白名单里"

def _messages(db, batch, ids):
    known = set(batch.get("message_ids") or []) & {m["id"] for m in batch.get("messages") or []}
    if not ids[0] or any(i not in known for i in ids):
        return "unknown_message", "动作引用了不属于本批的消息"
    if any(outbox.live_for_message(db, i) for i in ids):
        return "already_replied", "这条消息已经有发送记录"

def _rate(db, cfg, chat_id, now):
    q = "SELECT COUNT(*) FROM outbox WHERE created_at > ?"
    n_chat = db.execute(q + " AND chat_id = ?", (now - 3600, chat_id)).fetchone()[0]
    n_all = db.execute(q, (now - 3600,)).fetchone()[0]
    if n_chat >= cfg.reply.per_chat_per_hour or n_all >= cfg.reply.per_hour_total:
        return "rate_limited", "每小时发送数已到上限"

def _owner(db, cfg, lark, batch, ids, now, approved):
    """发送前现读一次会话，看三件事：机主自己回过没有，对方撤回没有，对方又说了别的没有。"""
    mine = sorted((m["ts"], m.get("pos") or 0, m["id"]) for m in batch["messages"] if m["id"] in ids) or [(now, 0, None)]
    seen, last = {}, mine[-1][0]
    spoke = owner.spoke_after(db, cfg, lark, batch["chat_id"], last, mine[-1][2], max(mine[0][0], last - RECALL_LOOK_S), seen)
    if spoke is None:
        return "read_failed", "发送前读会话没读全"
    if spoke:  # 助手代发的不算
        return "owner_replied", "机主已在会话里说过话"
    # 批准的草稿机主看过：只看被回复的那条还在不在，对方后来又说了什么不拦
    gone = {m.get("message_id") for m in seen["all"] if m.get("deleted")} & set(ids[:1] if approved else ids)
    if gone:
        return "recalled", "对方已经把原来的消息撤回了", gone
    if not approved and _more(db, cfg, batch, ids, seen["later"]):
        return "peer_more", "对方又发来新消息，连新消息一起重写"

def _more(db, cfg, batch, ids, later):
    """对方在这之后又说了话（补充、改口、「不用了」）。工人跑完过 REWRITE_RUNS 次还在说就不再等（写坏的也算；断线、没登录、中途崩掉的不算）：旧的照发，新的下一轮再回。"""
    known = lambda i: i in batch["message_ids"] or db.execute(  # noqa: E731  本批的，或以前已经处理过的
        "SELECT 1 FROM messages WHERE id = ? AND status != 'new'", (i,)).fetchone()
    first = min((m["created_at"] for m in batch["messages"] if m["id"] in ids), default=0)
    return any(scan.wants_reply(cfg, m) and not known(m["message_id"]) for m in later) and db.execute(
        "SELECT count(*) FROM runs WHERE chat_id = ? AND started >= ? AND "
        "outcome IN ('ok', 'bad_output', 'error', 'timeout')", (batch["chat_id"], first)).fetchone()[0] < REWRITE_RUNS

def _repeat(db, cfg, chat_id, text, now):
    """和这个会话最近发出的回复比。机主在那之后（时间只到分钟，同一分钟也算之后）说过话，就重新算。"""
    spoke = db.execute("SELECT last_ts - last_ts % 60 + 60 FROM owner_activity WHERE chat_id = ?", (chat_id,)).fetchone()
    old = [strip_disclosure(cfg, r[0]) for r in db.execute(
        "SELECT text FROM outbox WHERE chat_id = ? AND created_at >= ? AND text IS NOT NULL AND state IN (%s)"
        % ",".join("?" * len(outbox.LIVE_STATES)),
        (chat_id, max(now - REPEAT_WINDOW_S, spoke[0] if spoke else 0)) + outbox.LIVE_STATES)]
    if phrases.is_holding(text, cfg.owner.name) and any(phrases.is_holding(t, cfg.owner.name) for t in old):
        return "repeat_reply", "刚说过「不在、回来会看」这类话，这次还是没有新内容"
    same = store.normalize_text(text)
    if phrases.length(same) >= REPEAT_MIN and sum(store.normalize_text(t) == same for t in old) >= REPEAT_MAX:
        return "repeat_reply", "同一句话已经说过 %d 遍" % REPEAT_MAX

def _name(db, cfg, batch, text):
    """开头喊的是白名单里别的联系人。对方的名字从会话资料里拿，拿不到就不查。"""
    known = {r["chat_id"]: r["name"] for r in db.execute("SELECT chat_id, name FROM chats WHERE kind = 'p2p'") if r["name"]}
    peer = known.pop(batch["chat_id"], "")
    said = [m["text"] for m in batch["messages"]] + list(batch.get("heard") or ())
    hit = peer and names.called(text, [peer] + [m.get("sender_name") for m in batch["messages"]],
                                [n for c, n in known.items() if c in cfg.reply.allow], said)
    return hit and ("wrong_name", "开头叫错人了：这个会话里的对方是%s，不是%s" % (peer, hit))

def _scopes(db, cfg, lark, now):
    """缺发送权限就拒发并说清缺哪项、怎么补。"""
    miss = owner.send_missing(db, cfg, lark, now)
    if miss:
        return "missing_scope", "缺发送权限 %s。修法：请管理员按 docs/ADMIN.zh.md 开通后重新登录：%s" % (
            miss, lark.login(larkmod.scopes_for(cfg, True)))

_ID_RE = re.compile(r"(?<![A-Za-z0-9])(ou|oc|om|cli)_[A-Za-z0-9_-]{6,}")
_PATH_RE = re.compile(r"/Users/|/home/|/root/|[Cc]:\\Users\\")
_AT_ALL_RE = re.compile(r"@所有人|(?<![A-Za-z0-9.])@all(?![A-Za-z0-9_])|<at[\s>]", re.I)
_URL_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s<>\"'）)】]+")
_URL_USERINFO_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/?#\s@]+:[^/?#\s@]*@")
_CRED_PARAM_RE = re.compile(r"[?&#;]([A-Za-z0-9_.-]*(token|key|secret|sig|signature|password|passwd|pwd|"
                            r"credential|auth)[A-Za-z0-9_.-]*)=", re.I)
_PRIVATE_IP_RE = re.compile(
    r"(?<![\d.])(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|127\.\d{1,3}\.\d{1,3}\.\d{1,3})(?![\d.]\d)"
    r"|(?<![A-Za-z0-9])localhost:\d{2,5}", re.I)
_HEX_RE = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{32,}(?![0-9A-Za-z])")
# 日志脱敏的规则在中文紧挨着英文时 \b 不生效（中文也算「字」），这里改成只按 ASCII 判断词边界
_SECRET_RES = tuple(re.compile(r.pattern, (r.flags & ~re.UNICODE) | re.ASCII) for r in store._SECRET_RES)
# 中文聊天里常见的「键=值」写法：access_token=、app_secret:、密码：（全角冒号经 NFKC 变成半角）
_KEYVAL_RE = re.compile(r"(?i)(?<![A-Za-z0-9])[A-Za-z0-9_.-]*(token|secret|password|passwd|pwd|api[_-]?key|access[_-]?key)"
                        r"\s*[=:]\s*\S{6,}|(密码|口令|令牌|密钥|秘钥)\s*[:=是为]?\s*[!-~]{6,}")
# 换行和制表符以外的控制字符、改变显示方向的字符：前者能在终端里搞事，后者能让人看到的和发出的不一样
_CTRL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_MD_RE = re.compile(r"^\s{0,3}#{1,6}\s|^\s*\|.*\|\s*$", re.M)
_COMMIT = {}

def check_text(cfg, text):
    """纯函数：正文规则（含承诺兜底），返回 (code 或 None, hint, 修正后的正文)。规则对着去掉零宽字符、NFKC 后的副本匹配。"""
    t = restore_newlines(str(text or "")).strip()
    q = "".join(c for c in t if unicodedata.category(c) != "Cf")  # 词表是全角标点写的，只去格式字符不做 NFKC
    p = unicodedata.normalize("NFKC", q)
    no = (not t and ("text_empty", "正文是空的")
          or len(t) > cfg.reply.max_chars and ("text_too_long", "正文超过 %d 字，请写短一些" % cfg.reply.max_chars)
          or _CTRL_RE.search(t) and ("text_control", "正文里有控制字符或方向控制字符，请只写普通文字")
          or any(_URL_USERINFO_RE.search(u) or _CRED_PARAM_RE.search(u) for u in _URL_RE.findall(p))
          and ("text_cred_url", "链接里带凭据")
          or (any(rx.search(p) for rx in _SECRET_RES) or _KEYVAL_RE.search(p) or _PRIVATE_IP_RE.search(p)
              or _HEX_RE.search(p)) and ("text_secret", "正文像是带了密钥、令牌或内网地址")
          or _ID_RE.search(p) and ("text_id", "正文里不要出现飞书内部 ID")
          or _PATH_RE.search(p) and ("text_path", "正文里有本机路径")
          or _AT_ALL_RE.search(p) and ("text_at_all", "不要 @ 人，也不要 @所有人")
          or _MD_RE.search(t) and ("text_markdown", "飞书文本消息不渲染 Markdown 标题和表格，请用普通句子")
          or any(rx.search(q) or rx.search(p) for rx in cfg.reply.deny_res) and ("text_denied", "命中了配置里的禁止规则")
          or cfg.reply.commit_guard and any(rx.search(q) for rx in _commit_rules().get("commit", []))
          and any(rx.search(q) for sec, rxs in _commit_rules().items() if sec != "commit" for rx in rxs)
          and ("needs_owner", "像是替机主做承诺（钱、时间、会议或权限），要机主自己定"))
    return (no[0], no[1], t) if no else (None, "", t)

def _commit_rules():
    """中英两份词表合在一起用：中文用户也会收到英文回复，反过来也一样。"""
    if not _COMMIT:
        for lang in ("zh", "en"):
            sec = None
            with open(os.path.join(DATA_DIR, "commit.%s.txt" % lang), encoding="utf-8") as f:
                for s in (line.strip() for line in f):
                    if re.fullmatch(r"\[\w+\]", s):
                        sec = s[1:-1]
                    elif s and not s.startswith("#") and sec:
                        _COMMIT.setdefault(sec, []).append(re.compile(s, re.I | re.ASCII))
    return _COMMIT

def restore_newlines(text):
    """保守版：只有正文没有真换行、没有反引号、没有反斜杠路径时，才把字面 \\n 还原成换行。"""
    if "\\n" not in text or "\n" in text or "`" in text or re.search(r"[A-Za-z]:\\|\\\\|\\(?!n)", text):
        return text
    return text.replace("\\n", "\n")

def disclosure(cfg):
    return cfg.reply.disclose_text.replace("{name}", cfg.owner.name)
def has_disclosure(cfg, text):
    d = store.normalize_text(disclosure(cfg))
    return bool(d) and store.normalize_text(text).startswith(d)

def strip_disclosure(cfg, text):
    """草稿正文已经带声明；检查长度和规则前去掉，免得声明本身被算进去。"""
    d = store.normalize_text(disclosure(cfg))
    return store.normalize_text(text)[len(d):].strip() if has_disclosure(cfg, text) else text

def with_disclosure(db, cfg, chat_id, text, now):
    """按 disclose 加声明（正文开头已带则不重复）。只计算不落库，发出后由 outbox 写 disclosures 表。"""
    mode = cfg.reply.disclose
    if mode == "off" or not text or has_disclosure(cfg, text):
        return text
    if mode == "first":
        row = db.execute("SELECT last_at FROM disclosures WHERE chat_id = ?", (chat_id,)).fetchone()
        if row and now - row["last_at"] < FIRST_WINDOW_S:
            return text
    prefix = disclosure(cfg)
    return prefix + ("" if prefix[-1:].isspace() or prefix[-1:] in "：:，," else " ") + text
