"""再提醒机主一次：助手替他说了「回来会看」、或者把事情转给了他，过了几个小时他还没在那个会话里说过话。

管：哪些消息还在等他本人、什么时候提醒、提醒里写什么。不管：通知怎么合并和发送（notify）。
只给机主写通知，绝不给对方发消息；只查库，不多读飞书、不起模型。同一件事只提醒一次。
"""

import datetime, json

from . import clock as clockmod, gate, notify, outbox, owner, phrases, scan

LOOKBACK_S = 48 * 3600  # 更早的不再翻出来
DAYTIME = (8 * 60, 22 * 60)  # 只在配置时区的 8 点到 22 点提醒，夜里到点的等到早上

def due(db, cfg, now, t0):
    """白名单会话里有消息等满 remind_after_h 小时（从助手那次处理算起），就给这个会话入队一条通知；返回条数。t0 是这一轮开始的时刻。"""
    wait, n = cfg.owner_aware.remind_after_h * 3600, 0
    if not wait or not clockmod.in_span(DAYTIME, now, cfg.standin.timezone):
        return 0
    for chat_id in cfg.reply.allow:
        left = _waiting(db, cfg, chat_id, now, t0)
        if left and now - min(m["updated_at"] for m, _ in left) >= wait:
            n += notify.enqueue(db, now, "follow_up", _key(chat_id) + "%d" % now, _text(db, cfg, chat_id, left))
    return n

def _key(chat_id):
    return "follow_up:%s:" % chat_id

def _waiting(db, cfg, chat_id, now, t0):
    """这个会话里还在等机主本人的消息，按先后排，每条是 (消息, 助手当时怎么处理的)。上次提醒之前就处理好的不算。"""
    read = db.execute("SELECT from_ts FROM cursors WHERE source = ?", ("chat:" + chat_id,)).fetchone()
    if read is None or (read[0] or 0) < t0 - scan.OVERLAP_S:  # 这一轮没把它读全：机主可能刚回过，先不提醒
        return []
    told = db.execute("SELECT max(created_at) FROM notices WHERE kind = 'follow_up' AND instr(key, ?) = 1",
                      (_key(chat_id),)).fetchone()[0]
    drafts = {i: d for d in db.execute("SELECT * FROM drafts WHERE chat_id = ? AND created_at >= ? ORDER BY id",
                                       (chat_id, now - LOOKBACK_S)) for i in [d["source_msg_id"]] + json.loads(d["covers"])}
    rows = db.execute("SELECT * FROM messages WHERE chat_id = ? AND ts >= ? AND updated_at >= ? AND status IN ('replied', "
                      "'drafted', 'escalated', 'failed') AND NOT " + owner.ANSWERED + " ORDER BY ts, pos, id",
                      (chat_id, now - LOOKBACK_S, told or 0)).fetchall()
    return [(m, how) for m, how in ((m, _how(db, cfg, m, drafts.get(m["id"]))) for m in rows) if how]

def _how(db, cfg, m, draft):
    """助手当时怎么处理的；不用机主再管的（答完整了、草稿已经发出或丢弃）返回空串。"""
    if m["status"] == "replied":
        sent = outbox.live_for_message(db, m["id"])
        text = gate.strip_disclosure(cfg, sent and sent["text"] or "")
        return "助手当时回的是「%s」" % scan.clip(text, 60) if phrases.promises(text, cfg.owner.name) else ""
    if m["status"] == "failed":
        return "助手当时没处理成"
    if draft is None:
        return "当时转给你了" if m["status"] == "escalated" else ""
    return "草稿 %d 还没处理。%s" % (draft["id"], notify.approve_hint(cfg, draft["id"])) if draft["state"] == "open" else ""

def _text(db, cfg, chat_id, left):
    m, how = left[0]
    chat = db.execute("SELECT name FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
    when = datetime.datetime.fromtimestamp(m["ts"], clockmod.tz(cfg.standin.timezone)).strftime("%m-%d %H:%M")
    return "%s还在等你本人回（%d 条）。最早一条 %s：「%s」，%s" % (
        chat and chat["name"] or m["sender_name"] or chat_id, len(left), when, scan.clip(m["text"] or "[附件]"), how)
