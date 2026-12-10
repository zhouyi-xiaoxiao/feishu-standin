"""机主：口令的四个条件、停机开关、先等机主、三个让路时点、派工人前现读的上下文、助手代发不算机主发言、安静时段。"""

import os
import unittest
from unittest import mock

from base import START, StandinTestCase
from standin import clock as clockmod, notify, outbox, owner, scan, store, worker
from world import BOT_CHAT, OWNER_ID


class OwnerCase(StandinTestCase):
    def setUp(self):
        super().setUp()
        for name in ("enqueue", "alert"):
            p = mock.patch.object(notify, name, lambda *a, **k: True)
            p.start()
            self.addCleanup(p.stop)
        self.cfg = self.write_config(reply__allow=self.aming)
        self.db = self.open_db(self.cfg)
        self.addCleanup(self.db.close)
        self.lk = self.lark(self.cfg)

    def status(self, mid):
        return self.db.execute("SELECT status FROM messages WHERE id = ?", (mid,)).fetchone()["status"]

    def add_outbox(self, state, text="", sent_msg_id=None, key="k1"):
        now = self.clock.now()
        with store.tx(self.db):
            self.db.execute("INSERT INTO outbox(chat_id, source_msg_id, idem_key, text_hash, state, sent_msg_id, "
                            "created_at, updated_at) VALUES(?, 'om_src', ?, ?, ?, ?, ?, ?)",
                            (self.aming, key, store.text_hash(text), state, sent_msg_id, now, now))


class CommandTest(OwnerCase):
    def test_parse_command_exact_match_only(self):
        ok = {"停": ("stop", None), " 开 ": ("start", None), "状态": ("status", None), "STOP": ("stop", None),
              "Start": ("start", None), "status": ("status", None), "发 3": ("send", 3), "发3": ("send", 3),
              "不发 12": ("drop", 12), "send 7": ("send", 7), "DROP 2": ("drop", 2)}
        for text, want in ok.items():
            self.assertEqual(owner.parse_command(text), want, text)
        for text in ("停一下", "先停", "发", "发 x", "please stop", "send", "停。", "", None, "发 3 条"):
            self.assertIsNone(owner.parse_command(text), text)

    def test_read_commands_requires_all_four_conditions(self):
        self.advance(60)
        good = self.world.owner_commands_bot("停")
        self.world.post(BOT_CHAT, "ou_fake_aming", "停")            # 发送人不是机主
        self.world.post(BOT_CHAT, "bot", "停")                     # 机器人自己的回执
        self.world.owner_says(self.aming, "停")                    # 不是机器人私聊
        self.world.owner_commands_bot("停一下")                     # 不是整句
        self.world.owner_commands_bot("发 5", ts=START - 3600)      # 早于安装时间
        got = owner.read_commands(self.db, self.cfg, self.lk, self.clock)
        self.assertEqual(got, [(good, "stop", None)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM bot_cmds").fetchone()[0], 1)

    def test_command_before_install_ignored(self):
        with store.tx(self.db):
            self.db.execute("INSERT INTO cursors(source, from_ts) VALUES('bot', ?)", (START - 7200,))
        self.world.owner_commands_bot("停", ts=START - 600)
        self.assertEqual(owner.read_commands(self.db, self.cfg, self.lk, self.clock), [])

    def test_command_in_install_minute_counts(self):
        mid = self.world.owner_commands_bot("停", ts=START + 5)   # 读到的时间只到分钟，会早于安装时刻
        got = owner.read_commands(self.db, self.cfg, self.lk, self.clock)
        self.assertEqual(got, [(mid, "stop", None)])

    def test_commands_dedup_across_overlapping_reads(self):
        self.advance(60)
        self.world.owner_commands_bot("状态")
        self.assertEqual(len(owner.read_commands(self.db, self.cfg, self.lk, self.clock)), 1)
        self.advance(40)
        self.assertEqual(owner.read_commands(self.db, self.cfg, self.lk, self.clock), [])

    def test_read_failure_returns_none(self):
        self.world.set_fault_for("list_error_for", BOT_CHAT)
        self.assertIsNone(owner.read_commands(self.db, self.cfg, self.lk, self.clock))

    def test_commands_due_throttles_rereads(self):
        self.assertTrue(owner.commands_due(self.db, self.clock))
        owner.read_commands(self.db, self.cfg, self.lk, self.clock)
        self.advance(owner.RECHECK_MIN_S - 1)
        self.assertFalse(owner.commands_due(self.db, self.clock))
        self.advance(1)
        self.assertTrue(owner.commands_due(self.db, self.clock))

    def test_stop_and_start(self):
        with mock.patch.object(worker, "terminate_running", return_value=1) as term:
            msg = owner.apply_command(self.db, self.cfg, self.clock, "stop", None)
        term.assert_called_once_with(self.db)
        self.assertTrue(owner.stopped(self.cfg))
        if os.name == "nt":
            store.ensure_state_dir(self.cfg.state_dir)
            self.assertTrue(store.win_acl_private(self.cfg.stop_path))
        else:
            self.assertEqual(os.stat(self.cfg.stop_path).st_mode & 0o777, 0o600)
        self.assertIn("已停", msg)
        owner.apply_command(self.db, self.cfg, self.clock, "start", None)
        self.assertFalse(owner.stopped(self.cfg))
        owner.set_stop(self.cfg, False)  # 已经没有 STOP 时再删不报错

    def test_send_only_writes_ticket(self):
        with mock.patch.object(outbox, "create_approval", return_value=1) as ca:
            msg = owner.apply_command(self.db, self.cfg, self.clock, "send", 4)
        ca.assert_called_once_with(self.db, self.cfg, self.clock, 4, "bot")
        self.assertIn("4", msg)
        self.assertEqual(self.world.send_calls(), [])
        with mock.patch.object(outbox, "create_approval", side_effect=outbox.ApprovalRefused("dry_run", "先切到 notify")):
            msg = owner.apply_command(self.db, self.cfg, self.clock, "send", 4)
        self.assertIn("先切到 notify", msg)

    def test_drop_and_status(self):
        with store.tx(self.db):
            self.db.execute("INSERT INTO drafts(id, chat_id, text, reason_code, created_at) "
                            "VALUES(2, ?, '草稿', 'not_live', ?)", (self.aming, START))
        self.assertIn("已丢弃", owner.apply_command(self.db, self.cfg, self.clock, "drop", 2))
        self.assertEqual(self.db.execute("SELECT state FROM drafts WHERE id = 2").fetchone()[0], "dropped")
        self.assertIn("dropped", owner.apply_command(self.db, self.cfg, self.clock, "drop", 2))
        self.assertIn("没有草稿", owner.apply_command(self.db, self.cfg, self.clock, "drop", 9))
        st = owner.apply_command(self.db, self.cfg, self.clock, "status", None)
        self.assertIn("dry-run", st)
        self.assertIn("运行中", st)


class WaitAndQuietTest(OwnerCase):
    def test_wait_over_boundary(self):
        self.assertFalse(owner.wait_over(self.cfg, START, START + 119))
        self.assertTrue(owner.wait_over(self.cfg, START, START + 120))
        cfg = self.write_config(owner_aware__wait_for_owner_s=0)
        self.assertTrue(owner.wait_over(cfg, START, START))

    def test_quiet_hours_across_midnight_in_configured_timezone(self):
        cfg = self.write_config(owner_aware__quiet_hours="23:00-07:30", standin__timezone="Asia/Shanghai")
        day = 1_780_012_800.0  # 某天 00:00 UTC = 当地 08:00
        quiet = lambda c, t: clockmod.in_span(c.owner_aware.quiet_hours, t, c.standin.timezone)  # noqa: E731
        self.assertFalse(quiet(cfg, day))                    # 当地 08:00
        self.assertTrue(quiet(cfg, day + 15 * 3600))         # 当地 23:00
        self.assertTrue(quiet(cfg, day + 23 * 3600 + 1799))  # 当地 07:29
        self.assertFalse(quiet(cfg, day + 23 * 3600 + 1800))  # 当地 07:30
        self.assertFalse(quiet(self.cfg, day + 15 * 3600))   # 没配就不安静

    def test_daytime_span(self):
        self.assertTrue(clockmod.in_span((9 * 60, 18 * 60), 1_780_012_800.0 + 9 * 3600, "UTC"))
        self.assertFalse(clockmod.in_span((9 * 60, 18 * 60), 1_780_012_800.0 + 18 * 3600, "UTC"))


class YieldTest(OwnerCase):
    def spoke_since(self, ts):
        row = self.db.execute("SELECT last_ts FROM owner_activity WHERE chat_id = ?", (self.aming,)).fetchone()
        return row is not None and row[0] >= ts

    def scan(self):
        return scan.scan(self.db, self.cfg, self.lk, self.clock)

    def test_yield_before_dispatch_when_owner_replied_during_wait(self):
        mid = self.world.post(self.aming, "ou_fake_aming", "周报写好了吗")
        self.scan()
        self.assertFalse(owner.wait_over(self.cfg, self.db.execute(
            "SELECT ts FROM messages WHERE id = ?", (mid,)).fetchone()[0], self.clock.now()))
        self.advance(60)
        self.world.owner_says(self.aming, "写好了，马上发你")
        r = self.scan()
        self.assertEqual(r["owner_spoke"], [self.aming])
        self.assertTrue(self.spoke_since(START))
        self.assertEqual(owner.yield_pending(self.db, self.aming, self.clock.now()), 1)
        self.assertEqual(self.status(mid), "yielded")

    def test_message_after_owner_reply_is_not_yielded(self):
        self.world.owner_says(self.aming, "我先说一句")
        self.advance(180)
        mid = self.world.post(self.aming, "ou_fake_aming", "那后来呢")
        self.scan()
        self.assertEqual(owner.yield_pending(self.db, self.aming, self.clock.now()), 0)
        self.assertEqual(self.status(mid), "new")

    def test_assistant_reply_does_not_cause_yield(self):
        mid = self.world.post(self.aming, "ou_fake_aming", "第一件事")
        self.scan()
        self.advance(60)
        sent = self.world.owner_says(self.aming, "[代回] 第一件事我记下了")
        self.add_outbox("sent", sent_msg_id=sent)
        self.scan()
        self.assertEqual(owner.yield_pending(self.db, self.aming, self.clock.now()), 0)
        self.assertEqual(self.status(mid), "new")

    def test_send_time_check_sees_owner_reply_during_worker_run(self):
        mid = self.world.post(self.aming, "ou_fake_aming", "能帮我看下这个吗")
        self.scan()
        ts = self.db.execute("SELECT ts FROM messages WHERE id = ?", (mid,)).fetchone()[0]
        self.advance(150)
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, mid), False)
        self.advance(30)
        self.world.owner_says(self.aming, "我来看")  # 工人还在跑的时候本人回了
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, mid), True)
        self.assertTrue(self.spoke_since(ts))

    def test_send_time_check_excludes_assistant_messages(self):
        mid = self.world.post(self.aming, "ou_fake_aming", "在吗")
        ts = START - START % 60
        sent = self.world.owner_says(self.aming, "[代回] 在的")
        self.add_outbox("sent", sent_msg_id=sent)
        self.world.owner_says(self.aming, "[代回] 稍等")
        self.add_outbox("pending", text="[代回] 稍等", key="k2")
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, mid), False)

    def test_send_time_check_read_failure_is_none(self):
        self.world.set_fault("list_partial")
        self.assertIsNone(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, START, None))

    def test_same_minute_order_uses_list_position(self):
        self.world.owner_says(self.aming, "在吗", ts=START)
        peer = self.world.post(self.aming, "ou_fake_aming", "在", ts=START + 1)
        ts = START - START % 60
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, peer), False)
        # 不知道批次最后一条在列表哪里时，同一分钟的机主发言按「说过」算（宁可少回）
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, None), True)
        self.world.owner_says(self.aming, "好", ts=START + 2)
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, peer), True)

    def test_same_minute_uses_message_position(self):
        # 同一分钟里机主先说、对方后说：有顺序号时对方那条不让路；没有顺序号时退回「同一分钟算在之前」
        self.world.owner_says(self.aming, "在吗", ts=START)
        peer = self.world.post(self.aming, "ou_fake_aming", "在，问你个事", ts=START + 1)
        self.scan()
        self.assertEqual(self.db.execute("SELECT last_pos FROM owner_activity").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT pos FROM messages WHERE id = ?", (peer,)).fetchone()[0], 2)
        self.assertEqual(owner.yield_pending(self.db, self.aming, self.clock.now()), 0)
        self.assertEqual(self.status(peer), "new")
        ts = START - START % 60
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, peer), False)
        self.world.owner_says(self.aming, "说吧", ts=START + 2)
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, peer), True)

    def test_without_position_same_minute_still_yields(self):
        self.world.set_fault("no_message_position")
        self.world.owner_says(self.aming, "在吗", ts=START)
        peer = self.world.post(self.aming, "ou_fake_aming", "在，问你个事", ts=START + 1)
        self.scan()
        self.assertIsNone(self.db.execute("SELECT pos FROM messages WHERE id = ?", (peer,)).fetchone()[0])
        self.assertEqual(owner.yield_pending(self.db, self.aming, self.clock.now()), 1)  # 保守：宁可少回

    def test_spoke_after_uses_stored_position_when_batch_not_listed(self):
        peer = self.world.post(self.aming, "ou_fake_aming", "在吗", ts=START + 1)
        self.scan()
        self.world.owner_says(self.aming, "在", ts=START + 2)
        ts, real = START - START % 60, self.lk.read_chat
        hide = lambda *a, **k: (lambda r: ([m for m in r[0] if m["message_id"] != peer],) + r[1:])(real(*a, **k))
        # 读到的列表里没有批次最后一条（例如被撤回了）：用库里记下的顺序号比先后，不靠「同一分钟」猜
        with mock.patch.object(self.lk, "read_chat", hide):
            self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, peer), True)
            self.world.edit(lambda w: w["messages"].pop())  # 换成机主在对方之前说的话：同一分钟，但顺序号更小
            self.world.owner_says(self.aming, "早", ts=START - 1)
            self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming, ts, peer), False)

    def test_is_owner_speech(self):
        def m(sender, mid="om_a", text="x"):
            return {"message_id": mid, "sender": {"id": sender, "sender_type": "user"}, "content": text,
                    "create_time": "2026-06-01 10:00"}
        self.assertTrue(owner.is_owner_speech(self.db, self.cfg, self.aming, m(OWNER_ID)))
        self.assertFalse(owner.is_owner_speech(self.db, self.cfg, self.aming, m("ou_fake_aming")))
        self.add_outbox("sent", sent_msg_id="om_a")
        self.assertFalse(owner.is_owner_speech(self.db, self.cfg, self.aming, m(OWNER_ID)))
        self.assertTrue(owner.is_owner_speech(self.db, self.cfg, self.aming, m(OWNER_ID, "om_b")))


class RecentContextTest(OwnerCase):
    """派工人前现读会话：双方最近的话按时间顺序、每条标明是谁说的；机主在本批之后说过话就让路。"""

    def recent(self, batch_ids, n=20):
        return owner.recent_context(self.db, self.cfg, self.lk, self.aming, batch_ids, n, self.clock.now())

    def test_labels_peer_owner_and_standin_in_order(self):
        old = self.world.post(self.aming, "ou_fake_aming", "周五的会还开吗", ts=START - 600)
        by_id = self.world.owner_says(self.aming, "我是小周的 AI 助手：小周回来后会看", ts=START - 540)
        self.add_outbox("sent", sent_msg_id=by_id)
        by_hash = self.world.owner_says(self.aming, "我是小周的 AI 助手：稍等", ts=START - 150)
        self.add_outbox("unknown", text="我是小周的 AI 助手：稍等", key="k2")  # id 还没回填：按正文哈希认
        mine = self.world.owner_says(self.aming, "照常开，三点", ts=START - 120)
        self.world.post(self.aming, "bot", "机器人消息不算上下文", ts=START - 100)
        new = self.world.post(self.aming, "ou_fake_aming", "那我叫上阿红？", ts=START - 60)
        ctx, spoke = self.recent([new])
        self.assertFalse(spoke)
        self.assertEqual([(w, m["message_id"]) for w, m in ctx],
                         [("peer", old), ("standin", by_id), ("standin", by_hash), ("owner", mine)])
        self.assertEqual(self.recent([new], n=2)[0][0][1]["message_id"], by_hash)  # 只留最近 n 条
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)  # 不入库

    def test_owner_after_batch_yields_but_standin_does_not(self):
        new = self.world.post(self.aming, "ou_fake_aming", "在吗", ts=START - 120)
        sent = self.world.owner_says(self.aming, "[代回] 在的", ts=START - 60)
        self.add_outbox("sent", sent_msg_id=sent)
        self.assertIs(self.recent([new])[1], False)
        self.assertFalse(self.db.execute("SELECT 1 FROM owner_activity").fetchone())
        self.world.owner_says(self.aming, "好的")
        self.assertEqual(self.recent([new]), ([], True))
        self.assertEqual(self.db.execute("SELECT last_ts FROM owner_activity").fetchone()[0], START - START % 60)

    def test_order_by_message_position_within_a_minute(self):
        # 同一分钟里的几条：按顺序号排；机主那条在本批之后就让路，在之前就是上下文
        first = self.world.owner_says(self.aming, "先问一下", ts=START)
        new = self.world.post(self.aming, "ou_fake_aming", "你说", ts=START + 1)
        ctx, spoke = self.recent([new])
        self.assertEqual(([w for w, _ in ctx], spoke), (["owner"], False))
        self.assertEqual(ctx[0][1]["message_id"], first)
        self.world.owner_says(self.aming, "算了不用了", ts=START + 2)
        self.assertEqual(self.recent([new]), ([], True))

    def test_duplicate_positions_mean_page_is_wrong(self):
        new = self.world.post(self.aming, "ou_fake_aming", "在吗", ts=START)
        self.world.post(self.aming, "ou_fake_aming", "人呢", ts=START + 1)
        real = self.lk.list_messages
        def dup(*a, **k):
            r = real(*a, **k)
            for m in r.data["messages"]:
                m["message_position"] = "7"
            return r
        with mock.patch.object(self.lk, "list_messages", dup):
            self.assertIsNone(self.recent([new]))

    def test_read_failure_or_batch_not_on_page_is_none(self):
        new = self.world.post(self.aming, "ou_fake_aming", "在吗")
        self.world.set_fault_for("list_error_for", self.aming, 1)
        self.assertIsNone(self.recent([new]))
        self.assertIsNone(self.recent(["om_not_there"]))
        self.assertEqual(self.recent([new]), ([], False))
        call = [c for c in self.world.calls() if c.get("sub") == "im +chat-messages-list"][-1]
        self.assertEqual((call["flags"]["--order"], call["flags"]["--page-size"]), ("desc", "50"))


if __name__ == "__main__":
    unittest.main()
