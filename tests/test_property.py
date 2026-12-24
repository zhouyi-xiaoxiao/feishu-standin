"""性质测试：200 个固定种子，每个 20 轮 tick，每轮随机注入故障，断言每条来源消息的出站回复不超过 1 条；
dry-run 和 notify 模式下以用户身份的发送次数为 0（dry-run 里还会试着批准草稿，必须被拒）。

为了在普通笔记本上几秒到几十秒内跑完：工人在进程内按剧本出结果（真实子进程的超时、杀组由 test_worker 覆盖），
库连接在种子之间复用、只清表，日志写到内存，单实例锁由 test_e2e 的并发用例覆盖。
闸门、出站、对账、扫描、口令、假飞书命令行（进程内快路径）都是真的。人名和 ID 全部虚构。
"""

import contextlib
import json
import os
import random
import re
from types import SimpleNamespace
from unittest import mock

from base import START
from standin import outbox, store, worker
from tickkit import TickCase
from world import OWNER_ID, World

SEEDS, ROUNDS = 200, 20
SEND_FAULTS = ["send_timeout_but_persisted", "send_timeout_not_persisted", "send_crash_after_persist",
               "send_ok_readback_mismatch", "send_business_error"]
READ_FAULTS = ["list_partial", "mget_error", "chat_list_error", "search_error", "auth_expired"]
AGENT_MODES = ["auto"] * 6 + ["garbage", "partial", "wrong_chat", "secret", "not_logged_in", "timeout",
                              "skip", "escalate", "commit"]
TABLES = ("mode_log", "cursors", "chats", "messages", "outbox", "outbox_links", "chat_locks", "owner_activity",
          "runs", "drafts", "approvals", "notices", "alerts", "disclosures", "bot_cmds")


class _Keep:
    """库连接在种子之间复用：tick 结束时的 close 不真关。"""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, k):
        return getattr(self._db, k)

    def close(self):
        pass


class Property(TickCase):
    config = {"reply__others": "ignore", "reply__groups": "ignore", "reply__per_hour_total": "600",
              "reply__per_chat_per_hour": "60", "agent__max_attempts": "3"}

    def setUp(self):
        super().setUp()
        self.db.execute("PRAGMA synchronous = OFF")  # 这里不测断电；省下每次提交的刷盘
        keep = _Keep(self.db)
        self.rng = random.Random(0)
        for target, fake in ((store, "open_db"), (store, "tick_lock"), (store, "log_event"),
                             (worker, "_spawn_and_wait")):
            fn = {"open_db": lambda *a, **k: keep, "tick_lock": lambda d: contextlib.nullcontext(),
                  "log_event": lambda *a, **k: None, "_spawn_and_wait": self._agent}[fake]
            p = mock.patch.object(target, fake, fn)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(worker.tempfile, "mkdtemp", lambda **k: os.path.join(self.tmp, "no-such-dir"))
        p.start()  # run_batch 每批建、删一个空工作目录；进程内假代理用不上
        self.addCleanup(p.stop)

    # ---- 进程内假代理 ----

    def _agent(self, cfg, db, spec, prompt, run_id):
        m = re.search(r"<<<BATCH-([0-9a-f]+)>>>\n(.*?)\n?<<<END-\1>>>", prompt, re.S)
        ids = [json.loads(x)["id"] for x in m.group(2).split("\n") if x.strip()] if m else []
        mode = self.rng.choice(AGENT_MODES)
        res = SimpleNamespace(outcome=None, actions=None, error="", exit=0, duration=0.0, stderr_head="",
                              run_id=run_id, started=True, counts_attempt=False, stdout="", stderr="")
        # 每次说的不一样：同一句空话六小时里只发一遍（见 test_repeat），这里要的是一直有东西可发
        reply = {"type": "reply", "to": ids[-1], "covers": ids[:-1], "text": "第 %d 件事小周晚点回你。" % run_id}
        if mode == "timeout":
            res.outcome, res.error, res.exit = "timeout", "timeout", -15
        elif mode == "not_logged_in":
            res.exit, res.stderr = 1, "Not logged in. Please run /login"
        elif mode == "garbage":
            res.stdout = "%%% not json"
        elif mode == "partial":
            res.stdout = json.dumps({"actions": [{"type": "reply", "to": ids[-1], "text": "嗯"}]}) if len(ids) > 1 \
                else "{}"
        else:
            act = dict(reply)
            if mode == "wrong_chat":
                act["chat"] = "oc_fake_other"
            elif mode == "secret":
                act["text"] = "地址是 10.1.2.3:8080，令牌 sk-" + "a" * 40
            elif mode == "commit":
                act["text"] = "好的，我答应你明天下午三点开会。"
            elif mode == "skip":
                act = {"type": "skip", "to": ids[-1], "covers": ids[:-1], "reason": "寒暄"}
            elif mode == "escalate":
                act = {"type": "escalate", "to": ids[-1], "covers": ids[:-1], "summary": "要定时间", "suggest": ""}
            res.stdout = json.dumps({"actions": [act]}, ensure_ascii=False)
        return res

    # ---- 每个种子 ----

    def _reset(self, seed, mode):
        os.environ.pop("STANDIN_TEST_CRASH_AT", None)
        os.environ.pop("FAKE_AGENT_SCRIPT", None)
        for t in TABLES:
            self.db.execute("DELETE FROM %s" % t)
        if os.path.exists(self.cfg.stop_path):
            os.remove(self.cfg.stop_path)
        self.clock.set(START + seed * 86400)
        self.world = World.create(self.tmp, now=self.clock.now())
        self.aming = self.world.add_p2p("ou_fake_aming", "阿明")
        store.set_meta(self.db, "installed_at", self.clock.now() - 3600)
        store.set_meta(self.db, "bot_cmds_read_at", 0)
        if mode != "dry-run":
            store.record_mode(self.db, mode, self.clock.now() - 1, "test")
        self.rng = random.Random(seed)

    def _round(self, mode):
        rng = self.rng
        self.world.clear_faults()
        os.environ.pop("STANDIN_TEST_CRASH_AT", None)
        r = rng.random()
        if r < 0.45:
            self.aming_says(rng.choice(["方案看了吗", "下午有空吗", "收到", "那个接口怎么调", "在吗"]))
        if rng.random() < 0.15:
            self.world.owner_says(self.aming, "我来回")
        if rng.random() < 0.08:
            self.world.owner_commands_bot(rng.choice(["停", "开", "状态"]))
        f = rng.random()
        if f < 0.35:
            self.world.set_fault(rng.choice(SEND_FAULTS), rng.choice([True, 1]))
        elif f < 0.5:
            self.world.set_fault(rng.choice(READ_FAULTS), 1)
        elif f < 0.6:
            self.world.set_fault("delayed_visibility", rng.choice([1, 2]))
        elif f < 0.7:
            os.environ["STANDIN_TEST_CRASH_AT"] = rng.choice(outbox.CRASH_POINTS)
        if mode != "notify" and rng.random() < 0.2:  # notify 下批准会以本人身份发，不在这条断言的范围
            self._approve_some(mode)
        try:
            self.tick(advance=rng.choice([60, 120, 300, 600]))
        except outbox.CrashForTest:
            pass  # 进程「死」在发送途中；下一轮从库里接着来

    def _approve_some(self, mode):
        rows = self.rows("SELECT id, reason_code FROM drafts WHERE state = 'open' AND reason_code != 'not_found'")
        for d in rows[:1]:
            try:
                outbox.create_approval(self.db, self.cfg, self.clock, d["id"], "cli")
            except outbox.ApprovalRefused as e:
                self.assertTrue(mode == "dry-run" or e.code == "duplicate_ticket", e.code)
            else:
                self.assertNotEqual(mode, "dry-run")

    def _replies_per_message(self):
        """每条来源消息被世界里多少条回复覆盖（回复挂在 to 上，covers 从 outbox 记录里找）。"""
        covers = {}
        for r in self.rows("SELECT source_msg_id, covers FROM outbox"):
            covers.setdefault(r["source_msg_id"], set()).update(json.loads(r["covers"] or "[]"))
        count = {}
        for m in self.world.messages(self.aming):
            if m["sender"] == OWNER_ID and m.get("parent_id"):
                for mid in {m["parent_id"]} | covers.get(m["parent_id"], set()):
                    count[mid] = count.get(mid, 0) + 1
        return count

    def test_at_most_one_reply_per_message(self):
        sent_total = 0
        for seed in range(SEEDS):
            mode = {0: "dry-run", 1: "notify"}.get(seed % 10, "live")
            self._reset(seed, mode)
            for _ in range(ROUNDS):
                self._round(mode)
            os.environ.pop("STANDIN_TEST_CRASH_AT", None)
            bad = {k: v for k, v in self._replies_per_message().items() if v > 1}
            self.assertEqual(bad, {}, "seed %d" % seed)
            user = self.world.send_calls(as_="user")
            if mode in ("dry-run", "notify"):
                self.assertEqual(user, [], "seed %d (%s)" % (seed, mode))
            if mode == "dry-run":
                self.assertEqual(self.world.send_calls(), [], "seed %d" % seed)
            sent_total += len(user)
        self.assertGreater(sent_total, SEEDS)  # 确认真的走到了发送，不是一路被拒
