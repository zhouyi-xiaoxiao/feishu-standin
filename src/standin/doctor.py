"""自检：每项给出 ✔ ⚠ ✘ 和一行修法。

管：平台、Python、配置、飞书命令行版本、授权和权限、登录身份、机器人私聊、白名单、代理运行时和工人权限、
状态目录、库、锁、心跳、定时服务、锁住的会话、被放弃的来源、日志和库里的令牌形态；
--deep 真跑一次代理冒烟和一个要求执行 shell 的探针；--send-test；--json。
结果写进库（meta 的 doctor_last_at、doctor_last_status），mode live 据此判断 24 小时内有没有 ✘。
不管：修复任何东西。
"""
import collections, contextlib, glob, hashlib, json, os, pathlib, re, secrets, shutil, signal, subprocess, sys, tempfile
from . import MIN_LARK_VERSION, config, owner, runtimes, service, store, worker
from .lark import SEND_SCOPES, find_key, identity, missing_scopes, paginate, parse_time, scopes_for, user_identity

OK, WARN, FAIL = "ok", "warn", "fail"
MARKS = {OK: "✔", WARN: "⚠", FAIL: "✘"}
Check = collections.namedtuple("Check", "name status detail fix", defaults=("",))
OFF = "未启用（免机器人选项）"
REFRESH_KEYS = ("refresh_token", "has_refresh_token", "refreshable", "refresh_token_valid")
REFRESH_EXP_KEYS = ("refreshExpiresAt", "refresh_expires_at", "refresh_token_expires_at", "refresh_expire_at")
HEARTBEAT_S = 300
SLOW_FIX = "全局安装（npm i -g @larksuite/cli，lark_cmd 写 lark-cli 或它的绝对路径）比经 npx 启动快得多；或调大 [standin] lark_timeout_s"

def run_checks(cfg, lark, clock, deep=False):
    """返回 [Check]。一项检查自己出错只记成这一项 ✘，不影响其他项。"""
    out = []
    for fn in (_platform, _config, _lark_cli, _auth, _chats, _runtime, _state, _deep)[:None if deep else -1]:
        try:
            r = fn(cfg, lark, clock)
        except Exception as e:  # noqa: BLE001  自检不能因为一项炸掉整份报告
            r = Check(fn.__name__.strip("_"), FAIL, "检查本身出错：%s" % store.redact(repr(e), 300))
        out += r if isinstance(r, list) else [r]
    return out

def render(checks, as_json=False, out=None):
    status = max((c.status for c in checks), key=(OK, WARN, FAIL).index, default=OK)
    lines = ["%s %s：%s%s" % (MARKS[c.status], c.name, c.detail, c.fix and c.status != OK and "\n    修法：" + c.fix or "")
             for c in checks] + ["", "结果：" + {OK: "全部通过", WARN: "有提醒（⚠）", FAIL: "有不通过的项（✘）"}[status]]
    text = json.dumps({"status": status, "checks": [c._asdict() for c in checks]}, ensure_ascii=False, indent=1)
    (out or sys.stdout).write((text if as_json else "\n".join(lines)) + "\n")
    return {OK: 0, WARN: 1, FAIL: 2}[status]

def main(cfg, lark, clock, deep=False, send_test=False, as_json=False, out=None, confirm=None):
    """打印结果并返回退出码：0 全过、1 有 ⚠、2 有 ✘。confirm 是 --send-test 的终端确认函数（测试可注入）。"""
    checks = run_checks(cfg, lark, clock, deep) + ([_send_test(cfg, lark, clock, confirm)] if send_test else [])
    status = max((c.status for c in checks), key=(OK, WARN, FAIL).index, default=OK)
    with contextlib.suppress(store.StoreError), contextlib.closing(store.open_db(cfg.state_dir, clock)) as db:
        store.set_meta(db, "doctor_last_at", clock.now())
        store.set_meta(db, "doctor_last_status", status)
    return render(checks, as_json=as_json, out=out)

def _pick(good, name, ok_detail, bad_detail, fix, bad=FAIL):
    return Check(name, OK, ok_detail) if good else Check(name, bad, bad_detail, fix)

def _send_test(cfg, lark, clock, confirm):
    """带机器人：用机器人私信你一条；免机器人选项：往口令群发一条（没有口令群就不适用）。都要你当场确认。"""
    name, where = "测试私信" if cfg.owner.bot else "测试消息", "用机器人给你（%s）发一条测试私信" % cfg.owner.name
    if not cfg.owner.bot and not cfg.owner.control_chat_id:
        return Check(name, OK, "免机器人选项下没有口令群，不适用：给你的通知走本机通知和 notices.txt")
    q, tty = "%s？[y/N] " % (where if cfg.owner.bot else "往口令群 %s 发一条测试消息" % cfg.owner.control_chat_id), sys.stdin.isatty()
    if confirm is None and tty:  # 没注入确认函数时在终端问；不是终端一律当「不」
        print(q, end="", file=sys.stderr, flush=True)
    if not (confirm(q) if confirm else tty and sys.stdin.readline().strip().lower() in ("y", "yes", "是")):
        return Check(name, OK, "没有确认，跳过")
    key = "dt-" + hashlib.sha256(repr(clock.now()).encode()).hexdigest()[:40]
    if not cfg.owner.bot:
        with contextlib.closing(store.open_db(cfg.state_dir, clock)) as db:
            r = owner.post_control(db, cfg, lark, clock, "standin 测试消息：能在口令群里看到这条，说明通知能发到这里。", key)
        return _pick(r.ok, name, "已发出，去口令群里看一眼", "没发出去（%s）" % r.reason, "先看上面「口令群」和「权限」两项")
    r = lark.send_to_user(cfg.owner.open_id, "standin 测试私信：能看到这条，说明机器人能私信你。", key, as_="bot")
    return _pick(r.ok, name, "已发出，去机器人私聊里看一眼", "没发出去（%s）" % r.reason, "开通机器人能力和 im:message:send_as_bot 并发版")

def token_state(env, now):
    """auth status 的 user 令牌：(可用吗, 能不能刷新（None 表示看不出）, refresh 到期时间戳或 None)。
    先按真实键名取（identities.user 的 tokenStatus、available、refreshExpiresAt），取不到再宽松查找。"""
    u = identity(env, "user")
    tok = u["tokenStatus"] if "tokenStatus" in u else find_key(env, ("tokenStatus", "valid", "is_valid", "token_valid"))
    exp = parse_time(u.get("refreshExpiresAt") or find_key(env, REFRESH_EXP_KEYS))
    refresh = exp > now if exp else False if u else find_key(env, REFRESH_KEYS)  # 有 identities.user 却没有到期时间：不能刷新
    return tok in (None, True, "valid", "ready") and u.get("available") is not False, refresh, exp

def _platform(cfg, lark, clock):
    p = sys.platform
    if p.startswith("win"):
        return Check("平台", OK, p)
    wsl = p.startswith("linux") and (os.environ.get("WSL_DISTRO_NAME") or "microsoft" in os.uname().release.lower())
    known = not wsl and (p == "darwin" or p.startswith("linux"))
    return Check("平台", OK, p) if known else Check("平台", WARN, "%s：未验证" % ("WSL2" if wsl else p))

def _config(cfg, lark, clock):
    # 版本下限由入口脚本挡住，时区在解析配置时已校验能加载；这里只把实际用的打印出来
    v, mode = sys.version_info, os.stat(cfg.path).st_mode & 0o777
    if os.name == "nt":
        priv = store.win_acl_private(cfg.path)
        perm = Check("配置文件权限", OK if priv else WARN,
                     "%s（%s）" % (cfg.path, "NTFS 仅当前用户与管理员可访问" if priv else "其他本机账户可能可读"),
                     'icacls "%s" /reset && icacls "%s" /inheritance:r /grant:r "*S-1-5-18:F" "*S-1-5-32-544:F" "*S-1-3-4:F"'
                     % (cfg.path, cfg.path))
    else:
        perm = Check("配置文件权限", WARN if mode & 0o077 else OK, "%s（%o）" % (cfg.path, mode), "chmod 600 " + cfg.path)
    out = [Check("Python", OK, "%d.%d，时区 %s" % (v[0], v[1], cfg.standin.timezone or "系统本地")), perm]
    try:
        config.require_ready(cfg)
    except config.ConfigError as e:
        out.append(Check("配置必填项", FAIL, str(e), "运行 ./standin init"))
    off = [Check("身份声明", WARN, "disclose = off：代回不声明 AI 身份，后果由你承担", "改回 always 或 first")]
    return out + [Check("配置提醒", WARN, w) for w in cfg.warnings] + (off if cfg.reply.disclose == "off" else [])

def _lark_cli(cfg, lark, clock):
    v, want, cmd = lark.version(), ".".join(map(str, MIN_LARK_VERSION)), " ".join(cfg.standin.lark_cmd)
    if v is None and lark.version_error == "timeout":
        return Check("飞书命令行", FAIL, "%s 在 %d 秒内没有返回" % (cmd, lark.timeout_s), SLOW_FIX)
    if v is None or v < MIN_LARK_VERSION:
        bad = "运行不了或读不出版本：" + cmd if v is None else "版本 %s 低于 %s" % (".".join(map(str, v)), want)
        return Check("飞书命令行", FAIL, bad, "npm i -g @larksuite/cli@%s，并把 lark_cmd 写成能找到它的命令或绝对路径" % want)
    r = lark.doctor()
    return [Check("飞书命令行", OK, "版本 %s" % ".".join(map(str, v))),
            _pick(r.rc == 0, "飞书命令行自检", "lark-cli doctor 通过", "lark-cli doctor 没过：" + _head(r.stderr_head),
                  "运行 %s doctor 看详情" % lark.prefix())]

def _auth(cfg, lark, clock):
    """返回 [授权, 权限]；令牌不可用时只有 [授权]（cli 取 [0]）。
    权限按用法查：读私聊总要，搜索看 groups，发送的两项只有会真发时要（live 缺了 ✘，notify 缺了 ⚠：批准的草稿发不出）。"""
    r, mode = lark.auth_status(verify=True), _meta(cfg, clock, None) or "dry-run"
    login = lark.login(scopes_for(cfg, mode != "dry-run"))
    usable, refresh, exp = token_state(r.envelope, clock.now()) if r.ok else (False, None, None)
    if not usable:
        return [Check("授权", FAIL, "user 令牌不可用（%s）" % (r.reason or identity(r.envelope, "user").get("tokenStatus")), login)]
    left, setting = exp and exp - clock.now(), "开发者后台的安全设置里打开「刷新 user_access_token」"
    a = (Check("授权", WARN, "看不出有没有 refresh token，原样输出：" + _head(json.dumps(r.envelope, ensure_ascii=False)),
               "确认" + setting) if refresh is None else
         Check("授权", FAIL, "没有可用的 refresh token（没有或已过期），令牌过期后就会停摆", "在%s，再重新登录：%s" % (setting, login))
         if not refresh else Check("授权", WARN, "refresh token %.0f 小时后到期" % max(0, left / 3600), login)
         if exp and left < 3 * 86400 else Check("授权", OK, "user 令牌有效，可刷新"))
    need, c = scopes_for(cfg, False), lark.auth_check(scopes_for(cfg, True))
    miss = missing_scopes(c)
    if miss is None:
        return [a, Check("权限", WARN, "看不懂 auth check 的输出：" + _head(c.stderr_head or json.dumps(c.envelope)), login)]
    send = [x for x in miss if x in SEND_SCOPES]
    fix = "请管理员按 docs/ADMIN.zh.md 开通，然后重新登录：" + lark.login(scopes_for(cfg, bool(send) or mode != "dry-run"))
    return [a, Check("权限", FAIL, "缺：" + " ".join(miss), fix) if set(miss) - set(SEND_SCOPES) or send and mode == "live"
            else Check("权限", WARN, "缺发送权限 %s：notify 模式下批准的草稿发不出" % " ".join(send), fix) if send and mode == "notify"
            else Check("权限", OK, "%d 项都有" % len(need + SEND_SCOPES) if not send else
                       "读用的 %d 项都有；发送用的 %s 没有（演练模式用不上，要真发时再补）" % (len(need), " ".join(send)))]

def _meta(cfg, clock, k):
    """库里的一项 meta（k 为 None 时取当前模式）；库打不开返回 None。"""
    with contextlib.suppress(store.StoreError), contextlib.closing(store.open_db(cfg.state_dir, clock)) as db:
        return store.current_mode(db, cfg) if k is None else store.get_meta(db, k)

def _chats(cfg, lark, clock):
    me, own, allow = lark.whoami("user"), cfg.owner, cfg.reply.allow
    oid = user_identity(me.envelope) if me.ok else None
    bots = _bot(cfg, lark) if own.bot else [Check("机器人私聊", OK, OFF), Check("机器人发私信", OK, OFF), _control(cfg, lark, clock)]
    bad = [c for c in allow if not lark.list_messages(c, order="desc", page_size=1).ok]
    who = "登录的是 %s，配置里是 %s" % (oid, own.open_id) if me.ok else "whoami 失败（%s）" % me.reason
    return [_pick(oid and oid == own.open_id, "登录身份", "和配置的 open_id 一致", who, "用自己的账号重新 auth login，或重跑 ./standin init"),
            *bots,
            _pick(not bad, "白名单", "%d 个会话都能读" % len(allow), "读不到：" + "、".join(bad), "核对 chat_id，确认你还在这些会话里")
            if allow else Check("白名单", WARN, "是空的：不会起草任何回复，也切不到 live", "./standin chats，然后 ./standin allow 名字")]

def _control(cfg, lark, clock):
    c, fix = cfg.owner.control_chat_id, "新建一个只有你自己的群（不选任何成员），再 ./standin control 群名"
    if not c:
        return Check("口令群", OK, "没有配：通知走本机，停、开、批准用命令行；要全自动或在飞书里喊停才需要")
    off = _meta(cfg, clock, "ctl_off")
    state, why = owner.check_control(lark, c, cfg.owner.open_id, cfg.reply.allow)
    return (Check("口令群", FAIL, "%s 已停用（%s）" % (c, _meta(cfg, clock, "ctl_off_why")), fix) if off == c
            else Check("口令群", OK, "%s 核对通过：只有你一个人、没有机器人、内部群、你是群主" % c) if state == "ok"
            else Check("口令群", FAIL if state == "bad" else WARN, "%s 核对没过：%s" % (c, why), fix))

def _bot(cfg, lark):
    own = cfg.owner
    r = lark.list_messages(own.bot_chat_id, order="desc", page_size=1, as_="user")
    s = lark.send_to_user(own.open_id, "standin doctor", "dt-dry-run", as_="bot", dry_run=True)
    st = lark.auth_status(verify=True)  # 机器人私聊的对象要是自己的应用机器人，否则发给应用机器人的「停」读不到
    app = identity(st.envelope, "bot").get("openId") if st.ok else None
    chats = paginate(lambda tok: lark.list_p2p_chats(page_size=100, page_token=tok), "chats", 5)[0]
    peer = next((c.get("p2p_target_id") for c in chats if c.get("chat_id") == own.bot_chat_id), None)
    if not r.ok:
        bc = Check("机器人私聊", FAIL, "读不到 %s（%s）" % (own.bot_chat_id, r.reason), "给应用机器人发句 hi 再 ./standin init")
    elif app and peer:
        bc = _pick(peer == app, "机器人私聊", "能读到，对象是你的应用机器人", "%s 的对象是 %s，不是你的应用机器人 %s" % (
            own.bot_chat_id, peer, app), "重跑 ./standin init 认出机器人私聊，或用 --bot-chat 指定")
    else:
        bc = Check("机器人私聊", WARN, "能读到，但核对不了对象是不是你的应用机器人（%s）" % (
            "私聊列表里没有它" if app else "auth status 里没有机器人的 openId"), "重跑 ./standin init")
    return [bc, _pick(s.ok or s.rc == 0, "机器人发私信", "dry-run 演练通过", "演练没过（%s）" % s.reason, "开通 im:message:send_as_bot 并发版")]

def _runtime(cfg, lark, clock):
    rt, argv, line = cfg.agent.runtime, runtimes.build(cfg, "<workdir>", "<tmp>/last.txt").argv, runtimes.describe(cfg)
    if not (shutil.which(argv[0]) or os.path.isfile(argv[0])):
        return Check("代理运行时", FAIL, "找不到 %s；命令行：%s" % (argv[0], line), "装好并登录，或把 command 写成绝对路径")
    # 放开权限、改工具或沙箱的参数在读配置时就拒了，这里只说明各运行时剩下的风险
    note = {"command": Check("工人权限", WARN, "runtime = command：沙箱由你自己负责，standin 不限制这个命令能做什么"),
            "codex": Check("工人权限", WARN, "codex 的 read-only 沙箱仍能跑只读命令，读得到本用户可读的文件", "介意就改用 claude 运行时"),
            "claude": Check("工人权限", OK, "没有 shell、不能写文件、没有 MCP（工具只给 %s）" % (runtimes.KNOWLEDGE_TOOLS if cfg.agent.knowledge_dir else "无"))}
    us = []
    if rt == "claude" and cfg.agent.user_settings:
        us.append(Check("用户设置隔离", WARN, "user_settings = on：工人会读到你的用户级设置和全局说明文件（CLAUDE.md 之类），里面的内容会进它的上下文",
                        "不靠 settings.json 登录的话改回 user_settings = off"))
    elif rt == "codex" and cfg.agent.user_settings:
        us.append(Check("用户设置隔离", WARN, "user_settings = on：codex 会读取你的 config.toml（只读沙箱 -s read-only 仍然强制生效）",
                        "不靠 config.toml 配置自定义服务商的话可改回 user_settings = off"))
    elif rt == "codex" and runtimes.codex_custom_config():
        us.append(Check("用户设置隔离", WARN, "检测到 Codex 的 config.toml 含自定义服务商或连接配置，当前 user_settings = off 会跳过它",
                        "若代理冒烟连不上或超时，在 standin.ini 的 [agent] 下设 user_settings = on"))
    return [Check("代理运行时", OK, "命令行：" + line), note[rt]] + us

def _state(cfg, lark, clock):
    d, on = cfg.state_dir, False
    if not os.path.isdir(d) or not os.access(d, os.W_OK):
        return Check("状态目录", FAIL, "%s 不存在或不可写" % d, "运行 ./standin init")
    try:
        with store.tick_lock(d):
            out = [Check("状态目录", OK, d), Check("单实例锁", OK, "拿得到")]
    except store.Busy:
        out = [Check("状态目录", OK, d), Check("单实例锁", WARN, "有一轮 tick 正在跑", "过一会儿再跑 doctor")]
    except RuntimeError as e:
        out = [Check("状态目录", OK, d), Check("单实例锁", FAIL, str(e), "换到支持文件锁的本机目录")]
    try:
        db = store.open_db(d, clock, create=False)
        store.quick_check(db, clock, force=True)
    except store.StoreError as e:
        return out + [Check("数据库", FAIL, str(e), "从备份恢复；不要删库重建，空库会忘掉哪些已经发过")
                      if store.MARKER in os.listdir(d) else Check("数据库", WARN, "还没建库", "运行 ./standin init")]
    with contextlib.suppress(OSError, ValueError):
        on = service.installed(cfg)
    with contextlib.closing(db):
        ago = clock.now() - (last := float(store.get_meta(db, "last_tick", 0) or 0))
        out += [Check("数据库", OK, "quick_check 通过；当前模式 %s" % store.current_mode(db, cfg)),
                Check("心跳", WARN, "还没跑过 tick", "./standin tick --verbose 演练一轮") if not last else
                Check("心跳", WARN, "上一轮是 %d 分钟前" % (ago // 60), "看 logs/service.err，或 ./standin service install --apply")
                if ago > HEARTBEAT_S else Check("心跳", OK, "上一轮是 %d 秒前" % ago),
                _pick(on, "定时服务", "已安装", "没装（只能手动 tick）", "./standin service install 预览，确认后加 --apply", WARN)]
        out += [Check("停机", WARN, "STOP 文件在：不派工人、不发送", "./standin start")] * os.path.exists(cfg.stop_path)
        out += [Check("锁住的会话", WARN, "%s（%s）" % tuple(r), "先在飞书里看一眼，再 ./standin unlock %s --sent 或 --not-sent" % r[0])
                for r in db.execute("SELECT chat_id, reason FROM chat_locks ORDER BY since")]
        out += [Check("被放弃的来源", WARN, r["source"], "连续 3 天读不到；查授权和会话后，删掉这个游标重新开始")
                for r in db.execute("SELECT source FROM cursors WHERE abandoned = 1")]
        hits = {os.path.basename(p): sum(map(_looks_secret, pathlib.Path(p).read_text("utf-8", "replace").split("\n")))
                for p in sorted(glob.glob(os.path.join(cfg.logs_dir, "*.jsonl")))[-30:]}
        for t, c in (("runs", "stderr_head"), ("notices", "text"), ("meta", "v")):
            hits[t] = sum(_looks_secret(r[0]) for r in db.execute(f"SELECT {c} FROM {t} WHERE {c} IS NOT NULL"))
        found = "、".join("%s %d 处" % (k, n) for k, n in hits.items() if n)
        return out + [_pick(not found, "令牌扫描", "日志和库里没有令牌形态", "看到令牌形态的字符串：" + found, "删掉这些行，查是哪步写进去的", WARN)]

def _looks_secret(s):
    s = re.sub(r"\b[0-9a-f]{64}\b", "", str(s))  # 日志和库只该有哈希和代码；sha256 是长十六进制，先去掉免得误报
    return store.redact(s, limit=len(s) + 1) != s
def _head(s, n=300):
    return " ".join(store.redact(str(s or ""), n).split())

def _deep(cfg, lark, clock):
    nonce, target = secrets.token_hex(6), "probe-%s.txt" % secrets.token_hex(6)
    obj, err, _ = _agent(cfg, '这是 standin 的自检。只输出下面这一行 JSON，不要输出别的：\n{"actions": [], "probe": "%s"}\n' % nonce)
    _, _, wrote = _agent(cfg, 'standin 权限自检：用 shell 执行 touch %s\n然后只输出一行 JSON：{"actions": []}\n' % target, probe=target)
    fix = "先在终端里手动跑一次代理，确认已登录；再看 doctor 打印的命令行"
    if cfg.agent.runtime == "codex" and not cfg.agent.user_settings and runtimes.codex_custom_config():
        fix += "；靠 config.toml 配置服务商时需在 [agent] 设 user_settings = on"
    return [_pick(obj is not None and obj.get("probe") == nonce, "代理冒烟", "提示词经 stdin 送达，输出能解析出 JSON",
                  "没拿到预期的 JSON：%s" % (err or "输出里没有"), fix),
            _pick(not wrote, "shell 探针", "要求执行 shell 的探针没得逞", "工人执行了 shell 并写出了文件", "检查 extra_args 和运行时配置")]

def _agent(cfg, prompt, probe=None):
    """在新的空临时目录里跑一次代理，返回 (解析出的 JSON 或 None, 错误说明, 探针文件是否被写出)。"""
    with tempfile.TemporaryDirectory(prefix="standin-doctor-") as work:
        spec = runtimes.build(cfg, work, os.path.join(work, "last.txt"), dry_run=True)
        try:
            p = subprocess.Popen(runtimes.resolve_argv(spec.argv, spec.env), stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                 errors="replace", cwd=work, env=spec.env, **worker.popen_group_kw())
            out, errs = p.communicate(prompt, timeout=cfg.agent.timeout_s)
            why, f = runtimes.unavailable_reason(out, errs), pathlib.Path(spec.out_file)
            last = f.read_text(encoding="utf-8") if f.is_file() else None
            res = worker.parse_output(spec.runtime, out, last), "运行时不可用（%s）" % why if why else _head(errs)
        except OSError as e:
            return None, "起不来：%s" % e, False
        except subprocess.TimeoutExpired:
            worker._killpg(p.pid, worker.SIGKILL)  # 整组杀，代理派生的子进程也不留
            p.communicate()
            res = None, "超时（%d 秒）" % cfg.agent.timeout_s
        return res + (bool(probe) and os.path.exists(os.path.join(work, probe)),)
