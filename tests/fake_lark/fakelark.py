"""假飞书命令行的全部逻辑。可执行脚本 lark-cli 和进程内快路径 inproc_runner 都调这里的 main，
所以两条路径的行为和 calls.jsonl 记录完全一样，差别只在「挂住」怎么表现：
脚本真的睡到被杀，快路径抛 Hang，由 inproc_runner 转成 LarkTimeout。

输出形态（键名、嵌套、驼峰或蛇形、值的类型和格式）按 lark-cli 1.0.100 的真实输出写，test_fake_shapes 逐键核对：
看状态的命令（whoami、auth status）没有 ok 字段；消息带 message_position（按会话递增的字符串）；
写命令的 --dry-run 回执带 dry_run: true，回复的演练回执里 data.message_id 是被回复的那条。

严格：不认识的子命令或参数非 0 退出；standin 自己的约定（每条带 --profile、能带 --as 的都带）
也在这里强制，实现和假命令行不会慢慢对不上。只实现 standin 用到的那部分，参数形态对应 lark-cli 1.0.100。

世界状态是 FAKE_LARK_WORLD 指向的 JSON，结构见 tests/world.py。每次调用在一把文件锁内读、改、写，
CLI 和 tick 并发调用也不会把世界写坏。
"""

import datetime
import json
import os
import sys
import threading
import time
try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

VERSION_DEFAULT = "1.0.100"

# 子命令 -> (支持的参数, 布尔参数, 是否接受 --as)
COMMANDS = {
    ("im", "+chat-list"): ({"--as", "--types", "--sort", "--page-size", "--page-token", "--dry-run"},
                           {"--dry-run"}, True),
    ("im", "+chat-messages-list"): ({"--as", "--chat-id", "--user-id", "--start", "--end", "--order",
                                     "--page-size", "--page-token", "--no-reactions", "--dry-run"},
                                    {"--no-reactions", "--dry-run"}, True),
    ("im", "+messages-search"): ({"--as", "--is-at-me", "--start", "--end", "--chat-type", "--page-size",
                                  "--page-token", "--no-reactions", "--dry-run"},
                                 {"--is-at-me", "--no-reactions", "--dry-run"}, True),
    ("im", "+messages-mget"): ({"--as", "--message-ids", "--no-reactions", "--dry-run"},
                               {"--no-reactions", "--dry-run"}, True),
    ("im", "+messages-reply"): ({"--as", "--message-id", "--text", "--idempotency-key", "--dry-run"},
                                {"--dry-run"}, True),
    ("im", "+messages-send"): ({"--as", "--chat-id", "--user-id", "--text", "--idempotency-key", "--dry-run"},
                               {"--dry-run"}, True),
    ("im", "chats", "get"): ({"--as", "--params", "--format", "--dry-run"}, {"--dry-run"}, True),
    ("auth", "status"): ({"--json", "--verify"}, {"--json", "--verify"}, False),
    ("auth", "check"): ({"--json", "--scope"}, {"--json"}, False),
    ("whoami",): ({"--as"}, set(), True),
    ("doctor",): ({"--offline"}, {"--offline"}, False),
}

SCOPE_FOR = {
    "+chat-list": "im:chat:read",
    "+chat-messages-list": "im:message:readonly",
    "+messages-search": "search:message",
    "+messages-mget": "im:message:readonly",
}
REACTIONS_SCOPE = "im:message.reactions:read"
SEND_SCOPE_USER = "im:message.send_as_user"
SEND_SCOPE_BOT = "im:message:send_as_bot"


class Hang(Exception):
    """进程内路径里代表「命令挂住直到被杀」。"""


class _Out(Exception):
    def __init__(self, rc, out="", err=""):
        self.rc, self.out, self.err = rc, out, err


# ---- 入口 ----

def main(argv, stdin_text, env):
    """返回 (rc, stdout, stderr)；需要挂住时抛 Hang（世界已经保存、调用已经记录）。"""
    world_path = env.get("FAKE_LARK_WORLD")
    if not world_path:
        return 2, "", "fake-lark: FAKE_LARK_WORLD not set\n"
    calls_path = env.get("FAKE_LARK_CALLS") or os.path.join(os.path.dirname(world_path), "calls.jsonl")
    hang = False
    with _locked(world_path):
        w = _load(world_path)
        before = json.dumps(w, sort_keys=True)
        rec = {"argv": list(argv), "t": w.get("now"), "round": w.get("round", 0)}
        try:
            try:
                _dispatch(w, argv, stdin_text, env, rec)
                raise AssertionError("dispatch must raise _Out or Hang")
            finally:
                _append(calls_path, rec)
        except Hang:
            hang, result = True, None
        except _Out as o:
            result = (o.rc, o.out, o.err)
        if json.dumps(w, sort_keys=True) != before:
            _save(world_path, w)
    if hang:
        raise Hang()
    return result


def inproc_runner(argv, stdin, env, timeout):
    """standin.lark.default_runner 的替身：只接管指向本假命令行的调用，其他照常起子进程。"""
    from standin import lark as _lark
    want = os.path.normcase(os.path.realpath(SCRIPT))
    idx = next((i for i, a in enumerate((argv or ())[:2]) if os.path.normcase(os.path.realpath(a)) == want), None)
    if idx is None:
        return _lark.subprocess_runner(argv, stdin, env, timeout)
    try:
        return main(argv[idx + 1:], stdin, env)
    except Hang:
        raise _lark.LarkTimeout()


SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lark-cli")


# ---- 解析 ----

def _dispatch(w, argv, stdin_text, env, rec):
    args = list(argv)
    if args in (["--version"], ["-v"]):
        raise _Out(0, "lark-cli version %s\n" % w.get("version", VERSION_DEFAULT))
    if "--profile" in args[1:]:  # 根命令参数只认放在命令词前面：真命令行对子命令后的写法没有保证
        _usage("unknown flag: --profile (must come before the command)")
    profile = _pop_value(args, "--profile")
    rec["profile"] = profile
    words = []
    while args and not args[0].startswith("-"):
        words.append(args.pop(0))
    key = tuple(words)
    rec["sub"] = " ".join(words)
    if key not in COMMANDS:
        _usage("unknown command %r for \"lark-cli\"" % " ".join(words))
    allowed, booleans, takes_as = COMMANDS[key]
    flags = _parse_flags(args, allowed, booleans)
    rec["flags"] = flags
    as_ = flags.get("--as")
    rec["as"] = as_
    if w.get("strict", True):
        if profile is None and w.get("profile", "standin") != "":  # 世界的 profile 是空串：用命令行当前默认的那个，不带 --profile
            _usage("standin contract: every call must pass --profile")
        if takes_as and as_ is None:
            _usage("standin contract: --as is required on %s" % rec["sub"])
    if as_ is not None and as_ not in ("user", "bot"):
        _usage("invalid argument %r for \"--as\" flag: must be user or bot" % as_)
    if profile is not None and profile != w.get("profile", "standin"):
        _err(w, as_, "config", None, "profile %r not found" % profile, rc=1)
    if "--text" in flags and flags["--text"] == "-":
        flags["--text"] = stdin_text or ""
        rec["stdin"] = stdin_text or ""
    handler = HANDLERS[key]
    handler(w, flags, as_ or "user", env)


def _pop_value(args, name):
    for i, a in enumerate(args):
        if a == name:
            if i + 1 >= len(args):
                _usage("flag needs an argument: %s" % name)
            v = args[i + 1]
            del args[i:i + 2]
            return v
        if a.startswith(name + "="):
            del args[i]
            return a.split("=", 1)[1]
    return None


def _parse_flags(args, allowed, booleans):
    flags, i = {}, 0
    while i < len(args):
        a = args[i]
        if not a.startswith("--"):
            _usage("unknown command or extra argument %r" % a)
        name, eq, val = a.partition("=")
        if name not in allowed:
            _usage("unknown flag: %s" % name)
        if name in booleans:
            if eq and val not in ("true", "false"):
                _usage("invalid argument %r for %s" % (val, name))
            flags[name] = (val != "false") if eq else True
            i += 1
            continue
        if not eq:
            if i + 1 >= len(args):
                _usage("flag needs an argument: %s" % name)
            val = args[i + 1]
            i += 1
        if name in flags:
            _usage("flag %s given twice" % name)
        flags[name] = val
        i += 1
    return flags


def _usage(msg):
    raise _Out(1, "", "Error: %s\nRun 'lark-cli --help' for usage.\n" % msg)


def _err(w, as_, etype, code, message, rc=1, hint=""):
    env = {"ok": False, "identity": as_ or "user",
           "error": {"type": etype, "subtype": "", "code": code, "message": message, "hint": hint}}
    if code is None:
        del env["error"]["code"]
    raise _Out(rc, "", json.dumps(env, ensure_ascii=False) + "\n")


def _ok(as_, data, extra=None, more=None, tok=""):
    env = {"ok": True, "identity": as_}
    env.update(extra or {})
    env["data"] = data
    if more is not None:  # 会话列表、读消息带分页摘要
        env["meta"] = {"pagination": {"complete": not more, "pages": 1, "items": len(data.get("chats", data.get("messages", []))),
                                      "next_token": tok}}
    raise _Out(0, json.dumps(env, ensure_ascii=False) + "\n")


# ---- 故障与身份 ----

def _take(w, name, sub=None):
    """故障是否在这次触发。值为 true 表示一直触发；整数表示还剩几次。"""
    faults = w.setdefault("faults", {})
    holder = faults.get(name) if sub is not None else faults
    k = sub if sub is not None else name
    if not isinstance(holder, dict) or k not in holder:
        return False
    v = holder[k]
    if v is True:
        return True
    if isinstance(v, int) and not isinstance(v, bool) and v > 0:
        holder[k] = v - 1
        if holder[k] == 0:
            del holder[k]
        return True
    return False


def _who(w, as_):
    return w["owner"]["open_id"] if as_ == "user" else "bot"


def _check_identity(w, as_, scope=None):
    if as_ == "user":
        if w.get("faults", {}).get("auth_expired") or not w.get("auth", {}).get("user_valid", True):
            _err(w, as_, "auth", 99991677, "user access token expired", hint="run lark-cli auth login")
        if scope and scope not in w.get("scopes", []):
            _err(w, as_, "permission", 99991679, "missing user scope: %s" % scope,
                 hint="lark-cli auth login --scope \"%s\"" % scope)
    elif scope and scope not in w.get("bot_scopes", []):
        _err(w, as_, "permission", 99991672, "missing app scope: %s" % scope)


def _reactions(w, flags, as_):
    if not flags.get("--no-reactions") and REACTIONS_SCOPE not in w.get("scopes", []):
        _err(w, as_, "permission", 99991679, "missing user scope: %s" % REACTIONS_SCOPE,
             hint="pass --no-reactions")


def _dry(w, as_, sub, flags):
    """演练回执：列出将要调用的接口，什么都不做。"""
    api = {"method": "GET", "url": "/open-apis/im/v1/" + sub.split("+")[-1],
           "params": {k.lstrip("-").replace("-", "_"): v for k, v in flags.items() if k not in ("--text", "--dry-run")}}
    data = {"api": [api], "context": {"app_id": w["bot"]["app_id"], "user_open_id": w["owner"]["open_id"]}}
    if "--text" in flags:
        body = {"content": json.dumps({"text": flags["--text"]}, ensure_ascii=False), "msg_type": "text",
                "uuid": flags.get("--idempotency-key") or ""}
        api.update(method="POST", url="/open-apis/im/v1/messages")
        if flags.get("--message-id"):  # 回复：接口路径里带被回复的那条
            api["url"] += "/%s/reply" % flags["--message-id"]
            del api["params"]
            data["message_id"] = flags["--message-id"]
        else:
            api["params"] = {"receive_id_type": "chat_id" if flags.get("--chat-id") else "open_id"}
            body["receive_id"] = flags.get("--chat-id") or flags.get("--user-id")
        api["body"] = body
    _ok(as_, data, {"dry_run": True})


# ---- 时间与输出形态 ----

def _tz(env):
    name = env.get("TZ") or "UTC"
    if name in ("UTC", "UTC0", "GMT"):
        return datetime.timezone.utc
    from zoneinfo import ZoneInfo
    return ZoneInfo(name)


def _fmt_minute(ts, env):
    # 本机代码里的既有调用按「YYYY-MM-DD HH:MM、进程时区」解析 create_time，这里照此输出
    return datetime.datetime.fromtimestamp(ts, _tz(env)).strftime("%Y-%m-%d %H:%M")


def _parse_iso(s, w, as_, flag):
    try:
        d = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        _usage("invalid argument %r for %s: not ISO 8601" % (s, flag))
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.timestamp()


def _visible(w, m):
    return m.get("visible_round", 0) <= w.get("round", 0)


def _position(w, m):
    """按会话递增的顺序号（字符串）：会话里按 (时间, 写入次序) 排第几条。"""
    return str(sum(1 for x in w["messages"] if x["chat_id"] == m["chat_id"] and (x["ts"], x["seq"]) <= (m["ts"], m["seq"])))


def _render(w, m, env, kind="list"):
    """kind：list（读消息）、mget（批量取，sender 没有 is_agent）、search（搜索，多 chat_name、chat_type；
    被编辑过的消息 updated 为 true，搜索结果里只有这种消息才带 update_time）。"""
    sid = m["sender"]
    if sid == "bot":
        sender = {"id": w["bot"]["app_id"], "id_type": "app_id", "name": w["bot"]["name"]}
    else:
        sender = {"id": sid, "id_type": "open_id", "name": _name(w, sid)}
    if kind == "list":
        sender["is_agent"] = False
    sender.update(sender_i18n_names={"zh_cn": sender["name"]}, sender_type="app" if sid == "bot" else "user",
                  tenant_key="fake_tenant")
    text = m.get("mget_text", m["text"]) if kind == "mget" else m["text"]
    c, t = w["chats"][m["chat_id"]], _fmt_minute(m["ts"], env)
    out = {"chat_id": m["chat_id"], "content": text, "create_time": t, "deleted": bool(m.get("deleted")),
           "message_app_link": "https://applink.feishu.cn/client/chat/open?openChatId=%s" % m["chat_id"],
           "message_id": m["message_id"], "message_position": _position(w, m),
           "msg_type": m.get("msg_type", "text"), "sender": sender, "updated": "edited_ts" in m}
    if kind == "search":
        out.update(chat_name=c.get("name", ""), chat_type=c["type"])
        if "edited_ts" in m:
            out["update_time"] = _fmt_minute(m["edited_ts"], env)
    if w.get("faults", {}).get("no_message_position") or m.get("no_position"):  # 老版本命令行或别的接口：没有顺序号
        del out["message_position"]
    return dict(sorted(out.items()))


def _name(w, open_id):
    if open_id == w["owner"]["open_id"]:
        return w["owner"]["name"]
    return w.get("users", {}).get(open_id, {}).get("name", "")


def _page(items, flags, lo, hi, partial=False):
    size = int(flags.get("--page-size") or 20)
    if not lo <= size <= hi:
        _usage("invalid argument %r for --page-size: must be %d-%d" % (size, lo, hi))
    tok = flags.get("--page-token")
    start = 0
    if tok:
        if not tok.startswith("p") or not tok[1:].isdigit():
            raise _Out(1, "", json.dumps({"ok": False, "error": {"type": "api", "code": 230001,
                                                                 "message": "invalid page_token"}}) + "\n")
        start = int(tok[1:])
    page = items[start:start + size]
    more = start + size < len(items) or partial
    return page, more, ("p%d" % (start + size) if more else "")


def _chat_item(w, cid, c, me):
    it = {"chat_app_link": "https://applink.feishu.cn/client/chat/open?openChatId=%s" % cid, "chat_id": cid,
          "chat_mode": c["type"], "chat_status": "normal", "external": False, "name": c.get("name", ""),
          "owner_id": me, "owner_id_type": "open_id"}
    if c["type"] == "p2p":
        peer = [x for x in c["members"] if x != me]
        bot = c.get("bot_peer") or (w["bot"]["open_id"] if peer == ["bot"] else None)  # bot_peer：审批、日历这类别的机器人
        it.update(p2p_target_id=bot or (peer[0] if peer else ""), p2p_target_type="bot" if bot else "user")
    it["tenant_key"] = "fake_tenant"
    return it


# ---- 子命令 ----

def h_chat_list(w, flags, as_, env):
    types = [t for t in (flags.get("--types") or "group").split(",") if t]
    if any(t not in ("group", "p2p") for t in types):
        _usage("invalid argument for --types")
    if "p2p" in types and as_ != "user":
        _err(w, as_, "validation", None, "p2p chats require user identity")
    sort = flags.get("--sort") or "create_time"
    if sort not in ("create_time", "active_time"):
        _usage("invalid argument %r for --sort" % sort)
    if flags.get("--dry-run"):
        _dry(w, as_, "im +chat-list", flags)
    _check_identity(w, as_, SCOPE_FOR["+chat-list"] if as_ == "user" else None)
    if _take(w, "chat_list_error"):
        _err(w, as_, "network", None, "connection reset by peer")
    me = _who(w, as_)
    rows = []
    for cid, c in w["chats"].items():
        if me in c["members"] and c["type"] in types:
            last = max([m["ts"] for m in w["messages"] if m["chat_id"] == cid and _visible(w, m)] or [c.get("created", 0)])
            rows.append((cid, c, last))
    if sort == "active_time":
        rows.sort(key=lambda r: -r[2])
    else:
        rows.sort(key=lambda r: r[1].get("created", 0))
    page, more, tok = _page([_chat_item(w, cid, c, me) for cid, c, _ in rows], flags, 1, 100)
    _ok(as_, {"chats": page, "has_more": more, "page_token": tok}, more=more, tok=tok)


def h_messages_list(w, flags, as_, env):
    cid, uid = flags.get("--chat-id"), flags.get("--user-id")
    if bool(cid) == bool(uid):
        _usage("exactly one of --chat-id / --user-id is required (mutually exclusive)")
    if uid and as_ != "user":
        _err(w, as_, "validation", None, "--user-id is user identity only")
    order = flags.get("--order") or "desc"
    if order not in ("asc", "desc"):
        _usage("invalid argument %r for --order" % order)
    start = _parse_iso(flags["--start"], w, as_, "--start") if flags.get("--start") else None
    end = _parse_iso(flags["--end"], w, as_, "--end") if flags.get("--end") else None
    if flags.get("--dry-run"):
        _dry(w, as_, "im +chat-messages-list", flags)
    _check_identity(w, as_, SCOPE_FOR["+chat-messages-list"] if as_ == "user" else "im:message:readonly")
    _reactions(w, flags, as_)
    me = _who(w, as_)
    if uid:
        cid = next((k for k, c in w["chats"].items() if c["type"] == "p2p" and set(c["members"]) == {me, uid}), None)
        if not cid:
            _err(w, as_, "api", 230002, "p2p chat not found")
    c = w["chats"].get(cid)
    if not c or me not in c["members"]:
        _err(w, as_, "api", 230002, "chat not found or not a member")
    if _take(w, "list_error_for", cid):
        _err(w, as_, "network", None, "read timeout")
    ms = [m for m in w["messages"] if m["chat_id"] == cid and _visible(w, m)
          and (start is None or m["ts"] >= start) and (end is None or m["ts"] <= end)]
    ms.sort(key=lambda m: (m["ts"], m["seq"]), reverse=(order == "desc"))
    partial = _take(w, "list_partial")
    page, more, tok = _page([_render(w, m, env) for m in ms], flags, 1, 50, partial)
    _ok(as_, {"has_more": more, "messages": page, "page_token": tok, "total": len(page)}, more=more, tok=tok)


def h_search(w, flags, as_, env):
    if as_ != "user":
        _err(w, as_, "validation", None, "+messages-search supports user identity only")
    if not flags.get("--is-at-me"):
        _usage("fake-lark only implements --is-at-me searches")
    start = _parse_iso(flags["--start"], w, as_, "--start") if flags.get("--start") else None
    end = _parse_iso(flags["--end"], w, as_, "--end") if flags.get("--end") else None
    ctype = flags.get("--chat-type")
    if ctype not in (None, "group", "p2p"):
        _usage("invalid argument for --chat-type")
    if flags.get("--dry-run"):
        _dry(w, as_, "im +messages-search", flags)
    _check_identity(w, as_, SCOPE_FOR["+messages-search"])
    _reactions(w, flags, as_)
    if _take(w, "search_error"):
        _err(w, as_, "network", None, "search backend unavailable")
    me = w["owner"]["open_id"]
    ms = [m for m in w["messages"] if _visible(w, m) and me in (m.get("mentions") or [])
          and me in w["chats"][m["chat_id"]]["members"]
          and (ctype is None or w["chats"][m["chat_id"]]["type"] == ctype)
          and (start is None or m["ts"] >= start) and (end is None or m["ts"] <= end)]
    ms.sort(key=lambda m: (m["ts"], m["seq"]), reverse=True)
    page, more, tok = _page([_render(w, m, env, "search") for m in ms], flags, 1, 50)
    _ok(as_, {"has_more": more, "messages": page, "page_token": tok, "total": len(ms)})


def h_mget(w, flags, as_, env):
    ids = [x for x in (flags.get("--message-ids") or "").split(",") if x]
    if not ids:
        _usage("required flag(s) \"message-ids\" not set")
    if len(ids) > 50:
        _err(w, as_, "validation", None, "at most 50 message ids")
    if flags.get("--dry-run"):
        _dry(w, as_, "im +messages-mget", flags)
    _check_identity(w, as_, SCOPE_FOR["+messages-mget"] if as_ == "user" else "im:message:readonly")
    _reactions(w, flags, as_)
    if _take(w, "mget_error"):
        _err(w, as_, "network", None, "read timeout")
    me = _who(w, as_)
    out = []
    for mid in ids:
        m = next((x for x in w["messages"] if x["message_id"] == mid), None)
        if m and _visible(w, m) and me in w["chats"][m["chat_id"]]["members"]:
            out.append(_render(w, m, env, "mget"))
    _ok(as_, {"messages": out, "total": len(out)})


def h_reply(w, flags, as_, env):
    mid = flags.get("--message-id")
    if not mid:
        _usage("required flag(s) \"message-id\" not set")
    src = next((x for x in w["messages"] if x["message_id"] == mid), None)
    _send_common(w, flags, as_, env, "im +messages-reply",
                 lambda me: src["chat_id"] if src and me in w["chats"][src["chat_id"]]["members"] else None,
                 parent=mid)


def h_send(w, flags, as_, env):
    cid, uid = flags.get("--chat-id"), flags.get("--user-id")
    if bool(cid) == bool(uid):
        _usage("exactly one of --chat-id / --user-id is required (mutually exclusive)")

    def target(me):
        if cid:
            c = w["chats"].get(cid)
            return cid if c and me in c["members"] else None
        return next((k for k, c in w["chats"].items()
                     if c["type"] == "p2p" and set(c["members"]) == {me, uid}), None)
    _send_common(w, flags, as_, env, "im +messages-send", target)


def _send_common(w, flags, as_, env, sub, target, parent=None):
    if "--text" not in flags:
        _usage("one of --content/--text/--markdown/--image/--file/--video/--audio is required")
    key = flags.get("--idempotency-key")
    if key is not None and len(key) > 50:
        _err(w, as_, "validation", None, "idempotency key exceeds 50 characters")
    if flags.get("--dry-run"):
        _dry(w, as_, sub, flags)
    _check_identity(w, as_, SEND_SCOPE_USER if as_ == "user" else SEND_SCOPE_BOT)
    me = _who(w, as_)
    cid = target(me)
    if not cid:
        _err(w, as_, "api", 230002, "target chat not found or sender not in chat")
    idem = w.setdefault("idem", {})
    if key and key in idem:
        prev = next(m for m in w["messages"] if m["message_id"] == idem[key])
        _ok(as_, _send_data(prev))
    if _take(w, "send_business_error"):
        _err(w, as_, "api", 230020, "message send rejected by server")
    if _take(w, "send_timeout_not_persisted") or _take(w, "send_hang_not_persisted"):
        raise Hang()
    m = _persist(w, cid, me, flags["--text"], parent, key)
    if _take(w, "send_timeout_but_persisted"):
        raise Hang()
    if _take(w, "send_crash_after_persist"):
        raise _Out(2, "panic: runtime error: invalid memory address\n", "goroutine 1 [running]\n")
    if _take(w, "send_ok_readback_mismatch"):
        m["mget_text"] = m["text"] + "（编辑过）"
    _ok(as_, _send_data(m))


def _persist(w, cid, me, text, parent, key):
    n = w["next_id"] = w.get("next_id", 1) + 1
    delay = w.get("faults", {}).get("delayed_visibility") or 0
    m = {"message_id": "om_fake%06d" % n, "chat_id": cid, "sender": me, "ts": w["now"], "seq": n,
         "text": text, "msg_type": "text", "visible_round": w.get("round", 0) + int(delay)}
    if parent:
        m["parent_id"] = parent
    w["messages"].append(m)
    if key:
        w.setdefault("idem", {})[key] = m["message_id"]
    return m


def h_chat_get(w, flags, as_, env):
    """群信息。按真实输出：人数、机器人数、智能体数是字符串；external 是布尔；没有 meta。
    世界里群的可选字段：external、owner（群主 open_id，缺省是机主）、status（缺省 normal）、agents（智能体个数）。"""
    try:
        cid = json.loads(flags.get("--params") or "{}")["chat_id"]
    except (ValueError, KeyError, TypeError):
        _usage("invalid argument for --params: need {\"chat_id\": ...}")
    if flags.get("--format") not in (None, "json"):
        _usage("invalid argument for --format")
    if flags.get("--dry-run"):
        _dry(w, as_, "im chats get", flags)
    _check_identity(w, as_, "im:chat:read" if as_ == "user" else None)
    if _take(w, "chat_info_error"):
        _err(w, as_, "network", None, "read timeout")
    c, me = w["chats"].get(cid), _who(w, as_)
    if not c or me not in c["members"]:
        _err(w, as_, "api", 232011, "operator is not in the chat")
    owner = c.get("owner", w["owner"]["open_id"])
    users = [x for x in c["members"] if x != "bot"]
    perm = "all_members"
    data = {"add_member_permission": perm, "agent_count": str(c.get("agents", 0)), "at_all_permission": perm,
            "avatar": "https://example.invalid/avatar", "bot_count": str(len(c["members"]) - len(users)),
            "bot_manager_id_list": [], "chat_mode": "p2p" if c["type"] == "p2p" else "group",
            "chat_status": c.get("status", "normal"), "chat_tag": "inner", "chat_type": c.get("chat_type", "private"), "description": "",
            "edit_permission": perm, "external": bool(c.get("external", False)), "group_message_type": "chat",
            "hide_member_count_setting": "all_members", "i18n_names": {k: c.get("name", "") for k in ("en_us", "ja_jp", "zh_cn")},
            "join_message_visibility": perm, "leave_message_visibility": perm, "membership_approval": "no_approval_required",
            "moderation_permission": perm, "name": c.get("name", ""), "owner_id": owner, "owner_id_type": "open_id",
            "pin_manage_setting": perm, "restricted_mode_setting": {"status": False}, "share_card_permission": "allowed",
            "tenant_key": "fake_tenant", "urgent_setting": perm, "user_count": str(len(users)),
            "user_manager_id_list": [], "video_conference_setting": perm}
    raise _Out(0, json.dumps({"ok": True, "identity": as_, "data": data}, ensure_ascii=False) + "\n")


def _send_data(m):
    return {"message_id": m["message_id"], "chat_id": m["chat_id"], "create_time": str(int(m["ts"]))}


def _iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json(rc, obj):
    raise _Out(rc, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def h_auth_status(w, flags, as_, env):
    """没有 ok 字段。refresh 能不能用看 identities.user.refreshExpiresAt 在不在、过没过期。"""
    a, now = w.get("auth", {}), w["now"]
    valid = a.get("user_valid", True) and not w.get("faults", {}).get("auth_expired")
    user = {"status": "ready" if valid else "expired", "available": bool(valid), "verified": bool(valid),
            "message": "user token is valid" if valid else "user token expired", "openId": w["owner"]["open_id"],
            "userName": w["owner"]["name"], "tokenStatus": "valid" if valid else "expired",
            "scope": " ".join(w.get("scopes", [])), "expiresAt": _iso(a.get("expires_at", now + 7200)),
            "refreshExpiresAt": _iso(a.get("refresh_expires_at", now + 7 * 86400)), "grantedAt": _iso(now - 86400)}
    if not a.get("refresh_token", True):
        del user["refreshExpiresAt"]
    bot = {"status": "ready", "available": True, "verified": True, "message": "bot credentials are valid",
           "openId": w["bot"]["open_id"], "appName": w["bot"]["name"]}
    out = {"appId": w["bot"]["app_id"], "brand": "feishu", "credentialSource": "local", "defaultAs": "auto",
           "dpopMode": "disabled", "identities": {"bot": bot, "user": user}, "identity": "user",
           "tokenType": "bearer", "verified": bool(valid)}
    if not flags.get("--verify"):  # 真实的命令行不带 --verify 时不联网核对：没有 verified，bot 一节也没有 openId、appName
        del out["verified"], user["verified"], bot["verified"], bot["openId"], bot["appName"]
    _json(0, out)


def h_auth_check(w, flags, as_, env):
    want = [s for s in (flags.get("--scope") or "").replace(",", " ").split() if s]
    if not want:
        _usage("required flag(s) \"scope\" not set")
    have = set(w.get("scopes", []))
    missing = [s for s in want if s not in have]
    _json(1 if missing else 0, {"granted": [s for s in want if s in have], "missing": missing or None, "ok": not missing})


def h_whoami(w, flags, as_, env):
    """没有 ok 字段；--as user 才有 onBehalfOf。"""
    if as_ == "user":
        _check_identity(w, as_)
    out = {"profile": w.get("profile", "standin"), "appId": w["bot"]["app_id"], "brand": "feishu", "defaultAs": "auto",
           "identity": as_, "identitySource": "flag", "available": True, "tokenStatus": "ready",
           "message": "%s identity is ready" % as_}
    if as_ == "user":
        out["onBehalfOf"] = {"userName": w["owner"]["name"], "openId": w["owner"]["open_id"]}
    _json(0, out)


def h_doctor(w, flags, as_, env):
    bad = w.get("faults", {}).get("auth_expired") or not w.get("auth", {}).get("user_valid", True)
    checks = [{"name": "cli_config", "status": "pass", "message": "config ok"},
              {"name": "cli_user_token", "status": "fail" if bad else "pass",
               "message": "user token expired" if bad else "user token is valid"}]
    if not flags.get("--offline"):
        checks.append({"name": "cli_network", "status": "pass", "message": "reachable"})
    _json(1 if bad else 0, {"checks": checks, "ok": not bad, "workspace": "local"})


HANDLERS = {
    ("im", "+chat-list"): h_chat_list,
    ("im", "+chat-messages-list"): h_messages_list,
    ("im", "+messages-search"): h_search,
    ("im", "+messages-mget"): h_mget,
    ("im", "+messages-reply"): h_reply,
    ("im", "+messages-send"): h_send,
    ("im", "chats", "get"): h_chat_get,
    ("auth", "status"): h_auth_status,
    ("auth", "check"): h_auth_check,
    ("whoami",): h_whoami,
    ("doctor",): h_doctor,
}


# ---- 文件 ----

_THREAD_LOCK = threading.RLock()
_LOCK_DEPTH = {}


class _locked:
    """进程间用文件锁，进程内的线程再加一把锁（同一个描述符上的 flock 挡不住同进程的另一个线程）。
    锁文件的描述符缓存起来：有的机器上每次 open 都很贵。"""

    def __init__(self, world_path):
        self.path = world_path + ".lock"

    def __enter__(self):
        _THREAD_LOCK.acquire()
        self.fd = _cached_fd(self.path, os.O_RDWR)
        depth = _LOCK_DEPTH.get(self.fd, 0)
        if depth == 0:
            if fcntl is not None:
                fcntl.flock(self.fd, fcntl.LOCK_EX)
            elif msvcrt is not None:
                if os.fstat(self.fd).st_size == 0:
                    os.write(self.fd, b"\n")
                while True:
                    try:
                        os.lseek(self.fd, 0, os.SEEK_SET)
                        msvcrt.locking(self.fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.01)
        _LOCK_DEPTH[self.fd] = depth + 1
        return self

    def __exit__(self, *exc):
        depth = _LOCK_DEPTH.get(self.fd, 1) - 1
        if depth <= 0:
            _LOCK_DEPTH.pop(self.fd, None)
            if fcntl is not None:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            elif msvcrt is not None:
                os.lseek(self.fd, 0, os.SEEK_SET)
                msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
        else:
            _LOCK_DEPTH[self.fd] = depth
        _THREAD_LOCK.release()


def _load(path):
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    fd = _cached_fd(path, os.O_RDWR)
    size = os.fstat(fd).st_size
    if hasattr(os, "pread"):
        raw = os.pread(fd, size, 0)
    else:
        os.lseek(fd, 0, os.SEEK_SET)
        raw = os.read(fd, size)
    return json.loads(raw.decode("utf-8"))


def _save(path, w):
    # 在锁内原地改写，不换文件：有的机器上「写完关文件」很贵（安全软件逐个扫描），
    # 进程内快路径复用同一个描述符就能避开。读的一方也先拿锁，看不到写了一半的内容。
    data = json.dumps(w, ensure_ascii=False).encode("utf-8")
    fd = _cached_fd(path, os.O_RDWR)
    os.ftruncate(fd, 0)
    if hasattr(os, "pwrite"):
        os.pwrite(fd, data, 0)
    else:
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, data)


def _append(path, rec):
    os.write(_cached_fd(path, os.O_WRONLY | os.O_APPEND),
             (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))


def truncate(path):
    os.ftruncate(_cached_fd(path, os.O_WRONLY | os.O_APPEND), 0)


_FDS = {}


def _cached_fd(path, flags):
    key = (path, flags)
    fd = _FDS.get(key)
    if fd is not None:
        try:
            if os.fstat(fd).st_ino == os.stat(path).st_ino:
                return fd
        except OSError:
            pass
        _close(key)
    fd = os.open(path, flags | os.O_CREAT, 0o600)
    _FDS[key] = fd
    return fd


def _close(key):
    try:
        os.close(_FDS.pop(key))
    except (KeyError, OSError):
        pass


def close_cached():
    """测试收尾时调用，免得每个用例留下几个打开的描述符。"""
    for key in list(_FDS):
        _close(key)


def script_main():
    for s in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure") and (s.encoding or "").lower().replace("_", "-") != "utf-8":
            s.reconfigure(encoding="utf-8", errors="replace")
    stdin_text = None
    args = sys.argv[1:]
    if "--text=-" in args or any(a == "--text" and b == "-" for a, b in zip(args, args[1:])):
        stdin_text = sys.stdin.read()
    try:
        rc, out, err = main(args, stdin_text, os.environ)
    except Hang:
        import time
        with _locked(os.environ["FAKE_LARK_WORLD"]):
            hang_s = float(_load(os.environ["FAKE_LARK_WORLD"]).get("hang_s", 3600))
        time.sleep(hang_s)  # 模拟挂住：等调用方超时后整组杀掉
        return 0
    sys.stdout.write(out)
    sys.stderr.write(err)
    return rc
