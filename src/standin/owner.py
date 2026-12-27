"""机主：机器人私聊或口令群里的口令、口令群核对和往口令群发通知、先等机主自己回、本人已回就让路、停机开关。

管：口令读取与四个条件、口令群（免机器人选项下只有机主一个人的群）的独群核对、往群里发消息的唯一出口、发送权限核对、STOP 文件、wait_for_owner_s、三个让路时点（挑批次时看登记的发言、派工人前现读一次会话、发送前再现读一次）、
本人回过以后更早的草稿作废、派工人前读到的上下文里每条是谁说的（对方、机主本人、助手代发）、「机主名下的消息哪些是助手代发的」、quiet_hours。
不管：口令执行里的发送（approve 只写票据，见 outbox.create_approval）、通知的合并和发送（notify）。助手代发的回复也挂在机主名下，当成机主发言会让后面的消息全部让路，
所以先按 outbox 里记的 sent_msg_id 排除；结果不明、id 还没回填的，按对账窗口内正文哈希一致排除。
"""

import json, os, re

from standin import lark as larkmod, notify, outbox, store, worker

COMMANDS = {"停": "stop", "开": "start", "状态": "status", "stop": "stop", "start": "start", "status": "status"}
RECHECK_MIN_S, OVERLAP_S, FIRST_LOOK_S = 30, 120, 600  # RECHECK_MIN_S：发送前重读口令的节流间隔
RECENT_PAGE = 50  # 派工人前现读的一页：最新的这么多条，够放下本批和它之前的上下文
CTL_TTL_S = 600  # 口令群核对结果最多信这么久；过期后在读口令、发通知之前重新核对
SCOPE_TTL_S = 300  # 发送权限的核对结果缓存多久：补了权限重新登录后最多等这么久
# 这些状态的 outbox 行对应的消息可能已经出现在会话里（not_found 也可能是迟到）
_MAYBE_OURS = ("pending", "sent", "unknown", "sent_unverified", "duplicate", "not_found", "resolved_sent")
_T = {"stop": "已停：不再派工人、不再发送。发「开」恢复。", "start": "已恢复。", "send": "草稿 %d 已批准，下一轮发出。",
      "refused": "草稿 %d 没有批准：%s", "dropped": "草稿 %d 已丢弃。", "no_draft": "没有草稿 %d。", "on": "已停",
      "not_open": "草稿 %d 现在是 %s，没有改。", "off": "运行中", "status": "模式 %s；%s；待处理 %d 条；草稿 %d 份；锁住的会话 %d 个。"}
# 排在机主最后一次发言之前的消息：messages 表查询里的条件。两边都有顺序号时按顺序号比，否则同一分钟的也算在之前
ANSWERED = ("EXISTS (SELECT 1 FROM owner_activity o WHERE o.chat_id = messages.chat_id AND CASE WHEN messages.pos IS NOT NULL "
            "AND o.last_pos IS NOT NULL THEN messages.pos < o.last_pos ELSE messages.ts <= o.last_ts END)")
stopped = lambda cfg: os.path.exists(cfg.stop_path)  # noqa: E731
wait_over = lambda cfg, first_new_ts, now: now - first_new_ts >= cfg.owner_aware.wait_for_owner_s  # noqa: E731
commands_due = lambda db, clock: clock.now() - float(store.get_meta(db, "bot_cmds_read_at", 0)) >= RECHECK_MIN_S
_minute = lambda ts: ts - ts % 60  # noqa: E731

def parse_command(text):
    """整句精确匹配（去首尾空白、大小写不敏感），返回 (cmd, arg) 或 None；cmd 为 send、drop 时 arg 是草稿号 int。"""
    s = " ".join(str(text or "").split()).lower()
    if s in COMMANDS:
        return (COMMANDS[s], None)
    m = re.fullmatch(r"(?:(不发|发) ?|(send|drop) )([0-9]{1,6})", s)
    return ("send" if (m.group(1) or m.group(2)) in ("发", "send") else "drop", int(m.group(3))) if m else None

def read_commands(db, cfg, lark, clock):
    """读新口令，返回 [(msg_id, cmd, arg)]，读失败 None。会话、发送人、晚于安装时间、整句匹配四个条件都满足才算。
    口令会话：带机器人时是机器人私聊；免机器人时是核对通过的口令群（核对不过或读不到返回 None：这一轮什么都不发）；
    两样都没有返回 []：停、开、批准只走命令行。工具自己发进口令群的通知按消息 id 跳过。"""
    out, now, chat = [], clock.now(), command_chat(db, cfg)
    if not chat:
        return []
    src = "bot" if cfg.owner.bot else "control"
    if not cfg.owner.bot and not control_ok(db, cfg, lark, now):
        store.set_meta(db, "bot_cmds_read_at", now)
        return None
    floor = _minute(store.installed_at(db))  # 时间只到分钟：安装那一分钟发的口令也认，否则装完马上发「停」会被当成旧消息
    start = max(floor, db.execute("SELECT coalesce((SELECT from_ts FROM cursors WHERE source = ?), ?)",
                                  (src, now - FIRST_LOOK_S)).fetchone()[0])
    store.set_meta(db, "bot_cmds_read_at", now)  # 记的是「试过」：读失败时也按 30 秒节流，不在每次发送前狂读
    msgs, complete, err = lark.read_chat(chat, start, as_="user")
    if not complete and (err is not None or not msgs):  # 记下连续失败的起点，loop 据此判断要不要告警
        db.execute("INSERT INTO cursors(source, fail_count, first_fail_at, updated_at) VALUES(?, 1, ?, ?) "
                   "ON CONFLICT(source) DO UPDATE SET fail_count = fail_count + 1, first_fail_at = "
                   "coalesce(first_fail_at, excluded.first_fail_at), updated_at = excluded.updated_at", (src, now, now))
        first = db.execute("SELECT first_fail_at FROM cursors WHERE source = ?", (src,)).fetchone()[0]
        notify.alert(db, now, "bot_unreadable", now - first >= 600, "读不到口令会话，看不到你的口令，已暂停代发")  # 偶尔失败一次不打扰
        return None
    notify.alert(db, now, "bot_unreadable", False, "口令会话恢复可读")
    if not cfg.owner.bot and any(larkmod.sender_id(m) not in (cfg.owner.open_id, "", None) and m.get("msg_type") != "system"
                                 for m in msgs):  # 口令群里有了别人的话：不等缓存过期，现在就重新核对
        if db.execute("DELETE FROM meta WHERE k IN ('ctl_ok', 'ctl_ok_at')") and not control_ok(db, cfg, lark, now):
            return None
    with store.tx(db):
        for m in msgs:
            ts, hit = larkmod.parse_time(m.get("create_time")), parse_command(larkmod.message_text(m))
            if (larkmod.sender_id(m) == cfg.owner.open_id and ts is not None and ts >= floor and not m.get("deleted")
                    and str(m.get("chat_id") or chat) == chat and hit and m.get("message_id")
                    and db.execute("INSERT OR IGNORE INTO bot_cmds(msg_id, cmd, arg, at) VALUES(?, ?, ?, ?)",
                                   (m["message_id"], hit[0], hit[1], now)).rowcount == 1):
                out.append((m["message_id"], *hit))
        # 游标按读到的服务端时间推进，不超过本机「现在」减重叠：本机时钟快了又被校正回来时，口令不会落在游标之前
        seen = [_minute(t) for t in (larkmod.parse_time(m.get("create_time")) for m in msgs) if t is not None]
        nxt = min(now - OVERLAP_S, max(seen, default=start)) if complete else max(seen, default=start)
        db.execute("INSERT INTO cursors(source, from_ts, updated_at) VALUES(?, ?, ?) ON CONFLICT(source) "
                   "DO UPDATE SET from_ts = excluded.from_ts, fail_count = 0, first_fail_at = NULL, "
                   "updated_at = excluded.updated_at", (src, max(nxt, start), now))
    return out

def command_chat(db, cfg):
    """读口令的会话：带机器人时是机器人私聊；免机器人时是没被停用的口令群；都没有返回空串。"""
    c = cfg.owner.bot_chat_id if cfg.owner.bot else cfg.owner.control_chat_id
    return c if cfg.owner.bot or c and store.get_meta(db, "ctl_off") != c else ""

def check_control(lark, chat_id, open_id, allow):
    """独群核对（不碰库），返回 (ok | bad | unread, 原因)。bad 是明确不合格，unread 是读不到或字段不全。"""
    r = lark.chat_info(chat_id)
    d, n = r.data if r.ok else {}, lambda k: larkmod._int(d.get(k))  # 人数类字段是字符串
    if any(d.get(k) in (None, "") for k in "chat_mode chat_type user_count bot_count owner_id external chat_status".split()) \
            or d.get("owner_id_type", "open_id") != "open_id":
        return "unread", "读不到完整的群信息（%s）" % (r.reason or "缺字段")
    bad = [why for hit, why in (
        (d["chat_mode"] != "group", "不是普通群（%s）" % d["chat_mode"]), (d["chat_type"] != "private", "是公开群，别人搜得到"),
        (n("user_count") != 1, "群里有 %s 个人，只能有你自己" % d["user_count"]),
        (n("bot_count") != 0, "群里有机器人"), ("agent_count" in d and n("agent_count") != 0, "群里有智能体"),
        (d["external"] is not False, "是外部群"), (d["owner_id"] != open_id, "群主不是你"),
        (d["chat_status"] != "normal", "群状态是 %s" % d["chat_status"]), (chat_id in allow, "它也在代回白名单里")) if hit]
    return ("bad", "、".join(bad)) if bad else ("ok", "")

def control_ok(db, cfg, lark, now):
    """口令群核对在有效期内吗。lark 为 None 时只看缓存。过期就现核：通过 True；明确不合格 False（停用口令群、live 降回 notify、
    告警写明原因）；读不到 None（这一轮什么都不发，状态变化时告警一次）。"""
    chat = command_chat(db, cfg)
    if cfg.owner.bot or not chat:
        return False
    if store.get_meta(db, "ctl_ok") == chat and now - float(store.get_meta(db, "ctl_ok_at", 0)) < CTL_TTL_S:
        return True
    if lark is None:
        return False
    state, why = check_control(lark, chat, cfg.owner.open_id, cfg.reply.allow)
    db.execute("DELETE FROM meta WHERE k IN ('ctl_ok', 'ctl_ok_at')")
    if state != "bad":
        notify.alert(db, now, "control_unread", state == "unread", "口令群%s" % (why + "：这一轮什么都不发" if why else "恢复可读"))
    if state == "ok":
        store.set_meta(db, "ctl_ok", chat)
        store.set_meta(db, "ctl_ok_at", now)
        return True
    if state == "unread":
        return None
    store.set_meta(db, "ctl_off", chat)
    store.set_meta(db, "ctl_off_why", why)
    live = store.current_mode(db, cfg) == "live"
    if live:
        store.record_mode(db, "notify", now, "auto", "control_bad")
    notify.enqueue(db, now, "alert", "control_bad:%s:%r" % (chat, now), "口令群 %s 核对不过（%s），已停用：通知改走本机，口令只能用命令行%s。"
                   "修法：新建一个只有你自己的群，再 ./standin control 群名" % (chat, why, "，全自动已降回 notify" * live), urgent=True)
    return False

def post_control(db, cfg, lark, clock, text, key):
    """以机主身份往口令群发一条通知。全系统往群里发消息只有这一处：目标只能是配置的口令群，独群核对要在有效期内。"""
    now, chat = clock.now(), command_chat(db, cfg)
    if cfg.owner.bot or not chat or chat != cfg.owner.control_chat_id or not control_ok(db, cfg, lark, now):
        return larkmod.LarkResult(larkmod.LOCAL, reason="control_refused")
    r = lark.send_to_chat(chat, text, key)
    if r.ok and r.data.get("message_id"):  # 这条也挂在机主名下：记下 id，读口令时当成处理过的跳过
        db.execute("INSERT OR IGNORE INTO bot_cmds(msg_id, cmd, at) VALUES(?, 'self', ?)", (r.data["message_id"], now))
    return r

def send_missing(db, cfg, lark, now):
    """缺的发送权限，空串表示齐了。结果缓存 SCOPE_TTL_S；auth check 读不出时沿用上次的结论（没有结论按齐了：
    真发送时缺权限会被服务端明确拒绝，不会重发），并告诉机主一次权限状态读不出。"""
    if now - float(store.get_meta(db, "send_scopes_at", 0) or 0) >= SCOPE_TTL_S:
        miss = larkmod.missing_scopes(lark.auth_check(larkmod.SEND_SCOPES))
        notify.alert(db, now, "scopes_unread", miss is None, "发送权限读不出（auth check 的输出看不懂），先照常发，缺权限时"
                     "会被飞书拒掉转成草稿。修法：./standin doctor" if miss is None else "发送权限又读得出了")
        if miss is not None:
            store.set_meta(db, "send_scopes_at", now)
            store.set_meta(db, "send_scopes_missing", " ".join(miss))
            notify.alert(db, now, "send_scopes", bool(miss), "缺发送权限 %s，草稿和口令群通知发不出。修法：%s" % (
                " ".join(miss), lark.login(larkmod.scopes_for(cfg, True))) if miss else "发送权限齐了")
    return store.get_meta(db, "send_scopes_missing") or ""

def apply_command(db, cfg, clock, cmd, arg):
    """执行一条口令，返回给机主的回执文本。stop 写 STOP 并终止在跑的工人；send 只写票据。"""
    if cmd in ("stop", "start"):
        set_stop(cfg, cmd == "stop")
        if cmd == "stop":
            worker.terminate_running(db)
        return _T[cmd]
    if cmd == "send":
        try:
            outbox.create_approval(db, cfg, clock, arg, "bot" if cfg.owner.bot else "control")
        except outbox.ApprovalRefused as e:
            return _T["refused"] % (arg, e)
        return _T["send"] % arg
    if cmd == "drop":
        row = db.execute("SELECT state FROM drafts WHERE id = ?", (arg,)).fetchone()
        if row is None or row["state"] != "open":
            return _T["no_draft"] % arg if row is None else _T["not_open"] % (arg, row["state"])
        db.execute("UPDATE drafts SET state = 'dropped' WHERE id = ? AND state = 'open'", (arg,))
        return _T["dropped"] % arg
    if cmd == "status":
        n = db.execute("SELECT (SELECT count(*) FROM messages WHERE status IN ('new', 'running')), (SELECT count(*) "
                       "FROM drafts WHERE state = 'open'), (SELECT count(*) FROM chat_locks)").fetchone()
        return _T["status"] % ((store.current_mode(db, cfg), _T["on"] if stopped(cfg) else _T["off"]) + tuple(n))
    raise ValueError(cmd)

def bot_chat_wrong(db, cfg, lark):
    """配置的机器人私聊，私聊对象不是自己的应用机器人（私聊列表登记的对象和 auth status 里 bot 的 openId 对不上）就返回 True；
    看不出来返回 False。应用机器人的 openId 记在库里，对不上时先现查一次再下结论。"""
    row = db.execute("SELECT peer_id FROM chats WHERE chat_id = ?", (cfg.owner.bot_chat_id,)).fetchone()
    peer, app = row and row["peer_id"], store.get_meta(db, "app_bot_id")
    if not cfg.owner.bot or not peer or app == peer:
        return False
    r = lark.auth_status(verify=True)
    app = (larkmod.identity(r.envelope, "bot").get("openId") if r.ok else None) or app
    if app:
        store.set_meta(db, "app_bot_id", app)
    return bool(app) and app != peer

def set_stop(cfg, on):
    """写或删 STOP 文件。终止在跑的工人要用库，由调用方另调 worker.terminate_running(db)。"""
    if on:
        store.ensure_state_dir(cfg.state_dir)
        os.close(os.open(cfg.stop_path, os.O_WRONLY | os.O_CREAT, 0o600))
    elif os.path.exists(cfg.stop_path):
        os.remove(cfg.stop_path)

def is_owner_speech(db, cfg, chat_id, m, ts=None):
    """这条消息是不是机主本人说的话（排除助手以机主身份代发的）。"""
    if larkmod.sender_id(m) != cfg.owner.open_id or m.get("deleted") or (m.get("message_id") and db.execute(
            "SELECT 1 FROM outbox WHERE sent_msg_id = ?", (m["message_id"],)).fetchone()):
        return False
    ts = larkmod.parse_time(m.get("create_time")) if ts is None else ts  # 读不出时间时宁可当作本人说过话：多让路只会少回
    # 按正文排除只用于还不知道消息 id 的发送；已知 id 的再按正文排除，会把机主亲手打的同样的话吞掉
    return ts is None or db.execute(
        "SELECT 1 FROM outbox WHERE chat_id = ? AND text_hash = ? AND sent_msg_id IS NULL AND state IN (%s) AND ? "
        "BETWEEN created_at - ? AND created_at + ?" % ",".join("?" * len(_MAYBE_OURS)),
        (chat_id, store.text_hash(larkmod.message_text(m))) + _MAYBE_OURS
        + (ts, outbox.WINDOW_BEFORE_S, outbox.WINDOW_AFTER_S)).fetchone() is None

def record_activity(db, chat_id, ts, pos=None):
    """登记机主在会话里的最后发言时间和顺序号（只增不减）。时间一样而有一边没有顺序号时顺序号记成未知。
    不开事务，调用方可以放进自己的事务里。"""
    db.execute("INSERT INTO owner_activity(chat_id, last_ts, last_pos) VALUES(?, ?, ?) ON CONFLICT(chat_id) DO UPDATE "
               "SET last_pos = CASE WHEN excluded.last_ts > last_ts THEN excluded.last_pos WHEN excluded.last_ts = last_ts "
               "THEN max(last_pos, excluded.last_pos) ELSE last_pos END, last_ts = max(last_ts, excluded.last_ts)",
               (chat_id, ts, pos))

def yield_pending(db, chat_id, now):
    """把会话里机主发言之前的 new 消息记成 yielded，返回改了几条。"""
    return db.execute("UPDATE messages SET status = 'yielded', updated_at = ? WHERE chat_id = ? AND status = 'new' AND "
                      + ANSWERED, (now, chat_id)).rowcount

# 这些拒绝码在闸门里都排在现读会话之后：正文起草好以后刚看过，机主还没说话。他正好在看过之后、存草稿之前说的，也算在正文之后
LOOKED = ("repeat_reply", "claim_done", "owner_status", "wrong_name", "not_live", "missing_scope")

def drop_answered(db):
    """机主自己回过的：同一个会话里更早的、还挂着等批的草稿作废，返回作废了几份。只动这样的草稿：它答的每一条都排在机主最后一次发言之前，
    而且正文是在他说话之前起草好的。消息的先后按顺序号比，缺顺序号时同一分钟里的分不清，不动。机主说话的时间只到分钟：同一分钟里存下的草稿，
    只有 LOOKED 那几种确定起草在他说话之前，别的不动。有批准票据等着执行的留给票据那条路。"""
    n = 0
    with store.tx(db):
        for d in db.execute("SELECT d.*, o.last_ts, o.last_pos FROM drafts d JOIN owner_activity o ON o.chat_id = d.chat_id WHERE d.state = "
                            "'open' AND d.created_at < o.last_ts - o.last_ts %% 60 + 60 * (d.reason_code IN (%s)) AND NOT EXISTS (SELECT 1 FROM "
                            "approvals a WHERE a.draft_id = d.id AND a.state = 'open')" % ",".join("?" * len(LOOKED)), LOOKED).fetchall():
            ids = {d["source_msg_id"], *json.loads(d["covers"] or "[]")}
            before = db.execute("SELECT count(*) FROM messages WHERE id IN (%s) AND chat_id = ? AND CASE WHEN pos IS NOT NULL AND ? IS NOT "
                                "NULL THEN pos < ? ELSE ts < ? END" % ",".join("?" * len(ids)), [*ids, d["chat_id"], d["last_pos"],
                                d["last_pos"], _minute(d["last_ts"])]).fetchone()[0]
            if before == len(ids):
                n += db.execute("UPDATE drafts SET state = 'dropped', note = ? WHERE id = ?", (outbox.OWNER_ANSWERED, d["id"])).rowcount
    return n

def spoke_after(db, cfg, lark, chat_id, after_ts, after_id=None, since=None, seen=None):
    """发送前现读会话：after_id（时间 after_ts）之后机主说过话没有（读不全返回 None）。
    两条都有顺序号时按顺序号比；否则读到 after_id 时按列表顺序，再不然同一分钟的也算在之后。
    since：从更早的时刻读起。seen：给了 dict 就记下读到的 all（全部）和 later（after_id 之后的），调用方不用再读一次。"""
    msgs, complete, _ = lark.read_chat(chat_id, (after_ts if since is None else min(since, after_ts)) - 60)  # 列表里的时间只到分钟
    if not complete:
        return None
    idx = next((i + 1 for i, m in enumerate(msgs) if m.get("message_id") == after_id), None)
    ref = larkmod.position(msgs[idx - 1]) if idx else next(iter(db.execute(
        "SELECT pos FROM messages WHERE id = ?", (after_id,)).fetchone() or ()), None)
    seen = {} if seen is None else seen
    seen.update(all=msgs, later=[])
    for i, m in enumerate(msgs):
        ts, p = larkmod.parse_time(m.get("create_time")), larkmod.position(m)
        after = (p > ref if p is not None and ref is not None else i >= idx if idx is not None
                 else ts is None or ts >= _minute(after_ts))
        if after and is_owner_speech(db, cfg, chat_id, m, ts):
            record_activity(db, chat_id, ts or after_ts, p)
            return True
        seen["later"] += [m] * after
    return False

def recent_context(db, cfg, lark, chat_id, batch_ids, n, now):
    """派工人前现读会话最新一页（和发送前现读同一条命令，倒序），返回 (上下文, 机主说过话没有)。
    上下文：本批最新一条之前、不属于本批的最多 n 条，时间正序，每条 (who, 消息)，who 取 peer、owner、standin。
    机主在本批之后说过话（助手代发的不算）：登记发言时间，返回 ([], True)。读失败、这页没有本批或不是倒序：返回 None。
    每条都有顺序号时按顺序号排；否则按列表顺序，并要求时间不倒退。"""
    r, ids = lark.list_messages(chat_id, order="desc", page_size=RECENT_PAGE), set(batch_ids)
    msgs = [m for m in ((r.data.get("messages") or []) if r.ok else []) if isinstance(m, dict)][::-1]
    pos = [larkmod.position(m) for m in msgs]
    if None not in pos:  # 顺序号重复说明这页不对劲
        msgs, seen = sorted(msgs, key=larkmod.position), [] if len(set(pos)) == len(pos) else [1, 0]
    else:
        seen = [t for t in (larkmod.parse_time(m.get("create_time")) for m in msgs) if t is not None]
    last = max((i for i, m in enumerate(msgs) if m.get("message_id") in ids), default=None)
    if last is None or any(a > b for a, b in zip(seen, seen[1:])):
        return None
    for m in msgs[last + 1:]:  # 按顺序判断「之后」，和发送前现读读到本批消息时的口径一样
        ts = larkmod.parse_time(m.get("create_time"))
        if larkmod.sender_id(m) == cfg.owner.open_id and is_owner_speech(db, cfg, chat_id, m, ts):
            record_activity(db, chat_id, ts or now, larkmod.position(m))
            return [], True
    ctx = []
    for m in msgs[:last + 1]:
        if m.get("message_id") in ids or m.get("deleted") or larkmod.sender_type(m) == "app" \
                or m.get("msg_type") == "system":
            continue
        if larkmod.sender_id(m) != cfg.owner.open_id:
            ctx.append(("peer", m))
        else:
            ctx.append(("owner" if is_owner_speech(db, cfg, chat_id, m) else "standin", m))
    return ctx[-n:], False
