"""飞书命令行（@larksuite/cli）的唯一调用口。

管：组参数（配了 profile 就带 --profile，能带 --as 的都带）、正文走 stdin、超时、信封解析、结果归五类、字段宽松解析、分页读；不管要不要发、怎么记账（outbox 管），也不重试。
归类原则：只有请求根本没发出才是 local_error，只有服务端带错误码的 ok:false 才是 business_error 或 auth；其余一律 unknown（消息可能已发出）。
「看状态」的命令（whoami、auth status、auth check、doctor）的输出不一定带 ok 字段：rc 为 0 且是 JSON 对象就算成功；读消息、发消息只认 ok == true。
写命令的返回带 dry_run: true 说明只是演练（例如命令行外面套了只读壳）：没要演练时一律当「没发出」，绝不记成已发。
"""

import contextlib, datetime, json, os, re, subprocess
from . import runtimes

OK, BUSINESS, LOCAL, AUTH, UNKNOWN = "ok", "business_error", "local_error", "auth", "unknown"
# 令牌缺失、无效、过期、权限没授：都表示「这个身份现在用不了」，按飞书不可用处理。
AUTH_CODES = {99991661, 99991663, 99991668, 99991672, 99991677, 99991679}
AUTH_TYPES = {"auth", "authentication", "authorization", "token"}
LOCAL_TYPES = {"validation", "config", "usage", "argument", "flag"}
# 命令行自己的参数报错（请求没发出）。只认这些固定说法，认不出来的一律 unknown。
_USAGE_RE = re.compile(r"unknown (flag|shorthand flag|command)|required flag|invalid argument|"
                       r"flag needs an argument|accepts \d+ arg|mutually exclusive", re.I)
MAX_IDEM = 50
# 用户权限按用法要：读私聊总要；群里 @我 要转告才要搜索；会真发（live、批准的草稿、往口令群发通知）才要发送的两项
READ_SCOPES, SEARCH_SCOPE, SEND_SCOPES = ("im:message:readonly", "im:chat:read"), "search:message", ("im:message", "im:message.send_as_user")

def scopes_for(cfg, sending):
    return READ_SCOPES + (SEARCH_SCOPE,) * (cfg.reply.groups == "notify") + SEND_SCOPES * bool(sending)

def missing_scopes(r):
    """auth check 的结果里缺哪些权限（列表）；读不出返回 None。"""
    m = next((m for m in (r.envelope.get("missing"), r.data.get("missing")) if isinstance(m, list)), None)
    return m if m is not None else [] if r.ok else None

class LarkTimeout(Exception):
    pass

def _dict(v):
    return v if isinstance(v, dict) else {}

class LarkResult:
    def __init__(self, kind, envelope=None, rc=None, reason="", stderr=""):
        self.kind, self.envelope, self.rc, self.reason = kind, envelope or {}, rc, reason
        self.stderr_head = (stderr or "")[:4096]
    ok = property(lambda self: self.kind == OK)
    data = property(lambda self: _dict(self.envelope.get("data")))
    error = property(lambda self: _dict(self.envelope.get("error")))

def subprocess_runner(argv, stdin, env, timeout):
    """默认的执行方式。返回 (rc, stdout, stderr)；超时抛 LarkTimeout；起不来抛 OSError。"""
    try:
        p = subprocess.run(runtimes.resolve_argv(argv, env), input=stdin or "", capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise LarkTimeout()
    return p.returncode, p.stdout or "", p.stderr or ""

default_runner = subprocess_runner  # 测试把它换成进程内的假命令行；生产代码不改它。

def _opt(flag, v, conv=str):
    return [flag, conv(v)] if v is not None else []

class Lark:
    def __init__(self, cmd, profile, timeout_s=30, runner=None):
        self.cmd, self.profile, self.timeout_s, self._runner = list(cmd), profile, timeout_s, runner

    @classmethod
    def from_config(cls, cfg, runner=None):
        return cls(cfg.standin.lark_cmd, cfg.standin.lark_profile, cfg.standin.lark_timeout_s, runner)

    def call(self, args, as_=None, stdin=None, timeout=None, status=False):
        """args 是 lark-cli 之后、身份参数之前的部分，例如 ["im", "+messages-mget", ...]。status：看状态的命令。"""
        if as_ and as_ not in ("user", "bot"):
            raise ValueError(as_)
        argv = self.cmd + ["--profile", self.profile] * bool(self.profile) + list(args) + (["--as", as_] if as_ else [])
        env = dict(os.environ, TZ="UTC")  # 命令行按进程时区打印 create_time；固定成 UTC 才能无歧义地解析
        try:
            rc, out, err = (self._runner or default_runner)(argv, stdin, env, timeout or self.timeout_s)
        except LarkTimeout:
            return LarkResult(UNKNOWN, reason="timeout")
        except OSError as e:
            return LarkResult(LOCAL, reason="spawn:%s" % type(e).__name__)
        return classify(rc, out, err, status)

    def prefix(self):  # 给人看的命令前缀；profile 留空时用飞书命令行当前默认的那个
        return " ".join(self.cmd + ["--profile", self.profile] * bool(self.profile))
    def login(self, scopes):
        return '%s auth login --scope "%s"' % (self.prefix(), " ".join(scopes))

    def list_p2p_chats(self, page_size=50, page_token=None, types="p2p"):
        a = ["im", "+chat-list", "--types", types, "--sort", "active_time", "--page-size", str(page_size)]
        return self.call(a + _opt("--page-token", page_token or None), as_="user")
    def list_messages(self, chat_id, start_ts=None, end_ts=None, order="asc", page_size=50, page_token=None,
                      as_="user"):
        a = ["im", "+chat-messages-list", "--chat-id", chat_id, "--order", order, "--page-size", str(page_size),
             "--no-reactions"] + _opt("--start", start_ts, iso) + _opt("--end", end_ts, iso)
        return self.call(a + _opt("--page-token", page_token or None), as_=as_)
    def search_at_me(self, start_ts, end_ts=None, page_size=50, page_token=None):
        a = ["im", "+messages-search", "--is-at-me", "--start", iso(start_ts), "--page-size", str(page_size),
             "--no-reactions"] + _opt("--end", end_ts, iso)
        return self.call(a + _opt("--page-token", page_token or None), as_="user")
    def read_chat(self, chat_id, start_ts, end_ts=None, max_pages=10, as_="user"):
        """按时间正序读一段，返回 (消息, complete, 失败的 LarkResult 或 None)。扫描、发送前核对、对账共用这个口径。"""
        return paginate(lambda tok: self.list_messages(chat_id, start_ts, end_ts, "asc", 50, tok, as_),
                        "messages", max_pages)
    def mget(self, message_ids, as_="user"):
        return self.call(["im", "+messages-mget", "--message-ids", ",".join(message_ids), "--no-reactions"], as_=as_)
    # 写：正文一律走 stdin，避免进程列表和 shell 转义
    def reply(self, message_id, text, idem_key, dry_run=False):
        return self._write(["im", "+messages-reply", "--message-id", message_id], text, idem_key, "user", dry_run)
    def send_to_user(self, open_id, text, idem_key, as_="bot", dry_run=False):
        return self._write(["im", "+messages-send", "--user-id", open_id], text, idem_key, as_, dry_run)
    def send_to_chat(self, chat_id, text, idem_key, dry_run=False):  # 只有 owner.post_control 调它：目标只能是口令群
        return self._write(["im", "+messages-send", "--chat-id", chat_id], text, idem_key, "user", dry_run)
    def chat_info(self, chat_id):  # 群信息（人数、机器人数、群主、外部群等），口令群核对用
        return self.call(["im", "chats", "get", "--params", json.dumps({"chat_id": chat_id})], as_="user")

    def _write(self, head, text, idem_key, as_, dry_run):
        if not idem_key or len(idem_key) > MAX_IDEM:
            return LarkResult(LOCAL, reason="idem_key_len")
        a = head + ["--text", "-", "--idempotency-key", idem_key] + (["--dry-run"] if dry_run else [])
        r = self.call(a, as_=as_, stdin=text)
        if r.envelope.get("dry_run") is True and not dry_run:  # 演练的回执里 data.message_id 是被回复的那条，不是新消息
            return LarkResult(LOCAL, r.envelope, r.rc, "dry_run_echo", r.stderr_head)
        return r
    def whoami(self, as_="user"):
        return self.call(["whoami"], as_=as_, status=True)
    def auth_status(self, verify=True):
        return self.call(["auth", "status", "--json"] + (["--verify"] if verify else []), status=True)
    def auth_check(self, scopes):
        return self.call(["auth", "check", "--json", "--scope", " ".join(scopes)], status=True)
    def doctor(self, offline=False):
        return self.call(["doctor"] + (["--offline"] if offline else []), status=True)

    def version(self):
        """返回 (主, 次, 修订) 或 None；None 时 version_error 是 timeout（超时）、missing（起不来）或 bad（读不出版本）。
        --version 是根命令参数，不带 --profile 和 --as。"""
        self.version_error = None
        try:
            rc, out, err = (self._runner or default_runner)(self.cmd + ["--version"], None, dict(os.environ),
                                                            self.timeout_s)
        except LarkTimeout:
            self.version_error = "timeout"
            return None
        except OSError:
            self.version_error = "missing"
            return None
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", out + err)
        self.version_error = None if rc == 0 and m else "missing" if rc == 127 else "bad"
        return tuple(int(x) for x in m.groups()) if rc == 0 and m else None

def classify(rc, out, err, status=False):
    env = find_envelope(out, status) or find_envelope(err, status)
    if env is not None and env.get("ok") is True:
        return LarkResult(OK, env, rc) if rc == 0 else LarkResult(UNKNOWN, env, rc, "ok_but_rc_%s" % rc, err)
    if env is not None and env.get("ok") is False:
        etype, code = str(_dict(env.get("error")).get("type") or "").lower(), _dict(env.get("error")).get("code")
        kind = (AUTH if etype in AUTH_TYPES or _int(code) in AUTH_CODES
                else LOCAL if etype in LOCAL_TYPES and code is None else UNKNOWN if code is None else BUSINESS)
        return LarkResult(kind, env, rc, "%s:%s" % (etype or "error", code), err)
    if status and env is not None and rc == 0:  # 看状态的命令：没有 ok 字段的 JSON 对象
        return LarkResult(OK, env, rc)
    if rc not in (0, None) and _USAGE_RE.search(err or out or ""):
        return LarkResult(LOCAL, None, rc, "usage", err)
    return LarkResult(UNKNOWN, None, rc, "unparsed", err)

def find_envelope(text, any_obj=False):
    """从输出里找第一个带 ok 或 error 字段的 JSON 对象；前面混了日志行也能找到。any_obj（看状态的命令）时任何对象都行，
    但只认最外层（第一个或行首的「{」）：输出截断时不能捡里面完整的一节（例如 identities.bot）当成整份输出。"""
    text, dec = text or "", json.JSONDecoder()
    starts = [m.start() for m in re.finditer(r"\{", text)]
    if any_obj:
        starts = sorted(set(starts[:1] + [m.start() for m in re.finditer(r"(?m)^\{", text)]))
    for i in starts[:50]:
        with contextlib.suppress(ValueError):
            d = dec.raw_decode(text[i:])[0]
            if isinstance(d, dict) and (any_obj or "ok" in d or "error" in d):
                return d

def _int(v):
    with contextlib.suppress(TypeError, ValueError):
        return int(v)
def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).replace(microsecond=0).isoformat()

def parse_time(v):
    """create_time 可能是「YYYY-MM-DD HH:MM」（按进程时区，我们固定 UTC）、ISO 串或毫秒/秒时间戳。读不出返回 None。"""
    if isinstance(v, (int, float)) or (isinstance(v, str) and re.fullmatch(r"\d{10,13}", v)):
        return x / 1000.0 if (x := float(v)) > 1e11 else x
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip().replace("Z", "+00:00")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", None):
        with contextlib.suppress(ValueError):
            d = datetime.datetime.strptime(s, fmt) if fmt else datetime.datetime.fromisoformat(s)
            return (d.replace(tzinfo=datetime.timezone.utc) if d.tzinfo is None else d).timestamp()

def message_text(m):
    """content 可能是纯文本、{"text": ...} 对象或它的 JSON 串。"""
    c = str((c.get("text") or "") if isinstance(c := m.get("content"), dict) else (c or ""))
    if c.lstrip().startswith("{"):
        with contextlib.suppress(ValueError):
            j = json.loads(c)
            if isinstance(j, dict) and "text" in j:
                return str(j.get("text") or "")
    return c

def is_text(m):
    """文本和富文本（post）都有可读的正文；其余（图片、文件、卡片等）当附件。真实输出里 post 的 content 是纯文本串。"""
    return (m.get("msg_type") or "text") in ("text", "post")

def position(m):
    """消息在会话里的顺序号 message_position（按会话严格递增，比只到分钟的 create_time 精确）；没有或读不出返回 None。"""
    return _int(m.get("message_position")) if str(m.get("message_position") or "").strip().isdigit() else None

def user_identity(env):
    """whoami --as user 的 onBehalfOf.openId；读不到时宽松查找兜底。身份明确标成不可用时返回 None。"""
    if env.get("available") is False:
        return None
    return _dict(env.get("onBehalfOf")).get("openId") or find_key(env, ("openId", "open_id"))

def identity(env, who):
    """auth status --json 里 identities.<who>（user 或 bot）那一节；没有返回 {}。"""
    return _dict(_dict(env.get("identities")).get(who))

def sender_id(m):
    return str(_dict(m.get("sender")).get("id") or "")
def sender_type(m):
    return str(_dict(m.get("sender")).get("sender_type") or "")

def find_key(obj, names, depth=0):
    """在嵌套 JSON 里找第一个名字在 names 里的非空标量值（whoami、auth status 的输出字段没有文档，只能这样取）。"""
    if depth > 6:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in names and isinstance(v, (str, int, float, bool)) and v not in ("", None):
                return v
        obj = list(obj.values())
    found = (find_key(v, names, depth + 1) for v in (obj if isinstance(obj, list) else ()))
    return next((r for r in found if r is not None), None)

def paginate(fetch, key, max_pages=10):
    """fetch(page_token) -> LarkResult。返回 (条目, complete, 出错的 LarkResult 或 None)；页数到顶或断页都算没读全。"""
    items, token = [], None
    for _ in range(max_pages):
        r = fetch(token)
        if not r.ok:
            return items, False, r
        d = r.data
        items += [x for x in (d.get(key) or []) if isinstance(x, dict)]
        token = d.get("page_token")
        if not d.get("has_more") or not token:
            return items, not d.get("has_more"), None
    return items, False, None
