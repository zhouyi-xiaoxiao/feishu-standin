import unittest
from unittest import mock

from base import StandinTestCase
from standin import config, gate, scan


class WatchGroupsTest(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.notes = []
        self.g = self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        self.cfg = self.write_config(reply__allow=self.aming, reply__watch_groups=self.g)
        self.db = self.open_db(self.cfg)
        self.addCleanup(self.db.close)
        self.lk = self.lark(self.cfg)

    def test_watch_forwards_three_latest_and_summary_without_storage(self):
        mids = [self.world.post(self.g, "ou_fake_aming", "消息%d" % i) for i in range(5)]
        self._enqueue = mock.patch.object(scan.notify, "enqueue",
                                          lambda db, now, kind, key, text, urgent=False: self.notes.append((kind, key, text)) or True)
        self._enqueue.start()
        self.addCleanup(self._enqueue.stop)
        scan.scan(self.db, self.cfg, self.lk, self.clock)
        self.assertEqual(len([x for x in self.notes if x[0] == "group_at"]), 4)
        self.assertIn("群「项目群」里 阿明：消息4", [x[2] for x in self.notes])
        self.assertTrue(any("另有 2 条新消息" in x for x in [n[2] for n in self.notes]))
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
        self.assertEqual(self.world.send_calls(), [])
        row = self.db.execute("SELECT kind,name FROM chats WHERE chat_id=?", (self.g,)).fetchone()
        self.assertEqual((row["kind"], row["name"]), ("group", "项目群"))

    def test_watch_works_with_groups_ignore_and_never_searches(self):
        cfg = self.write_config(owner__bot="off", owner__bot_chat_id="", reply__watch_groups=self.g,
                                reply__groups="ignore", reply__allow=self.aming)
        db = self.open_db(cfg)
        self.addCleanup(db.close)
        self.world.post(self.g, "ou_fake_aming", "看一下")
        with mock.patch.object(scan.notify, "enqueue", lambda db, now, kind, key, text, urgent=False: True):
            scan.scan(db, cfg, self.lark(cfg), self.clock)
        self.assertEqual(sum(c.get("sub") == "im +messages-search" for c in self.world.calls()), 0)

    def test_watch_leaves_at_me_search_alone(self):
        self.world.add_group("oc_fake_at", "提及群", ["ou_fake_aming"])
        counts = []
        for n, (bot, groups) in enumerate((("on", ""), ("off", ""), ("on", self.g), ("off", self.g))):
            cfg = self.write_config(owner__bot=bot, owner__bot_chat_id="" if bot == "off" else "oc_fake_bot",
                                    reply__watch_groups=groups, reply__groups="notify", reply__allow=self.aming)
            db = self.open_db(cfg)
            self.addCleanup(db.close)
            self.world.reset_calls()
            if n:
                self.advance(300)
            self.world.post("oc_fake_at", "ou_fake_aming", "@小周", mentions=["ou_fake_owner"])
            scan.scan(db, cfg, self.lark(cfg), self.clock)
            counts.append(sum(c.get("sub") == "im +messages-search" for c in self.world.calls()))
            db.close()
        self.assertEqual(counts, [1, 1, 1, 1])

    def test_watch_overlap_reread_does_not_recount(self):
        cfg = self.write_config(reply__others_interval_s="60", reply__watch_groups=self.g)
        db = self.open_db(cfg)
        self.addCleanup(db.close)
        for i in range(5):
            self.world.post(self.g, "ou_fake_aming", "消息%d" % i)
        with mock.patch.object(scan.notify, "enqueue", lambda db, now, kind, key, text, urgent=False: self.notes.append((kind, key, text)) or True):
            scan.scan(db, cfg, self.lark(cfg), self.clock)
            first = len(self.notes)
            self.advance(60)
            scan.scan(db, cfg, self.lark(cfg), self.clock)
        self.assertEqual(len(self.notes), first)

    def test_watch_not_reread_before_interval(self):
        cfg = self.write_config(reply__others_interval_s="300", reply__watch_groups=self.g)
        db = self.open_db(cfg)
        self.addCleanup(db.close)
        with mock.patch.object(scan.notify, "enqueue", lambda db, now, kind, key, text, urgent=False: self.notes.append((kind, key, text)) or True):
            scan.scan(db, cfg, self.lark(cfg), self.clock)
            base = len(self.notes)
            self.world.post(self.g, "ou_fake_aming", "间隔内来的消息")
            self.advance(120)
            scan.scan(db, cfg, self.lark(cfg), self.clock)
            self.assertEqual(len(self.notes), base)  # 没到间隔：不读，也就没有转告
            self.advance(200)
            scan.scan(db, cfg, self.lark(cfg), self.clock)
        self.assertEqual(len(self.notes), base + 1)

    def test_watch_two_bursts_same_remainder_both_reported(self):
        cfg = self.write_config(reply__others_interval_s="60", reply__watch_groups=self.g)
        db = self.open_db(cfg)
        self.addCleanup(db.close)
        for i in range(5):
            self.world.post(self.g, "ou_fake_aming", "甲%d" % i)
        with mock.patch.object(scan.notify, "enqueue", lambda db, now, kind, key, text, urgent=False: self.notes.append((kind, key, text)) or True):
            scan.scan(db, cfg, self.lark(cfg), self.clock)
            self.advance(300)
            for i in range(5):
                self.world.post(self.g, "ou_fake_aming", "乙%d" % i)
            scan.scan(db, cfg, self.lark(cfg), self.clock)
        more = [n for n in self.notes if "另有 2 条" in n[2]]
        self.assertEqual(len(more), 2)
        self.assertNotEqual(more[0][1], more[1][1])

    def test_watch_removed_group_clears_seen_meta(self):
        self.world.post(self.g, "ou_fake_aming", "消息")
        scan.scan(self.db, self.cfg, self.lk, self.clock)
        self.assertIsNotNone(scan.store.get_meta(self.db, "watch_seen:" + self.g))
        cfg = self.write_config(reply__watch_groups="")
        scan.scan(self.db, cfg, self.lark(cfg), self.clock)
        self.assertIsNone(scan.store.get_meta(self.db, "watch_seen:" + self.g))

    def test_watch_first_read_does_not_replay_history(self):
        self.world.post(self.g, "ou_fake_aming", "旧消息", ts=self.clock.now() - 3600)
        with mock.patch.object(scan.notify, "enqueue", lambda db, now, kind, key, text, urgent=False: self.notes.append((kind, key, text)) or True):
            scan.scan(self.db, self.cfg, self.lk, self.clock)
        self.assertFalse(any(n[0] == "group_at" for n in self.notes))

    def test_watch_stops_after_auth_error(self):
        g2 = self.world.add_group("oc_fake_team2", "另一个群", ["ou_fake_aming"])
        cfg = self.write_config(reply__watch_groups=", ".join((self.g, g2)))
        db = self.open_db(cfg)
        self.addCleanup(db.close)
        lk = self.lark(cfg)
        original = lk.read_chat
        calls = []
        def read(cid, *args, **kwargs):
            calls.append(cid)
            if cid == self.g:
                return [], False, scan.larkmod.LarkResult(scan.larkmod.AUTH, reason="expired")
            return original(cid, *args, **kwargs)
        with mock.patch.object(lk, "read_chat", side_effect=read):
            scan.scan(db, cfg, lk, self.clock)
        self.assertEqual([c for c in calls if c in (self.g, g2)], [self.g])

    def test_watch_config_rejects_limit_and_overlap(self):
        with self.assertRaises(config.ConfigError):
            self.write_config(reply__watch_groups=", ".join("oc_fake_%d" % i for i in range(11)))
        with self.assertRaises(config.ConfigError):
            self.write_config(reply__watch_groups=self.aming, reply__allow=self.aming)
        with self.assertRaises(config.ConfigError):
            self.write_config(reply__watch_groups="oc_fake_bot")
        self.assertEqual(list(self.write_config().reply.watch_groups), [])
        for over in ({"reply__watch_groups": "oc_fake_g1, oc_fake_g1"},
                     {"reply__watch_groups": "oc_fake_ctl", "owner__control_chat_id": "oc_fake_ctl"}):
            with self.assertRaises(config.ConfigError) as cm:
                self.write_config(**over)
            self.assertIn("watch_groups", str(cm.exception))

    def test_status_line_mentions_count_only_when_configured(self):
        self.assertIn("旁听 1 个群", scan.others_line(self.db, self.cfg, self.clock.now()))
        cfg = self.write_config(reply__watch_groups="")
        self.assertNotIn("旁听", scan.others_line(self.db, cfg, self.clock.now()))

    def test_watch_group_can_never_be_replied_to(self):
        self.world.post(self.g, "ou_fake_aming", "请回复我")
        scan.scan(self.db, self.cfg, self.lk, self.clock)
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE chat_id = ?", (self.g,)).fetchone()[0], 0)
        batch = {"chat_id": self.g, "message_ids": [], "messages": []}
        verdict = gate.check(self.db, self.cfg, self.lk, self.clock, batch,
                             {"to": "om_fake000001", "text": "收到"}, "live")
        self.assertEqual((verdict.code, verdict.disposition), ("group", "notify"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM outbox").fetchone()[0], 0)
        self.assertEqual(self.world.send_calls(), [])

    def test_watch_partial_next_minute_is_not_reported_as_skipped(self):
        cfg = self.write_config(reply__others_interval_s="60", reply__watch_groups=self.g)
        db = self.open_db(cfg)
        self.addCleanup(db.close)
        lk = self.lark(cfg)
        scan.scan(db, cfg, lk, self.clock)
        start = self.clock.now() - self.clock.now() % 60
        db.execute("UPDATE cursors SET from_ts = ? WHERE source = ?", (start, "chat:" + self.g))
        for i in range(30):
            self.world.post(self.g, "ou_fake_aming", "前%d" % i)
        self.advance(60)
        for i in range(30):
            self.world.post(self.g, "ou_fake_aming", "后%d" % i)
        with mock.patch.object(scan.notify, "enqueue", lambda db, now, kind, key, text, urgent=False: self.notes.append((kind, key, text)) or True):
            with mock.patch.object(scan, "MAX_PAGES", 1):
                result = scan.scan(db, cfg, lk, self.clock)
        self.assertNotIn("chat:" + self.g, result["truncated"])
        self.assertFalse(any(n[0] == "truncated" for n in self.notes))
        row = db.execute("SELECT from_ts FROM cursors WHERE source = ?", ("chat:" + self.g,)).fetchone()
        self.assertEqual(row["from_ts"], start + 60)

    def test_watch_unreadable_seen_record_does_not_stop_scan(self):
        scan.scan(self.db, self.cfg, self.lk, self.clock)
        for bad in ("{坏的", "5"):
            scan.store.set_meta(self.db, "watch_seen:" + self.g, bad)
            self.advance(301)
            mid = self.world.post(self.g, "ou_fake_aming", "新消息" + bad[-1])
            with mock.patch.object(scan.notify, "enqueue", lambda db, now, kind, key, text, urgent=False: self.notes.append((kind, key, text)) or True):
                scan.scan(self.db, self.cfg, self.lk, self.clock)
            self.assertIn("群「项目群」里 阿明：新消息" + bad[-1], [n[2] for n in self.notes])
            self.assertIn(mid, scan.json.loads(scan.store.get_meta(self.db, "watch_seen:" + self.g)))

    def test_watch_name_kept_when_lookup_fails(self):
        scan.scan(self.db, self.cfg, self.lk, self.clock)
        self.advance(86401)
        failed = scan.larkmod.LarkResult(scan.larkmod.BUSINESS, reason="失败")
        with mock.patch.object(self.lk, "chat_info", return_value=failed) as call:
            scan.scan(self.db, self.cfg, self.lk, self.clock)
            row = self.db.execute("SELECT name FROM chats WHERE chat_id = ?", (self.g,)).fetchone()
            self.assertEqual(row["name"], "项目群")
            self.advance(600)
            scan.scan(self.db, self.cfg, self.lk, self.clock)
            self.assertEqual(call.call_count, 1)
            self.advance(3601)
            scan.scan(self.db, self.cfg, self.lk, self.clock)
            self.assertEqual(call.call_count, 2)

    def test_watch_abandon_notice_uses_group_name(self):
        alerts = []
        with mock.patch.object(scan.notify, "alert",
                               lambda db, now, key, urgent, text: alerts.append((key, urgent, text)) or True):
            scan.scan(self.db, self.cfg, self.lk, self.clock)
            self.world.set_fault_for("list_error_for", self.g)
            self.world.set_fault_for("list_error_for", self.aming)
            self.advance(300)
            scan.scan(self.db, self.cfg, self.lk, self.clock)
            self.advance(2 * 86400)
            scan.scan(self.db, self.cfg, self.lk, self.clock)
            self.advance(86400)
            scan.scan(self.db, self.cfg, self.lk, self.clock)
        group_alert = next(text for key, _, text in alerts if key == "source_abandoned:chat:" + self.g)
        self.assertIn("项目群", group_alert)
        self.assertNotIn("chat:oc_", group_alert)
        p2p_alert = next(text for key, _, text in alerts if key == "source_abandoned:chat:" + self.aming)
        self.assertIn("chat:" + self.aming, p2p_alert)


if __name__ == "__main__":
    unittest.main()
