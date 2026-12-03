"""定时服务：生成 launchd plist、systemd 用户定时器、cron 行，并在 --apply 时写入和加载。

管：默认只打印，--apply 才写入并加载；PATH、HOME、USER 写全（取当前进程的值，因为定时服务的环境很干净，找不到飞书命令行和代理是最常见的「装了不跑」）；卸载。不管：服务环境里能不能真的找到命令（doctor 查）。
"""

import os, pathlib, plistlib, shlex, shutil, subprocess, sys

KINDS, LABEL, UNIT = ("launchd", "systemd", "cron"), "io.github.standin", "standin"
ENTRY = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "standin")

def detect_kind():
    return "launchd" if sys.platform == "darwin" else "systemd" if shutil.which("systemctl") else "cron"
def _marker(cfg):
    return "# feishu-standin " + cfg.path.replace("%", "\\%")  # cron 里 % 是换行，整行都要转义

def render(cfg, kind, entry, python, environ):
    """返回 [(目标路径或 'crontab', 内容)]。entry 是 ./standin 的绝对路径。"""
    env = {k: environ.get(k, "") for k in ("PATH", "HOME", "USER")}
    home = environ.get("HOME") or os.path.expanduser("~")
    argv, every = [python, entry, "--config", cfg.path, "tick"], cfg.standin.tick_interval_s
    if kind == "launchd":
        plist = dict(Label=LABEL, ProgramArguments=argv, StartInterval=every, RunAtLoad=True, EnvironmentVariables=env,
                     WorkingDirectory=cfg.state_dir, StandardOutPath=os.path.join(cfg.logs_dir, "service.out"),
                     StandardErrorPath=os.path.join(cfg.logs_dir, "service.err"))
        return [(os.path.join(home, "Library", "LaunchAgents", LABEL + ".plist"), plistlib.dumps(plist).decode())]
    if kind == "systemd":
        d = os.path.join(home, ".config", "systemd", "user")
        envs = "\n".join("Environment=%s" % _sd_quote("%s=%s" % kv) for kv in env.items())
        svc = ("[Unit]\nDescription=feishu-standin tick\n\n[Service]\nType=oneshot\n%s\nWorkingDirectory=%s\n"
               "ExecStart=%s\n" % (envs, cfg.state_dir.replace("%", "%%"), " ".join(_sd_quote(a) for a in argv)))
        timer = ("[Unit]\nDescription=feishu-standin every %ds\n\n[Timer]\nOnBootSec=60\n"
                 "OnUnitActiveSec=%d\nAccuracySec=5\n\n[Install]\nWantedBy=timers.target\n" % (every, every))
        return [(os.path.join(d, UNIT + ".service"), svc), (os.path.join(d, UNIT + ".timer"), timer)]
    if kind == "cron":
        when = "* * * * *" if (n := max(1, round(every / 60))) == 1 else "*/%d * * * *" % n  # cron 最细一分钟
        cmd = "cd %s && %s %s >> %s 2>&1" % (
            shlex.quote(cfg.state_dir), " ".join("%s=%s" % (k, shlex.quote(v)) for k, v in env.items()),
            shlex.join(argv), shlex.quote(os.path.join(cfg.logs_dir, "cron.log")))
        return [("crontab", "%s %s %s" % (when, cmd.replace("%", "\\%"), _marker(cfg)))]
    raise ValueError("不认识的服务类型：%s（可选 %s）" % (kind, "、".join(KINDS)))

def _sd_quote(s):
    s = s.replace("%", "%%")  # systemd 的引号规则和 shell 不同；% 是它的占位符，要写成 %%
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"') if any(c in s for c in ' "\\\'') else s

def _run(argv, stdin=None):  # 测试替换它，避免真的去动本机服务。返回 (退出码, 输出)
    try:
        p = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=30)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)

def _crontab_without(cfg):
    rc, cur = _run(["crontab", "-l"])
    return [ln for ln in (cur.splitlines() if rc == 0 else []) if not ln.endswith(_marker(cfg))]  # 没有时 -l 非 0
def _plan(cfg, kind, out, environ):
    kind = kind or detect_kind()
    return out or sys.stdout, kind, render(cfg, kind, ENTRY, sys.executable, os.environ if environ is None else environ)

def install(cfg, kind=None, apply=False, out=None, environ=None):
    """打印要写的内容；apply=True 才写入并加载。返回退出码。"""
    out, kind, files = _plan(cfg, kind, out, environ)
    out.write("".join("---- %s ----\n%s\n" % (path, content.rstrip("\n")) for path, content in files))
    if not apply:
        out.write("\n以上只是预览，什么都没写。确认后加 --apply 写入并加载。\n")
        return 0
    os.makedirs(cfg.logs_dir, mode=0o700, exist_ok=True)
    for path, content in (files if kind != "cron" else ()):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pathlib.Path(path).write_text(content, encoding="utf-8")
    if kind == "cron":
        steps = [(["crontab", "-"], "\n".join(_crontab_without(cfg) + [files[0][1]]) + "\n")]
    elif kind == "launchd":
        _run(["launchctl", "bootout", "gui/%d" % os.getuid(), files[0][0]])  # 旧的先卸，失败说明本来没装
        steps = [(["launchctl", "bootstrap", "gui/%d" % os.getuid(), files[0][0]], None)]
    else:
        steps = [(["systemctl", "--user", "daemon-reload"], None),
                 (["systemctl", "--user", "enable", "--now", UNIT + ".timer"], None)]
    rc = _steps(steps, out)
    if rc == 0 and kind == "systemd":
        out.write("提示：要在你没登录时也跑，运行 loginctl enable-linger %s\n" % os.environ.get("USER", "$USER"))
    return rc

def uninstall(cfg, kind=None, apply=False, out=None, environ=None):
    out, kind, files = _plan(cfg, kind, out, environ)
    targets = [p for p, _ in files if p != "crontab"]
    out.write("将移除：%s\n" % ("crontab 里带「%s」的那一行" % _marker(cfg) if kind == "cron" else "、".join(targets)))
    if not apply:
        out.write("以上只是预览，什么都没动。确认后加 --apply。\n")
        return 0
    steps = ([(["crontab", "-"], "\n".join(_crontab_without(cfg)) + "\n")] if kind == "cron" else
             [(["launchctl", "bootout", "gui/%d" % os.getuid(), targets[0]], None)] if kind == "launchd" else
             [(["systemctl", "--user", "disable", "--now", UNIT + ".timer"], None)])
    rc = _steps(steps, out, tolerate=kind != "cron")  # 本来就没加载时卸载命令会报错，不算失败
    for p in filter(os.path.exists, targets):
        os.remove(p)
    if kind == "systemd":
        _run(["systemctl", "--user", "daemon-reload"])
    return rc

def _steps(steps, out, tolerate=False):
    for argv, stdin in steps:
        rc, msg = _run(argv, stdin)
        out.write("$ %s -> %d\n" % (" ".join(argv), rc) + ("" if rc == 0 or tolerate else msg.strip()[:500] + "\n"))
        if rc != 0 and not tolerate:
            return 1
    return 0

def installed(cfg, kind=None):
    """doctor 用：服务文件或 crontab 行在不在（不判断是否真在跑，心跳由 last_tick 判断）。"""
    _, kind, files = _plan(cfg, kind, None, None)
    if kind == "cron":
        return (r := _run(["crontab", "-l"]))[0] == 0 and any(ln.endswith(_marker(cfg)) for ln in r[1].splitlines())
    return all(os.path.exists(p) for p, _ in files)
