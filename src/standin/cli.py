"""命令行：子命令分发、输出和退出码。

管：解析参数、读配置、调用各模块、把结果打印成人能看的样子；init 交互生成配置（也能全靠参数跑完）。
不管：业务规则。切到 live 的前置条件在这里检查，但读的是 doctor 和库里的记录。
退出码：0 成功（含 tick 的 BUSY）；1 被拒或用法错误；2 配置或数据库错误。
"""

import argparse, contextlib, datetime, glob, json, os, shlex, shutil, sys

from . import __version__, clock as clockmod, config, doctor, loop, outbox, owner, scan, service, store, worker
from .lark import Lark, identity, paginate, user_identity

DRAFT_STATES = {"open": "待定", "sent": "已发", "failed": "发送失败", "dropped": "已丢弃", "expired": "已过期"}
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCOPES = " ".join(doctor.SCOPES)

class Refused(Exception):
    """被拒：打印原因和修法，退出码 1。"""

def main(argv=None):
    p = _parser()
    a = p.parse_args(argv)
    if a.version or not a.cmd:
        print("feishu-standin %s" % __version__) if a.version else p.print_help()
        return 0 if a.version else 1
    clock = clockmod.from_env()
    try:
        if a.cmd == "init":
            return cmd_init(a, a.config or config.default_path(), clock)
        cfg = config.load(a.config)
        print("".join("⚠ %s\n" % w for w in cfg.warnings), end="", file=sys.stderr)  # 不混进要解析的 stdout
        return globals()["cmd_" + a.cmd.replace("-", "_")](a, cfg, clock)
    except config.ConfigError as e:
        print("配置有问题：%s" % e)
        return 2
    except store.StoreError as e:
        print("数据库有问题：%s\n修法：别删库；先跑 ./standin doctor 看详情" % e)
        return 2
    except Refused as e:
        print(e)
        return 1

def _parser():
    p = argparse.ArgumentParser(prog="standin", description="飞书代回小助手")
    p.add_argument("--config", help="配置文件路径（默认 ~/.standin/standin.ini 或 $STANDIN_CONFIG）")
    p.add_argument("--version", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    i = sub.add_parser("init", help="生成配置")
    for k in ("name", "runtime", "command", "lark-cmd", "profile", "state-dir", "bot-chat", "send-hours",
              "quiet-hours", "timezone", "language"):
        i.add_argument("--" + k)
    i.add_argument("--yes", action="store_true", help="不问，缺的用默认值")
    for name, hlp, flags in (("doctor", "自检", ("--deep", "--json", "--send-test")), ("chats", "列最近 50 个私聊（--all 最多 500 个）", ("--all",)),
                             ("tick", "跑一轮", ("--verbose",)),
                             ("run", "前台循环：每 tick_interval_s 跑一轮，Ctrl-C 退出（给没有定时服务的环境用）", ("--verbose",)),
                             ("status", "状态", ()),
                             ("drafts", "看草稿", ("--all",)), ("stop", "停机", ()), ("start", "恢复", ())):
        sp = sub.add_parser(name, help=hlp)
        for f in flags:
            sp.add_argument(f, action="store_true")
    for name, arg, hlp in (("allow", "who", "加进白名单"), ("deny", "who", "移出白名单"), ("approve", "n", "批准草稿"),
                           ("drop", "n", "丢弃草稿")):
        sub.add_parser(name, help=hlp).add_argument(arg, type=int if arg == "n" else str)
    lg = sub.add_parser("log", help="看日志")
    lg.add_argument("--chat")
    sub.add_parser("mode", help="切换模式").add_argument("mode", choices=("dry-run", "notify", "live"))
    u = sub.add_parser("unlock", help="人工给结果不明的发送定论")
    u.add_argument("chat")
    g = u.add_mutually_exclusive_group(required=True)
    g.add_argument("--sent", action="store_true")
    g.add_argument("--not-sent", action="store_true")
    s = sub.add_parser("service", help="定时服务")
    s.add_argument("action", choices=("install", "uninstall"))
    for k in service.KINDS:
        s.add_argument("--" + k, dest="kind", action="store_const", const=k)
    s.add_argument("--apply", action="store_true")
    return p

def _db(cfg, clock):
    return contextlib.closing(store.open_db(cfg.state_dir, clock, create=not os.path.exists(
        os.path.join(cfg.state_dir, store.MARKER))))
def _when(cfg, ts):
    return datetime.datetime.fromtimestamp(float(ts), clockmod.tz(cfg.standin.timezone)).strftime("%m-%d %H:%M")

def _ask(a, key, question, default="", required=False):
    given = getattr(a, key.replace("-", "_"))
    if given is not None:
        return given
    if a.yes or not sys.stdin.isatty():
        return default
    return input(question + ("（回车用 %s）" % default if default else "（必填）" if required else "（回车跳过）") + "：").strip() or default

def cmd_init(a, path, clock):
    lark_cmd = _ask(a, "lark-cmd", "飞书命令行", "lark-cli")
    profile = _ask(a, "profile", "lark-cli 的 profile 名", "standin")
    lk = Lark(shlex.split(lark_cmd), profile, 30)
    ver = lk.version()
    if ver is None and lk.version_error == "timeout":
        raise Refused("飞书命令行「%s」%d 秒没有返回（不是找不到）。\n修法：%s" % (lark_cmd, lk.timeout_s, doctor.SLOW_FIX.split("；")[0]))
    if ver is None:
        raise Refused("找不到飞书命令行「%s」。\n修法：npm i -g @larksuite/cli，或用 --lark-cmd 写全路径" % lark_cmd)
    login = "%s --profile %s auth login --scope \"%s\"" % (lark_cmd, profile, SCOPES)
    r = lk.whoami("user")
    open_id = user_identity(r.envelope) if r.ok else None
    if not open_id:
        why = "%d 秒没有返回" % lk.timeout_s if r.reason == "timeout" else r.reason or "输出里没有 openId"
        raise Refused("读不到你的飞书身份（%s）。\n修法：先以本人身份登录：%s" % (why, login))
    bot, how = (a.bot_chat, "用 --bot-chat 指定") if a.bot_chat else _pick_bot(lk)
    name = _ask(a, "name", "怎么称呼你（用在身份声明里，例如 小周）", required=True)
    if not name:
        raise Refused("需要一个称呼。修法：加 --name 小周，或在终端里交互运行 ./standin init")
    vals = {("owner", "name"): name, ("owner", "open_id"): open_id, ("owner", "bot_chat_id"): bot,
            ("standin", "lark_cmd"): lark_cmd, ("standin", "lark_profile"): profile,
            ("agent", "runtime"): _ask(a, "runtime", "代理运行时 claude / codex / command", "claude"),
            ("reply", "send_hours"): _ask(a, "send-hours", "只在这个时段代回，例如 08:00-22:00"),
            ("owner_aware", "quiet_hours"): _ask(a, "quiet-hours", "安静时段（通知攒成摘要），例如 23:30-07:30")}
    if vals[("agent", "runtime")] == "command":
        vals[("agent", "command")] = _ask(a, "command", "要执行的命令")
    vals.update({("standin", k): getattr(a, k) for k in ("state_dir", "timezone", "language") if getattr(a, k)})
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), mode=0o700, exist_ok=True)
        shutil.copyfile(os.path.join(ROOT, "examples", "standin.ini"), path)
    os.chmod(path, 0o600)
    for (sec, key), v in vals.items():
        config.update_key(path, sec, key, v)
    cfg = config.load(path)
    store.open_db(cfg.state_dir, clock, create=True).close()
    print("已写入 %s（权限 600）。飞书命令行 %s，身份 %s，机器人私聊 %s（%s）。" % (
        path, ".".join(map(str, ver)), open_id, bot, how))
    print("下一步：./standin doctor → ./standin chats → ./standin allow 名字 → ./standin tick --verbose")
    return 0

def _pick_bot(lk):
    """在机器人私聊里认出自己应用的那个，返回 (chat_id, 怎么认出来的)。审批、日历这类系统机器人的私聊也是 bot 类型。
    按 auth status 里应用机器人的 openId 认；拿不到 openId、而且私聊列表读全了，才按应用名认（租户里可能有别人建的同名应用）。"""
    st = lk.auth_status(verify=True)  # 不带 --verify 时输出里没有机器人的 openId 和应用名
    me = identity(st.envelope, "bot") if st.ok else {}
    got, complete, err = paginate(lambda tok: lk.list_p2p_chats(page_size=100, page_token=tok), "chats", 5)
    bots = [c for c in got if c.get("p2p_target_type") == "bot" and c.get("chat_id")]
    key, val, how = (("p2p_target_id", me["openId"], "按机器人 openId 认出：私聊对象就是 auth status 里应用机器人的 openId")
                     if me.get("openId") else ("name", me.get("appName") if complete else None,
                                               "按应用名认出：私聊名字和 auth status 里的应用名「%s」一致" % me.get("appName")))
    hit = [b for b in bots if val and b.get(key) == val]
    if len(hit) == 1:
        return hit[0]["chat_id"], how
    why = ("私聊列表没读全：%s" % (err.reason if err else "超过 5 页") if not complete else
           "%d 个机器人私聊里没有私聊对象是 %s 的" % (len(bots), me["openId"]) if me.get("openId") else
           "拿不到应用机器人的 openId（%s），按应用名认不出唯一一个" % (st.reason or "输出里没有"))
    raise Refused("认不出哪个是你的应用机器人「%s」的私聊（%s）。候选：%s\n修法：先在飞书里给你的应用机器人发一句话，再重跑 init；"
                  "或用 --bot-chat 指定" % (me.get("appName") or "?", why,
                                         "、".join("%s（%s）" % (b.get("name"), b["chat_id"]) for b in bots[:20]) or "无"))

def cmd_doctor(a, cfg, clock):
    return doctor.main(cfg, Lark.from_config(cfg), clock, deep=a.deep, send_test=a.send_test, as_json=a.json)

def _chats(cfg, pages):
    lk = Lark.from_config(cfg)
    out, _, err = paginate(lambda tok: lk.list_p2p_chats(page_size=50, page_token=tok), "chats", pages)
    if err is not None:
        raise Refused("读不到私聊列表（%s）。\n修法：./standin doctor 看授权" % err.reason)
    return [c for c in out if isinstance(c, dict) and c.get("chat_id")]

def cmd_chats(a, cfg, clock):
    print("%-34s %-8s %s" % ("chat_id", "白名单", "名字"))  # 名字放最后一列：中文宽度不齐也不影响对齐
    for c in _chats(cfg, 10 if a.all else 1):
        mark = "机器人" if c["chat_id"] == cfg.owner.bot_chat_id else ("✓" if c["chat_id"] in cfg.reply.allow else "")
        print("%-34s %-8s %s" % (c["chat_id"], mark, c.get("name") or "?"))
    return 0

def _resolve(cfg, who):
    """名字或 chat_id 都要在最近的私聊列表里对上：机器人私聊、群、写错的 id 都拒绝。"""
    if who == cfg.owner.bot_chat_id:
        raise Refused("%s 是你和机器人的私聊，只用来收通知和发口令，不能代回" % who)
    hits = [c for c in _chats(cfg, 5) if who in (c.get("name"), c["chat_id"])
            and c["chat_id"] != cfg.owner.bot_chat_id and c.get("p2p_target_type") != "bot"]
    if len(hits) != 1:
        raise Refused("「%s」%s。\n修法：./standin chats 看列表，改用 chat_id" % (
            who, "匹配到 %d 个：%s" % (len(hits), "、".join(c["chat_id"] for c in hits)) if hits else
            "不在你最近的 250 个私聊里（群聊和机器人私聊不能代回；也可能是写错了）"))
    return hits[0]["chat_id"]

def cmd_allow(a, cfg, clock):
    cid = a.who if a.who in cfg.reply.allow else _resolve(cfg, a.who)
    new = [c for c in cfg.reply.allow if c != cid] + ([cid] if a.cmd == "allow" else [])
    config.update_key(cfg.path, "reply", "allow", ", ".join(new))
    print("已%s白名单：%s（下一轮生效）" % ("加入" if a.cmd == "allow" else "移出", cid))
    return 0

cmd_deny = cmd_allow

def cmd_tick(a, cfg, clock):
    return loop.tick(cfg, clock, verbose=a.verbose)

def cmd_run(a, cfg, clock):
    return loop.run(cfg, clock, verbose=a.verbose)

def cmd_status(a, cfg, clock):
    now = clock.now()
    with _db(cfg, clock) as db:
        for r in db.execute("SELECT chat_id FROM chat_locks WHERE reason = 'duplicate'").fetchall():
            print("‼ 会话 %s 里同一条回复出现了不止一次，已锁住。看过后：./standin unlock %s --sent" % (r[0], r[0]))
        print("模式：%s%s" % (store.current_mode(db, cfg), "（已停机，./standin start 恢复）" if owner.stopped(cfg) else ""))
        last = float(store.get_meta(db, "last_tick", 0) or 0)
        age = "%d 秒前" % (now - last) if last else "还没跑过"
        print("上一轮：%s" % ("⚠ %s（超过 5 分钟，检查定时服务）" % age if now - last > doctor.HEARTBEAT_S else age))
        for r in db.execute("SELECT * FROM chat_locks ORDER BY since"):
            print("锁住：%s（%s，自 %s）→ ./standin unlock %s --sent 或 --not-sent"
                  % (r["chat_id"], r["reason"], _when(cfg, r["since"]), r["chat_id"]))
        print(scan.others_line(db, cfg, now))
        for r in db.execute("SELECT * FROM cursors ORDER BY source"):
            print("来源 %-28s 下次从 %s 读%s%s" % (r["source"], _when(cfg, r["from_ts"] or now), "，已放弃" * r["abandoned"],
                                               "，连续失败 %d 次" % r["fail_count"] if r["fail_count"] else ""))
        n = dict(db.execute("SELECT status, count(*) FROM messages GROUP BY status").fetchall())
        print("待处理 %d 条；草稿 %d 份；通知排队 %d 条%s" % (n.get("new", 0) + n.get("running", 0),
              db.execute("SELECT count(*) FROM drafts WHERE state = 'open'").fetchone()[0],
              db.execute("SELECT count(*) FROM notices WHERE state IN ('queued', 'digest')").fetchone()[0],
              "（演练模式不发通知；切到 notify 后合并成一条发给你）" if store.current_mode(db, cfg) == "dry-run" else ""))
        if store.get_meta(db, "lark_unavailable_since"):
            print("⚠ 飞书用户身份不可用，已停止派发。修法：%s --profile %s auth login" % (
                " ".join(cfg.standin.lark_cmd), cfg.standin.lark_profile))
        until = float(store.get_meta(db, "runtime_unavailable_until", 0) or 0)
        if until > now:
            print("⚠ 代理运行时不可用（%s），%s 后再试" % (store.get_meta(db, "runtime_unavailable_reason"), _when(cfg, until)))
    a = doctor._auth(cfg, Lark.from_config(cfg), clock)[0]
    print("令牌：%s %s" % (doctor.MARKS[a.status], a.detail))
    return 0

def cmd_log(a, cfg, clock):
    files = sorted(glob.glob(os.path.join(cfg.logs_dir, "*.jsonl")))
    print("" if files else "还没有日志：%s" % cfg.logs_dir, end="")
    for path in files:
        with open(path, encoding="utf-8") as f:
            _print_log(cfg, f, a.chat)
    return 0

def _print_log(cfg, f, chat):
    for line in f:
        r = json.loads(line) if line.endswith("\n") else {}  # 写了一半的最后一行先跳过
        if not r or chat and chat not in (r.get("chat"), r.get("chat_id")):
            continue
        rest = " ".join("%s=%s" % (k, v) for k, v in sorted(r.items()) if k not in ("t", "event"))
        print("%s %-14s %s" % (_when(cfg, r.get("t", 0)), r.get("event"), rest))
    sys.stdout.flush()

def cmd_drafts(a, cfg, clock):
    with _db(cfg, clock) as db:
        rows = db.execute("SELECT d.*, c.name, m.text AS src FROM drafts d LEFT JOIN chats c ON c.chat_id = d.chat_id "
                          "LEFT JOIN messages m ON m.id = d.source_msg_id %s ORDER BY d.id"
                          % ("" if a.all else "WHERE d.state = 'open'")).fetchall()
        ok = {r[0] for r in db.execute("SELECT draft_id FROM approvals WHERE state = 'open'")}
        mode = store.current_mode(db, cfg)
    if not rows:
        print("没有%s草稿" % ("" if a.all else "待处理的"))
    for r in rows:
        state = "已批准，下一轮发" if r["id"] in ok else DRAFT_STATES.get(r["state"], r["state"])
        print("#%d [%s] %s %s%s %s\n    对方：%s\n    会回：%s" % (
            r["id"], state, r["name"] or r["chat_id"], r["reason_code"], "（演练：live 模式下会发出）" * (
                r["reason_code"] == "not_live" and r["state"] == "open"), _when(cfg, r["created_at"]), r["src"] or "（看不到）",
            r["text"] if r["text"] is not None else "（正文已过保留期清理）"))
    if rows and not a.all:
        print("\n%s" % ("演练模式下不能批准；先 ./standin mode notify" if mode == "dry-run"
                        else "批准：./standin approve 号；丢弃：./standin drop 号"))
    return 0

def cmd_approve(a, cfg, clock):
    with _db(cfg, clock) as db:
        try:
            print(owner.apply_command(db, cfg, clock, "drop", a.n) if a.cmd == "drop" else outbox.create_approval(
                db, cfg, clock, a.n, "cli") and "草稿 %d 已批准。下一轮 tick 发送（发送前闸门的其余检查照做）。" % a.n)
        except outbox.ApprovalRefused as e:
            raise Refused("没有批准：%s" % e)
    return 0

cmd_drop = cmd_approve

def cmd_mode(a, cfg, clock):
    with _db(cfg, clock) as db:
        why = _live_blockers(cfg, db, clock) if a.mode == "live" else []
        if why:
            raise Refused("没有切到 live：\n" + "\n".join("  - " + w for w in why))
        store.record_mode(db, a.mode, clock.now(), "cli")
    print("已切到 %s。%s" % (a.mode, {"dry-run": "什么都不发。", "notify": "只用机器人私信你，不自动代回；你批准的草稿会以你的身份发出。",
                                    "live": "白名单私聊会真的代回。出事时：机器人私聊里发「停」，或 ./standin stop。"}[a.mode]))
    return 0

def _live_blockers(cfg, db, clock):
    why = []
    if not cfg.reply.allow:
        why.append("白名单是空的。修法：./standin chats，然后 ./standin allow 名字")
    at = float(store.get_meta(db, "doctor_last_at", 0) or 0)
    if clock.now() - at > 86400 or store.get_meta(db, "doctor_last_status") == doctor.FAIL:
        why.append("最近 24 小时没有通过的自检（没跑过，或结果里有 ✘）。修法：./standin doctor，修好 ✘ 的项")
    r = Lark.from_config(cfg).auth_status(verify=True)
    if not (r.ok and doctor.token_state(r.envelope, clock.now())[1]):
        why.append("看不到可用的 refresh token，令牌过期后会停摆。修法：开发者后台打开「刷新 user_access_token」后重新 auth login")
    return why

def cmd_stop(a, cfg, clock):
    owner.set_stop(cfg, a.cmd == "stop")
    with _db(cfg, clock) as db:
        n = worker.terminate_running(db) if a.cmd == "stop" else 0
    print("已停机：不派工人、不发送%s。恢复：./standin start" % ("，已终止 %d 个在跑的工人" % n if n else "")
          if a.cmd == "stop" else "已恢复，下一轮照常运行。")
    return 0

cmd_start = cmd_stop

def cmd_unlock(a, cfg, clock):
    try:  # 拿单实例锁：tick 对账读到一半时人工定论，会被对账结果覆盖或同一轮重发
        with store.tick_lock(cfg.state_dir), _db(cfg, clock) as db:
            outbox.unlock(db, cfg, clock, a.chat, a.sent)
    except ValueError as e:
        raise Refused("%s。用 ./standin status 看锁住的会话" % e)
    except store.Busy:
        raise Refused("有一轮 tick 正在跑（可能正在对账这个会话），等它跑完再解锁")
    print("已解锁 %s：记为%s。" % (a.chat, "已发出" if a.sent else "没发出，下一轮重新起草（新的幂等键）"))
    return 0

def cmd_service(a, cfg, clock):
    return (service.install if a.action == "install" else service.uninstall)(cfg, a.kind, apply=a.apply)
