"""端到端测试共用：用假飞书命令行和假代理跑完整的 tick。

假代理默认走进程内快路径：同一份脚本代码，在本进程里按工人生成的 argv、环境和 stdin 跑一遍，
省掉每批一次的解释器冷启动。剧本里有 hang 的步骤（要测超时杀组、停机终止）照常起真的子进程。
人名和 ID 全部虚构（机主「小周」、同事「阿明」）。本机兜底通知换成只记一笔的替身，测试里不会弹系统通知。
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import threading
from types import SimpleNamespace
from unittest import mock

from base import FAKE_AGENT, StandinTestCase
from standin import loop, notify, store, worker
from world import BOT_CHAT, OWNER_ID

_loader = importlib.machinery.SourceFileLoader("fake_agent", FAKE_AGENT)
_agent = importlib.util.module_from_spec(importlib.util.spec_from_loader("fake_agent", _loader))
_loader.exec_module(_agent)
_AGENT_LOCK = threading.Lock()
_real_spawn = worker._spawn_and_wait


def inproc_spawn(cfg, db, spec, prompt, run_id):
    """worker._spawn_and_wait 的替身：剧本当前这一步不是 hang 就在进程内跑假代理。"""
    path = os.environ.get("FAKE_AGENT_SCRIPT")
    is_fake = FAKE_AGENT in spec.argv[:2]
    if path and is_fake:
        with open(path, encoding="utf-8") as f:
            steps = json.load(f)
        state = spec.env.get("FAKE_AGENT_STATE")
        n = 0
        if state and os.path.exists(state):
            with open(state) as f:
                n = int(f.read() or 0)
        if steps[min(n, len(steps) - 1)].get("mode") == "hang":
            return _real_spawn(cfg, db, spec, prompt, run_id)
    if not is_fake:
        return _real_spawn(cfg, db, spec, prompt, run_id)
    out, err = io.StringIO(), io.StringIO()
    with _AGENT_LOCK, mock.patch.dict(os.environ, spec.env, clear=True), \
            mock.patch.object(sys, "argv", list(spec.argv)), mock.patch.object(sys, "stdin", io.StringIO(prompt)), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = _agent.main()
    return SimpleNamespace(outcome=None, actions=None, error="", exit=rc or 0, duration=0.0, stderr_head="",
                           run_id=run_id, started=True, counts_attempt=False, stdout=out.getvalue(),
                           stderr=err.getvalue())


AMING = "ou_fake_aming"


class TickCase(StandinTestCase):
    mode = "live"
    config = {}

    def setUp(self):
        super().setUp()
        self.fallbacks = []
        for target, name, fn in ((notify, "local_fallback", lambda cfg, text, now: self.fallbacks.append(text) or "file"),
                                 (worker, "_spawn_and_wait", inproc_spawn)):
            p = mock.patch.object(target, name, fn)
            p.start()
            self.addCleanup(p.stop)
        over = {"reply__allow": self.aming, "owner_aware__wait_for_owner_s": "0"}
        over.update(self.config)
        self.cfg = self.write_config(**over)
        self.lk = self.lark(self.cfg)
        self.db = self.open_db(self.cfg)
        self.addCleanup(self.db.close)
        if self.mode != "dry-run":
            store.record_mode(self.db, self.mode, self.clock.now() - 1, "test")

    # ---- 跑 ----

    def tick(self, advance=60, cfg=None):
        """先拨时钟、推进世界的轮次，再跑一轮。返回 (退出码, verbose 输出)。"""
        if advance:
            self.advance(advance)
        self.world.bump_round()
        out = io.StringIO()
        rc = loop.tick(cfg or self.cfg, self.clock, self.lk, verbose=True, out=out)
        return rc, out.getvalue()

    def script(self, *steps):
        path = os.path.join(self.tmp, "agent.script.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(list(steps), f)
        os.environ["FAKE_AGENT_SCRIPT"] = path

    def agent_calls(self):
        path = os.environ["FAKE_AGENT_CALLS"]
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    # ---- 看 ----

    def aming_says(self, text, chat_id=None, sender=AMING):
        return self.world.post(chat_id or self.aming, sender, text)

    def user_sends(self):
        return self.world.send_calls(as_="user")

    def bot_sends(self):
        return self.world.send_calls(as_="bot")

    def status(self, mid):
        r = self.db.execute("SELECT status FROM messages WHERE id = ?", (mid,)).fetchone()
        return r and r[0]

    def attempts(self, mid):
        return self.db.execute("SELECT attempts FROM messages WHERE id = ?", (mid,)).fetchone()[0]

    def rows(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def drafts(self, code=None):
        return [r for r in self.rows("SELECT * FROM drafts ORDER BY id") if code is None or r["reason_code"] == code]

    def notices(self, kind=None):
        return [r for r in self.rows("SELECT * FROM notices ORDER BY id") if kind is None or r["kind"] == kind]

    def locked(self, chat_id=None):
        return bool(self.rows("SELECT 1 FROM chat_locks WHERE chat_id = ?", chat_id or self.aming))

    def outbox_states(self):
        return [r["state"] for r in self.rows("SELECT state FROM outbox ORDER BY id")]


__all__ = ["TickCase", "AMING", "BOT_CHAT", "OWNER_ID"]
