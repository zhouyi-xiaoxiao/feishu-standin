"""静默升级：程序目录是 git 检出时，跟上 origin 远端的发布标签（vX.Y.Z）。

管：判断能不能升、取标签、只快进、升级后用新代码跑 selfcheck、不过就回滚并记成坏标签、做到一半被打断的下次收拾、结果记进库给 status 看。
不管：标签可不可信（等于你克隆的那个远端可不可信，没有签名校验）。永不降级、永不换远端、不覆盖没提交给 git 的文件；
git 调用不经 shell、带超时、不弹交互、不跑仓库里的钩子。
"""

import contextlib, hashlib, json, os, re, shlex, shutil, signal, subprocess, sys

from . import __version__, notify, outbox, store, worker

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 程序目录（./standin 所在）
TAG_RE = re.compile(r"v(\d{1,6})\.(\d{1,6})\.(\d{1,6})")
NS = "refs/standin-update/"  # origin 的标签取到这里（强制覆盖、随 origin 删除），不碰本地 refs/tags
FETCH_S, GIT_S, CHECK_S = 60, 30, 180  # 自检没过这一版就不再试，所以给足时间，免得好版本只因为机器慢被记成坏的
WRITE_S, TERM_S = 120, 5  # 会写工作区的 git 命令多给点时间：写到一半被停最麻烦；超时先 SIGTERM，等这么久再 SIGKILL
WHY = {"auto_off": "auto = off", "interval": "还没到检查间隔", "not_git": "程序目录不是 git 检出（下载压缩包装的不会自动升级）",
       "no_git": "找不到 git 命令", "no_origin": "没有 origin 远端", "detached": "不在分支上（游离 HEAD）", "head": "读不出当前提交",
       "dirty": "被跟踪的文件有本地改动", "busy": "有在途的发送或在跑的工人", "fetch": "取标签失败", "merge": "快进失败，已退回原来的提交",
       "not_descendant": "新标签不是当前提交的后代，只做快进", "clash": "新版本要放的文件和你本地没提交的文件同名，不覆盖",
       "pending": "上次自动升级还没做完，下一轮会接着收拾；要你处理的写在 ./standin status 里"}

def _git(root, *args, timeout=GIT_S):
    """不经 shell、带超时、不弹交互：脱离控制终端（ssh 要口令、问主机指纹时直接失败），超时连子进程（ssh 等）一起杀。
    先 SIGTERM：git 收到它会删掉自己的 .lock 文件；直接 SIGKILL 会把锁留下，之后每条 git 命令都失败（Windows 上只有 taskkill /F，做不到这一步）。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # 环境里的 GIT_DIR 之类不能把操作引到别处
    env.update(GIT_TERMINAL_PROMPT="0", SSH_ASKPASS_REQUIRE="never")
    null_hooks = "NUL" if os.name == "nt" else "/dev/null"
    p = None
    try:
        p = subprocess.Popen(["git", "-c", "core.hooksPath=" + null_hooks, "-C", root, *args], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                             errors="replace", env=env, **worker.popen_group_kw())
        out = p.communicate(timeout=timeout)[0]
        return p.returncode, out.strip()
    except (OSError, subprocess.SubprocessError):  # 含超时：git 和它起的 ssh 等在同一个进程组里，一起杀掉
        with contextlib.suppress(OSError, AttributeError):
            if p is not None:
                worker._killpg(p.pid, signal.SIGTERM)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(TERM_S)
                worker._killpg(p.pid, worker.SIGKILL)
                p.communicate()
    return 1, ""

def version_of(root):
    """程序目录里那份代码的版本号；读不出时用正在运行的版本。"""
    try:
        with open(os.path.join(root, "src", "standin", "__init__.py"), encoding="utf-8") as f:
            return re.search(r'__version__ = "([^"]+)"', f.read()).group(1)
    except (OSError, AttributeError):
        return __version__

def code_of(root):
    """程序目录里那份代码、自带词表和提示词的指纹；读不出、少了提示词返回 None。src/standin 下加了新的子目录要写进来。
    点开头的（编辑器、系统留下的）和 prompts 里程序不读的文件不算。"""
    h, top = hashlib.sha256(), os.path.join(root, "src", "standin")
    try:
        files = [os.path.join(d, n) for d in ("", "data") for n in sorted(os.listdir(os.path.join(top, d)))
                 if n.endswith((".py", ".txt")) and not n.startswith(".")]
        for name in files + [os.path.join("prompts", n) for n in worker.PROMPTS]:
            with open(os.path.join(top, name), "rb") as f:
                h.update(b"%s %s\n" % (name.encode(), hashlib.sha256(f.read()).hexdigest().encode()))
    except OSError:
        return None
    return h.hexdigest()

LOADED = code_of(ROOT)  # 这个进程启动时磁盘上的代码，也就是它载入的那份
IN_PLACE = os.path.dirname(os.path.abspath(__file__)) == os.path.join(ROOT, "src", "standin")  # 是不是从程序目录里跑的，只看路径

def code_state():
    """拿磁盘上的代码和这个进程载入的比。same：同一份；moved：不是同一份了（启动时可能正好新旧文件混着，后来别处收拾好了，
    版本号不一定看得出来）；unreadable：现在读不出。程序不是从 src/standin 下跑的没法比，当 same。"""
    if not IN_PLACE:
        return "same"
    now = code_of(ROOT)
    return "unreadable" if now is None else "same" if now == LOADED else "moved"

def _ver(s):
    m = TAG_RE.fullmatch(s)
    return tuple(map(int, m.groups())) if m else None

def _blocked(root, db, cfg):
    """升级前提，返回不满足的那一条（WHY 的键），都满足返回 None。"""
    if not shutil.which("git"):
        return "no_git"
    rc, top = _git(root, "rev-parse", "--show-toplevel")
    if rc or os.path.realpath(top) != os.path.realpath(root):  # 程序目录必须就是仓库根，不去动外层别人的仓库
        return "not_git"
    for why, args in (("no_origin", ("remote", "get-url", "origin")), ("detached", ("symbolic-ref", "-q", "HEAD"))):
        if _git(root, *args)[0]:
            return why
    if any(_git(root, "status", "--porcelain", "--untracked-files=no")):  # 读不出也算有改动
        return "dirty"
    if db.execute("SELECT 1 FROM outbox WHERE state IN (%s) UNION SELECT 1 FROM approvals WHERE state = 'open'"
                  % outbox._q(len(outbox.OPEN_STATES)), outbox.OPEN_STATES).fetchone() or _workers(db):
        return "busy"

def _workers(db):
    for (pgid,) in db.execute("SELECT pgid FROM runs WHERE ended IS NULL AND pgid IS NOT NULL").fetchall():
        if worker.group_alive(pgid):
            return True
    return False

def run(root, db, cfg, clock, check=False, python=None):
    """现在就查（check 为真只查不动）。返回 {"result": updated | available | rolled_back | rollback_failed | skipped | none,
    "why", "from", "to", "note"}。上次升级做到一半（update_pending 还在）就先收拾那次。
    hold 为真：程序目录停在没过自检（或还没跑成自检）的版本上，或者新旧文件混着，调用方这一轮不派工人、不发送。
    restart 为真：刚从那种状态退回旧版，但这个进程载入的还是退回之前的代码，调用方结束这一轮，下一轮用旧版代码。"""
    now, cur, python = clock.now(), version_of(root), python or sys.executable
    if store.get_meta(db, "update_pending"):
        if check:  # 只查不动：不收拾，也不记结果，免得盖掉 status 里写的处理办法
            return {"result": "skipped", "why": "pending", "from": cur, "to": None}
        res = _recover(root, db, cfg, now, python, cur)
        if not store.get_meta(db, "update_pending"):  # 停下来时通知过的，收拾好了说一声；没通知过就什么都不发
            notify.alert(db, now, "update_stuck", False, "上次没做完的自动升级收拾好了，恢复照常运行")
        return res
    res = {"result": "skipped", "why": _blocked(root, db, cfg), "from": cur, "to": None}
    if res["why"] != "busy" and not check:  # 在途发送一结束就该再试；其余原因按间隔再看。只查（--check）不算，免得推迟自动升级
        store.set_meta(db, "update_checked_at", now)
    if res["why"] in ("no_git", "not_git", "no_origin") or res["why"] and not check:
        return _note(db, now, res)
    if _git(root, "fetch", "--quiet", "--prune", "--no-tags", "origin", "+refs/tags/*:%s*" % NS, timeout=FETCH_S)[0]:
        return _note(db, now, dict(res, why="fetch"))
    bad = set((store.get_meta(db, "update_bad_tags") or "").split())
    tags = sorted((t for t in _git(root, "for-each-ref", "--format=%(refname:lstrip=2)", NS)[1].splitlines()
                   if _ver(t) and t not in bad and _ver(t) > (_ver("v" + cur) or (0, 0, 0))), key=_ver, reverse=True)
    sha = {t: _git(root, "rev-parse", "--verify", "--quiet", "%s%s^{commit}" % (NS, t))[1] for t in tags}
    tag = next((t for t in tags if sha[t] and not _git(root, "merge-base", "--is-ancestor", "HEAD", sha[t])[0]), None)
    passed, sha = tags[:tags.index(tag)] if tag else tags, sha.get(tag)  # 从高到低取第一个是后代的；跳过的写进 note
    res.update(to=tag and tag[1:], why=None if tag or not passed else "not_descendant", note=" ".join(passed) and
               "跳过了不是当前提交后代的 %s" % " ".join(passed), result="available" if tag else "skipped" if passed else "none")
    if not tag or check:
        return _note(db, now, res)
    rc, old = _git(root, "rev-parse", "--verify", "HEAD")
    rc2, added = _git(root, "diff", "-z", "--name-only", "--no-renames", "--diff-filter=A", "HEAD", sha)
    clash = [f for f in added.split("\0") if f and os.path.lexists(os.path.join(root, f))]
    if clash:  # 不说的话会一直停在旧版。每个新版本只说一次；旧版照常运行，不算紧急
        notify.enqueue(db, now, "alert", "update_clash:" + tag, "自动升级到 %s 没有做：新版本要放的文件，你本地已经有同名的，没有覆盖：%s%s。不是你建的，就是上次升级中断留下的，删掉它；是你自己的，先移到别处。挪开以后，下次检查时会再升；现在的版本照常运行" % (
            tag[1:], "、".join(clash[:5]), "，共 %d 个" % len(clash) if len(clash) > 5 else ""))
    if rc or rc2 or not old or clash:  # 被 .gitignore 忽略的本地文件（例如配置）git 会直接覆盖，先拦下
        return _note(db, now, dict(res, result="skipped", why="clash" if clash else "head", note="、".join(clash[:5])))
    store.set_meta(db, "update_pending", json.dumps([old, tag, sha]))  # 中途被杀，下次启动认得出这次没做完
    if _git(root, "merge", "--ff-only", "--quiet", sha, timeout=WRITE_S)[0]:
        return _rollback(root, db, cfg, now, dict(res, result="skipped", why="merge"), old, tag, sha, False)
    return _verify(root, db, cfg, now, python, res, old, tag, sha)

def _verify(root, db, cfg, now, python, res, old, tag, sha):
    """用新代码跑自检：过了记升级、不发通知；不过就回滚并记坏标签。"""
    if not _selfcheck(root, cfg, python):
        return _rollback(root, db, cfg, now, dict(res, result="rolled_back"), old, tag, sha, True)
    db.execute("DELETE FROM meta WHERE k = 'update_pending'")
    store.log_event(cfg.state_dir, now, "update", old=res["from"], new=tag[1:])
    return _note(db, now, dict(res, result="updated", to=tag[1:]))

def _rollback(root, db, cfg, now, res, old, tag, sha, bad):
    """回到 old（只在 HEAD 是 old 或新标签时调；被跟踪的文件升级前是干净的，所以 reset --hard 安全）。核对返回码和结果。"""
    if bad:  # 坏标签不再试。先记再退：退到一半被杀，下次启动凭它接着退
        store.set_meta(db, "update_bad_tags", " ".join(sorted({tag, *(store.get_meta(db, "update_bad_tags") or "").split()})))
    rc, head = _git(root, "reset", "--quiet", "--hard", old, timeout=WRITE_S)[0], _git(root, "rev-parse", "HEAD")[1]
    ok = not rc and head == old
    db.execute("DELETE FROM meta WHERE k = 'update_pending' AND ?", (ok and _sweep(root, old, sha),))  # 没退干净就留着标记：下次启动再试
    if not ok:  # 文件和旧版一样的（例如只是留着锁）照常运行；停住时按状态通知，免得被同一标签以前的通知挡掉
        res = dict(res, result="rollback_failed", hold=head != old or _git(root, "diff", "--quiet", old)[0] != 0)
        text = "自动升级到 %s 失败，而且没能退回原来的版本。修法：确认没有别的 git 在跑，删掉 .git/index.lock（有的话），下一轮会自己退回；没有这个文件还退不了的，停掉 standin 再运行 git -C %s reset --hard %s%s" % (
            tag[1:], shlex.quote(root), old, "。退回之前不派工人、不发送" if res["hold"] else "")
        if res["hold"]:
            notify.alert(db, now, "update_stuck", True, text)
        else:
            notify.enqueue(db, now, "alert", "update_bad:%s:False" % tag, text, urgent=True)
    elif bad:
        notify.enqueue(db, now, "alert", "update_bad:%s:True" % tag, "自动升级到 %s 后自检没过，已退回 %s，这个版本不再试。详情见 ./standin status" % (
            tag[1:], res["from"]), urgent=True)
    store.log_event(cfg.state_dir, now, "update_rollback", old=res["from"], new=tag[1:], ok=ok)
    return _note(db, now, res)

def _sweep(root, old, sha):
    """退回旧版以后，清掉这次升级写出来的新文件（旧版没有，内容和新版一样或还是空的）：reset 不管它们，留着会挡住以后每一次升级。
    升级前核对过这些位置没有文件；内容对不上的不动（后来别人写的，或只写了一半的）。
    git 没跑成（超时等）返回 False，下次再清；128 是 git 说做不了（例如那个提交已经不在本机），再试也没用，不算。"""
    rc, added = _git(root, "diff", "-z", "--name-only", "--no-renames", "--diff-filter=A", old, sha)
    done = rc in (0, 128)
    for f in added.split("\0") if not rc else ():
        path = os.path.join(root, f)
        if f and os.path.isfile(path) and not os.path.islink(path):
            (rc1, mine), (rc2, new) = _git(root, "hash-object", "--", f), _git(root, "rev-parse", sha + ":" + f)
            if not os.path.getsize(path) or not rc1 and not rc2 and mine == new:
                with contextlib.suppress(OSError):
                    os.remove(path)
            elif 1 in (rc1, rc2):
                done = False
    return done

def _edited(root, old, new):
    """工作区里内容既不是旧版也不是新版的文件（用户改的、删的、git add 的，或写到一半的）；还停在旧版的、新版才有而还没写出来的不算。读不出返回 None。"""
    outs = [_git(root, "diff", "-z", "--name-only", "--no-renames", *a) for a in ((new,), (old,), ("--diff-filter=A", old, new))]
    if any(rc for rc, _ in outs):
        return None
    vs_new, vs_old, added = (set(out.split("\0")) - {""} for _, out in outs)
    return sorted(f for f in vs_new & (vs_old | added) if f not in added or os.path.lexists(os.path.join(root, f))
                  and _git(root, "hash-object", "--", f) != (0, _git(root, "rev-parse", new + ":" + f)[1]))  # 索引还停在旧版时，写好了的新文件也会被 diff 列出来

def _recover(root, db, cfg, now, python, cur):
    """上次升级没做完就断了。HEAD 已是新标签：自检没过、正在退的接着退，否则把工作区对齐到它、补跑自检；还在原来的提交就把工作区退回原样；
    被人挪走了就只清标记。用户改过文件或 git 读不出来：停下来，不派工人、不发送，通知一次。"""
    old, tag, sha = json.loads(store.get_meta(db, "update_pending"))
    was = re.search(r'__version__ = "([^"]+)"', _git(root, "show", old + ":src/standin/__init__.py")[1])  # 磁盘上可能已经是新版的版本号
    (rc, head), res = _git(root, "rev-parse", "HEAD"), {"result": "skipped", "why": "merge", "from": was.group(1) if was else cur, "to": tag[1:]}
    mixed = head != old or _git(root, "diff", "--quiet", old)[0] != 0  # 启动时载入的可能不是完整的旧版代码

    def back(res, bad):
        out = _rollback(root, db, cfg, now, res, old, tag, sha, bad)
        return dict(out, restart=True) if mixed and not out.get("hold") else out
    if head in (sha, old) and tag in (store.get_meta(db, "update_bad_tags") or "").split():  # 这时和两版都不一样的文件是退到一半的，不是用户改的
        return back(dict(res, result="rolled_back"), True)
    if rc or head == sha:  # HEAD 到了不等于文件都写完了：不对齐就会拿旧文件过自检，还记成已升级
        mine = None if rc else _edited(root, old, sha)
        if mine is None or mine:  # 中断以后用户自己改过文件：不覆盖，留着标记，等用户处理完再接着做
            notify.alert(db, now, "update_stuck", True, "自动升级到 %s 没做完，新版本还没通过自检，先不派工人、不发送。%s。处理办法见 ./standin status" % (
                tag[1:], "这些文件你改过，或者只写了一半：" + "、".join(mine[:5]) if mine else "git 读不出程序目录的状态，下一轮再试"))
            return _note(db, now, dict(res, why="dirty", hold=True, note="上次升级没做完，处理好之前不派工人、不发送；这些文件和新旧两版都不一样（你改过，或只写了一半），没有动它们：%s%s。要留的先另存，再 git checkout "
                                       "HEAD -- 文件名（报找不到的，新版里没有它，直接移走），下次启动接着升" % (
                                           "、".join(mine[:5]), "，共 %d 个" % len(mine) if len(mine) > 5 else "")
                                       if mine else "上次升级没做完，git 读不出程序目录的状态，读得出之前不派工人、不发送"))
        if _git(root, "reset", "--quiet", "--hard", sha, timeout=WRITE_S)[0]:
            return back(res, False)
        out = _verify(root, db, cfg, now, python, res, old, tag, sha)
        return dict(out, restart=True) if out["result"] == "rolled_back" else out
    if head == old:
        return back(res, False)
    db.execute("DELETE FROM meta WHERE k = 'update_pending'")
    return _note(db, now, res)

def _selfcheck(root, cfg, python):
    """用新代码跑一次 selfcheck：导入全部模块、读配置、只读打开库核对库版本，不联网。退出码 0 且输出 ok 才算过。"""
    try:
        p = subprocess.run([python, os.path.join(root, "standin"), "--config", cfg.path, "selfcheck"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=CHECK_S, stdin=subprocess.DEVNULL,
                           **worker.popen_group_kw())
        return p.returncode == 0 and json.loads(p.stdout.strip().splitlines()[-1]).get("ok") is True
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, AttributeError):
        return False

def _note(db, now, res):  # 把这次的结果记进库，./standin status 显示
    store.set_meta(db, "update_note", json.dumps(dict(res, at=now), ensure_ascii=False))
    return res

def auto(db, cfg, clock, say=lambda s: None, root=None):
    """每轮 tick 开头调：auto = on 且间隔到了才查。升级了返回 result = updated，调用方结束这一轮；hold 见 run。"""
    pending = store.get_meta(db, "update_pending")  # 上次没做完的不管开关和间隔，先收拾
    if not pending and (not cfg.update.auto or os.environ.get("STANDIN_AUTO_UPDATE") == "off"):
        return {"result": "skipped", "why": "auto_off"}
    if not pending and clock.now() - float(store.get_meta(db, "update_checked_at", 0) or 0) < cfg.update.interval_h * 3600:
        return {"result": "skipped", "why": "interval"}
    res = run(root or ROOT, db, cfg, clock)
    say("自动升级：%s" % describe(res))
    return res

def describe(res):
    r, why = res.get("result"), WHY.get(res.get("why"), res.get("why"))
    return {"updated": "已自动升级到 %s（原来是 %s）" % (res.get("to"), res.get("from")),
            "available": "有新版本 %s（现在是 %s）" % (res.get("to"), res.get("from")),
            "rolled_back": "升级到 %s 后自检没过，已退回 %s" % (res.get("to"), res.get("from")),
            "rollback_failed": "升级到 %s 失败，没能退回 %s：确认没有别的 git 在跑，删掉 .git/index.lock（有的话），下一轮会再退" % (res.get("to"), res.get("from")),
            "none": "已是最新（%s）" % res.get("from")}.get(r, "跳过：%s" % why) + ("（%s）" % res["note"] if res.get("note") else "")
