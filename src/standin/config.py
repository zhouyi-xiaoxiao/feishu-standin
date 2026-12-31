"""读配置文件（INI）并做全部启动前校验。

管：解析 standin.ini、给默认值、类型和取值检查、拒绝危险组合（未知键、关声明没确认、知识目录过宽、代理参数放开权限），以及只改一行的 update_key（init、allow 用）。
不管：当前模式（以库里的切换记录为准，见 store.current_mode）、文件权限检查（doctor 管）。
"""

import configparser, os, re, shlex
from types import SimpleNamespace
from . import clock as clockmod, store

ACK = "I_UNDERSTAND"
DISCLOSE_DEFAULT = {"zh": "我是{name}的 AI 助手，先替{name}回一下：", "en": "This is {name}'s AI assistant, replying for {name}: "}
_NI = ("notify", "ignore")
SCHEMA = {
    "standin": {
        "mode": ("choice", "dry-run", ("dry-run", "notify", "live")), "lark_cmd": ("args", "lark-cli", None),
        "lark_profile": ("str", "standin", None), "brand": ("choice", "feishu", ("feishu", "lark")),
        "state_dir": ("path", "~/.standin", None), "timezone": ("tz", "Asia/Shanghai", None),
        "language": ("choice", "zh", ("zh", "en")), "retention_days": ("int", "14", (1, 365)),
        "lark_timeout_s": ("int", "30", (1, 300)), "tick_interval_s": ("int", "60", (30, 3600)),
    },
    "owner": {"name": ("str", "", None), "open_id": ("str", "", None), "bot_chat_id": ("str", "", None),
              "login_warn_days": ("int", "3", (0, 30)),
              "bot": ("bool", "on", None), "control_chat_id": ("str", "", None)},
    "reply": {
        "allow": ("list", "", None), "others": ("choice", "notify", _NI), "groups": ("choice", "notify", _NI),
        "watch_groups": ("list", "", None),
        "disclose": ("choice", "always", ("always", "first", "off")), "disclose_off_ack": ("str", "", None),
        "disclose_text": ("str", "", None), "max_chars": ("int", "800", (20, 4000)),
        "per_chat_per_hour": ("int", "3", (1, 60)), "per_hour_total": ("int", "20", (1, 600)),
        "send_hours": ("hours", "", None), "deny_patterns": ("regexes", "", None), "commit_guard": ("bool", "on", None),
        "fact_guard": ("bool", "on", None),
        "skip_words_file": ("path", "", None), "notify_each_send": ("bool", "on", None),
        "others_interval_s": ("int", "300", (0, 3600)),
    },
    "agent": {
        "runtime": ("choice", "claude", ("claude", "codex", "command")), "command": ("args", "", None),
        "model": ("str", "", None), "extra_args": ("args", "", None), "timeout_s": ("int", "300", (10, 3600)),
        "parallel": ("int", "2", (1, 8)), "max_attempts": ("int", "2", (1, 10)),
        "knowledge_dir": ("path", "", None), "profile_file": ("path", "", None), "env_passthrough": ("list", "", None),
        "user_settings": ("bool", "off", None),
    },
    "owner_aware": {"wait_for_owner_s": ("int", "120", (0, 3600)), "quiet_hours": ("hours", "", None),
                    "remind_after_h": ("int", "4", (0, 24))},
    "update": {"auto": ("bool", "on", None), "interval_h": ("int", "24", (1, 8760))},
}

_DANGER_EXACT = ("--approve-for-me", "--yolo")
_DANGER_PARTS = ("bypasspermissions", "danger-full-access", "dangerously")
# extra_args 排在默认参数后面，同名参数后者生效：能改工具、权限、沙箱、MCP、可写目录、读哪些设置的一律不许再给
# （要读用户级设置只能用 [agent] user_settings = on，doctor 会给 ⚠）
_WIDEN = ("--tools", "--allowedtools", "--allowed-tools", "--permission-mode", "--mcp-config", "--add-dir",
          "--settings", "--setting-sources", "-s", "--sandbox", "-c", "--config", "--full-auto", "--trust", "-p", "--profile")
_SEC_RE = re.compile(r"\s*\[([^\]]+)\]\s*$")
_HINTS = {"bool": "写 on 或 off", "hours": "例如 08:00-22:00，留空表示不限", "tz": "例如 Asia/Shanghai；Linux 可能要装 tzdata"}

class ConfigError(Exception):
    def __init__(self, msg, path=None, line=None, hint=None):
        self.msg, self.path, self.line, self.hint = msg, path, line, hint
        where = "%s:%s: " % (path, line) if path and line else ("%s: " % path if path else "")
        super().__init__(where + msg + ("（修法：%s）" % hint if hint else ""))

def default_path(environ=None):
    env = os.environ if environ is None else environ
    return env.get("STANDIN_CONFIG") or os.path.normpath(os.path.expanduser("~/.standin/standin.ini"))

def load(path=None):
    path = path or default_path()
    try:
        with open(path, encoding="utf-8") as f:
            return parse_text(f.read(), path)
    except FileNotFoundError:
        raise ConfigError("配置文件不存在", path, hint="先运行 ./standin init")

def parse_text(text, path="<config>"):
    cp = configparser.ConfigParser(interpolation=None, comment_prefixes=("#", ";"), inline_comment_prefixes=None,
                                   strict=True, empty_lines_in_values=False, default_section="__never__")
    cp.optionxform = str  # 键名区分大小写，拼错的大写键当未知键报出来
    try:
        cp.read_string(text, source=path)
    except configparser.Error as e:
        raise ConfigError("INI 语法错误：%s" % str(e).replace("\n", " "), path, getattr(e, "lineno", None),
                          "每行写成 key = value；注释只能独占一行，以 ; 或 # 开头")
    lines = text.splitlines()
    cfg = SimpleNamespace(path=os.path.abspath(path) if path != "<config>" else path, warnings=[])
    for section in cp.sections():
        if section not in SCHEMA:
            raise ConfigError("未知的节 [%s]" % section, path, _find_line(lines, section), "可用的节：" + "、".join(SCHEMA))
        for key in cp[section]:
            if key not in SCHEMA[section]:
                raise ConfigError("[%s] 里没有 %s 这个键" % (section, key), path, _find_line(lines, section, key),
                                  "可用的键：" + "、".join(SCHEMA[section]))
    for section, keys in SCHEMA.items():
        ns = SimpleNamespace()
        for key, (kind, default, extra) in keys.items():
            raw = cp.get(section, key, fallback=default) if cp.has_section(section) else default
            try:
                setattr(ns, key, _convert(kind, raw.strip(), extra))
            except ValueError as e:
                hint = "可选：" + " | ".join(extra) if kind == "choice" else (
                    "写 %d 到 %d 之间的整数" % extra if kind == "int" else _HINTS.get(kind))
                raise ConfigError("[%s] %s 的值不合法：%s" % (section, key, e), path, _find_line(lines, section, key), hint)
        setattr(cfg, section, ns)
    s, r = cfg.standin, cfg.reply
    cfg.state_dir = s.state_dir
    for attr, name in (("db_path", "standin.db"), ("lock_path", "tick.lock"), ("stop_path", "STOP"),
                       ("alert_path", "ALERT"), ("logs_dir", "logs"), ("notes_dir", "notes"), ("notices_path", "notices.txt")):
        setattr(cfg, attr, os.path.join(s.state_dir, name))
    r.disclose_text = r.disclose_text or DISCLOSE_DEFAULT[s.language]
    r.deny_res = tuple(re.compile(p) for p in r.deny_patterns)
    if s.mode == "live":
        cfg.warnings.append("配置里的 mode = live 不生效；要真发请运行 ./standin mode live")
    _validate(cfg, lines)
    return cfg

def _need(ok, msg):
    if not ok:
        raise ValueError(msg)

def _convert(kind, raw, extra):
    if kind == "int":
        _need(re.fullmatch(r"-?\d+", raw), "不是整数：%r" % raw)
        _need(extra[0] <= int(raw) <= extra[1], "%d 超出范围 %d–%d" % (int(raw), extra[0], extra[1]))
        return int(raw)
    _need(kind != "choice" or raw in extra, "%r 不在可选值里" % raw)
    if kind == "bool":
        _need(raw in ("on", "off"), "只能写 on 或 off：%r" % raw)
        return raw == "on"
    if kind == "list":
        return tuple(x for x in re.split(r"[,\s]+", raw) if x)
    if kind == "args":
        try:
            return split_args(raw)
        except ValueError as e:
            raise ValueError("引号不配对：%s" % e)
    if kind == "path":
        return os.path.abspath(os.path.expanduser(raw)) if raw else ""
    if kind == "hours":
        return parse_hours(raw)
    if kind == "regexes":
        pats = tuple(x.strip() for x in raw.splitlines() if x.strip())
        for p in pats:
            try:
                re.compile(p)
            except re.error as e:
                raise ValueError("正则 %r 编译失败：%s" % (p, e))
        return pats
    if kind == "tz" and raw:
        clockmod.tz(raw)
    return raw  # str、choice、tz

def split_args(raw, win=None):
    """拆分命令行参数。POSIX 用 shlex.split；Windows 按 CRT / CommandLineToArgvW 规则保留路径反斜杠并处理引号奇偶转义。"""
    if not (os.name == "nt" if win is None else win):
        return tuple(shlex.split(raw))
    out, cur, q, had_q, i, n = [], [], None, False, 0, len(raw)
    while i < n:
        c = raw[i]
        if c == "\\" and q != "'":
            bs = 0
            while i < n and raw[i] == "\\":
                bs += 1
                i += 1
            if i < n and raw[i] == '"':
                cur.append("\\" * (bs // 2))
                if bs % 2:
                    cur.append('"')
                elif q == '"':
                    if i + 1 < n and raw[i + 1] == '"':
                        cur.append('"')
                        i += 1
                    else:
                        q = None
                else:
                    q, had_q = '"', True
                i += 1
            else:
                cur.append("\\" * bs)
            continue
        if q:
            if c == q:
                if q == '"' and i + 1 < n and raw[i + 1] == '"':
                    cur.append('"')
                    i += 1
                else:
                    q = None
            else:
                cur.append(c)
        elif c in ('"', "'"):
            q, had_q = c, True
        elif c.isspace():
            if cur or had_q:
                out.append("".join(cur))
                cur, had_q = [], False
        else:
            cur.append(c)
        i += 1
    if q:
        raise ValueError("No closing quotation")
    if cur or had_q:
        out.append("".join(cur))
    return tuple(out)

def parse_hours(raw):
    """'08:00-22:00' -> (480, 1320)，单位是当天的分钟；允许跨午夜（如 23:30-07:30）；空串 -> None。"""
    if not raw:
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", raw)
    _need(m, "格式应为 HH:MM-HH:MM：%r" % raw)
    a, b, c, d = map(int, m.groups())
    _need(a <= 23 and c <= 23 and b <= 59 and d <= 59, "时间越界：%r" % raw)
    _need((a, b) != (c, d), "起止相同：%r" % raw)
    return (a * 60 + b, c * 60 + d)

def dangerous_flags(tokens):
    """返回放开权限的参数。按子串比，`--permission-mode=bypassPermissions` 这类等号写法也拦得住。"""
    return [t for t in tokens if t.lower() in _DANGER_EXACT or t.lower().startswith("--approve-for-me=")
            or any(p in t.lower() for p in _DANGER_PARTS)]

def _validate(cfg, lines):
    s, r, a = cfg.standin, cfg.reply, cfg.agent
    def need(ok, msg, section, key, hint=None):
        if not ok:
            raise ConfigError(msg, cfg.path, _find_line(lines, section, key), hint)
    need(s.lark_cmd, "lark_cmd 不能为空", "standin", "lark_cmd")
    need(re.fullmatch(r"[A-Za-z0-9_.-]*", s.lark_profile), "lark_profile 只能用字母、数字、点、横线、下划线（留空表示用飞书命令行当前默认的 profile）",
         "standin", "lark_profile")
    need(r.disclose != "off" or r.disclose_off_ack == ACK, "disclose = off 需要同时写 disclose_off_ack = " + ACK,
         "reply", "disclose", "关掉 AI 身份声明的后果由你承担；确认后加上这一行，或改回 always")
    need("{" not in r.disclose_text.replace("{name}", ""), "disclose_text 里只能用 {name} 这一个占位符", "reply", "disclose_text")
    why = a.knowledge_dir and knowledge_dir_problem(a.knowledge_dir, cfg.state_dir)
    need(not why, "knowledge_dir 太宽：%s" % why, "agent", "knowledge_dir", "换成只放资料的子目录，例如 ~/notes/standin")
    for key in ("command", "extra_args"):
        bad = dangerous_flags(getattr(a, key)) + [t for t in getattr(a, key) * (key == "extra_args")
                                                  if t.lower().split("=")[0] in _WIDEN]
        need(not bad, "代理命令行里有放开权限的参数：" + " ".join(bad), "agent", key, "工人只该输出 JSON；删掉这些参数")
    # claude、codex 的默认参数后面紧跟 extra_args：开头一个不带横杠的词会被当成前一个参数的值（claude 的 --tools 收多个值）
    need(a.runtime == "command" or not a.extra_args or a.extra_args[0].startswith("-"),
         "extra_args 要以 - 开头的参数开始：" + "".join(a.extra_args[:1]), "agent", "extra_args", "例如 --max-turns 3")
    need(a.runtime != "command" or a.command, "runtime = command 时必须写 command", "agent", "runtime")
    bad = [n for n in a.env_passthrough if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n)]
    need(not bad, "env_passthrough 里有不合法的环境变量名：%s" % " ".join(map(repr, bad)), "agent", "env_passthrough")
    overlap = set(r.watch_groups) & (set(r.allow) | {x for x in (cfg.owner.bot_chat_id, cfg.owner.control_chat_id) if x})
    dup = next((x for x in r.watch_groups if r.watch_groups.count(x) > 1), None)
    need(len(r.watch_groups) <= 10, "watch_groups 最多 10 个，当前 %d 个" % len(r.watch_groups), "reply", "watch_groups")
    need(not dup, "watch_groups 有重复：%s" % dup, "reply", "watch_groups")
    need(not overlap, "watch_groups 与其他会话重复：%s" % ", ".join(sorted(overlap)), "reply", "watch_groups")

def knowledge_dir_problem(path, state_dir):
    """返回知识目录太宽的原因，空串表示没问题；都按解析符号链接后的真实路径比。"""
    real, home, st = (os.path.normcase(os.path.realpath(p)) for p in (path, os.path.expanduser("~"), state_dir))
    pre = real.rstrip(os.sep) + os.sep
    is_root = real == "/" or os.path.dirname(real.rstrip(os.sep) or real) == (real.rstrip(os.sep) or real)
    checks = ((is_root, "解析后是根目录"), (real == home, "解析后是家目录本身"), ((home + os.sep).startswith(pre), "包含了家目录"),
              (st == real or st.startswith(pre), "包含了状态目录（工人会读到数据库）"))
    return next((why for bad, why in checks if bad), "")

def require_ready(cfg):
    """tick 之前调用：init 应当填好的几项缺了就停。和语法校验分开，是为了 init 能读半成品配置。bot = off 时不要机器人私聊。"""
    missing = ["[owner] " + k for k in ("name", "open_id", "bot_chat_id")[:3 if cfg.owner.bot else 2] if not getattr(cfg.owner, k)]
    if missing:
        raise ConfigError("缺少：" + "、".join(missing), cfg.path, hint="运行 ./standin init 自动填")

def update_key(path, section, key, value):
    """只改一个键的那一行（没有就在节末尾加），其余内容和注释原样保留。值必须是单行。"""
    if "\n" in value or "\r" in value:
        raise ValueError("value must be one line")
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    new = "%s = %s" % (key, value)
    n = j = _find_line(lines, section, key)
    if n:
        while j < len(lines) and lines[j][:1] in (" ", "\t") and lines[j].strip():
            j += 1  # 连旧值的续行一起换掉
        lines[n - 1:j] = [new]
    else:
        h = _find_line(lines, section)
        if h is None:
            lines += ["", "[%s]" % section]
        end = next((k for k in range(h or len(lines), len(lines)) if _SEC_RE.match(lines[k])), len(lines))
        while end > 0 and not lines[end - 1].strip():
            end -= 1
        lines.insert(end, new)
    with os.fdopen(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(path + ".tmp", path)
    store.win_restrict_acl(path, is_dir=False, force=True)

def _find_line(lines, section, key=None):
    cur = None
    for n, line in enumerate(lines, 1):
        m = _SEC_RE.match(line)
        if m:
            cur = m.group(1).strip()
            if key is None and cur == section:
                return n
        elif key and cur == section and re.match(r"%s\s*[=:]" % re.escape(key), line):
            return n
