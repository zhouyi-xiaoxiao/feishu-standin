"""出站：意图落盘、真正发送、读回核对、三分类、对账、人工解锁、批准票据。

管：每条来源消息最多一条在世的 outbox 记录（库里有部分唯一索引兜底）；先写意图再调命令行；结果只分 sent / failed / unknown 三类（再加读回不一致的 sent_unverified）；对账的终点；批准票据。
不管：能不能发（gate 管）、给机主的私信怎么合并（notify 管）。任何情况下都不自动重发：结果不明就锁会话等对账，对账定不了就交给机主。
"""

import contextlib, hashlib, json, os, sqlite3
from standin import clock as clockmod, lark as larkmod, notify, store

STATES = ("pending", "sent", "failed", "unknown", "sent_unverified", "duplicate", "not_found",
          "resolved_sent", "resolved_not_sent")
LIVE_STATES = ("pending", "sent", "unknown", "sent_unverified", "duplicate", "resolved_sent")
OPEN_STATES = ("pending", "unknown", "sent_unverified")  # 每轮要对账的
CRASH_POINTS = ("after_intent", "after_call", "before_record")
WINDOW_BEFORE_S, WINDOW_AFTER_S = 180, 900  # 对账读窗口：意图前 3 分钟（时间只到分钟，再留两分钟时钟偏差）到后 15 分钟
SECOND_READ_GAP_S, PARTIAL_NOTIFY_S, APPROVAL_TTL_S = 600, 7200, 86400  # 两次完整读至少隔 600 秒才判 not_found
RECON_MAX_PER_ROUND = 5
RECON_BACKOFF_S = (60, 120, 240, 480, 900)
NOT_FOUND_NOTE = "可能已延迟送达，先在飞书里看一眼再决定"
OWNER_ANSWERED = "owner_answered"  # 草稿的 note：机主自己回过了才作废的，不是他丢弃的

def _recon_meta_key(kind, oid):
    return "recon_%s:%s" % (kind, oid)

def _clear_recon_meta(db, oid):
    db.execute("DELETE FROM meta WHERE k IN (?, ?)", (_recon_meta_key("partial_count", oid),
                                                       _recon_meta_key("next_at", oid)))

def _partial_meta(db, oid):
    count = int(store.get_meta(db, _recon_meta_key("partial_count", oid), 0) or 0)
    next_at = store.get_meta(db, _recon_meta_key("next_at", oid))
    return count, float(next_at) if next_at is not None else None


def _lock_2h(db, row, since, now, notes):
    """读不全满 2 小时提醒一次，按第一次读不全计时；真正去读、退避跳过、排队没排上都要查。"""
    if since is None or now - since < PARTIAL_NOTIFY_S or row["notified_at"] is not None:
        return
    db.execute("UPDATE outbox SET notified_at = ? WHERE id = ?", (now, row["id"]))
    notes.append(("lock_2h", "lock_2h:%d" % row["id"], "会话「%s」有一条发送 2 小时还对不上账（读不全）。在飞书里看一眼后运行 ./standin unlock "
                  "%s --sent 或 ./standin unlock %s --not-sent" % (_name(db, row["chat_id"]), row["chat_id"], row["chat_id"]), False))


class CrashForTest(BaseException):
    """STANDIN_TEST_CRASH_AT 注入的崩溃。继承 BaseException，免得被普通 except 吞掉。"""

class ApprovalRefused(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code

class AlreadyLive(Exception):
    """写意图时撞上「同一条消息只能有一条在世记录」的唯一索引。闸门本该先拦住。"""

def crash_point(name):
    if os.environ.get("STANDIN_TEST_CRASH_AT") == name:
        raise CrashForTest(name)
def idem_key(chat_id, source_msg_id, seq):
    """幂等键：'sd-' + sha256(chat|source|seq) 前 40 位，共 43 个字符（命令行上限 50）。"""
    return "sd-" + hashlib.sha256(("%s|%s|%s" % (chat_id, source_msg_id, seq)).encode()).hexdigest()[:40]
def _q(n):
    return ",".join("?" * n)

@contextlib.contextmanager
def _tx(db, now):
    """写事务，事务里要发的通知攒着，提交后再入队：notify 可能自己开事务，不能嵌套。"""
    notes = []
    with store.tx(db):
        yield notes
    for kind, key, text, urgent in notes:
        notify.enqueue(db, now, kind, key, text, urgent=urgent)

def _log(cfg, now, event, **fields):
    store.log_event(cfg.state_dir, now, event, tz=clockmod.tz(cfg.standin.timezone), **fields)

def deliver(db, cfg, lark, clock, chat_id, source_msg_id, covers, text, via="tick", draft_id=None, send_key=None):
    """发一条已过闸门的回复，返回 (state, outbox_id)。send_key 沿用以前那次的幂等键（服务端 1 小时内同键只发一条）。"""
    now = clock.now()
    covers = [c for c in dict.fromkeys(covers or []) if c != source_msg_id]
    ids = [source_msg_id] + covers
    try:
        with store.tx(db):
            seq = db.execute("SELECT COUNT(*) FROM outbox WHERE source_msg_id = ?", (source_msg_id,)).fetchone()[0] + 1
            key = idem_key(chat_id, source_msg_id, seq)
            send_key = send_key or key
            oid = db.execute("INSERT INTO outbox(chat_id, source_msg_id, covers, idem_key, send_key, text_hash, text, "
                             "text_len, state, via, draft_id, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,'pending',?,?,?,?)",
                             (chat_id, source_msg_id, json.dumps(covers), key, send_key, store.text_hash(text), text,
                              len(text), via, draft_id, now, now)).lastrowid
            db.executemany("INSERT INTO outbox_links(outbox_id, msg_id, live) VALUES(?,?,1)", [(oid, m) for m in ids])
            db.execute("UPDATE messages SET status = 'replied', updated_at = ? WHERE id IN (%s)" % _q(len(ids)),
                       [now] + ids)
    except sqlite3.IntegrityError:
        raise AlreadyLive(source_msg_id)
    _log(cfg, now, "send_intent", outbox_id=oid, chat_id=chat_id, hash=store.text_hash(text)[:16],
         len=len(text), via=via)
    crash_point("after_intent")
    r = lark.reply(source_msg_id, text, send_key)
    crash_point("after_call")
    sent_id = r.data.get("message_id") if r.kind == larkmod.OK else None  # 只有确定没发出或被明确拒绝才算 failed
    if r.kind != larkmod.OK:
        state = "failed" if r.kind in (larkmod.BUSINESS, larkmod.LOCAL, larkmod.AUTH) else "unknown"
    elif not sent_id or r.data.get("chat_id") not in (None, "", chat_id):
        state = "sent_unverified"
    else:
        back = lark.mget([sent_id])
        state = "sent" if any(m.get("message_id") == sent_id and m.get("chat_id") in (None, "", chat_id)
                              and _mine(cfg, m, store.text_hash(text))
                              for m in (back.data.get("messages") or [] if back.ok else [])) else "sent_unverified"
    crash_point("before_record")
    now, reason, auth = clock.now(), r.reason or r.kind, r.kind == larkmod.AUTH
    with _tx(db, now) as notes:
        row = db.execute("SELECT * FROM outbox WHERE id = ?", (oid,)).fetchone()
        db.execute("UPDATE outbox SET state = ?, sent_msg_id = ?, error = ?, updated_at = ? WHERE id = ?",
                   (state, sent_id, None if state == "sent" else reason, now, oid))
        if state in ("sent", "sent_unverified"):
            _on_sent(db, cfg, row, now, notes)
        if state in ("sent_unverified", "unknown"):
            db.execute("INSERT OR IGNORE INTO chat_locks(chat_id, outbox_id, since, reason) VALUES(?,?,?,?)",
                       (row["chat_id"], oid, now, state))
        if state == "failed":
            _to_draft(db, row, now, notes, "send_failed", "发送失败（%s），没有自动重发" % reason, cfg)
            if auth and store.get_meta(db, "lark_unavailable_since") is None:
                store.set_meta(db, "lark_unavailable_since", now)  # 授权失效按飞书不可用处理，loop 停止派发
        if row["draft_id"]:
            db.execute("UPDATE drafts SET state = ? WHERE id = ?",
                       ("failed" if state == "failed" else "sent", row["draft_id"]))
    if state == "failed" and auth:
        notify.alert(db, now, "lark_unavailable", True, "飞书授权失效，已停止派发；请重新登录飞书命令行")
    _log(cfg, now, "send_result", outbox_id=oid, state=state, reason=reason)
    return state, oid

def _on_sent(db, cfg, row, now, notes):
    """发出后刷新声明时间、抄送机主。只有真带了声明的那条才刷新，disclose = first 的 12 小时窗口才不会被续期。"""
    from standin import gate
    if row["text"] and gate.has_disclosure(cfg, row["text"]):
        db.execute("INSERT INTO disclosures(chat_id, last_at) VALUES(?, ?) "
                   "ON CONFLICT(chat_id) DO UPDATE SET last_at = excluded.last_at", (row["chat_id"], now))
    if cfg.reply.notify_each_send and store.current_mode(db, cfg) == "live":
        name = db.execute("SELECT name FROM chats WHERE chat_id = ?", (row["chat_id"],)).fetchone()
        src = db.execute("SELECT text FROM messages WHERE id = ?", (row["source_msg_id"],)).fetchone()
        notes.append(("cc", "cc:%d" % row["id"], notify.cc_line(name["name"] if name else row["chat_id"],
                      src["text"] if src else "", gate.strip_disclosure(cfg, row["text"] or "")), False))

def _mine(cfg, m, text_hash):
    return larkmod.sender_id(m) == cfg.owner.open_id and store.text_hash(larkmod.message_text(m)) == text_hash

def _release(db, row, now, status_set):
    ids = [row["source_msg_id"]] + list(json.loads(row["covers"] or "[]"))
    db.execute("UPDATE outbox_links SET live = 0 WHERE outbox_id = ?", (row["id"],))
    db.execute("UPDATE messages SET %s, updated_at = ? WHERE id IN (%s)" % (status_set, _q(len(ids))), [now] + ids)

def _to_draft(db, row, now, notes, code, note, cfg):
    """放弃这条发送：放开来源消息、消息转 drafted、正文存草稿、通知机主（怎么放行看有没有机器人或口令群）。"""
    _release(db, row, now, "status = 'drafted'")
    did = db.execute("INSERT INTO drafts(chat_id, source_msg_id, covers, text, text_hash, reason_code, note,"
                     " created_at) VALUES(?,?,?,?,?,?,?,?)", (row["chat_id"], row["source_msg_id"], row["covers"],
                                                             row["text"], row["text_hash"], code, note, now)).lastrowid
    notes.append((code, "%s:%d" % (code, row["id"]), "草稿 %d：%s。看过后%s" % (did, note, notify.approve_hint(cfg, did)), False))

def _relock(db, chat_id, now):
    """一个会话的锁跟着它还没定论的发送走：定论一条后，若还有别的未定论记录，就换成那一条。"""
    db.execute("DELETE FROM chat_locks WHERE chat_id = ?", (chat_id,))
    db.execute("INSERT INTO chat_locks(chat_id, outbox_id, since, reason) SELECT chat_id, id, ?, state FROM outbox "
               "WHERE chat_id = ? AND state IN (%s) ORDER BY id LIMIT 1" % _q(len(OPEN_STATES) + 1),
               (now, chat_id) + OPEN_STATES + ("duplicate",))


def _skip(db, row, count, now, skipped, why):
    """这一轮不读的记录。正卡在读不全上的（count > 0）照样查 2 小时提醒；读全过、只是没排上的不查。"""
    if count and row["partial_since"] is not None and now - row["partial_since"] >= PARTIAL_NOTIFY_S and row["notified_at"] is None:
        with _tx(db, now) as notes:
            _lock_2h(db, row, row["partial_since"], now, notes)
    skipped.append((row["id"], None, why))

def reconcile(db, cfg, lark, clock):
    """对账：处理 OPEN_STATES 的记录（每轮开头）。返回事件列表 [(outbox_id, 新状态或 None, 说明)]。"""
    rows = db.execute("SELECT * FROM outbox WHERE state IN (%s) ORDER BY id" % _q(len(OPEN_STATES)), OPEN_STATES).fetchall()
    now = clock.now()
    with store.tx(db):
        for row in rows:
            if row["state"] == "pending":
                db.execute("INSERT OR IGNORE INTO chat_locks(chat_id, outbox_id, since, reason) VALUES(?,?,?,'pending')",
                           (row["chat_id"], row["id"], now))
    fresh, due, skipped = [], [], []  # fresh：一次都没读过的；due：读全过还在等窗口的、退避到点的，按等了多久排
    for row in rows:
        count, next_at = _partial_meta(db, row["id"])
        if count == 0 and row["last_full_read_at"] is None:
            fresh.append((row["id"], row, count))
        elif count and next_at is not None and next_at > now:
            _skip(db, row, count, now, skipped, "backoff")
        else:
            due.append((next_at if count and next_at is not None else row["last_full_read_at"] or now, row, count))
    selected = sorted(fresh, key=lambda x: x[0]) + sorted(due, key=lambda x: (x[0], x[1]["id"]))
    for _, row, count in selected[RECON_MAX_PER_ROUND:]:
        _skip(db, row, count, now, skipped, "deferred")
    return [_reconcile_one(db, cfg, lark, clock, row) for _, row, _n in selected[:RECON_MAX_PER_ROUND]] + skipped

def _reconcile_one(db, cfg, lark, clock, row):
    now, oid, chat = clock.now(), row["id"], row["chat_id"]
    if row["state"] == "pending":  # 上一轮在发送途中崩了：结果不明，先锁上
        with store.tx(db):
            db.execute("INSERT OR IGNORE INTO chat_locks(chat_id, outbox_id, since, reason) "
                       "VALUES(?,?,?,'pending')", (chat, oid, now))
    msgs, complete, _ = lark.read_chat(chat, row["created_at"] - WINDOW_BEFORE_S, row["created_at"] + WINDOW_AFTER_S)
    if not complete:
        since = row["partial_since"] if row["partial_since"] is not None else now
        count, _ = _partial_meta(db, oid)
        delay = RECON_BACKOFF_S[min(count, len(RECON_BACKOFF_S) - 1)]
        with _tx(db, now) as notes:
            db.execute("UPDATE outbox SET partial_since = ? WHERE id = ?", (since, oid))
            store.set_meta(db, _recon_meta_key("partial_count", oid), count + 1)
            store.set_meta(db, _recon_meta_key("next_at", oid), now + delay)
            _lock_2h(db, row, since, now, notes)
        return _done(cfg, now, oid, None, "partial")
    with store.tx(db):
        _clear_recon_meta(db, oid)
    found = _found(db, cfg, row, msgs)
    if db.execute("SELECT state FROM outbox WHERE id = ?", (oid,)).fetchone()[0] != row["state"]:  # 读时被人工定论了
        return _done(cfg, now, oid, None, "changed")
    if len(found) == 1:
        with _tx(db, now) as notes:
            db.execute("UPDATE outbox SET state = 'sent', sent_msg_id = ?, partial_since = NULL, updated_at = ? "
                       "WHERE id = ?", (found[0], now, oid))
            _relock(db, chat, now)
            if row["state"] != "sent_unverified":  # sent_unverified 发出时已经记过声明、抄送过
                _on_sent(db, cfg, row, now, notes)
        return _done(cfg, now, oid, "sent", "found")
    if len(found) > 1:
        with _tx(db, now) as notes:
            db.execute("UPDATE outbox SET state = 'duplicate', updated_at = ? WHERE id = ?", (now, oid))
            db.execute("INSERT INTO chat_locks(chat_id, outbox_id, since, reason) VALUES(?,?,?,'duplicate') "
                       "ON CONFLICT(chat_id) DO UPDATE SET outbox_id = excluded.outbox_id, reason = 'duplicate'",
                       (chat, oid, now))
            notes.append(("duplicate", "duplicate:%d" % oid, "会话「%s」里同一条回复出现了 %d 次，已锁住。看过后运行 "
                          "./standin unlock %s --sent" % (_name(db, chat), len(found), chat), True))
        return _done(cfg, now, oid, "duplicate", "found_%d" % len(found))
    first = row["first_full_read_at"]
    if first is not None and now - first >= SECOND_READ_GAP_S and now >= row["created_at"] + WINDOW_AFTER_S:
        with _tx(db, now) as notes:
            db.execute("UPDATE outbox SET state = 'not_found', full_reads = full_reads + 1, "
                       "last_full_read_at = ?, updated_at = ? WHERE id = ?", (now, now, oid))
            _relock(db, chat, now)
            _to_draft(db, row, now, notes, "not_found", NOT_FOUND_NOTE, cfg)
        return _done(cfg, now, oid, "not_found", "two_full_reads")
    with store.tx(db):
        db.execute("UPDATE outbox SET full_reads = full_reads + 1, last_full_read_at = ?, updated_at = ?, "
                   "partial_since = NULL, first_full_read_at = COALESCE(first_full_read_at, ?) WHERE id = ?",
                   (now, now, now, oid))  # 读全了：读不全的 2 小时从下一次读不全重新算
    return _done(cfg, now, oid, None, "not_seen_yet")

def _found(db, cfg, row, msgs):
    """窗口里机主名下、正文一致、且不是别的发送已经认领的消息 id。"""
    taken = {r[0] for r in db.execute("SELECT sent_msg_id FROM outbox WHERE sent_msg_id NOTNULL AND id != ?", (row["id"],))}
    return [m.get("message_id") for m in msgs if m.get("message_id") not in taken and _mine(cfg, m, row["text_hash"])]

def earlier_send(db, cfg, lark, clock, batch):
    """批准「对不上账」的草稿前再找一次原来那条（可能只是迟到）。找到返回 True 并改记 sent，没有 False，读不全 None。"""
    for row in db.execute("SELECT * FROM outbox WHERE source_msg_id = ? AND state = 'not_found'",
                          (batch["message_ids"][0],)).fetchall():
        msgs, complete, _ = lark.read_chat(row["chat_id"], row["created_at"] - WINDOW_BEFORE_S,
                                           row["created_at"] + WINDOW_AFTER_S)
        found, ids, now = complete and _found(db, cfg, row, msgs), [row["source_msg_id"]] + json.loads(row["covers"]), clock.now()
        if not found:
            if not complete:
                return None
            continue
        with store.tx(db):
            db.execute("UPDATE outbox SET state = 'sent', sent_msg_id = ?, updated_at = ? WHERE id = ?", (found[0], now, row["id"]))
            db.execute("UPDATE outbox_links SET live = 1 WHERE outbox_id = ?", (row["id"],))
            db.execute("UPDATE drafts SET state = 'sent', note = 'late_delivery' WHERE id = ?", (batch["draft_id"],))
            db.execute("UPDATE messages SET status = 'replied', updated_at = ? WHERE id IN (%s)" % _q(len(ids)), [now] + ids)
        return True
    return False

def _done(cfg, now, oid, state, note):
    _log(cfg, now, "reconcile", outbox_id=oid, state=state, note=note)
    return (oid, state, note)
def _name(db, chat_id):
    return next((r[0] for r in db.execute("SELECT name FROM chats WHERE chat_id = ?", (chat_id,))), None) or chat_id

def unlock(db, cfg, clock, chat_id, sent):
    """人工定论：sent=True 记 resolved_sent；False 记 resolved_not_sent，消息回到 new 下轮重新起草。duplicate 只能走这里解锁。"""
    now = clock.now()
    with store.tx(db):
        lock = db.execute("SELECT * FROM chat_locks WHERE chat_id = ?", (chat_id,)).fetchone()
        if lock is None:
            raise ValueError("会话 %s 没有被锁" % chat_id)
        row = db.execute("SELECT * FROM outbox WHERE id = ?", (lock["outbox_id"],)).fetchone()
        db.execute("UPDATE outbox SET state = ?, updated_at = ? WHERE id = ?",
                   ("resolved_sent" if sent else "resolved_not_sent", now, row["id"]))
        _clear_recon_meta(db, row["id"])
        if not sent:
            _release(db, row, now, "status = 'new', attempts = 0, next_try_at = 0")
        _relock(db, chat_id, now)
    _log(cfg, now, "unlock", outbox_id=row["id"], sent=bool(sent))
    return db.execute("SELECT * FROM outbox WHERE id = ?", (row["id"],)).fetchone()

def is_locked(db, chat_id):
    return db.execute("SELECT 1 FROM chat_locks WHERE chat_id = ?", (chat_id,)).fetchone() is not None

def live_for_message(db, msg_id):
    """这条来源消息（作为 source 或 covers）有没有在世的 outbox 记录；有就返回那一行。"""
    return db.execute("SELECT o.* FROM outbox_links l JOIN outbox o ON o.id = l.outbox_id WHERE l.msg_id = ? AND "
                      "l.live = 1 AND o.state IN (%s)" % _q(len(LIVE_STATES)), (msg_id,) + LIVE_STATES).fetchone()

def create_approval(db, cfg, clock, draft_id, by):
    """写一张批准票据（草稿正文哈希、24 小时过期），不发送。"""
    now = clock.now()
    with store.tx(db):
        d = db.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        no = (store.current_mode(db, cfg) == "dry-run" and ("dry_run", "演练模式不发送任何消息；先运行 ./standin mode notify")
              or d is None and ("no_draft", "没有草稿 %s" % draft_id)
              or d["state"] == "dropped" and d["note"] == OWNER_ANSWERED and ("not_open", "你自己回过了，草稿 %s 已作废" % draft_id)
              or d["state"] != "open" and ("not_open", "草稿 %s 已是 %s" % (draft_id, d["state"]))
              or not d["text"] and ("text_gone", "草稿 %s 的正文已过保留期被清理" % draft_id)
              or db.execute("SELECT 1 FROM approvals WHERE draft_id = ? AND state = 'open' AND expires_at > ?",
                            (draft_id, now)).fetchone() and ("duplicate_ticket", "草稿 %s 已经批准过，等下一轮发送" % draft_id))
        if no:
            raise ApprovalRefused(*no)
        return db.execute("INSERT INTO approvals(draft_id, text_hash, by, created_at, expires_at) VALUES(?,?,?,?,?)",
                          (draft_id, store.text_hash(d["text"]), by, now, now + APPROVAL_TTL_S)).lastrowid

def due_approvals(db, clock):
    """本轮要执行的票据：state=open 且没过期；过期的顺手标 expired。返回行列表。"""
    now = clock.now()
    with store.tx(db):
        db.execute("UPDATE approvals SET state = 'expired' WHERE state = 'open' AND expires_at <= ?", (now,))
    return db.execute("SELECT * FROM approvals WHERE state = 'open' ORDER BY id").fetchall()

def approval_batch(db, approval):
    """按票据构造给闸门的批次和动作。草稿不在、正文被清或哈希变了返回 (None, None)。"""
    d = db.execute("SELECT * FROM drafts WHERE id = ?", (approval["draft_id"],)).fetchone()
    if d is None or not d["text"] or d["state"] != "open" or store.text_hash(d["text"]) != approval["text_hash"]:
        return None, None
    ids = [d["source_msg_id"]] + list(json.loads(d["covers"] or "[]"))
    msgs = [dict(r) for r in db.execute("SELECT * FROM messages WHERE id IN (%s)" % _q(len(ids)), ids)]
    chat = db.execute("SELECT * FROM chats WHERE chat_id = ?", (d["chat_id"],)).fetchone()
    return ({"chat_id": d["chat_id"], "chat_name": chat["name"] if chat else "", "kind": chat["kind"] if chat else "",
             "peer_id": chat["peer_id"] if chat else "", "message_ids": ids, "messages": msgs,
             "approval_id": approval["id"], "draft_id": d["id"]},
            {"type": "reply", "to": ids[0], "covers": ids[1:], "text": d["text"], "reason": "", "summary": "",
             "suggest": ""})
