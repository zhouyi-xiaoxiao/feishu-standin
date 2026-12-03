"""给机主的通知：入队去重、告警只在状态变化时发、合成一条机器人私信、安静时段摘要、本机兜底。

管：notices 和 alerts 两张表、每发一条的抄送行、失败退避、连续失败后的本机兜底。
dry-run 模式下一条都不发（只留在库里，切到 notify 后的第一轮合并发出）。
不管：通知内容由谁产生（各模块调 enqueue 或 alert）。
"""

import contextlib, datetime, hashlib, os, shutil, subprocess, sys

from . import clock as clockmod, store

FAIL_FALLBACK_AFTER, MAX_LINES = 3, 30  # 一条私信最多列 MAX_LINES 项，再多只报个数，免得一条消息长到没人看
# 告警（alert）是否紧急看方向：变坏紧急、恢复不紧急，由 alert() 自己定
URGENT_KINDS = ("lark_unavailable", "runtime_unavailable", "db_broken", "token_expiring", "duplicate")
WORDS = {"head": "standin：%d 条", "digest": "安静时段攒下的：", "cc": "本轮代发：",
         "more": "……另有 %d 条，用 ./standin status 和 ./standin drafts 看"}  # 给机主看的文字只有中文

def enqueue(db, now, kind, key, text, urgent=False):
    """按 key 去重入队（key 已存在返回 False）。不自己开事务，调用方可以放进自己的事务里。"""
    return db.execute("INSERT INTO notices(kind, key, text, urgent, created_at) VALUES(?, ?, ?, ?, ?) ON CONFLICT(key) "
                      "DO NOTHING", (kind, key, text, int(bool(urgent) or kind in URGENT_KINDS), now)).rowcount == 1

def alert(db, now, key, bad, text):
    """同一个 key 只有在 bad 状态变化时才入队：变坏一次、恢复一次。第一次见到就是好的不发。"""
    bad = int(bool(bad))
    row = db.execute("SELECT bad FROM alerts WHERE key = ?", (key,)).fetchone()
    if (row is None and not bad) or (row is not None and row["bad"] == bad):
        if row is None:
            db.execute("INSERT INTO alerts(key, bad, since, text) VALUES(?, 0, ?, ?)", (key, now, text))
        return False
    db.execute("INSERT INTO alerts(key, bad, since, notified_at, text) VALUES(?, ?, ?, ?, ?) "
               "ON CONFLICT(key) DO UPDATE SET bad = excluded.bad, since = excluded.since, "
               "notified_at = excluded.notified_at, text = excluded.text", (key, bad, now, now, text))
    return enqueue(db, now, "alert", "alert:%s:%d:%r" % (key, bad, now), text, urgent=bool(bad))

def flush(db, cfg, lark, clock, mode):
    """到期通知合成一条机器人私信发给机主，返回 {"sent", "failed", "fallback"}；安静时段里非紧急的记 digest，结束后一起发。"""
    res = {"sent": 0, "failed": 0, "fallback": False}
    if mode == "dry-run":
        return res
    quiet = clockmod.in_span(cfg.owner_aware.quiet_hours, now := clock.now(), cfg.standin.timezone)
    with store.tx(db):
        if quiet:
            db.execute("UPDATE notices SET state = 'digest' WHERE state = 'queued' AND urgent = 0")
        rows = db.execute("SELECT * FROM notices WHERE (state = 'queued' AND next_try_at <= ?) OR "
                          "(state = 'digest' AND ?) ORDER BY urgent DESC, id", (now, int(not quiet))).fetchall()
    if not rows:
        return res
    ids, text = [r["id"] for r in rows], compose(cfg, rows)
    key = "nt-" + hashlib.sha256(",".join(map(str, ids)).encode()).hexdigest()[:40]
    r = lark.send_to_user(cfg.owner.open_id, text, key, as_="bot")
    marks = ",".join("?" * len(ids))
    with store.tx(db):
        if r.ok:
            db.execute("UPDATE notices SET state = 'sent', sent_at = ? WHERE id IN (%s)" % marks, [now] + ids)
            store.set_meta(db, "notify_fail_streak", 0)
            res["sent"] = len(ids)
        else:
            store.set_meta(db, "notify_fail_streak", fails := int(store.get_meta(db, "notify_fail_streak", 0) or 0) + 1)
            res["failed"], res["fallback"] = len(ids), fails >= FAIL_FALLBACK_AFTER
            if res["fallback"]:  # 本机兜底已经把这批内容交给机主，不再反复重试同一批
                db.execute("UPDATE notices SET state = 'failed', tries = tries + 1 WHERE id IN (%s)" % marks, ids)
            else:
                db.executemany("UPDATE notices SET state = 'queued', tries = tries + 1, next_try_at = ? WHERE id = ?",
                               [(now + min(3600, 60 * 2 ** row["tries"]), row["id"]) for row in rows])
    if res["fallback"]:
        local_fallback(cfg, text, now)
    store.log_event(cfg.state_dir, now, "notify_flush", tz=clockmod.tz(cfg.standin.timezone), items=len(ids),
                    ok=r.ok, kind=r.kind, reason=r.reason, fallback=res["fallback"])
    return res

def compose(cfg, rows):
    """紧急的排最前，攒下的摘要和抄送各成一段。行数超过 MAX_LINES 只报个数。"""
    w = WORDS
    lines, shown = [w["head"] % len(rows)], 0
    for g, title in enumerate((None, w["digest"], w["cc"])):  # 正文、安静时段攒下的、抄送
        items = [("! " if r["urgent"] else "· ") + " ".join(str(r["text"] or r["kind"]).split()) for r in rows
                 if (2 if r["kind"] == "cc" else int(r["state"] == "digest")) == g]
        lines += ([title] if items and title else []) + [ln[:300] for ln in items[:max(0, MAX_LINES - shown)]]
        shown += len(items)
    return "\n".join(lines + ([w["more"] % (shown - MAX_LINES)] if shown > MAX_LINES else []))

def local_fallback(cfg, text, now):
    """macOS 用 osascript，Linux 用 notify-send，都没有或失败就写 ALERT 文件；返回用了哪条路。只依赖 cfg，库坏了也能用。"""
    flat, argv, via = " ".join(str(text).split()), None, "file"
    if sys.platform == "darwin" and shutil.which("osascript"):
        # 正文经 argv 传进去，不拼进 AppleScript 源码，免得引号把脚本弄坏
        argv = ["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "standin"',
                "-e", "end run", flat[:200]]
    elif sys.platform.startswith("linux") and shutil.which("notify-send"):
        argv = ["notify-send", "standin", flat[:200]]
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if argv and subprocess.run(argv, capture_output=True, timeout=10).returncode == 0:
            via = argv[0]
    with contextlib.suppress(OSError):  # 兜底的兜底：连状态目录都写不了时只能放弃，调用方已经在打印错误
        if via == "file":
            os.makedirs(cfg.state_dir, mode=0o700, exist_ok=True)
            fd = os.open(cfg.alert_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (datetime.datetime.fromtimestamp(now, clockmod.tz(cfg.standin.timezone)).isoformat(
                    timespec="seconds"), flat))
        store.log_event(cfg.state_dir, now, "local_fallback", via=via, length=len(str(text)))
    return via

def cc_line(chat_name, incoming, reply):
    """抄送的一行：谁、来信摘要（不超过 40 字）、回了什么（单行，截 200 字）。"""
    inc, rep = (" ".join(str(x or "").split()) for x in (incoming, reply))
    return "%s「%s」→「%s」" % (chat_name, *(s[:n] + ("…" if len(s) > n else "") for s, n in ((inc, 40), (rep, 200))))
