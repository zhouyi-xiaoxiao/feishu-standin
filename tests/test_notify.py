"""通知队列：去重、告警只在变化时发、同轮合并、安静时段摘要、退避、本机兜底、dry-run 不发。"""

import glob
import os
import stat
from unittest import mock

from base import OWNER_ID, StandinTestCase
from standin import notify, store


class NotifyTest(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = self.write_config()
        self.db = self.open_db(self.cfg)
        self.world.reset_calls()

    def tearDown(self):
        self.db.close()
        super().tearDown()

    def flush(self, mode="notify"):
        return notify.flush(self.db, self.cfg, self.lark(self.cfg), self.clock, mode)

    def states(self):
        return [r["state"] for r in self.db.execute("SELECT state FROM notices ORDER BY id")]

    def test_enqueue_dedupes_by_key(self):
        now = self.clock.now()
        self.assertTrue(notify.enqueue(self.db, now, "draft", "draft:1", "阿明那条起草好了"))
        self.assertFalse(notify.enqueue(self.db, now, "draft", "draft:1", "阿明那条起草好了"))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM notices").fetchone()[0], 1)

    def test_urgent_kinds_marked_urgent(self):
        notify.enqueue(self.db, self.clock.now(), "duplicate", "dup:1", "可能发重了")
        notify.enqueue(self.db, self.clock.now(), "draft", "draft:2", "草稿")
        self.assertEqual([r[0] for r in self.db.execute("SELECT urgent FROM notices ORDER BY id")], [1, 0])

    def test_alert_only_on_state_change(self):
        now = self.clock.now()
        self.assertFalse(notify.alert(self.db, now, "lark", False, "飞书正常"))  # 一开始就好，不发
        self.assertTrue(notify.alert(self.db, now + 1, "lark", True, "飞书读不了"))
        self.assertFalse(notify.alert(self.db, now + 2, "lark", True, "飞书读不了"))
        self.assertTrue(notify.alert(self.db, now + 3, "lark", False, "飞书恢复了"))
        self.assertFalse(notify.alert(self.db, now + 4, "lark", False, "飞书恢复了"))
        rows = self.db.execute("SELECT kind, urgent FROM notices ORDER BY id").fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [("alert", 1), ("alert", 0)])

    def test_dry_run_sends_nothing(self):
        notify.enqueue(self.db, self.clock.now(), "draft", "d1", "草稿一")
        notify.enqueue(self.db, self.clock.now(), "duplicate", "d2", "紧急的也不发")
        self.assertEqual(self.flush("dry-run"), {"sent": 0, "failed": 0, "fallback": False})
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])
        self.assertEqual(self.states(), ["queued", "queued"])
        # 切到 notify 后的第一轮把攒着的合成一条发出
        self.assertEqual(self.flush("notify")["sent"], 2)
        self.assertEqual(len(self.world.bot_dms()), 1)

    def test_same_round_merged_into_one_bot_dm(self):
        now = self.clock.now()
        notify.enqueue(self.db, now, "draft", "a", "阿明那条起草好了")
        notify.enqueue(self.db, now, "other_chat", "b", "阿红找你：周五方便吗")
        notify.enqueue(self.db, now, "duplicate", "c", "可能发重了，先看一眼")
        res = self.flush()
        self.assertEqual(res, {"sent": 3, "failed": 0, "fallback": False})
        calls = self.world.send_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["as"], "bot")
        self.assertEqual(calls[0]["flags"].get("--user-id"), OWNER_ID)
        self.assertLessEqual(len(calls[0]["flags"]["--idempotency-key"]), 50)
        dm = self.world.bot_dms()[0]["text"]
        self.assertTrue(dm.splitlines()[1].startswith("! "), dm)  # 紧急的排最前
        for part in ("阿明那条起草好了", "阿红找你", "可能发重了"):
            self.assertIn(part, dm)
        self.assertEqual(self.states(), ["sent"] * 3)
        self.assertEqual(self.flush(), {"sent": 0, "failed": 0, "fallback": False})  # 不再发第二次

    def test_cc_lines_grouped(self):
        now = self.clock.now()
        line = notify.cc_line("阿明", "周五下午的评审还开吗？我这边可能要晚到十分钟，你看要不要改个时间呢，或者我们改成视频会也行，你定吧", "照常开，晚到没关系")
        self.assertIn("…", line)
        self.assertLessEqual(len(line.split("「")[1].split("」")[0]), 41)
        notify.enqueue(self.db, now, "cc", "cc:1", line)
        notify.enqueue(self.db, now, "cc", "cc:2", notify.cc_line("阿红", "收到吗", "收到"))
        notify.enqueue(self.db, now, "draft", "d", "有一条草稿")
        self.flush("live")
        dm = self.world.bot_dms()[0]["text"]
        self.assertIn("本轮代发：", dm)
        self.assertLess(dm.index("有一条草稿"), dm.index("本轮代发："))
        self.assertEqual(len(self.world.send_calls()), 1)

    def test_too_many_items_summarised(self):
        for i in range(notify.MAX_LINES + 5):
            notify.enqueue(self.db, self.clock.now(), "draft", "d%d" % i, "草稿 %d" % i)
        self.assertEqual(self.flush()["sent"], notify.MAX_LINES + 5)
        self.assertIn("另有 5 条", self.world.bot_dms()[0]["text"])

    def test_quiet_hours_digest_then_one_message(self):
        # 起始时刻是 UTC 20:26，安静时段 20:00-21:00
        self.cfg = self.write_config(owner_aware__quiet_hours="20:00-21:00")
        now = self.clock.now()
        notify.enqueue(self.db, now, "draft", "q1", "安静时段里的草稿")
        notify.enqueue(self.db, now, "other_chat", "q2", "阿红找你")
        self.assertEqual(self.flush()["sent"], 0)
        self.assertEqual(self.states(), ["digest", "digest"])
        notify.enqueue(self.db, now, "lark_unavailable", "u1", "飞书读不了了")
        self.assertEqual(self.flush()["sent"], 1)  # 紧急的穿透
        self.assertIn("飞书读不了了", self.world.bot_dms()[0]["text"])
        self.advance(35 * 60)
        self.assertEqual(self.flush()["sent"], 2)
        dms = self.world.bot_dms()
        self.assertEqual(len(dms), 2)
        self.assertIn("安静时段攒下的", dms[1]["text"])
        self.assertEqual(self.states(), ["sent"] * 3)

    def test_backoff_then_local_fallback_after_three_failures(self):
        self.world.set_fault("send_business_error", True)
        notify.enqueue(self.db, self.clock.now(), "draft", "f1", "草稿等你定")
        with mock.patch.object(notify.shutil, "which", return_value=None):
            self.assertEqual(self.flush()["failed"], 1)
            self.assertEqual(self.flush(), {"sent": 0, "failed": 0, "fallback": False})  # 退避期内不重试
            self.advance(60)
            self.assertEqual(self.flush()["failed"], 1)
            self.advance(119)
            self.assertEqual(self.flush()["failed"], 0)  # 第二次退避 120 秒，还差 1 秒
            self.advance(1)
            res = self.flush()
        self.assertTrue(res["fallback"])
        self.assertEqual(len(self.world.send_calls()), 3)
        self.assertEqual(self.states(), ["failed"])
        with open(self.cfg.alert_path, encoding="utf-8") as f:
            self.assertIn("草稿等你定", f.read())
        if os.name == "nt":
            self.assertTrue(store.win_acl_private(self.cfg.alert_path))
        else:
            self.assertEqual(stat.S_IMODE(os.stat(self.cfg.alert_path).st_mode), 0o600)
        # 日志里只有计数和类别，没有正文
        logs = ""
        for p in glob.glob(os.path.join(self.cfg.logs_dir, "*")):
            with open(p, encoding="utf-8") as f:
                logs += f.read()
        self.assertIn("notify_flush", logs)
        self.assertNotIn("草稿等你定", logs)

    def test_success_resets_fail_streak(self):
        self.world.set_fault("send_business_error", 1)
        notify.enqueue(self.db, self.clock.now(), "draft", "s1", "草稿")
        self.flush()
        self.assertEqual(store.get_meta(self.db, "notify_fail_streak"), "1")
        self.advance(60)
        self.assertEqual(self.flush()["sent"], 1)
        self.assertEqual(store.get_meta(self.db, "notify_fail_streak"), "0")

    def test_local_fallback_osascript_passes_text_as_argument(self):
        seen = []

        def fake_run(argv, **kw):
            seen.append(argv)
            return mock.Mock(returncode=0)
        with mock.patch.object(notify.sys, "platform", "darwin"), \
                mock.patch.object(notify.shutil, "which", return_value="/usr/bin/osascript"), \
                mock.patch.object(notify.subprocess, "run", side_effect=fake_run):
            via = notify.local_fallback(self.cfg, '数据库打不开了 "quoted"', self.clock.now())
        self.assertEqual(via, "osascript")
        self.assertEqual(seen[0][-1], '数据库打不开了 "quoted"')
        self.assertFalse(os.path.exists(self.cfg.alert_path))

    def test_local_fallback_notify_send_failure_writes_alert_file(self):
        with mock.patch.object(notify.sys, "platform", "linux"), \
                mock.patch.object(notify.shutil, "which", return_value="/usr/bin/notify-send"), \
                mock.patch.object(notify.subprocess, "run", side_effect=OSError("no display")):
            via = notify.local_fallback(self.cfg, "数据库打不开了", self.clock.now())
        self.assertEqual(via, "file")
        self.assertTrue(os.path.exists(self.cfg.alert_path))

    def test_local_fallback_without_state_db(self):
        # 库坏了时也要能用：只依赖 cfg
        self.db.close()
        os.remove(self.cfg.db_path)
        with mock.patch.object(notify.shutil, "which", return_value=None):
            self.assertEqual(notify.local_fallback(self.cfg, "库丢了", self.clock.now()), "file")
        self.db = mock.Mock()  # tearDown 还要 close
