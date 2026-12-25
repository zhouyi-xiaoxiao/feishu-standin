"""本机状态：一个 SQLite 库、单实例锁、按天日志、正文哈希。

管：建表和迁移、事务、目录和文件权限、quick_check、单实例 flock、模式切换记录、按 retention_days 删原文并增量回收、事件日志（不记正文）、日志脱敏、正文规范化哈希。
不管：任何业务判断（闸门、对账、扫描各自在自己的模块里）。库坏了或不见了一律抛 StoreError，调用方走本机兜底通知；绝不新建空库：空库会丢掉「已发」记录，下一轮就会重发。
"""

import contextlib, datetime, errno, functools, hashlib, json, os, re, sqlite3, subprocess, tempfile
try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

QUICK_CHECK_EVERY_S, MARKER = 6 * 3600, "standin.id"  # 标记文件建库时写下，库不见了才能识别出来而不是悄悄重建

MIGRATIONS = ["""CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE mode_log(id INTEGER PRIMARY KEY, mode TEXT NOT NULL, at REAL NOT NULL, by TEXT NOT NULL, note TEXT);
CREATE TABLE cursors(source TEXT PRIMARY KEY, from_ts REAL, fail_count INTEGER NOT NULL DEFAULT 0, first_fail_at REAL,
  abandoned INTEGER NOT NULL DEFAULT 0, note TEXT, updated_at REAL);
CREATE TABLE chats(chat_id TEXT PRIMARY KEY, name TEXT, kind TEXT NOT NULL, peer_id TEXT, last_active REAL,
  updated_at REAL);
CREATE TABLE messages(id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, sender_id TEXT, sender_name TEXT, ts REAL NOT NULL,
  text TEXT, text_len INTEGER, kind TEXT NOT NULL DEFAULT 'text', status TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0, next_try_at REAL NOT NULL DEFAULT 0, result_note TEXT, created_at REAL NOT NULL,
  updated_at REAL NOT NULL); CREATE INDEX messages_chat_status ON messages(chat_id, status);
CREATE TABLE outbox(id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL, source_msg_id TEXT NOT NULL,
  covers TEXT NOT NULL DEFAULT '[]', idem_key TEXT NOT NULL UNIQUE, text_hash TEXT NOT NULL, text TEXT,
  text_len INTEGER, state TEXT NOT NULL, via TEXT NOT NULL DEFAULT 'tick', draft_id INTEGER, sent_msg_id TEXT,
  error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL, full_reads INTEGER NOT NULL DEFAULT 0,
  first_full_read_at REAL, last_full_read_at REAL, partial_since REAL, notified_at REAL);
CREATE INDEX outbox_state ON outbox(state);
CREATE TABLE outbox_links(outbox_id INTEGER NOT NULL, msg_id TEXT NOT NULL, live INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX outbox_links_live ON outbox_links(msg_id) WHERE live = 1;
CREATE TABLE chat_locks(chat_id TEXT PRIMARY KEY, outbox_id INTEGER NOT NULL, since REAL NOT NULL, reason TEXT);
CREATE TABLE owner_activity(chat_id TEXT PRIMARY KEY, last_ts REAL NOT NULL);
CREATE TABLE runs(id INTEGER PRIMARY KEY, chat_id TEXT, runtime TEXT, pgid INTEGER, started REAL NOT NULL, ended REAL,
  exit INTEGER, outcome TEXT, duration REAL, stderr_head TEXT);
CREATE TABLE drafts(id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL, source_msg_id TEXT,
  covers TEXT NOT NULL DEFAULT '[]', text TEXT, text_hash TEXT, reason_code TEXT NOT NULL, note TEXT,
  created_at REAL NOT NULL, state TEXT NOT NULL DEFAULT 'open');
CREATE TABLE approvals(id INTEGER PRIMARY KEY, draft_id INTEGER NOT NULL, text_hash TEXT NOT NULL, by TEXT NOT NULL,
  created_at REAL NOT NULL, expires_at REAL NOT NULL, state TEXT NOT NULL DEFAULT 'open', note TEXT);
CREATE TABLE notices(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL UNIQUE, text TEXT,
  urgent INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'queued', tries INTEGER NOT NULL DEFAULT 0,
  next_try_at REAL NOT NULL DEFAULT 0, created_at REAL NOT NULL, sent_at REAL);
CREATE TABLE alerts(key TEXT PRIMARY KEY, bad INTEGER NOT NULL, since REAL NOT NULL, notified_at REAL, text TEXT);
CREATE TABLE disclosures(chat_id TEXT PRIMARY KEY, last_at REAL NOT NULL);
CREATE TABLE bot_cmds(msg_id TEXT PRIMARY KEY, cmd TEXT NOT NULL, arg TEXT, at REAL NOT NULL, result TEXT);""",
              "ALTER TABLE outbox ADD COLUMN send_key TEXT",  # 实际交给命令行的幂等键（重发对不上账的草稿时沿用原键）
              # 消息在会话里的顺序号 message_position：判断「谁在谁之后」时比只到分钟的时间精确
              "ALTER TABLE messages ADD COLUMN pos INTEGER; ALTER TABLE owner_activity ADD COLUMN last_pos INTEGER"]

class StoreError(Exception):
    """库打不开、校验不过或丢失。调用方必须停下并走本机兜底通知。"""

class Busy(Exception):
    """另一个 tick 正拿着单实例锁。"""

_ACL_CACHE = set()
_SDDL_ALLOW_RE = re.compile(r"\(A;[^)]*;([^;)]+)\)")

@functools.lru_cache(maxsize=1)
def _win_user_sid():
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        p = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=10, stdin=subprocess.DEVNULL)
        if p.returncode == 0 and "," in p.stdout:
            sid = p.stdout.strip().splitlines()[-1].split(",")[-1].strip().strip('"')
            return sid if sid.startswith("S-1-") else ""
    return ""

@functools.lru_cache(maxsize=1)
def _win_la_sid():
    """本机内置管理员的 SID：让系统解析一段只写了 O:LA 的 SDDL，不靠用户名、机器名或环境变量猜。读不出是空串。"""
    with contextlib.suppress(OSError, AttributeError, ValueError):
        import ctypes
        adv, k32, ptr = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32"), ctypes.c_void_p
        ref = ctypes.POINTER(ptr)
        adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ref, ptr]
        adv.GetSecurityDescriptorOwner.argtypes = [ptr, ref, ctypes.POINTER(ctypes.c_int)]
        adv.ConvertSidToStringSidW.argtypes = [ptr, ref]
        k32.LocalFree.argtypes, k32.LocalFree.restype = [ptr], ptr
        sd, sid, text, defaulted = ptr(), ptr(), ptr(), ctypes.c_int()
        if adv.ConvertStringSecurityDescriptorToSecurityDescriptorW("O:LA", 1, ctypes.byref(sd), None):
            try:  # sid 指向 sd 里面，不单独释放
                if adv.GetSecurityDescriptorOwner(sd, ctypes.byref(sid), ctypes.byref(defaulted)) and sid.value \
                        and adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
                    try:
                        return ctypes.wstring_at(text.value)
                    finally:
                        k32.LocalFree(text)
            finally:
                k32.LocalFree(sd)
    return ""

def win_restrict_acl(path, is_dir=False, force=False):
    """Windows 上重置并收紧目录或文件 ACL：清除原有显式 ACE，只保留当前用户 SID、SYSTEM、Administrators。"""
    if os.name != "nt" or not path:
        return
    key = (os.path.normcase(os.path.abspath(path)), bool(is_dir))
    if not force and key in _ACL_CACHE or not os.path.exists(path):
        return
    sid = _win_user_sid()
    if not sid:
        return
    perm = ":(OI)(CI)F" if is_dir else ":F"
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["icacls", path, "/reset", "/q"], capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
        r = subprocess.run(["icacls", path, "/inheritance:r", "/grant:r",
                            "*S-1-5-18" + perm, "*S-1-5-32-544" + perm, "*" + sid + perm],
                           capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            _ACL_CACHE.add(key)

def sddl_private(sddl, sid, la_sid=""):
    """SDDL 里全部允许 ACE 的主体都在 {SYSTEM, Administrators, 所有者, 当前用户} 里才算收紧；一条都没认出来不算。
    当前用户就是本机内置管理员（la_sid）时，Windows 导出的是缩写 LA 而不是 SID；别的用户（包括域管理员）名下出现 LA 不认。"""
    ok = {"SY", "BA", "OW", "S-1-5-18", "S-1-5-32-544", "S-1-3-4", sid} | ({"LA"} if la_sid and sid == la_sid else set())
    found = set(_SDDL_ALLOW_RE.findall(sddl))
    return bool(found) and found <= ok

def win_acl_private(path):
    """导出 Windows SDDL（icacls /save），核对全部允许 ACE 的主体均在 {SY, BA, 当前用户 SID} 白名单内。"""
    if os.name != "nt":
        return True
    sid = _win_user_sid()
    if not sid or not os.path.exists(path):
        return False
    fd, tmp = tempfile.mkstemp(prefix="standin-acl-")
    os.close(fd)
    try:
        r = subprocess.run(["icacls", path, "/save", tmp, "/q"], capture_output=True, timeout=10,
                           stdin=subprocess.DEVNULL)
        with open(tmp, encoding="utf-16-le", errors="replace") as f:
            return r.returncode == 0 and sddl_private(f.read(), sid, _win_la_sid())
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)

def ensure_state_dir(state_dir):
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    with contextlib.suppress(OSError if os.name == "nt" else FileNotFoundError):
        os.chmod(state_dir, 0o700)
    win_restrict_acl(state_dir, is_dir=True)
    for sub in ("logs", "notes"):
        os.makedirs(os.path.join(state_dir, sub), mode=0o700, exist_ok=True)

def fix_perms(state_dir):
    """目录 700，库和 -wal、-shm、日志 600；Windows 收紧目录继承 ACL。每次打开库后都跑。"""
    with contextlib.suppress(OSError if os.name == "nt" else FileNotFoundError):
        os.chmod(state_dir, 0o700)
    win_restrict_acl(state_dir, is_dir=True)
    for name in ("standin.db", "standin.db-wal", "standin.db-shm", MARKER, "tick.lock", "ALERT"):
        with contextlib.suppress(OSError if os.name == "nt" else FileNotFoundError):
            os.chmod(os.path.join(state_dir, name), 0o600)

def open_db(state_dir, clock, create=False):
    """打开库并跑迁移。create=True 只在从没建过库时有效；标记文件在而库不在说明库丢了，抛 StoreError，不重建。"""
    path, marker = os.path.join(state_dir, "standin.db"), os.path.join(state_dir, MARKER)
    exists = os.path.exists(path)
    if not exists and (os.path.exists(marker) or not create):
        raise StoreError("数据库不存在：%s%s" % (path, "（之前建过，可能被删了）" if os.path.exists(marker) else ""))
    ensure_state_dir(state_dir)
    old, db = os.umask(0o077), sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        if not exists:
            db.execute("PRAGMA auto_vacuum = INCREMENTAL")  # 必须在建表之前设
        for pragma in ("journal_mode = WAL", "secure_delete = ON", "busy_timeout = 10000"):
            db.execute("PRAGMA " + pragma)
        for i in range(db.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS)):
            with tx(db):
                for stmt in filter(str.strip, MIGRATIONS[i].split(";")):
                    db.execute(stmt)
                if i == 0:
                    db.execute("INSERT INTO meta(k, v) VALUES('installed_at', ?)", (repr(clock.now()),))
                db.execute("PRAGMA user_version = %d" % (i + 1))
        if not exists:
            with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                f.write("%.3f\n" % clock.now())
        fix_perms(state_dir)
        quick_check(db, clock)
    except (sqlite3.DatabaseError, StoreError) as e:
        db.close()
        raise e if isinstance(e, StoreError) else StoreError("数据库打不开：%s" % e)
    finally:
        os.umask(old)
    return db

def quick_check(db, clock, force=False):
    """每 6 小时（或 force）跑一次 PRAGMA quick_check；不过就抛 StoreError。"""
    try:
        last = float(get_meta(db, "last_quick_check", 0))
        if force or not clock.now() - last < QUICK_CHECK_EVERY_S:
            rows = [r[0] for r in db.execute("PRAGMA quick_check").fetchall()]
            if rows != ["ok"]:
                raise StoreError("quick_check 不通过：%s" % "; ".join(rows)[:300])
            set_meta(db, "last_quick_check", clock.now())
    except sqlite3.DatabaseError as e:
        raise StoreError("quick_check 失败：%s" % e)
    return True

@contextlib.contextmanager
def tx(db):
    """写事务。BEGIN IMMEDIATE 先拿写锁，CLI 和 tick 并发时一方等另一方，不会两边各写一半。"""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")

def get_meta(db, k, default=None):
    return (db.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone() or [default])[0]
def set_meta(db, k, v):
    db.execute("INSERT INTO meta(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, str(v)))
def installed_at(db):
    return float(get_meta(db, "installed_at", 0))
def record_mode(db, mode, now, by, note=""):
    with tx(db):
        db.execute("INSERT INTO mode_log(mode, at, by, note) VALUES(?, ?, ?, ?)", (mode, now, by, note))

def current_mode(db, cfg):
    """库里最近一次切换记录说了算；没有记录时用配置里的 mode，但配置写 live 不算数，按 dry-run。"""
    row = db.execute("SELECT mode FROM mode_log ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row else (cfg.standin.mode if cfg.standin.mode in ("dry-run", "notify") else "dry-run")

@contextlib.contextmanager
def tick_lock(state_dir):
    """整轮持有的单实例锁。拿不到抛 Busy。锁文件里写 pid 只为排障时看，判断不靠它。"""
    if fcntl is None and msvcrt is None:
        raise RuntimeError("当前平台不支持单实例文件锁")
    ensure_state_dir(state_dir)
    fd = os.open(os.path.join(state_dir, "tick.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    locked = False
    try:
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b"\n")  # 先保证至少 1 字节，避免空文件上字节区间锁行为不一致
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            locked = True
        except OSError as e:
            if fcntl is None or e.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise Busy()
            raise
        buf = ("%-16d\n" % os.getpid()).encode()
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, buf)
        with contextlib.suppress(OSError):
            os.ftruncate(fd, len(buf))
        yield fd
    finally:
        if locked and fcntl is None and msvcrt is not None:
            with contextlib.suppress(OSError):
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)  # 关闭即释放文件锁

def purge(db, retention_days, now):
    """过期原文置空（哈希和长度留着对账去重；还锁着的会话的 outbox 不清），删已结束的旧运行记录，再增量回收。"""
    where = {"messages": "ts < ? AND status != 'new'",
             "outbox": "updated_at < ? AND id NOT IN (SELECT outbox_id FROM chat_locks)",
             "drafts": "created_at < ?", "notices": "created_at < ?"}
    cut = now - retention_days * 86400
    with tx(db):  # 过了保留期还没发的通知（含别人消息的摘要）不再发，正文一样清空
        db.execute("UPDATE notices SET state = 'dropped' WHERE state IN ('queued', 'digest') AND created_at < ?", (cut,))
        counts = {t: db.execute("UPDATE %s SET text = NULL WHERE text IS NOT NULL AND %s" % (t, w), (cut,)).rowcount
                  for t, w in where.items()}
        counts["runs"] = db.execute("DELETE FROM runs WHERE started < ? AND ended IS NOT NULL", (cut,)).rowcount
    db.execute("PRAGMA incremental_vacuum")
    return counts

def normalize_text(s):
    """统一换行、行内连续空白压成一个空格、去掉首尾空行。飞书读回时偶尔改空白；读回比对、对账、批准票据共用这个口径。"""
    s = str(s or "").replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    return "\n".join(re.sub(r"[ \t　]+", " ", ln).strip() for ln in s.split("\n")).strip()

def text_hash(s):
    return hashlib.sha256(normalize_text(s).encode("utf-8")).hexdigest()

_SECRET_RES = [re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
               re.compile(r"\b(sk|rk|pk|ghp|gho|ghs|xox[abprs])[-_][A-Za-z0-9_-]{12,}"),
               re.compile(r"\b(?:u|t)-[A-Za-z0-9_-]{20,}"),
               re.compile(r"(?i)\b(bearer|authorization)[:\s]+[A-Za-z0-9._~+/=-]{12,}"),
               re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd|access[_-]?key)\b\s*[=:]\s*\S{6,}"),
               re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
               re.compile(r"\b[0-9a-fA-F]{40,}\b")]

def redact(text, limit=4096):
    """先截到 limit 再按密钥形态替换成 [REDACTED]。工人 stderr 写日志前必须过这一步。"""
    return functools.reduce(lambda s, rx: rx.sub("[REDACTED]", s), _SECRET_RES, str(text or "")[:limit])

def log_event(state_dir, now, event, tz=None, **fields):
    """追加一行到 logs/YYYY-MM-DD.jsonl（日期按 tz，缺省 UTC）。传了正文类字段直接报错，防止误记。"""
    if bad := sorted({"text", "body", "prompt", "content"} & set(fields)):
        raise ValueError("log_event 不记正文：%s" % "、".join(bad))
    ensure_state_dir(state_dir)
    logs = os.path.join(state_dir, "logs")
    path = os.path.join(logs, "%s.jsonl" % datetime.datetime.fromtimestamp(now, tz or datetime.timezone.utc).date())
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
        print(json.dumps({"t": round(now, 3), "event": event, **fields}, ensure_ascii=False, sort_keys=True), file=f)
    return path
