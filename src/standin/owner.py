"""机主：机器人私聊口令、先等机主自己回、本人已回就让路、安静时段、停机开关。

管：口令读取与四个条件、STOP 文件、wait_for_owner_s、三个让路时点（挑批次时看登记的发言、派工人前现读一次会话、发送前再现读一次）、
派工人前读到的上下文里每条是谁说的（对方、机主本人、助手代发）、「机主名下的消息哪些是助手代发的」、quiet_hours。
不管：口令执行里的发送（approve 只写票据，见 outbox.create_approval）、通知的合并和发送（notify）。助手代发的回复也挂在机主名下，当成机主发言会让后面的消息全部让路，
所以先按 outbox 里记的 sent_msg_id 排除；结果不明、id 还没回填的，按对账窗口内正文哈希一致排除。
"""

import os, re

from standin import lark as larkmod, notify, outbox, store, worker

COMMANDS = {"停": "stop", "开": "start", "状态": "status", "stop": "stop", "start": "start", "status": "status"}
RECHECK_MIN_S, OVERLAP_S, FIRST_LOOK_S = 30, 120, 600  # RECHECK_MIN_S：发送前重读口令的节流间隔
RECENT_PAGE = 50  # 派工人前现读的一页：最新的这么多条，够放下本批和它之前的上下文
# 这些状态的 outbox 行对应的消息可能已经出现在会话里（not_found 也可能是迟到）
_MAYBE_OURS = ("pending", "sent", "unknown", "sent_unverified", "duplicate", "not_found", "resolved_sent")
_T = {"stop": "已停：不再派工人、不再发送。发「开」恢复。", "start": "已恢复。", "send": "草稿 %d 已批准，下一轮发出。",
      "refused": "草稿 %d 没有批准：%s", "dropped": "草稿 %d 已丢弃。", "no_draft": "没有草稿 %d。", "on": "已停",
      "not_open": "草稿 %d 现在是 %s，没有改。", "off": "运行中", "status": "模式 %s；%s；待处理 %d 条；草稿 %d 份；锁住的会话 %d 个。"}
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
    """读新口令，返回 [(msg_id, cmd, arg)]，读失败 None。会话、发送人、晚于安装时间、整句匹配四个条件都满足才算。"""
    out, now, bot = [], clock.now(), cfg.owner.bot_chat_id
    if not bot:
        return []
    floor = _minute(store.installed_at(db))  # 时间只到分钟：安装那一分钟发的口令也认，否则装完马上发「停」会被当成旧消息
    start = max(floor, db.execute("SELECT coalesce((SELECT from_ts FROM cursors WHERE source = 'bot'), ?)",
                                  (now - FIRST_LOOK_S,)).fetchone()[0])
    store.set_meta(db, "bot_cmds_read_at", now)  # 记的是「试过」：读失败时也按 30 秒节流，不在每次发送前狂读
    msgs, complete, err = lark.read_chat(bot, start, as_="user")
    if not complete and (err is not None or not msgs):  # 记下连续失败的起点，loop 据此判断要不要告警
        db.execute("INSERT INTO cursors(source, fail_count, first_fail_at, updated_at) VALUES('bot', 1, ?, ?) "
                   "ON CONFLICT(source) DO UPDATE SET fail_count = fail_count + 1, first_fail_at = "
                   "coalesce(first_fail_at, excluded.first_fail_at), updated_at = excluded.updated_at", (now, now))
        first = db.execute("SELECT first_fail_at FROM cursors WHERE source = 'bot'").fetchone()[0]
        notify.alert(db, now, "bot_unreadable", now - first >= 600, "读不到机器人私聊，看不到你的口令，已暂停代发")  # 偶尔失败一次不打扰
        return None
    notify.alert(db, now, "bot_unreadable", False, "机器人私聊恢复可读")
    with store.tx(db):
        for m in msgs:
            ts, hit = larkmod.parse_time(m.get("create_time")), parse_command(larkmod.message_text(m))
            if (larkmod.sender_id(m) == cfg.owner.open_id and ts is not None and ts >= floor and not m.get("deleted")
                    and str(m.get("chat_id") or bot) == bot and hit and m.get("message_id")
                    and db.execute("INSERT OR IGNORE INTO bot_cmds(msg_id, cmd, arg, at) VALUES(?, ?, ?, ?)",
                                   (m["message_id"], hit[0], hit[1], now)).rowcount == 1):
                out.append((m["message_id"], *hit))
        # 游标按读到的服务端时间推进，不超过本机「现在」减重叠：本机时钟快了又被校正回来时，口令不会落在游标之前
        seen = [_minute(t) for t in (larkmod.parse_time(m.get("create_time")) for m in msgs) if t is not None]
        nxt = min(now - OVERLAP_S, max(seen, default=start)) if complete else max(seen, default=start)
        db.execute("INSERT INTO cursors(source, from_ts, updated_at) VALUES('bot', ?, ?) ON CONFLICT(source) "
                   "DO UPDATE SET from_ts = excluded.from_ts, fail_count = 0, first_fail_at = NULL, "
                   "updated_at = excluded.updated_at", (max(nxt, start), now))
    return out

def apply_command(db, cfg, clock, cmd, arg):
    """执行一条口令，返回给机主的回执文本。stop 写 STOP 并终止在跑的工人；send 只写票据。"""
    if cmd in ("stop", "start"):
        set_stop(cfg, cmd == "stop")
        if cmd == "stop":
            worker.terminate_running(db)
        return _T[cmd]
    if cmd == "send":
        try:
            outbox.create_approval(db, cfg, clock, arg, "bot")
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
    if not peer or app == peer:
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
    """把会话里机主发言之前的 new 消息记成 yielded，返回改了几条。两边都有顺序号时按顺序号比，否则同一分钟的也算在之前。"""
    return db.execute("UPDATE messages SET status = 'yielded', updated_at = ? WHERE chat_id = ? AND status = 'new' AND "
                      "EXISTS (SELECT 1 FROM owner_activity o WHERE o.chat_id = messages.chat_id AND CASE WHEN "
                      "messages.pos IS NOT NULL AND o.last_pos IS NOT NULL THEN messages.pos < o.last_pos "
                      "ELSE messages.ts <= o.last_ts END)", (now, chat_id)).rowcount

def spoke_after(db, cfg, lark, chat_id, after_ts, after_id=None):
    """发送前现读会话：after_id（时间 after_ts）之后机主说过话没有（读不全返回 None）。
    两条都有顺序号时按顺序号比；否则读到 after_id 时按列表顺序，再不然同一分钟的也算在之后。"""
    msgs, complete, _ = lark.read_chat(chat_id, after_ts - 60)  # 列表里的时间只到分钟
    if not complete:
        return None
    idx = next((i + 1 for i, m in enumerate(msgs) if m.get("message_id") == after_id), None)
    ref = larkmod.position(msgs[idx - 1]) if idx else next(iter(db.execute(
        "SELECT pos FROM messages WHERE id = ?", (after_id,)).fetchone() or ()), None)
    for i, m in enumerate(msgs):
        ts, p = larkmod.parse_time(m.get("create_time")), larkmod.position(m)
        after = (p > ref if p is not None and ref is not None else i >= idx if idx is not None
                 else ts is None or ts >= _minute(after_ts))
        if after and is_owner_speech(db, cfg, chat_id, m, ts):
            record_activity(db, chat_id, ts or after_ts, p)
            return True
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
