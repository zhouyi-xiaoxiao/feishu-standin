"""扫描：从飞书读新消息并零 token 分类。

管：p2p 列表、白名单会话逐个读（每轮）、白名单外私聊和群里 @我 只转通知（按 others_interval_s 隔一段时间读一次）、机主发言登记、小词表消息直接记 skipped；
每个来源一个游标（读失败不动、分页读到上限只推进到读到的最后一分钟、一分钟读不完就跳过并通知、回读上限 24 小时、
连续失败 3 天放弃并告警一次）。不管：机器人私聊口令（owner 管）、让路和派工人（owner、loop 管）、通知怎么发（notify 管）。

游标 from_ts 存「下次从哪一刻开始读」，重叠已算在里面；分页读到上限时不能再往回重叠，否则一分钟消息特别多时永远前进不了。
"""

import datetime, json, os, re, unicodedata

from standin import clock as clockmod, lark as larkmod, notify, owner, phrases, store

OVERLAP_S = 120          # 读全之后下次往回多读的秒数：消息时间只到分钟，再加上两边时钟的偏差
MAX_PAGES, MAX_LOOKBACK_S, ABANDON_AFTER_S = 10, 24 * 3600, 3 * 86400
FIRST_LOOK_S = 600       # 第一次读一个会话时，在等待时长之外只往回看这么久，不回溯历史
OTHERS_MAX = 20          # 白名单外的私聊每轮只看最活跃的这么多个；每个都要起一次命令行
SMALL_MAX, PREVIEW = 8, 40
SMALLTALK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "smalltalk.txt")
_T = {"lookback": "「%s」落后超过 24 小时，更早的消息不会自动处理，请自己在飞书里看一眼。", "minute": "「%s」在 %s 那一分钟里消息太多，读不完，跳过了这一分钟。",
      "abandon": "「%s」连续读失败满 3 天，已停止读取：%s", "at_more": "@我 的消息一轮读不完，较早的部分没有转告。", "auth": "飞书用户身份不可用：%s",
      "at": "%s在%s里 @了你：%s", "other": "%s找你：%s", "watch": "群「%s」里 %s：%s",
      "watch_more": "群「%s」另有 %d 条新消息没有逐条转告", "attach": "[附件]", "auto": "%s的 AI 助手或自动回复：%s（没有回它）"}
_WORDS = {}

def scan(db, cfg, lark, clock):
    """跑一遍全部来源，返回 new、owner_spoke、notices、errors、truncated、abandoned。单个来源失败不影响其他；身份失效时停读。"""
    now, notes = clock.now(), []  # notes 在事务提交后再入队：notify 自己也要开事务
    res = {"new": 0, "owner_spoke": [], "notices": 0, "errors": {}, "truncated": [], "abandoned": []}
    listed, bot = _scan_list(db, cfg, lark, now, res), cfg.owner.bot_chat_id  # listed 为 None：私聊列表没读到
    allow = [c for c in cfg.reply.allow if c != bot]
    # 白名单外私聊和群里 @我 只是转告，每个私聊都要起一次命令行：隔 others_interval_s 才读一次，游标留着，下次接着读
    due = now - float(store.get_meta(db, "others_read_at", 0) or 0) >= cfg.reply.others_interval_s
    others = [c["chat_id"] for c in listed or () if c["chat_id"] not in allow and c["chat_id"] != bot
              and c.get("p2p_target_type") != "bot"] if cfg.reply.others == "notify" and due else []
    for cid in allow + others[:OTHERS_MAX]:
        if "auth" not in res["errors"].values():
            _scan_chat(db, cfg, lark, now, cid, cid in allow, res, notes)
    if cfg.reply.groups == "notify" and due and "auth" not in res["errors"].values():
        _scan_at_me(db, cfg, lark, now, res, notes)
    if due and cfg.reply.watch_groups and "auth" not in res["errors"].values():
        for cid in cfg.reply.watch_groups:
            _scan_watch_group(db, cfg, lark, now, cid, res, notes)
            if "auth" in res["errors"].values():
                break
    configured = set(cfg.reply.watch_groups)
    for row in db.execute("SELECT k FROM meta WHERE k GLOB 'watch_seen:*'").fetchall():
        if row[0][len("watch_seen:"):] not in configured:
            with store.tx(db):
                db.execute("DELETE FROM meta WHERE k = ?", (row[0],))
    # 私聊列表没读到时白名单外私聊一个都没读：不记成读过，下一轮再试，不白等一整个间隔
    res["others_read"] = due and (listed is not None or cfg.reply.others != "notify") and "auth" not in res["errors"].values()
    if res["others_read"]:
        store.set_meta(db, "others_read_at", now)
    res["notices"] = sum(1 for n in notes if notify.enqueue(db, now, *n))
    return res

def others_line(db, cfg, now, read=None):
    """一行说明白名单外私聊和群里 @我 什么时候读（status、tick --verbose 用）；read 是这一轮读没读。"""
    if cfg.reply.others == "ignore" and cfg.reply.groups == "ignore" and not cfg.reply.watch_groups:
        return "白名单外私聊和群里 @我：不读（others、groups 都是 ignore）"
    nxt = float(store.get_meta(db, "others_read_at", 0) or 0) + cfg.reply.others_interval_s
    when = datetime.datetime.fromtimestamp(nxt, clockmod.tz(cfg.standin.timezone)).strftime("%m-%d %H:%M:%S")
    suffix = "；旁听 %d 个群" % len(cfg.reply.watch_groups) if cfg.reply.watch_groups else ""
    return "白名单外私聊和群里 @我：%s每 %d 秒读一次，%s%s" % ({True: "本轮读了；", False: "本轮没读；"}.get(read, ""),
                                                  cfg.reply.others_interval_s, "下一轮就读" if nxt <= now else "下次在 %s 之后" % when, suffix)

def is_small_talk(cfg, text):
    """不超过 8 个字、整条都由小词表里的词或表情组成就返回 True。问号不当标点去掉，「好？」照常交给工人。"""
    s = re.sub(r"\[[^\[\]\s]{1,8}\]", "\u263a", str(text or "").strip().lower())  # 飞书文本里的 [微笑] 算一个表情
    s = s.strip(" \t\r\n。.!！~～,，、")
    if not s or len(re.findall(r"[a-z0-9']+|\S", s)) > SMALL_MAX:  # 一个汉字、一个英文词各算一个字
        return False
    # 表情本体是 So；肤色修饰、变体选择符、零宽连接符跟在表情后面，一起算
    core = "".join(ch for ch in s if not (unicodedata.category(ch) in ("So", "Sk") or ch in "\ufe0f\u200d\u20e3"
                                         or "\U0001F3FB" <= ch <= "\U0001F3FF"))
    if not core.strip(" ，,、。.!！~～"):
        return True
    path = cfg.reply.skip_words_file or SMALLTALK_FILE
    if path not in _WORDS:  # 一轮里每条消息都要查；词表改了重启（下一轮 tick 是新进程）就生效
        with open(path, encoding="utf-8") as f:  # 词表里的空格去掉：「thank you」和「thankyou」一样对待
            _WORDS[path] = {w.replace(" ", "") for w in (ln.strip().lower() for ln in f) if w and not w.startswith("#")}
    return all(phrases.segments(p, _WORDS[path]) for p in ("".join(x.split()) for x in re.split(r"[，,、。.!！~～]+", core)) if p)

def _scan_list(db, cfg, lark, now, res):
    r = lark.list_p2p_chats(page_size=50)
    if not r.ok:
        return _fail(db, cfg, "p2p_list", now, r, res)
    chats = [c for c in (r.data.get("chats") or []) if isinstance(c, dict) and c.get("chat_id")]
    with store.tx(db):
        db.executemany("INSERT INTO chats(chat_id, name, kind, peer_id, updated_at) VALUES(?, ?, ?, ?, ?) "
                       "ON CONFLICT(chat_id) DO UPDATE SET name = excluded.name, kind = excluded.kind, "
                       "peer_id = excluded.peer_id, updated_at = excluded.updated_at",
                       [(c["chat_id"], c.get("name") or "", "bot" if c["chat_id"] == cfg.owner.bot_chat_id else "p2p",
                         c.get("p2p_target_id") or "", now) for c in chats])
        _ok_cursor(db, "p2p_list", now, now)
    return chats

def _scan_chat(db, cfg, lark, now, cid, allowed, res, notes):
    source = "chat:" + cid
    # 白名单外的会话不在前几名时不读，游标自然落后；这不是故障，不发截断通知
    got = _read(db, cfg, source, now, res, notes, lambda s: lark.read_chat(cid, s, max_pages=MAX_PAGES), not allowed)
    if got is None:
        return
    start, msgs, complete = got
    with store.tx(db):
        last = 0.0
        for m in msgs:
            ts = now if (ts := larkmod.parse_time(m.get("create_time"))) is None else ts
            last = max(last, ts)
            if allowed:
                _take(db, cfg, cid, m, ts, now, res, notes)
            elif m.get("message_id") and not _ignorable(cfg, m):
                _forward(cfg, notes, "other_chat", "other", cid, m)
        if last:
            db.execute("UPDATE chats SET last_active = max(coalesce(last_active, 0), ?) WHERE chat_id = ?", (last, cid))
        if complete:
            _ok_cursor(db, source, now - OVERLAP_S, now)
        elif last - last % 60 > start - start % 60:  # 读到上限：只推进到读到的最后一条所在的那一分钟
            _ok_cursor(db, source, last - last % 60, now)
        else:  # 还没走出起点那一分钟：这一分钟的消息比一轮能读的还多，跳过它，否则每轮卡在原地
            skip = start - start % 60
            _truncated(cfg, res, notes, source, "minute:%d" % skip, "minute", source, larkmod.iso(skip))
            _ok_cursor(db, source, skip + 60, now)

def _scan_watch_group(db, cfg, lark, now, cid, res, notes):
    source = "chat:" + cid
    got = _read(db, cfg, source, now, res, notes,
                lambda s: lark.read_chat(cid, s, max_pages=MAX_PAGES), True)
    if got is None:
        return
    start, msgs, complete = got
    _watch_group_name(db, lark, cid, now)
    shown = [m for m in msgs if m.get("message_id") and not _ignorable(cfg, m)]
    shown.sort(key=lambda m: (larkmod.parse_time(m.get("create_time")) or 0,
                              larkmod.position(m) or 0), reverse=True)
    last = max([larkmod.parse_time(m.get("create_time")) or 0 for m in msgs] or [0])
    skipped = not complete and last - last % 60 <= start - start % 60  # 一分钟里的消息就占满了页数，只能跳过这一分钟
    if complete:
        next_from = now - OVERLAP_S
    elif not skipped:
        next_from = last - last % 60
    else:
        next_from = start - start % 60 + 60
    try:
        old_seen = set(json.loads(store.get_meta(db, "watch_seen:" + cid, "[]") or "[]"))
    except (ValueError, TypeError):  # 记录读不出来：当成都没看过，不让一条坏记录停掉整轮扫描
        old_seen = set()
    fresh = [m for m in shown if m.get("message_id") not in old_seen]
    keep = [m["message_id"] for m in shown
            if (larkmod.parse_time(m.get("create_time")) or now) >= next_from - 60][:500]
    with store.tx(db):
        row = db.execute("SELECT name FROM chats WHERE chat_id = ?", (cid,)).fetchone()
        name = row["name"] if row else "群 …" + cid[-6:]
        for m in fresh[:3]:
            _forward(cfg, notes, "group_at", "watch", cid, m, name, key_tag="at")
        if len(fresh) > 3:
            notes.append(("group_at", "watch:%s:more:%s" % (cid, fresh[0]["message_id"]),
                          _T["watch_more"] % (name, len(fresh) - 3)))
        if keep or store.get_meta(db, "watch_seen:" + cid) is not None:
            store.set_meta(db, "watch_seen:" + cid, json.dumps(keep, ensure_ascii=False))
        if last:
            db.execute("UPDATE chats SET last_active = max(coalesce(last_active, 0), ?) WHERE chat_id = ?", (last, cid))
        _ok_cursor(db, source, next_from, now)
        if skipped:
            skip = start - start % 60
            _truncated(cfg, res, notes, source, "minute:%d" % skip, "minute", name, larkmod.iso(skip))

def _watch_group_name(db, lark, cid, now):
    row = db.execute("SELECT name, updated_at FROM chats WHERE chat_id = ?", (cid,)).fetchone()
    if row and row["name"] and row["updated_at"] and now - row["updated_at"] < 86400:
        return
    r = lark.chat_info(cid)
    name = r.data.get("name") if r.ok else None
    stamp = now if name else now - 86400 + 3600  # 取不到群名：一小时后再试，不等满一天
    name = name or (row["name"] if row and row["name"] else "群 …" + cid[-6:])  # 已有的名字留着，不拿占位名盖掉
    with store.tx(db):
        db.execute("INSERT INTO chats(chat_id, name, kind, peer_id, updated_at) VALUES(?, ?, 'group', '', ?) "
                   "ON CONFLICT(chat_id) DO UPDATE SET name=excluded.name, kind='group', updated_at=excluded.updated_at",
                   (cid, name, stamp))

def _scan_at_me(db, cfg, lark, now, res, notes):
    got = _read(db, cfg, "at_me", now, res, notes,
                lambda s: larkmod.paginate(lambda tok: lark.search_at_me(s, page_token=tok), "messages", MAX_PAGES))
    if got is None:
        return
    with store.tx(db):
        for m in got[1]:
            cid, ctype = str(m.get("chat_id") or ""), m.get("chat_type")
            # 私聊里的 @ 归私聊那条路。先看搜索结果自带的 chat_type；没有时才查会话表（表里只有私聊列表第一页）
            p2p = ctype == "p2p" if ctype else bool(db.execute(
                "SELECT 1 FROM chats WHERE chat_id = ? AND kind IN ('p2p', 'bot')", (cid,)).fetchone())
            if m.get("message_id") and cid and not p2p and not _ignorable(cfg, m):
                _forward(cfg, notes, "group_at", "at", cid, m, "群「%s」" % m["chat_name"] if m.get("chat_name") else "群")
        if not got[2]:  # 搜索结果是倒序的：读不全时缺的是较早的部分，没法按「最后一分钟」续读，只能通知
            _truncated(cfg, res, notes, "at_me", "%d" % now, "at_more")
        _ok_cursor(db, "at_me", now - OVERLAP_S, now)

def skip_reason(cfg, m):
    """不用起工人也不用回的消息，返回 (原因, 要转告机主的内容)；要处理的返回 (None, "")。
    对方的 AI 助手代回的不接话，免得两个助手互相回个没完；它带来的内容转告机主，只是「他在忙、稍后回你」就不转告。"""
    text = larkmod.message_text(m) if larkmod.is_text(m) else ""
    auto = phrases.auto_reply(text, cfg.owner.name)
    if auto:
        return "peer_assistant", "" if is_small_talk(cfg, auto[1]) or phrases.is_holding(auto[1], auto[0]) else auto[1]
    return "small_talk" if is_small_talk(cfg, text) else None, ""

def wants_reply(cfg, m):
    """对方发来的、要起工人处理的一条（撤回的、机器人发的、小词表里的、对方助手代回的都不算）。"""
    return bool(m.get("message_id")) and not _ignorable(cfg, m) and skip_reason(cfg, m)[0] is None

def _take(db, cfg, cid, m, ts, now, res, notes):
    """白名单会话里的一条：机主发言登记、对方的新消息入库（按 id 去重）。"""
    mid = m.get("message_id")
    if not mid or _ignorable(cfg, m, mine=False):
        return
    if larkmod.sender_id(m) == cfg.owner.open_id:
        if owner.is_owner_speech(db, cfg, cid, m, ts):
            owner.record_activity(db, cid, ts, larkmod.position(m))
            if cid not in res["owner_spoke"]:
                res["owner_spoke"].append(cid)
        return
    is_text = larkmod.is_text(m)
    name = (m.get("sender") if isinstance(m.get("sender"), dict) else {}).get("name") or ""
    text, (why, said) = larkmod.message_text(m) if is_text else None, skip_reason(cfg, m)
    status = "skipped" if why else "new"
    cur = db.execute(
        "INSERT INTO messages(id, chat_id, sender_id, sender_name, ts, text, text_len, kind, status, result_note, "
        "created_at, updated_at, pos) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
        (mid, cid, larkmod.sender_id(m), name, ts, text, len(text or ""), "text" if is_text else "other", status,
         why, now, now, larkmod.position(m)))
    res["new"] += int(cur.rowcount == 1 and status == "new")
    if cur.rowcount == 1 and said:  # 对方的助手常对每条消息都回同一句：同一句话一天只转告一次
        notes.append(("peer_assistant", "peer_assistant:%s:%d:%s" % (cid, ts // 86400, store.text_hash(said)),
                      _T["auto"] % (name or "对方", _clip(said))))

def _forward(cfg, notes, kind, tag, cid, m, where=None, key_tag=None):
    """白名单外私聊、群里 @我（where 是群名）：只转告机主「谁：前 40 字」，不入库、不起模型。"""
    t = _T
    body = _clip(larkmod.message_text(m)) if larkmod.is_text(m) else t["attach"]
    who = (m.get("sender") if isinstance(m.get("sender"), dict) else {}).get("name") or larkmod.sender_id(m) or "?"
    key_tag = key_tag or tag
    text = t[tag] % ((where, who, body) if tag == "watch" else ((who, where, body) if where else (who, body)))
    notes.append((kind, "%s:%s:%s" % (key_tag, cid, m["message_id"]), text))

def _clip(s):  # 合成一行，截到前 PREVIEW 字
    s = " ".join(s.split())
    return s[:PREVIEW] + ("…" if len(s) > PREVIEW else "")
def _ignorable(cfg, m, mine=True):  # 已删、机器人或系统消息；mine 为真时机主自己发的也算
    return (bool(m.get("deleted")) or larkmod.sender_type(m) == "app" or m.get("msg_type") == "system"
            or (mine and larkmod.sender_id(m) == cfg.owner.open_id))
def _truncated(cfg, res, notes, source, key, word, *args):
    res["truncated"].append(source)
    notes.append(("truncated", "truncated:%s:%s" % (source, key), _T[word] % args))

def _read(db, cfg, source, now, res, notes, fetch, quiet=False):
    """按游标读一个来源，返回 (起点, 消息, 是否读全)；来源已放弃或读失败返回 None。quiet：白名单外的私聊。
    白名单外私聊和 @我 隔 others_interval_s 才读：第一次读至少往回看一个间隔加重叠，否则两次读之间来的新联系人会漏报。"""
    row = db.execute("SELECT * FROM cursors WHERE source = ?", (source,)).fetchone()
    if row is not None and row["abandoned"]:
        res["abandoned"].append(source)
        return None
    new = row is None or row["from_ts"] is None  # 还没有游标：不回溯历史
    wide = (quiet or source == "at_me") * (cfg.reply.others_interval_s + OVERLAP_S)
    start = now - max(cfg.owner_aware.wait_for_owner_s + FIRST_LOOK_S, wide) if new else max(row["from_ts"], now - MAX_LOOKBACK_S)
    if not new and row["from_ts"] < now - MAX_LOOKBACK_S and not quiet:  # 键里带旧游标：游标没动时下一轮不会重复通知
        _truncated(cfg, res, notes, source, "lookback:%d" % row["from_ts"], "lookback", source)
    msgs, complete, err = fetch(start)
    if not complete and (err is not None or not msgs):
        return _fail(db, cfg, source, now, err, res)
    return start, msgs, complete

def _ok_cursor(db, source, from_ts, now):
    db.execute("INSERT INTO cursors(source, from_ts, fail_count, first_fail_at, note, updated_at) VALUES(?, ?, 0, "
               "NULL, NULL, ?) ON CONFLICT(source) DO UPDATE SET from_ts = excluded.from_ts, fail_count = 0, "
               "first_fail_at = NULL, note = NULL, updated_at = excluded.updated_at", (source, from_ts, now))

def _fail(db, cfg, source, now, r, res):
    """读失败：游标不动。身份失效不算这个来源的错，不计入放弃的天数，本轮也不再读别的来源。"""
    reason, t = r.reason if r is not None else "no_page_token", _T
    if r is not None and r.kind == larkmod.AUTH:
        res["errors"][source] = "auth"
        if store.get_meta(db, "lark_unavailable_since") is None:
            store.set_meta(db, "lark_unavailable_since", now)
        notify.alert(db, now, "lark_unavailable", True, t["auth"] % reason)
        return
    res["errors"][source] = reason
    # t0 是连续失败的起点。上次尝试已是满 3 天前（电脑合上、停机）时重新计时：中间没有尝试，两次失败不算连续失败了 3 天
    t0 = (db.execute("SELECT CASE WHEN ? - updated_at >= ? THEN ? ELSE ifnull(first_fail_at, ?) END FROM cursors "
                     "WHERE source = ?", (now, ABANDON_AFTER_S, now, now, source)).fetchone() or (now,))[0]
    gone = now - t0 >= ABANDON_AFTER_S
    db.execute("INSERT INTO cursors(source, fail_count, first_fail_at, abandoned, note, updated_at) "
               "VALUES(?, 1, ?, ?, ?, ?) ON CONFLICT(source) DO UPDATE SET fail_count = fail_count + 1, "
               "first_fail_at = excluded.first_fail_at, abandoned = excluded.abandoned, note = excluded.note, "
               "updated_at = excluded.updated_at", (source, t0, int(gone), reason, now))
    if gone:
        res["abandoned"].append(source)
        label = source
        if source.startswith("chat:"):
            row = db.execute("SELECT name, kind FROM chats WHERE chat_id = ?", (source[5:],)).fetchone()
            if row and row["kind"] == "group":
                label = row["name"] or "群 …" + source[-6:]
        notify.alert(db, now, "source_abandoned:" + source, True, t["abandon"] % (label, reason))
