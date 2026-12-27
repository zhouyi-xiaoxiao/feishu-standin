"""每一轮 tick 的编排。

管：单实例锁、打开库、口令、对账、批准票据、扫描、挑批次、并行跑工人、交闸门、按处置落库、通知、收尾；
前台循环 run（没有 launchd、systemd 的环境用）：按间隔一轮接一轮地跑 tick，收到 SIGINT、SIGTERM 时终止工人后退出。
不管：每一步的细节（都在各自模块里）。tick 是全系统唯一的发送者，工人只交回 JSON。
"""

import contextlib, datetime, json, os, re, signal, sqlite3, subprocess, sys, threading, time, traceback, types
from concurrent.futures import ThreadPoolExecutor

from . import __version__, clock as clockmod, config, doctor, gate, notify, outbox, owner, remind, scan, store, update, worker
from .lark import Lark

BACKOFF_S, RUNTIME_DOWN_S, CONTEXT_N, ERRORS_ALERT = 600, 1800, 20, 3  # ERRORS_ALERT：run 连续出错几轮提醒机主
TRANSIENT_MAX = 4  # 502、断流这类临时故障连着几次就不再试；每次等的时间翻倍
MOVED_ALERT = 5  # 程序文件连着几轮都在变就提醒机主

def tick(cfg, clock=None, lark=None, verbose=False, out=None, stats=None, cancel=None):
    """跑一轮，返回退出码。拿不到锁打印 BUSY 返回 0；库打不开走本机兜底通知返回 2。
    stats：给了 dict 就填本轮摘要（前台循环用）；cancel：threading.Event，置位后本轮不再起工人、不再发送。"""
    clock, out = clock or clockmod.SystemClock(), out or sys.stdout
    try:
        config.require_ready(cfg)
        with store.tick_lock(cfg.state_dir):
            return _locked_tick(cfg, clock, lark or Lark.from_config(cfg), verbose, out, stats, cancel)
    except config.ConfigError as e:
        out.write("%s\n" % e)
        return 2
    except store.Busy:
        out.write("BUSY\n")
        if stats is not None:
            stats["busy"] = True
        return 0

HELD = "上次自动升级没做完，程序文件不是一个自检过的版本"
UNREADABLE = "程序目录里有文件读不出来，说不准是不是正在用的这一版"

def _default_reexec(argv):
    if os.name == "nt":
        raise SystemExit(subprocess.call(argv))
    os.execv(argv[0], argv)

def run(cfg, clock=None, lark=None, verbose=False, out=None, rounds=None, reexec=_default_reexec):
    """前台循环：每 tick_interval_s 开始一轮（上一轮没跑完就等它跑完，不叠加），每轮打印一行摘要。
    收到 SIGINT、SIGTERM、SIGHUP/SIGBREAK：不再起新工人，终止在跑的（不计次），起草好的不发、存草稿（stopped），收尾后退出码 0。
    这一轮自动升级了：本轮结束后换成新代码重新执行自己。rounds、reexec 只给测试用。"""
    clock, out = clock or clockmod.SystemClock(), out or sys.stdout
    try:
        config.require_ready(cfg)
    except config.ConfigError as e:
        out.write("%s\n" % e)
        return 2
    lark, cancel, n, errs, stats, moved = lark or Lark.from_config(cfg), threading.Event(), 0, 0, {}, False
    handler = lambda signum, frame: cancel.set()  # noqa: E731  只置位；终止工人在主循环里做，不在信号处理里碰库
    sigs = tuple(getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, name))
    old = {s: signal.signal(s, handler) for s in sigs}
    out.write("前台运行：每 %d 秒一轮，Ctrl-C 或 SIGTERM 退出\n" % cfg.standin.tick_interval_s)
    out.flush()
    try:
        while not cancel.is_set() and (rounds is None or n < rounds) \
                and not (moved := update.version_of(update.ROOT) != __version__):  # 别处（./standin update）换过代码
            n, t0 = n + 1, time.monotonic()
            stats, box = {}, {}
            th = threading.Thread(target=_one_round, args=(cfg, clock, lark, verbose, out, stats, cancel, box),
                                  daemon=True)
            th.start()
            _wait_round(cfg, clock, th, cancel)
            out.write(_summary(cfg, clock, n, box, stats, time.monotonic() - t0) + "\n")
            out.flush()
            if (errs := errs + 1 if box.get("error") else 0) == ERRORS_ALERT:  # 库可能就是病根：走本机兜底通知
                notify.local_fallback(cfg, "standin run 连续 %d 轮出错：%s" % (errs, box["error"]), clock.now())
            if stats.get("updated") and not cancel.is_set():
                if stats["updated"] == "moved":  # 可能还有人在改：隔满一个间隔再重启，免得新进程一起来又不一样，来回空转
                    cancel.wait(max(0.0, cfg.standin.tick_interval_s - (time.monotonic() - t0)))
                break
            if rounds is None or n < rounds:
                cancel.wait(max(0.0, cfg.standin.tick_interval_s - (time.monotonic() - t0)))
    finally:
        for s, h in old.items():
            signal.signal(s, h)
    if cancel.is_set():
        out.write("收到退出信号，已退出\n")
    elif stats.get("updated") or moved:  # 升级过了：换成新代码重新执行自己，参数照旧
        out.write({"back": "已退回原来的版本，重新启动\n", "moved": "程序文件换过了，重新启动\n"}.get(
            stats.get("updated"), "已自动升级，用新版本重新启动\n"))
        out.flush()
        reexec([sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:])
    return 0

def _one_round(cfg, clock, lark, verbose, out, stats, cancel, box):
    try:
        box["rc"] = tick(cfg, clock, lark, verbose, out, stats, cancel)
    except Exception as e:  # 一轮出错不让前台循环退出；和定时服务下一分钟重新拉起一样。调用栈脱敏后写 stderr
        box["rc"], box["error"] = 1, store.redact("%s: %s" % (type(e).__name__, e), 300)
        sys.stderr.write(store.redact(traceback.format_exc()))

def _wait_round(cfg, clock, th, cancel):
    """等这一轮跑完。收到退出信号后反复对在跑的工人发 SIGTERM（刚起来的也躲不过），过了宽限期还在就改发 SIGKILL。"""
    term_at = None
    while th.is_alive():
        th.join(0.2)
        if cancel.is_set() and th.is_alive():
            term_at = term_at or time.monotonic()
            _signal_workers(cfg, clock, signal.SIGTERM if time.monotonic() - term_at < worker.KILL_GRACE_S
                            else worker.SIGKILL)

def _signal_workers(cfg, clock, sig):
    """和 ./standin stop 一样另开一个库连接去终止：本轮的连接在跑 tick 的线程里，不能跨线程用。"""
    with contextlib.suppress(store.StoreError, OSError, sqlite3.Error), \
            contextlib.closing(store.open_db(cfg.state_dir, clock)) as db:
        worker.terminate_running(db, sig)

def _summary(cfg, clock, n, box, stats, took):
    when = datetime.datetime.fromtimestamp(clock.now(), clockmod.tz(cfg.standin.timezone)).strftime("%m-%d %H:%M:%S")
    head = "%s 第 %d 轮：" % (when, n)
    if box.get("error"):
        return head + "出错（%s），下一轮照常" % box["error"]
    if stats.get("busy"):
        return head + "另一轮 tick 正在跑，这一轮跳过"
    if stats.get("stopped"):
        return head + "已停机（STOP），不派工人、不发送；./standin start 恢复"
    if stats.get("held"):
        return head + "%s，不派工人、不发送；%s" % (
            stats["held"], "处理办法见 ./standin status" if stats["held"] == HELD else "读得出了自动恢复")
    if stats.get("updated"):
        return head + "程序文件换过了，到此为止，换成现在的文件再跑"
    if "pending" not in stats:
        return head + "没有跑完（退出码 %s，原因见上面）" % box.get("rc")
    return head + "新消息 %d 条，派工人 %d 批，发送 %d 条，草稿 %d 份，待处理 %d 条（%.1f 秒）" % (
        stats.get("new", 0), stats.get("batches", 0), stats["sent"], stats["drafts"], stats["pending"], took)

def _locked_tick(cfg, clock, lark, verbose, out, stats=None, cancel=None):
    say = (lambda s: out.write(s + "\n")) if verbose else (lambda s: None)
    try:
        db = store.open_db(cfg.state_dir, clock, create=not os.path.exists(os.path.join(cfg.state_dir, store.MARKER)))
    except store.StoreError as e:  # 绝不新建空库：空库会丢掉「已发」记录，下一轮就可能重发
        notify.local_fallback(cfg, "standin 停了：%s" % e, clock.now())
        out.write("数据库有问题，本轮没有运行：%s\n修法：别删库；从备份恢复，或用 sqlite3 的 .recover 检查\n" % e)
        return 2
    t0, stats, cancel = clock.now(), {} if stats is None else stats, cancel or threading.Event()
    try:
        up = update.auto(db, cfg, clock, say)
        code = "same" if up.get("hold") else update.code_state()  # 停住时不换：磁盘上的可能是坏的，换了连通知都发不出去
        moved, held = code == "moved", HELD if up.get("hold") else UNREADABLE if code == "unreadable" else None
        if up.get("result") == "updated" or up.get("restart") or moved:  # 只在一轮的最开头；这一轮到此为止，下一轮用换好的代码
            stats["updated"] = "back" if up.get("restart") else True if up.get("result") == "updated" else "moved"
            if stats["updated"] == "moved":
                say("程序文件和这个进程启动时的不一样了：这一轮不派工人、不发送，下一轮用现在的文件")
                store.set_meta(db, "code_moved", n := int(store.get_meta(db, "code_moved", 0)) + 1)
                if n >= MOVED_ALERT and notify.alert(db, clock.now(), "code_moving", True, "程序目录里的文件一直在变，连着 %d 轮没有派工人、没有发送。"
                                                     "看看是什么在改 src/standin 下的文件，停下来就自动恢复" % n):
                    notify.flush(db, cfg, lark, clock, store.current_mode(db, cfg))
            store.set_meta(db, "last_tick", clock.now())
            return 0
        _login_warn(db, cfg, lark, clock)
        if not up.get("hold"):
            notify.alert(db, clock.now(), "code_unreadable", bool(held),
                         UNREADABLE + "。读得出之前不派工人、不发送，看看这个目录的权限和磁盘" if held else "程序目录里的文件读得出了，继续代回")
        if not held and store.get_meta(db, "code_moved"):
            db.execute("DELETE FROM meta WHERE k = 'code_moved'")
            notify.alert(db, clock.now(), "code_moving", False, "程序目录里的文件不再变了，继续代回")
        fresh, hold = _commands(db, cfg, lark, clock, say), _no_bot_live(db, cfg, clock, say)
        if owner.stopped(cfg) or held:  # 程序目录停在没过自检的版本上，或者读不出：和停机一样只读口令、发通知
            stats["stopped" if owner.stopped(cfg) else "held"] = held or True
            say("已停机（STOP）：不派工人、不发送" if stats.get("stopped") else "%s：不派工人、不发送" % held)
            notify.flush(db, cfg, lark, clock, store.current_mode(db, cfg))  # 「已停」的回执、升级停住的通知要让机主看到
            store.set_meta(db, "last_tick", clock.now())
            return 0
        for oid, state, note in outbox.reconcile(db, cfg, lark, clock):
            say("对账 #%d：%s（%s）" % (oid, state or "未定", note))
        if fresh and not hold and not _wrong_bot(db, cfg, lark, clock, say):  # 读不到口令就不知道机主有没有发「停」：这一轮一条都不发
            _approvals(db, cfg, lark, clock, say, cancel)
        res = scan.scan(db, cfg, lark, clock)
        stats["new"] = res["new"]
        say("扫描：新消息 %d 条，通知 %d 条，出错 %s" % (res["new"], res["notices"], res["errors"] or "无"))
        say(scan.others_line(db, cfg, clock.now(), res["others_read"]))
        if store.current_mode(db, cfg) != "dry-run" and (n := owner.drop_answered(db)):  # 演练时每条都是他自己回的：留着给他看
            say("你自己回过了，更早的 %d 份草稿作废" % n)
        if store.current_mode(db, cfg) != "dry-run" and (n := remind.due(db, cfg, clock.now(), t0)):  # 演练时没替他答应过谁
            say("%d 个会话还在等你本人回，再提醒你一次" % n)
        if "auth" not in res["errors"].values() and store.get_meta(db, "lark_unavailable_since"):
            db.execute("DELETE FROM meta WHERE k = 'lark_unavailable_since'")
            notify.alert(db, clock.now(), "lark_unavailable", False, "飞书身份恢复了，继续代回")
        if store.get_meta(db, "lark_unavailable_since"):
            say("飞书用户身份不可用：本轮不派工人")
        elif not fresh:
            say("读不到口令会话（或口令群核对没过），不知道你有没有发「停」：本轮不派工人、不发送")
        elif owner.stopped(cfg) or _wrong_bot(db, cfg, lark, clock, say):
            say("已停机（STOP）：不派工人、不发送")
        else:
            stats["batches"] = _dispatch(db, cfg, lark, clock, say, cancel)
        mode = store.current_mode(db, cfg)
        sent = notify.flush(db, cfg, lark, clock, mode)
        say("通知：发出 %d 项%s" % (sent["sent"], "（演练模式不发）" if mode == "dry-run" else ""))
        _finish(db, cfg, clock.now())
        stats.update(zip(("sent", "drafts", "pending"), db.execute(
            "SELECT (SELECT count(*) FROM outbox WHERE created_at >= ?), (SELECT count(*) FROM drafts WHERE "
            "created_at >= ?), (SELECT count(*) FROM messages WHERE status IN ('new', 'running'))", (t0, t0)).fetchone()))
        return 0
    finally:
        db.close()

def _login_warn(db, cfg, lark, clock):
    """每天核对一次 refresh token；失败只在一小时后再试，避免每轮重复起命令行。"""
    days = cfg.owner.login_warn_days
    if not days:
        return
    now = clock.now()
    checked = float(store.get_meta(db, "login_warn_checked_at", 0) or 0)
    failed = float(store.get_meta(db, "login_warn_auth_failed_at", 0) or 0)
    if now - checked < 86400 or now - failed < 3600:
        return
    r = lark.auth_status(verify=True)
    if not r.ok:
        store.set_meta(db, "login_warn_auth_failed_at", now)
        return
    store.set_meta(db, "login_warn_checked_at", now)
    db.execute("DELETE FROM meta WHERE k = 'login_warn_auth_failed_at'")
    app = doctor.identity(r.envelope, "bot").get("openId")
    if app:
        store.set_meta(db, "app_bot_id", app)
    _usable, _refresh, exp = doctor.token_state(r.envelope, now)
    if exp is None:
        return
    left, limit = exp - now, days * 86400
    d = datetime.datetime.fromtimestamp(exp, clockmod.tz(cfg.standin.timezone))
    when = "%d 月 %d 日 %02d:%02d" % (d.month, d.day, d.hour, d.minute)
    login = lark.login(doctor.scopes_for(cfg, store.current_mode(db, cfg) != "dry-run"))
    remain = "不到 1 天" if left < 86400 else " %d 天" % -(-left // 86400)  # 向上取整
    text = ("飞书登录已续上，到 %s 到期" % when if left >= limit else  # 好的那句只在从快到期恢复时发一次
            "飞书登录已在 %s 到期，现在读不了也发不了。重新登录：%s" % (when, login) if left <= 0 else
            "飞书登录还有%s到期（%s），到期后读不了也发不了。重新登录：%s" % (remain, when, login))
    notify.alert(db, now, "token_expiring", left < limit, text)

def _set(db, ids, now, status, extra="", args=()):
    db.execute("UPDATE messages SET status = ?, updated_at = ?%s WHERE id IN (%s)" % (extra, outbox._q(len(ids))),
               [status, now] + list(args) + list(ids))

def _commands(db, cfg, lark, clock, say, due_only=False):
    """读口令，读不到返回 False。due_only：发送前调用，距上次读满 30 秒才再读（STOP 文件由闸门第一项现查）。"""
    if due_only and not owner.commands_due(db, clock):
        return True
    cmds = owner.read_commands(db, cfg, lark, clock)
    if cmds is None:
        say("口令会话没读到或口令群核对没过（下一轮再试）")
    for mid, cmd, arg in cmds or []:
        reply = owner.apply_command(db, cfg, clock, cmd, arg)
        notify.enqueue(db, clock.now(), "command_reply", "cmd:" + mid, reply)
        say("口令 %s %s：%s" % (cmd, "" if arg is None else arg, reply))
    return cmds is not None

NO_BOT_LIVE = ("免机器人选项下全自动要有口令群：在飞书里新建一个只有你自己的群（不选任何成员），再 ./standin control 群名；"
               "口令群用来远程喊停、收抄送")

def _no_bot_live(db, cfg, clock, say):
    """免机器人选项下库里是 live，却没有可用的口令群（没配、被停用）：本轮一条都不发，降回 notify，本机通知一次。"""
    if cfg.owner.bot or store.current_mode(db, cfg) != "live" or owner.command_chat(db, cfg):
        return False
    now = clock.now()
    store.record_mode(db, "notify", now, "auto", "no_control_chat")
    text = "没有可用的口令群，已从 live 降回 notify，本轮不发送。" + NO_BOT_LIVE
    notify.enqueue(db, now, "alert", "no_bot_live:%d" % now, text, urgent=True)
    say(text)
    return True

def _wrong_bot(db, cfg, lark, clock, say):
    """机器人私聊配错了（对象不是自己的应用机器人）：读不到机主发给应用机器人的「停」，只能停机并告诉机主。"""
    if not owner.bot_chat_wrong(db, cfg, lark):
        return False
    owner.set_stop(cfg, True)
    text = ("配置的机器人私聊 %s 的对象不是你的应用机器人，读不到你发给它的口令，已停机。修法：./standin init 重新认出机器人私聊"
            "（或用 --bot-chat 指定），再 ./standin start" % cfg.owner.bot_chat_id)
    notify.enqueue(db, clock.now(), "alert", "bot_chat_wrong:%d" % clock.now(), text, urgent=True)
    say(text)
    return True

def _approvals(db, cfg, lark, clock, say, cancel):
    for ap in outbox.due_approvals(db, clock):
        batch, action = outbox.approval_batch(db, ap)
        if batch is not None and not _commands(db, cfg, lark, clock, say, True):
            continue  # 口令没读到：票据留着下一轮再试
        early = outbox.earlier_send(db, cfg, lark, clock, batch) if batch else False
        if early is not False:  # 原来那条迟到了（True）就不再发；读不全（None）时票据留着下轮再试
            if early:
                _ticket(db, clock, ap, "refused", "already_delivered")
            continue
        v = batch and gate.check(db, cfg, lark, clock, batch, action, store.current_mode(db, cfg), True, cancel.is_set())
        if not v or not v.ok:
            if not v or v.disposition != "retry":  # 读不全时票据留着，下一轮再试
                _ticket(db, clock, ap, "refused", v.code if v else "draft_changed",
                        v and (v.code in ("missing_scope", "recalled") and v.hint or v.code == "owner_replied" and "你自己回过了，草稿已作废"))
            if v and v.code in ("recalled", "owner_replied"):  # 再批准也发不了：草稿不留着
                db.execute("UPDATE drafts SET state = 'dropped', note = ? WHERE id = ?",
                           (outbox.OWNER_ANSWERED if v.code == "owner_replied" else v.hint, ap["draft_id"]))
            continue
        _ticket(db, clock, ap, "used", None)  # 先作废票据再发：中途崩了也不会凭同一张票再发一次
        old = db.execute(  # 同一条来源、同样正文以前发过但对不上账：沿用原键，服务端 1 小时内只发一条
            "SELECT coalesce(send_key, idem_key) FROM outbox WHERE source_msg_id = ? AND state = 'not_found' AND "
            "text_hash = ? ORDER BY id DESC", (action["to"], store.text_hash(v.text))).fetchone()
        state, _ = outbox.deliver(db, cfg, lark, clock, batch["chat_id"], action["to"], action["covers"],
                                  v.text, via="approve", draft_id=ap["draft_id"], send_key=old and old[0])
        say("草稿 %d 已按批准发送：%s" % (ap["draft_id"], state))

def _ticket(db, clock, ap, state, code, hint=None):
    with store.tx(db):
        db.execute("UPDATE approvals SET state = ?, note = ? WHERE id = ?", (state, code, ap["id"]))
    if state == "refused":
        notify.enqueue(db, clock.now(), "approval_refused", "approval:%d" % ap["id"], "草稿 %d 没有发出（%s）。%s" % (
            ap["draft_id"], code, hint or "用 ./standin drafts 看原因"))

def _dispatch(db, cfg, lark, clock, say, cancel):
    """挑批次、跑工人、逐批落账，返回派出的批数。"""
    until = float(store.get_meta(db, "runtime_unavailable_until", 0) or 0)
    if until > clock.now():
        say("代理运行时不可用，%d 秒后再派" % (until - clock.now()))
        return 0
    batches = _pick(db, cfg, lark, clock.now(), say)
    say("派工人：%d 批" % len(batches))
    if len(batches) <= 1 or cfg.agent.parallel == 1:
        results = [(b, _run_batch(cfg, db, clock, b, p, cancel)) for b, p in batches]
    else:  # 线程里 run_batch 自己开库连接（sqlite 连接不能跨线程）
        with ThreadPoolExecutor(max_workers=cfg.agent.parallel) as pool:
            futs = [(b, pool.submit(_run_batch, cfg, db, clock, b, p, cancel)) for b, p in batches]
            results = [(b, f.result()) for b, f in futs]
    for b, r in results:
        _settle(db, cfg, lark, clock, b, r, say, cancel)
    return len(batches)

def _run_batch(cfg, db, clock, batch, prompt, cancel):
    if cancel.is_set():  # 前台循环要退出了：还没起的工人不再起，按停机处理（不计次）
        return types.SimpleNamespace(outcome="killed", error="stopped", actions=None, counts_attempt=False)
    return worker.run_batch(cfg, db, clock, batch, prompt)

def _pick(db, cfg, lark, now, say=lambda s: None):
    """同一会话的 new 消息聚成一批；等够了、机主没说过话、没锁、不在退避期才派。派之前现读一次会话拿上下文。"""
    with store.tx(db):  # 上一轮崩在工人途中留下的 running；持着单实例锁，不可能是别人在跑
        db.execute("UPDATE messages SET status = 'new' WHERE status = 'running'")
    out = []
    for (chat_id,) in db.execute("SELECT DISTINCT chat_id FROM messages WHERE status = 'new'").fetchall():
        if chat_id not in cfg.reply.allow or outbox.is_locked(db, chat_id):
            continue
        with store.tx(db):
            owner.yield_pending(db, chat_id, now)
        rows = [dict(r) for r in db.execute("SELECT * FROM messages WHERE chat_id = ? AND status = 'new' "
                                            "ORDER BY ts, pos, id", (chat_id,))]
        if rows and not owner.wait_over(cfg, rows[0]["ts"], now):
            say("%s：先等你自己回，还剩 %d 秒" % (chat_id, rows[0]["ts"] + cfg.owner_aware.wait_for_owner_s - now))
        if not rows or not owner.wait_over(cfg, rows[0]["ts"], now) or max(r["next_try_at"] for r in rows) > now:
            continue
        chat, ids = db.execute("SELECT * FROM chats WHERE chat_id = ?", (chat_id,)).fetchone(), [r["id"] for r in rows]
        batch = {"chat_id": chat_id, "chat_name": chat["name"] if chat else chat_id, "kind": "p2p",
                 "peer_id": chat["peer_id"] if chat else "", "message_ids": ids, "messages": rows}
        ctx = _context(db, cfg, lark, batch, now, say)
        if ctx is None:
            continue
        spent = [r["id"] for r in rows if r["attempts"] >= cfg.agent.max_attempts]
        if spent:  # 每次都崩在工人途中，次数用完了；机主自己回过的上面已经让路。同批其余的下一轮再派
            _fail(db, cfg, now, dict(batch, message_ids=spent), "处理到一半就中断了")
            continue
        with store.tx(db):
            # 起工人前先记这一次：工人途中整个进程崩掉，次数也还在
            _set(db, ids, now, "running", ", attempts = attempts + 1")
        for r in (r for r in rows if r["kind"] != "text"):
            notify.enqueue(db, now, "attachment", "attachment:" + r["id"], "%s 发了附件或图片，助手看不到内容" % batch["chat_name"])
        hint = next((r["result_note"] for r in rows if r["result_note"]), None)
        batch["grounds"], batch["heard"] = worker.owner_words(cfg, batch, ctx), worker.heard(cfg, batch, ctx)
        out.append((batch, worker.build_prompt(cfg, batch, ctx, hint)))
    return out

def _context(db, cfg, lark, batch, now, say):
    """派工人前现读会话，拿双方最近的话当上下文；机主在本批之后说过话就让路，返回 None。
    读失败不拦派工：退回库里已有的对方消息（库里只存对方的消息，机主和助手的话不入库）。"""
    chat_id, ids = batch["chat_id"], batch["message_ids"]
    got = owner.recent_context(db, cfg, lark, chat_id, ids, CONTEXT_N, now)
    if got is not None and got[1]:
        with store.tx(db):
            _set(db, ids, now, "yielded")
        say("%s：你在这批消息之后说过话，让路" % batch["chat_name"])
        return None
    if got is not None:
        return got[0]
    say("%s：没读到最近的聊天记录（或这页顺序不对、没有这批），上下文只带库里对方的消息" % batch["chat_name"])
    q = "SELECT * FROM messages WHERE chat_id = ? AND id NOT IN (%s) ORDER BY ts DESC, pos DESC, id DESC LIMIT ?"
    return [dict(r) for r in db.execute(q % outbox._q(len(ids)), [chat_id] + ids + [CONTEXT_N])][::-1]

def _settle(db, cfg, lark, clock, batch, r, say, cancel):
    now, ids = clock.now(), batch["message_ids"]
    with store.tx(db):
        if not r.counts_attempt:
            # 起工人前已经先记过：没登录、额度用完、停机、断线、没真正起来的，还回去
            db.execute("UPDATE messages SET attempts = max(0, attempts - 1) WHERE id IN (%s)" % outbox._q(len(ids)), ids)
        if r.outcome == "unavailable":
            store.set_meta(db, "runtime_unavailable_until", now + RUNTIME_DOWN_S)
            store.set_meta(db, "runtime_unavailable_reason", r.error)
        if r.outcome in ("unavailable", "killed"):
            _set(db, ids, now, "new")  # 不是这批消息的错：不计次、不退避
    say("工人 %s：%s%s" % (batch["chat_name"], r.outcome, "" if r.outcome == "ok" else "（%s）" % r.error))
    if r.outcome == "unavailable":
        notify.alert(db, now, "runtime_unavailable", True, "代理运行时不可用（%s），30 分钟内不派工人" % r.error)
    elif r.outcome != "killed":
        if r.outcome == "ok":
            notify.alert(db, now, "runtime_unavailable", False, "代理运行时恢复了")
        if r.outcome != "ok" or not _act(db, cfg, lark, clock, batch, r.actions, say, cancel):
            _fail(db, cfg, now, batch, r.error or r.outcome, _dropped(db, batch) if r.outcome == "transient" else 0)

def _dropped(db, batch):
    """这个会话的工人连着断线几次了：从本批第一条进来以后、上一次跑成以后算起。从运行记录里数，不另存。"""
    first = min(m["created_at"] for m in batch["messages"])
    return db.execute("SELECT count(*) FROM runs WHERE chat_id = ? AND outcome = 'transient' AND started >= ? AND id > "
                      "(SELECT COALESCE(max(id), 0) FROM runs WHERE chat_id = ? AND outcome = 'ok')",
                      (batch["chat_id"], first, batch["chat_id"])).fetchone()[0]

def _fail(db, cfg, now, batch, why, dropped=0):
    """本批失败：次数没用完就退避 10 分钟，用完了标 failed 并告诉机主。dropped 是连着断线的次数，另有上限，每次等的时间翻倍。"""
    ids = batch["message_ids"]
    rows = db.execute("SELECT id, attempts FROM messages WHERE status IN ('running', 'new') AND id IN (%s)"
                      % outbox._q(len(ids)), ids).fetchall()
    used = [x["id"] for x in rows if (dropped >= TRANSIENT_MAX if dropped else x["attempts"] >= cfg.agent.max_attempts)]
    with store.tx(db):
        _set(db, [x["id"] for x in rows if x["id"] not in used], now, "new", ", next_try_at = ?", (now + BACKOFF_S * 2 ** max(0, dropped - 1),))
        _set(db, used, now, "failed", ", result_note = ?", (why,))
    if used:
        notify.enqueue(db, now, "worker_failed", "worker_failed:%s" % used[0],
                       "助手没能处理%s的 %d 条消息（%s），请自己看一眼" % (batch["chat_name"], len(used), why))

def _act(db, cfg, lark, clock, batch, actions, say, cancel):
    """逐条执行动作。返回 False 表示本批算失败（工人引用了不该引用的东西）。"""
    ok = True
    for a in actions:
        ids, now = [a["to"]] + a["covers"], clock.now()
        if a["type"] == "reply":
            ok = _reply(db, cfg, lark, clock, batch, a, ids, say, cancel) and ok
            continue
        with store.tx(db):
            _set(db, ids, now, "skipped" if a["type"] == "skip" else "escalated", ", result_note = ?",
                 ((a["reason"] or a["summary"])[:200],))
        if a["type"] == "escalate":
            notify.enqueue(db, now, "escalate", "escalate:" + a["to"], "%s：%s%s" % (
                batch["chat_name"], a["summary"], _then(a["summary"], _suggest(batch, ids, a["suggest"]))))
    return ok

def _suggest(batch, ids, s):
    """上报要带建议。代理没给也马上转给机主，不退回去重写（多起一次模型，写坏了还可能没人管）：写明没有，附上对方的原话。"""
    if re.fullmatch(r"\W*(?:(?:暂?无|没有|空)(?:建议)?|none|null|nil|n/?a)?\W*", s, re.I):
        return "助手没有给建议，对方原话：「%s」" % _said(batch, ids)
    return "建议：" + s

def _then(head, tail):
    """接在一句话后面：前一句已经以句末标点结尾就不再加句号（免得出现「。。建议：」）。"""
    return ("" if head.rstrip().endswith(tuple("。！？.!?…")) else "。") + tail

def _reply(db, cfg, lark, clock, batch, a, ids, say, cancel):
    fresh = _commands(db, cfg, lark, clock, say, True)
    mode, now = store.current_mode(db, cfg), clock.now()
    if not fresh or store.get_meta(db, "lark_unavailable_since"):  # 口令读不到或授权失效：后面的都不发，下轮重来
        with store.tx(db):
            _set(db, ids, now, "new", ", attempts = max(0, attempts - 1)")
        return True
    v = gate.check(db, cfg, lark, clock, batch, a, mode, stop=cancel.is_set())
    _log(cfg, now, "gate", chat=batch["chat_id"], to=a["to"], ok=v.ok, code=v.code, hash=store.text_hash(v.text)[:16],
         len=len(v.text))
    if v.ok:
        with contextlib.suppress(outbox.AlreadyLive):  # 闸门第 6 项本该拦住；这里只是不让它把整轮带崩
            state, oid = outbox.deliver(db, cfg, lark, clock, batch["chat_id"], a["to"], a["covers"], v.text)
            say("已发 %s：%s（#%d）" % (batch["chat_name"], state, oid))
        return True
    d = v.disposition
    say("演练：给 %s 的回复 live 模式下会发出，这次存成草稿" % batch["chat_name"] if v.code == "not_live"
        else "闸门拒绝 %s：%s（%s）" % (batch["chat_name"], v.code, d))
    if d == "drop":
        return v.code == "already_replied"
    spent = max(r[0] for r in db.execute("SELECT attempts FROM messages WHERE id IN (%s)" % outbox._q(len(ids)), ids))
    d = "draft" if d == "redo" and spent >= cfg.agent.max_attempts else d
    did = None
    with store.tx(db):
        if d == "yield":
            _set(db, ids, now, "yielded", ", attempts = max(0, attempts - 1)")
        elif d == "retry":  # 发送前读不全不是工人的错，把这次的次数还回去
            _set(db, ids, now, "new", ", next_try_at = ?, attempts = max(0, attempts - 1)", (now + BACKOFF_S,))
        elif d == "redo":
            _set(db, ids, now, "new", ", result_note = ?", (v.hint,))
        elif d == "again":
            _set(db, v.gone, now, "skipped", ", attempts = max(0, attempts - 1), result_note = ?", (v.code,))
            _set(db, [i for i in ids if i not in v.gone], now, "new", ", attempts = max(0, attempts - 1)")
        elif d == "notify":
            _set(db, ids, now, "escalated", ", result_note = ?", (v.code,))
        else:
            _set(db, ids, now, "escalated" if d == "escalate" else "drafted")
            did = db.execute("INSERT INTO drafts(chat_id, source_msg_id, covers, text, text_hash, reason_code, note, "
                             "created_at) VALUES(?,?,?,?,?,?,?,?)", (batch["chat_id"], a["to"], json.dumps(a["covers"]),
                             v.text, store.text_hash(v.text), v.code, v.hint, now)).lastrowid
    if d == "notify":
        notify.enqueue(db, now, "escalate", "refused:" + a["to"], "%s 的消息没有代回（%s）" % (batch["chat_name"], v.code))
    elif did and (mode != "dry-run" or d == "escalate"):  # 演练模式的草稿只留在本地
        what = "草稿 %d（%s）%s →「%s」。%s" % (did, v.code, batch["chat_name"], " ".join(v.text.split())[:200],
                                             notify.approve_hint(cfg, did))
        if v.code == "repeat_reply":  # 这次对方什么都没收到：说清他又说了什么
            what = "%s又发来「%s」，助手想回的话刚说过，没有再发。%s" % (batch["chat_name"], _said(batch, ids), what)
        elif v.code in [code for code, _ in gate.BASELESS.values()]:
            what = "%s发来「%s」，助手想回的话%s，没有发。%s" % (batch["chat_name"], _said(batch, ids), v.hint, what)
        notify.enqueue(db, now, "escalate" if d == "escalate" else "draft", "draft:%d" % did, what)
    return True

def _said(batch, ids):
    """对方这几条说了什么，合成一行。"""
    return scan.clip(" ".join(m["text"] or "[附件]" for m in batch["messages"] if m["id"] in ids))

def _log(cfg, now, event, **kw):
    store.log_event(cfg.state_dir, now, event, tz=clockmod.tz(cfg.standin.timezone), **kw)

def _finish(db, cfg, now):
    store.purge(db, cfg.standin.retention_days, now)
    notify.trim_local(cfg, now)
    store.set_meta(db, "last_tick", now)
    if cfg.reply.disclose == "off":
        _log(cfg, now, "warn", what="disclose_off")
    counts = dict(db.execute("SELECT status, count(*) FROM messages GROUP BY status").fetchall())
    _log(cfg, now, "tick", mode=store.current_mode(db, cfg), **{"n_" + k: v for k, v in counts.items()})
