"""测试基类：临时 HOME、临时状态目录、假时钟、假飞书世界，并把假命令行接进配置。

默认走进程内快路径（standin.lark.default_runner 换成 fakelark.inproc_runner），
单次调用不起子进程；要验证真实子进程路径的测试把 use_subprocess 设为 True。
两条路径共用同一份 fakelark.main，行为和 calls.jsonl 记录一致。
"""

import contextlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from standin import clock as clockmod  # noqa: E402
from standin import config as configmod  # noqa: E402
from standin import lark as larkmod  # noqa: E402
from standin import store, worker  # noqa: E402
from world import BOT_CHAT, FAKE_LARK, OWNER_ID, World, fakelark  # noqa: E402

FAKE_AGENT = os.path.join(HERE, "fake_agent", "agent")
START = 1_780_000_000.0  # 一个固定的「现在」，所有测试从这里开始拨
ENTRY = os.path.join(ROOT, "standin")
# macOS 的每用户临时目录上文件元数据操作可能很慢（安全软件逐个检查）；/tmp 通常快得多，mkdtemp 仍是 700 权限
TEST_TMP = os.environ.get("STANDIN_TEST_TMPDIR") or ("/tmp" if os.path.isdir("/tmp") else None)

BASE_CONFIG = {
    "standin": {"lark_cmd": None, "lark_profile": "standin", "state_dir": None, "timezone": "UTC",
                "language": "zh", "lark_timeout_s": "60"},  # 只是上限：很忙的机器上假命令行冷启动也可能要好几秒
    "owner": {"name": "小周", "open_id": OWNER_ID, "bot_chat_id": BOT_CHAT},
    "reply": {},
    "agent": {"runtime": "command", "command": None,
              "env_passthrough": "FAKE_AGENT_SCRIPT FAKE_AGENT_STATE FAKE_AGENT_CALLS PYTHONDONTWRITEBYTECODE"},
    "owner_aware": {},
    "update": {"auto": "off"},  # 测试里绝不碰真实仓库；静默升级的测试用临时目录里的本地仓库
}


def make_ready(tmp, name="ready"):
    path = os.path.join(tmp, name)
    if hasattr(os, "mkfifo"):
        os.mkfifo(path)
    return path


def wait_ready(path, timeout=180.0):
    """等假代理挂住后写来的那一行；到时间还没来就算这条测试不过。"""
    ln, end = "", time.monotonic() + timeout
    if hasattr(os, "mkfifo"):
        # 打开 FIFO 会一直等到有人来写；假代理没起来时到点自己写一下，免得整套测试卡死
        guard = threading.Timer(timeout, lambda: open(path, "w").close())
        guard.daemon = True
        guard.start()
        try:
            with open(path) as f:
                ln = f.readline()
        finally:
            guard.cancel()
    else:
        while not ln and time.monotonic() < end:
            time.sleep(0.05)
            if os.path.isfile(path):
                with open(path) as f:
                    ln = f.readline()
    if not ln:
        raise AssertionError("等了 %d 秒，假代理还没挂住" % timeout)
    return ln


def read_pids(path):
    """假代理挂住以后写下的进程号（自己和孙进程）；还没写就是空的。"""
    with contextlib.suppress(OSError), open(path) as f:
        return [int(p) for p in f.read().split()]
    return []


def gone(pid, within=5.0):
    """进程不在了；已经死了、只等收尸的僵尸也算。刚被杀的要过一会儿才退干净，等几秒；没被杀的假代理会睡 10 分钟，不会误判。"""
    end = time.monotonic() + within
    while True:
        dead = not worker.group_alive(pid) if os.name == "nt" else subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()[:1] in ("", "Z", "X", "E")
        if dead or time.monotonic() > end:
            return dead
        time.sleep(0.05)


class StandinTestCase(unittest.TestCase):
    use_subprocess = False

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="standin-test-", dir=TEST_TMP)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.state_dir = os.path.join(self.home, ".standin")
        self.ini_path = os.path.join(self.tmp, "standin.ini")
        self.world = World.create(self.tmp, now=START)
        self.clock = clockmod.FakeClock(START)
        env = {"HOME": self.home, "USERPROFILE": self.home, "FAKE_LARK_WORLD": self.world.path,
               "STANDIN_CONFIG": self.ini_path,
               "FAKE_AGENT_STATE": os.path.join(self.tmp, "agent.state"),
               "FAKE_AGENT_CALLS": os.path.join(self.tmp, "agent.calls.jsonl"), "STANDIN_AUTO_UPDATE": "off",
               # 苹果自带的 Python 把标准库的字节码缓存写进 HOME；这里每个用例的 HOME 都是新的，
               # 不关掉的话假代理每起一次多写四十来个小文件，盘忙的时候要几十秒
               "PYTHONDONTWRITEBYTECODE": "1"}
        self._env = mock.patch.dict(os.environ, env)
        self._env.start()
        for k in ("STANDIN_TEST_CRASH_AT", "STANDIN_TEST_NOW", "FAKE_LARK_CALLS", "FAKE_AGENT_SCRIPT"):
            os.environ.pop(k, None)
        self._saved_runner = larkmod.default_runner
        if not self.use_subprocess:
            larkmod.default_runner = fakelark.inproc_runner
        self.aming = self.world.add_p2p("ou_fake_aming", "阿明")

    def tearDown(self):
        larkmod.default_runner = self._saved_runner
        fakelark.close_cached()
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- 配置 ----

    def ini_text(self, **over):
        """over 用「节__键」写，例如 reply__allow="oc_x"；值为 None 表示删掉这个键。"""
        secs = {s: dict(v) for s, v in BASE_CONFIG.items()}
        if os.name == "nt":
            secs["standin"]["lark_cmd"] = '"%s" "%s"' % (sys.executable, FAKE_LARK)
            secs["agent"]["command"] = '"%s" "%s"' % (sys.executable, FAKE_AGENT)
        else:
            secs["standin"]["lark_cmd"] = shlex.quote(FAKE_LARK)
            secs["agent"]["command"] = shlex.quote(FAKE_AGENT)
        secs["standin"]["state_dir"] = self.state_dir
        for k, v in over.items():
            sec, _, key = k.partition("__")
            if v is None:
                secs.setdefault(sec, {}).pop(key, None)
            else:
                secs.setdefault(sec, {})[key] = str(v)
        lines = []
        for sec, kv in secs.items():
            lines.append("[%s]" % sec)
            for k, v in kv.items():
                lines.append("%s = %s" % (k, v))
            lines.append("")
        return "\n".join(lines)

    def write_config(self, **over):
        with open(self.ini_path, "w", encoding="utf-8") as f:
            f.write(self.ini_text(**over))
        os.chmod(self.ini_path, 0o600)
        store.win_restrict_acl(self.ini_path, is_dir=False)
        return configmod.load(self.ini_path)

    def lark(self, cfg=None):
        return larkmod.Lark.from_config(cfg or configmod.load(self.ini_path))

    def open_db(self, cfg=None, create=True):
        cfg = cfg or configmod.load(self.ini_path)
        return store.open_db(cfg.state_dir, self.clock, create=create)

    # ---- 时间：假时钟和世界的「现在」一起拨 ----

    def advance(self, seconds):
        self.clock.advance(seconds)
        self.world.set_now(self.clock.now())
        return self.clock.now()

    # ---- 以子进程方式跑 ./standin ----

    def subprocess_env(self, **extra):
        env = dict(os.environ)
        env["STANDIN_TEST_NOW"] = repr(self.clock.now())
        env.update({k: str(v) for k, v in extra.items()})
        return env

    def run_standin(self, *args, input=None, timeout=60, **env_extra):
        return subprocess.run([sys.executable, ENTRY] + list(args), input=input, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              env=self.subprocess_env(**env_extra), cwd=self.tmp)
