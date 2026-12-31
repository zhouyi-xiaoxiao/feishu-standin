"""工人：拼提示词、起运行时、超时杀整组、解析输出。

管：四层提示词加数据块、新进程组、超时先 SIGTERM 10 秒后 SIGKILL 整组、stderr 截前 4KB 脱敏入库、输出 JSON 的解析和覆盖检查、停机时终止在跑的工人。
不管：组批和 attempts 记账（loop，按返回的 counts_attempt 加）、动作能不能发（gate）、运行时的命令行长什么样（runtimes）。
"""

import contextlib, datetime, functools, json, os, re, secrets, shutil, signal, sqlite3, subprocess, tempfile, types

from . import clock as clockmod, lark, runtimes, store

KILL_GRACE_S = 10
SIGKILL = getattr(signal, "SIGKILL", signal.SIGTERM)
CONTEXT_MSGS, MSG_CLIP, PROFILE_CLIP, NOTES_CLIP, OUT_CLIP = 20, 1500, 1500, 800, 1_000_000  # 失控的输出只看末尾
_SEPS = {c: "\\u%04x" % c for c in (0x85, 0x2028, 0x2029)}  # json.dumps 不转义、str.splitlines 却会断行的字符
PROMPT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts")
PROMPTS = ("core.en.md", "core.zh.md", "frame.json", "p2p.en.md", "p2p.zh.md")  # 会读的全部；update 按它核对文件在不在、变没变

def build_prompt(cfg, batch, context, retry_hint=None):
    """L0 core、L1 p2p、L2 profile_file、L3 notes/<chat_id>.md、退回原因，最后是数据块。
    消息可以是表行或飞书命令行读到的 dict；上下文的每条也可以是 (who, 消息)，who 取 peer、owner、standin。"""
    t = json.loads(_static("frame.json"))[cfg.standin.language]
    owner = cfg.owner.name or t["nobody"]
    parts = [_static("%s.%s.md" % (n, cfg.standin.language)) for n in ("core", "p2p")]
    profile, notes = _own_files(cfg, batch)
    parts += [t[k] + "\n" + v for k, v in (("profile", profile), ("notes", notes)) if v.strip()]
    parts += [t["retry"].replace("{hint}", str(retry_hint)[:300])] if retry_hint else []
    head = "\n\n".join(p.strip() for p in parts).replace("{owner}", owner)  # 数据块里别人写的「{owner}」不替换
    ids = [str(i) for i in batch.get("message_ids") or [_mid(m) for m in batch.get("messages", [])]]
    ctx = _recent(cfg, ids, context)
    ctx = [_line(cfg, m, t, owner, w) for w, m in ctx]
    new = [_line(cfg, m, t, owner, "peer") for m in batch.get("messages", [])]
    # 分隔符随机，消息里伪造不出标记；万一撞上就换一个
    tag = next(x for x in iter(lambda: secrets.token_hex(8), "") if x not in "\n".join(ctx + new))
    mark = {k: "<<<%s-%s>>>" % (k.upper(), tag) for k in ("data", "ctx", "batch", "end")}
    intro = t["data"].replace("{open}", mark["data"]).replace("{close}", mark["end"]).replace("{ctx}", mark["ctx"]) \
        .replace("{batch}", mark["batch"]).replace("{owner}", owner)
    lines = [head, "", intro, mark["data"], mark["ctx"]] + ctx + [mark["batch"]] + new + [mark["end"]]
    return "\n".join(lines + [t["todo"].replace("{ids}", ", ".join(ids)), ""])

def _own_files(cfg, batch):
    """机主自己写的两份：profile_file 和这个会话的备注。"""
    chat = batch.get("chat_id") or ""  # 来自飞书，拼路径前只放行安全字符，防止跳出 notes 目录
    return (_read(cfg.agent.profile_file, PROFILE_CLIP) if cfg.agent.profile_file else "",
            _read(os.path.join(cfg.notes_dir, chat + ".md"), NOTES_CLIP) if re.fullmatch(r"[\w-]+", chat) else "")

def _recent(cfg, ids, context):
    return [(w, m) for w, m in (_who(cfg, x) for x in context or []) if _mid(m) not in ids][-CONTEXT_MSGS:]

def owner_words(cfg, batch, context):
    """机主自己说过、写过的话，和提示词里给工人看的同一份：最近聊天里他说的、profile、备注。闸门拿它当依据；对方说的、助手说的不算。"""
    return [t for t in heard(cfg, batch, context, ("owner",)) + list(_own_files(cfg, batch)) if t.strip()]

def heard(cfg, batch, context, whose=("peer", "owner")):
    """最近聊天里对方和机主说过的话，只要正文。"""
    return [str((m.get("text") if "sender_id" in m or "ts" in m else lark.message_text(m)) or "")[:MSG_CLIP]
            for who, m in _recent(cfg, [str(i) for i in batch.get("message_ids") or []], context) if who in whose]

@functools.lru_cache(maxsize=None)  # 包里自带的提示词文件，一个进程只读一次
def _static(name):
    return _read(os.path.join(PROMPT_DIR, name))

def _read(path, limit=None):
    with contextlib.suppress(OSError), open(path, encoding="utf-8", errors="replace") as f:
        return f.read(limit) if limit else f.read()
    return ""  # profile 或 notes 读不到就不带；doctor 负责提醒

def _mid(m):
    return str(m.get("id") or m.get("message_id") or "")

def _who(cfg, item):
    """上下文里的一条：(who, 消息) 原样返回；只给了消息时，机主名下的算 owner，其余算 peer（调用方没分辨过）。"""
    if isinstance(item, tuple):
        return item
    sid = item.get("sender_id") if "sender_id" in item else lark.sender_id(item)
    return ("owner" if sid and sid == cfg.owner.open_id else "peer"), item

def _line(cfg, m, t, owner, who):
    """一条消息一行 JSON，带上是谁说的（who）。json.dumps 转义换行，它不转义的 Unicode 断行符这里补上：正文造不出新的一行。"""
    if "sender_id" in m or "ts" in m:  # messages 表的行
        sid, name, ts, text = m.get("sender_id"), m.get("sender_name"), m.get("ts"), m.get("text")
        kind = m.get("kind", "text")
    else:  # 飞书命令行读到的消息
        sender = m.get("sender") if isinstance(m.get("sender"), dict) else {}
        sid, name, kind = lark.sender_id(m), sender.get("name"), "text" if lark.is_text(m) else "other"
        ts, text = lark.parse_time(m.get("create_time")), lark.message_text(m)
    name = owner + t[who + "_tag"] if who in ("owner", "standin") else str(name or sid or "?")
    when = (datetime.datetime.fromtimestamp(float(ts), clockmod.tz(cfg.standin.timezone)).strftime("%Y-%m-%d %H:%M")
            if ts else "")
    text = t["other"] if kind != "text" else str(text or "")[:MSG_CLIP]
    return json.dumps({"id": _mid(m), "who": who, "from": name, "time": when, "text": text}, ensure_ascii=False).translate(_SEPS)

def parse_output(runtime, stdout, out_file_text=None):
    """返回最后一个带 actions 的 JSON 对象或 None。claude 的 stdout 是结果信封，取 result；codex 先读 -o 文件再看 stdout。"""
    text = (stdout or "")[-OUT_CLIP:]
    if runtime == "claude":
        env = _last_json(text, lambda o: "result" in o or "is_error" in o)
        if env is None or env.get("is_error") or not isinstance(env.get("result"), str):
            return None
        text = env["result"]
    elif runtime == "codex" and out_file_text:
        text = out_file_text[-OUT_CLIP:]
    return _last_json(text, lambda o: "actions" in o)

def _last_json(text, want):
    dec, i = json.JSONDecoder(), text.rfind("{")
    while i >= 0:
        with contextlib.suppress(ValueError):
            obj = dec.raw_decode(text, i)[0]
            if isinstance(obj, dict) and want(obj):
                return obj
        i = text.rfind("{", 0, i)
    return None

def _has_surrogate(value):
    """带 actions 的那个 JSON 里，任何字符串都必须是合法 Unicode，连未知字段和字典键也检查。它前后的闲话不用也不存，不看。"""
    if isinstance(value, str):
        return any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    if isinstance(value, dict):
        return any(_has_surrogate(k) or _has_surrogate(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_has_surrogate(v) for v in value)
    return False

def validate(obj, batch):
    """返回 (actions, None) 或 (None, 错误码)。一条消息出现在两个动作里也算 bad_json：不知道该听哪个。"""
    try:
        if _has_surrogate(obj):
            return None, "bad_json"
    except RecursionError:
        return None, "bad_json"
    if not isinstance(obj, dict) or not isinstance(obj.get("actions"), list):
        return None, "bad_json"
    ids, out, seen = [str(i) for i in batch.get("message_ids") or []], [], []
    for a in obj["actions"]:
        if not isinstance(a, dict) or a.get("type") not in ("reply", "skip", "escalate"):
            return None, "unknown_type" if isinstance(a, dict) else "bad_json"
        to, covers = a.get("to"), a.get("covers", [])
        if not (to and isinstance(to, str) and isinstance(covers, list) and all(isinstance(c, str) for c in covers)):
            return None, "bad_json"
        refs = [to] + [c for c in covers if c != to]
        if any(r not in ids or r in seen for r in refs):
            return None, "foreign_message" if any(r not in ids for r in refs) else "bad_json"
        seen += refs
        act = dict({k: _s(a.get(k)) for k in ("type", "to", "text", "reason", "summary", "suggest")}, covers=refs[1:])
        chat = a.get("chat", a.get("chat_id"))  # 会话以批次为准；工人写了就原样交给闸门去拒
        out.append(act if chat is None else dict(act, chat=_s(chat)))
    return (None, "not_covered") if any(i not in seen for i in ids) else (out, None)

def _s(v):
    return v if isinstance(v, str) else ("" if v is None else json.dumps(v, ensure_ascii=False))

def run_batch(cfg, db, clock, batch, prompt):
    """起一次工人并等它结束。返回 WorkerResult；counts_attempt = 起来了，且不是不可用、停机或临时断线；不算的由 loop 把预记的次数还回去。"""
    conn = db
    try:
        db.execute("SELECT 1")
    except sqlite3.ProgrammingError:  # loop 可能在线程里调用；sqlite3 连接不能跨线程用，这时自己开一个
        conn = sqlite3.connect(cfg.db_path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
    tmp = tempfile.mkdtemp(prefix="standin-batch-")
    try:
        spec = runtimes.build(cfg, cfg.agent.knowledge_dir or tmp, os.path.join(tmp, "last.txt"),
                              dry_run=store.current_mode(conn, cfg) != "live")
        t0 = clock.monotonic()
        with store.tx(conn):
            run_id = conn.execute("INSERT INTO runs(chat_id, runtime, started) VALUES(?, ?, ?)",
                                  (batch.get("chat_id"), spec.runtime, clock.now())).lastrowid
        res = _spawn_and_wait(cfg, conn, spec, prompt, run_id)
        res.duration = round(clock.monotonic() - t0, 3)
        if res.started and res.outcome != "timeout":
            out_text = _read(spec.out_file, OUT_CLIP) if spec.runtime == "codex" else None
            try:
                obj = parse_output(spec.runtime, res.stdout, out_text) if res.exit == 0 else None
            except RecursionError:
                obj = None
            if obj is not None:
                res.actions, res.error = validate(obj, batch)
                res.outcome = "ok" if res.actions is not None else "bad_output"
            # 没拿到合法结果时才看是不是不可用，免得模型正文里碰巧写了「429」被误判
            elif reason := runtimes.unavailable_reason(res.stdout, res.stderr):
                res.outcome, res.error = "unavailable", reason
            elif res.exit != 0 and (reason := runtimes.transient_reason(res.stdout, res.stderr, prompt)):
                res.outcome, res.error = "transient", reason
            else:
                res.outcome, res.error = ("bad_output", "bad_json") if res.exit == 0 else ("error", f"exit_{res.exit}")
        res.counts_attempt = res.started and res.outcome not in ("unavailable", "killed", "transient")
        res.stderr_head, now = store.redact(res.stderr, 4096), clock.now()
        with store.tx(conn):  # 停机时 terminate_running 已经把 outcome 记成 killed，下面不覆盖
            conn.execute("UPDATE runs SET outcome = COALESCE(outcome, ?), ended = ?, exit = ?, duration = ?, "
                         "stderr_head = ? WHERE id = ?", (res.outcome, now, res.exit, res.duration, res.stderr_head,
                                                          res.run_id))
            killed = conn.execute("SELECT outcome FROM runs WHERE id = ?", (res.run_id,)).fetchone()[0] == "killed"
        if killed:
            res.outcome, res.error, res.actions, res.counts_attempt = "killed", "stopped", None, False
        del res.stdout, res.stderr  # 可能含正文，不往外带
        store.log_event(cfg.state_dir, now, "worker_run", tz=clockmod.tz(cfg.standin.timezone),
                        chat=batch.get("chat_id"), run=res.run_id, outcome=res.outcome, error=res.error,
                        exit=res.exit, duration=res.duration, prompt_hash=store.text_hash(prompt)[:16],
                        prompt_len=len(prompt), stderr_len=len(res.stderr_head))
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if conn is not db:
            conn.close()

def popen_group_kw():
    return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)} if os.name == "nt" else {"start_new_session": True}

def group_alive(pgid):
    if pgid is None or int(pgid) <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pgid))
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == 259)
        finally:
            k32.CloseHandle(h)
    with contextlib.suppress(ProcessLookupError, PermissionError, ValueError, OSError):
        return os.killpg(int(pgid), 0) is None
    return False

def _spawn_and_wait(cfg, db, spec, prompt, run_id):
    res = types.SimpleNamespace(outcome=None, actions=None, error="", exit=None, duration=0.0, stderr_head="",
                          run_id=run_id, started=True, counts_attempt=False, stdout="", stderr="")
    try:
        proc = subprocess.Popen(runtimes.resolve_argv(spec.argv, spec.env), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=spec.cwd, env=spec.env,
                                **popen_group_kw())
    except (OSError, ValueError) as e:
        res.outcome, res.error, res.started = "spawn_failed", type(e).__name__, False
        return res
    with store.tx(db):
        db.execute("UPDATE runs SET pgid = ? WHERE id = ?", (proc.pid, run_id))
    try:
        out, err = proc.communicate(prompt.encode("utf-8"), timeout=cfg.agent.timeout_s)
    except subprocess.TimeoutExpired:
        res.outcome, res.error = "timeout", "timeout"
        _killpg(proc.pid, signal.SIGTERM)
        try:
            out, err = proc.communicate(timeout=KILL_GRACE_S)
        except subprocess.TimeoutExpired:  # 不理 SIGTERM，或孙进程拿着管道不放
            _killpg(proc.pid, SIGKILL)
            out, err = proc.communicate()
    _killpg(proc.pid, SIGKILL)  # 工人自己退出了，它派生的进程也不许留下
    res.exit = proc.returncode
    res.stdout, res.stderr = out.decode("utf-8", "replace")[-OUT_CLIP:], err.decode("utf-8", "replace")
    return res

def _killpg(pgid, sig=signal.SIGTERM):
    if os.name == "nt":
        if not pgid or int(pgid) <= 0:
            return False
        alive = group_alive(pgid)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            r = subprocess.run(["taskkill", "/PID", str(int(pgid)), "/T", "/F"], capture_output=True,
                               timeout=10, stdin=subprocess.DEVNULL)
            return alive or r.returncode == 0
        return False
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        return os.killpg(pgid, sig) is None
    return False

def terminate_running(db, sig=signal.SIGTERM):
    """停机：对未结束的进程组发信号（默认 SIGTERM）并记 killed，返回发出个数。组已不在的行直接收尾，免得以后误杀复用这个号的进程组。"""
    sent = 0
    for r in db.execute("SELECT id, pgid, started FROM runs WHERE ended IS NULL AND pgid IS NOT NULL").fetchall():
        sent += (alive := _killpg(r["pgid"], sig))
        sql = ("UPDATE runs SET outcome = 'killed' WHERE id = ?", (r["id"],)) if alive else \
            ("UPDATE runs SET outcome = COALESCE(outcome, 'killed'), ended = ? WHERE id = ?", (r["started"], r["id"]))
        with store.tx(db):
            db.execute(*sql)
    return sent
