"""对账：结果不明的发送怎么收尾。四种结局（sent、duplicate、not_found、读不全一直锁着）、
重复判定、延迟可见、人工 unlock，以及任何结局下都不自动重发。"""

import unittest

from sendkit import SendCase
from standin import outbox, store

PREFIX = "我是小周的 AI 助手，先替小周回一下："
TEXT = PREFIX + "收到，我晚点看"


class Reconcile(SendCase):
    def send(self, mid, text=TEXT):
        return outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, mid, [], text)

    def rec(self):
        return outbox.reconcile(self.db, self.cfg, self.lk, self.clock)

    def unknown(self, fault, text=TEXT):
        mid = self.incoming("在吗")
        self.world.set_fault(fault, 1)
        state, oid = self.send(mid, text)
        self.assertEqual(state, "unknown")
        return mid, oid

    # ---- 结局一：恰好一条 → sent ----

    def test_persisted_timeout_becomes_sent_and_unlocks(self):
        mid, oid = self.unknown("send_timeout_but_persisted")
        for _ in range(3):  # 锁着的几轮里不会再发
            self.assertTrue(outbox.is_locked(self.db, self.aming))
            self.assertEqual(len(self.sends()), 1)
            if self.rec() == [(oid, "sent", "found")]:
                break
            self.advance(60)
        row = self.outbox_row(oid)
        self.assertEqual(row["state"], "sent")
        self.assertEqual(row["sent_msg_id"], self.world.replies_to(mid)[0]["message_id"])
        self.assertIsNone(self.lock())
        self.assertEqual(self.rec(), [])
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(len(self.notices("cc")), 1)

    def test_delayed_visibility(self):
        mid = self.incoming("在吗")
        self.world.set_fault("delayed_visibility", 2)
        state, oid = self.send(mid)
        self.assertEqual(state, "sent_unverified")  # 读回时还看不到
        self.assertTrue(outbox.is_locked(self.db, self.aming))
        results = []
        for _ in range(3):
            self.world.bump_round()
            self.advance(60)
            results.append(self.rec())
        self.assertEqual(results[0], [(oid, None, "not_seen_yet")])
        self.assertEqual(results[1], [(oid, "sent", "found")])
        self.assertEqual(len(self.world.replies_to(mid)), 1)
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(len(self.notices("cc")), 1)  # sent_unverified 时抄送过一次，对账判 sent 不再抄

    def test_readback_mismatch_reconciles_to_sent(self):
        mid = self.incoming("在吗")
        self.world.set_fault("send_ok_readback_mismatch", 1)
        state, oid = self.send(mid)
        self.assertEqual(state, "sent_unverified")
        self.assertEqual(self.rec(), [(oid, "sent", "found")])
        self.assertIsNone(self.lock())

    # ---- 结局二：多条 → duplicate，只能人工解锁 ----

    def test_duplicate_stays_locked_until_manual_unlock(self):
        mid, oid = self.unknown("send_timeout_but_persisted")
        self.owner_says(TEXT)  # 同样的正文在机主名下又出现一次（例如机主手动补发了）
        self.assertEqual(self.rec(), [(oid, "duplicate", "found_2")])
        self.assertEqual(self.lock()["reason"], "duplicate")
        dup = self.notices("duplicate")
        self.assertEqual(len(dup), 1)
        self.assertEqual(dup[0]["urgent"], 1)
        for _ in range(3):
            self.advance(3600)
            self.assertEqual(self.rec(), [])
            self.assertTrue(outbox.is_locked(self.db, self.aming))
        self.assertEqual(len(self.notices("duplicate")), 1)
        row = outbox.unlock(self.db, self.cfg, self.clock, self.aming, sent=True)
        self.assertEqual(row["state"], "resolved_sent")
        self.assertIsNone(self.lock())
        self.assertEqual(len(self.sends()), 1)

    def test_duplicate_ignores_other_peoples_and_our_earlier_messages(self):
        first = self.incoming("周一的会")
        state, first_oid = self.send(first, TEXT)
        self.assertEqual(state, "sent")
        self.advance(120)
        self.world.post(self.aming, "ou_fake_aming", TEXT)  # 对方发了同样的字，不算机主名下
        mid, oid = self.unknown("send_timeout_but_persisted")
        self.assertEqual(self.rec(), [(oid, "sent", "found")])  # 上一条同文的回复靠 sent_msg_id 排除

    # ---- 结局三：两次完整读都没有 → not_found，解锁、转草稿、不重发 ----

    def test_not_persisted_becomes_not_found(self):
        mid, oid = self.unknown("send_timeout_not_persisted")
        self.assertEqual(self.rec(), [(oid, None, "not_seen_yet")])
        self.advance(599)
        self.assertEqual(self.rec(), [(oid, None, "not_seen_yet")])  # 间隔不到 10 分钟
        self.advance(1)
        self.assertEqual(self.rec(), [(oid, None, "not_seen_yet")])  # 还没过意图后 15 分钟
        self.advance(300)
        self.assertEqual(self.rec(), [(oid, "not_found", "two_full_reads")])
        self.assertIsNone(self.lock())
        self.assertEqual(self.msg_status(mid), "drafted")
        self.assertIsNone(outbox.live_for_message(self.db, mid))
        d = self.drafts("not_found")
        self.assertEqual((len(d), d[0]["text"], d[0]["note"]), (1, TEXT, outbox.NOT_FOUND_NOTE))
        self.assertEqual(len(self.notices("not_found")), 1)
        self.advance(3600)
        self.assertEqual(self.rec(), [])
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(self.world.replies_to(mid), [])

    def test_late_arrival_before_second_read_is_sent(self):
        mid = self.incoming("在吗")
        self.world.set_fault("delayed_visibility", 3)
        self.world.set_fault("send_timeout_but_persisted", 1)
        state, oid = self.send(mid)
        self.assertEqual(state, "unknown")
        self.assertEqual(self.rec(), [(oid, None, "not_seen_yet")])
        self.world.bump_round(3)
        self.advance(700)
        self.assertEqual(self.rec(), [(oid, "sent", "found")])

    # ---- 结局四：读不全 → 一直锁，满 2 小时通知一次 ----

    def test_partial_reads_keep_lock_and_notify_once_after_two_hours(self):
        mid, oid = self.unknown("send_timeout_not_persisted")
        self.world.set_fault("list_partial")
        for _ in range(4):
            self.assertEqual(self.rec(), [(oid, None, "partial")])
            self.advance(1800)
        self.assertEqual(self.notices("lock_2h"), [])
        self.assertEqual(self.rec(), [(oid, None, "partial")])  # 读不全满 2 小时
        n = self.notices("lock_2h")
        self.assertEqual(len(n), 1)
        self.assertIn("unlock %s --not-sent" % self.aming, n[0]["text"])
        self.advance(7200)
        self.rec()
        self.assertEqual(len(self.notices("lock_2h")), 1)
        self.assertTrue(outbox.is_locked(self.db, self.aming))
        self.assertEqual(self.outbox_row(oid)["state"], "unknown")
        self.assertEqual(len(self.sends()), 1)

    def test_full_read_restarts_two_hour_clock(self):
        mid, oid = self.unknown("send_timeout_not_persisted")
        self.world.set_fault_for("list_error_for", self.aming, 1)
        self.assertEqual(self.rec(), [(oid, None, "partial")])
        self.advance(60)
        self.assertEqual(self.rec(), [(oid, None, "not_seen_yet")])  # 读全了，还没到判定窗口
        self.assertIsNone(self.outbox_row(oid)["partial_since"])
        self.advance(7200)
        self.world.set_fault_for("list_error_for", self.aming, 1)
        self.assertEqual(self.rec(), [(oid, None, "partial")])  # 隔了 2 小时才又读失败一次
        self.assertEqual(self.notices("lock_2h"), [])

    def test_read_error_counts_as_partial(self):
        mid, oid = self.unknown("send_timeout_but_persisted")
        self.world.set_fault_for("list_error_for", self.aming, 1)
        self.assertEqual(self.rec(), [(oid, None, "partial")])
        self.advance(60)
        self.assertEqual(self.rec(), [(oid, "sent", "found")])

    def test_read_error_backs_off_like_partial(self):
        mid, oid = self.unknown("send_timeout_but_persisted")
        self.world.set_fault_for("list_error_for", self.aming, 1)
        self.assertEqual(self.rec(), [(oid, None, "partial")])
        self.assertEqual(self.rec(), [(oid, None, "backoff")])
        self.advance(60)
        self.assertEqual(self.rec(), [(oid, "sent", "found")])

    def test_partial_backoff_sequence_and_full_read_clears_it(self):
        mid, oid = self.unknown("send_timeout_but_persisted")
        self.world.set_fault("list_partial")
        delays = (60, 120, 240, 480, 900, 900)
        for delay in delays:
            self.assertEqual(self.rec(), [(oid, None, "partial")])
            nxt = float(store.get_meta(self.db, "recon_next_at:%s" % oid))
            self.assertEqual(nxt - self.clock.now(), delay)
            if delay == 60:
                before = len([c for c in self.world.calls() if c.get("sub") == "im +chat-messages-list"])
                self.assertEqual(self.rec(), [(oid, None, "backoff")])
                after = len([c for c in self.world.calls() if c.get("sub") == "im +chat-messages-list"])
                self.assertEqual(after, before)
            self.advance(delay)
        self.world.clear_faults()
        self.assertEqual(self.rec(), [(oid, "sent", "found")])
        self.assertIsNone(store.get_meta(self.db, "recon_partial_count:%s" % oid))
        self.assertIsNone(store.get_meta(self.db, "recon_next_at:%s" % oid))

    def test_budget_reads_five_and_rotates(self):
        rows = []
        for i in range(6):
            chat = "oc_fake_chat_%d" % i
            self.world.add_p2p("ou_fake_peer_%d" % i, "阿明%d" % i, chat)
            self.add_chat(chat, "阿明%d" % i)
            mid = self.incoming("在吗%d" % i, chat_id=chat)
            self.world.set_fault("send_timeout_not_persisted", 1)
            rows.append(outbox.deliver(self.db, self.cfg, self.lk, self.clock, chat, mid, [], PREFIX + str(i))[1])
        result = self.rec()
        self.assertEqual(len(result), 6)
        self.assertEqual(result[-1][2], "deferred")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_locks").fetchone()[0], 6)
        self.assertEqual(sum(x[2] == "not_seen_yet" for x in result), 5)
        result = self.rec()
        self.assertEqual(result[0][0], rows[-1])
        self.assertEqual(result[-1][2], "deferred")

    def test_all_pending_locked_even_beyond_budget(self):
        rows = []
        for i in range(6):
            chat = "oc_pending_%d" % i
            self.world.add_p2p("ou_pending_%d" % i, "阿明%d" % i, chat)
            self.add_chat(chat, "阿明%d" % i)
            mid = self.incoming("待处理%d" % i, chat_id=chat)
            self.world.set_fault("send_timeout_not_persisted", 1)
            rows.append(outbox.deliver(self.db, self.cfg, self.lk, self.clock, chat, mid, [], PREFIX + str(i))[1])
        self.db.execute("UPDATE outbox SET state = 'pending'")
        self.db.execute("DELETE FROM chat_locks")
        self.rec()
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chat_locks").fetchone()[0], 6)

    def test_stuck_partial_does_not_starve_new(self):
        old = []
        for i in range(5):
            mid, oid = self.unknown("send_timeout_but_persisted", PREFIX + "旧%d" % i)
            old.append(oid)
        self.world.set_fault("list_partial")
        self.assertEqual(len(self.rec()), 5)
        self.advance(900)
        new_mid, new_oid = self.unknown("send_timeout_but_persisted", PREFIX + "新")
        got = {x[0]: x[2] for x in self.rec()}
        self.assertNotIn(got[new_oid], ("deferred", "backoff"))  # 新记录这一轮真的被读了
        self.assertEqual([got[o] for o in old].count("deferred"), 1)  # 让位的是一条旧记录

    def test_two_hour_notice_fires_during_backoff_once(self):
        mid, oid = self.unknown("send_timeout_but_persisted")
        self.world.set_fault("list_partial")
        self.assertEqual(self.rec()[0][2], "partial")
        self.advance(7190)
        self.assertEqual(self.rec(), [(oid, None, "partial")])
        self.assertEqual(len(self.notices("lock_2h")), 0)
        self.advance(10)
        self.assertEqual(self.rec(), [(oid, None, "backoff")])
        self.assertEqual(len(self.notices("lock_2h")), 1)
        self.assertEqual(self.rec(), [(oid, None, "backoff")])
        self.assertEqual(len(self.notices("lock_2h")), 1)

    def test_two_hour_notice_fires_for_deferred_once(self):
        rows = []
        for i in range(6):
            chat = "oc_deferred_%d" % i
            self.world.add_p2p("ou_deferred_%d" % i, "阿明%d" % i, chat)
            self.add_chat(chat, "阿明%d" % i)
            mid = self.incoming("排队%d" % i, chat_id=chat)
            self.world.set_fault("send_timeout_not_persisted", 1)
            rows.append(outbox.deliver(self.db, self.cfg, self.lk, self.clock, chat, mid, [], PREFIX + str(i))[1])
        old = self.clock.now() - 7200
        self.db.execute("UPDATE outbox SET partial_since = ? WHERE id = ?", (old, rows[-1]))
        store.set_meta(self.db, "recon_partial_count:%s" % rows[-1], 1)
        store.set_meta(self.db, "recon_next_at:%s" % rows[-1], self.clock.now())
        result = self.rec()
        self.assertEqual(result[-1], (rows[-1], None, "deferred"))
        self.assertEqual(len(self.notices("lock_2h")), 1)
        self.assertEqual(self.rec()[-1], (rows[-1], None, "deferred"))
        self.assertEqual(len(self.notices("lock_2h")), 1)

    def test_read_but_waiting_does_not_starve_due(self):
        rows = []
        for i in range(6):
            chat = "oc_waiting_%d" % i
            self.world.add_p2p("ou_waiting_%d" % i, "阿明%d" % i, chat)
            self.add_chat(chat, "阿明%d" % i)
            mid = self.incoming("排队%d" % i, chat_id=chat)
            self.world.set_fault("send_timeout_not_persisted", 1)
            rows.append(outbox.deliver(self.db, self.cfg, self.lk, self.clock, chat, mid, [], PREFIX + str(i))[1])
        store.set_meta(self.db, "recon_partial_count:%s" % rows[-1], 1)
        store.set_meta(self.db, "recon_next_at:%s" % rows[-1], self.clock.now())
        got = []
        for _ in range(3):
            result = self.rec()
            got.append(next(x[2] for x in result if x[0] == rows[-1]))
            self.advance(60)
        self.assertTrue(any(x not in ("deferred", "backoff") for x in got), got)

    def test_no_two_hour_notice_for_fully_read_deferred(self):
        rows = []
        for i in range(6):
            chat = "oc_full_deferred_%d" % i
            self.world.add_p2p("ou_full_deferred_%d" % i, "阿明%d" % i, chat)
            self.add_chat(chat, "阿明%d" % i)
            mid = self.incoming("排队%d" % i, chat_id=chat)
            self.world.set_fault("send_timeout_not_persisted", 1)
            rows.append(outbox.deliver(self.db, self.cfg, self.lk, self.clock, chat, mid, [], PREFIX + str(i))[1])
        now = self.clock.now()
        self.db.execute("UPDATE outbox SET partial_since = ?, last_full_read_at = ? WHERE id = ?",
                        (now - 7200, now - 60, rows[-1]))
        result = self.rec()
        self.assertEqual(result[-1], (rows[-1], None, "deferred"))
        self.assertEqual(self.notices("lock_2h"), [])

    def test_recon_meta_cleared_on_every_ending(self):
        for i, ending in enumerate(("sent", "duplicate", "not_found", "unlock_sent", "unlock_not_sent")):
            chat = "oc_end_%d" % i
            self.world.add_p2p("ou_end_%d" % i, "阿明%d" % i, chat)
            self.add_chat(chat, "阿明%d" % i)
            mid = self.incoming("结局%d" % i, chat_id=chat)
            if ending == "not_found":
                self.world.set_fault("send_timeout_not_persisted", 1)
            else:
                self.world.set_fault("send_timeout_but_persisted", 1)
            _, oid = self.send(mid, PREFIX + str(i)) if chat == self.aming else outbox.deliver(self.db, self.cfg, self.lk, self.clock, chat, mid, [], PREFIX + str(i))
            self.world.set_fault_for("list_partial", chat, 1)
            self.world.set_fault("list_partial")
            self.rec()
            self.world.clear_faults()
            if ending == "sent":
                self.advance(60)
                self.rec()
            elif ending == "duplicate":
                self.advance(60)
                self.owner_says(PREFIX + str(i), chat)
                self.rec()
            elif ending == "not_found":
                self.advance(60)
                self.rec()
                self.advance(1000)
                self.rec()
            else:
                outbox.unlock(self.db, self.cfg, self.clock, chat, sent=ending == "unlock_sent")
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM meta WHERE k LIKE 'recon_%'").fetchone()[0], 0)

    def test_old_db_without_recon_meta_reads_at_once(self):
        mid, oid = self.unknown("send_timeout_but_persisted")
        self.world.set_fault("list_partial")
        self.assertEqual(self.rec(), [(oid, None, "partial")])
        self.db.execute("DELETE FROM meta WHERE k LIKE 'recon_%'")
        self.world.clear_faults()
        self.assertEqual(self.rec(), [(oid, "sent", "found")])

    def test_healthy_rounds_unchanged(self):
        for i in range(3):
            mid = self.incoming("健康%d" % i)
            self.world.set_fault("send_timeout_not_persisted", 1)
            self.send(mid, PREFIX + str(i))
        self.assertEqual(len(self.rec()), 3)
        self.assertEqual(len([c for c in self.world.calls() if c.get("sub") == "im +chat-messages-list"]), 3)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM meta WHERE k LIKE 'recon_%'").fetchone()[0], 0)

    # ---- 人工 unlock ----

    def test_unlock_not_sent_redrafts_with_new_key_and_sends_once(self):
        mid, oid = self.unknown("send_timeout_not_persisted")
        self.world.set_fault("list_partial")
        self.rec()
        row = outbox.unlock(self.db, self.cfg, self.clock, self.aming, sent=False)
        self.assertEqual(row["state"], "resolved_not_sent")
        self.assertIsNone(self.lock())
        self.assertEqual(self.msg_status(mid), "new")
        self.assertIsNone(outbox.live_for_message(self.db, mid))
        self.world.clear_faults()
        state, oid2 = self.send(mid)
        self.assertEqual(state, "sent")
        self.assertNotEqual(self.outbox_row(oid2)["idem_key"], self.outbox_row(oid)["idem_key"])
        self.assertEqual(self.outbox_row(oid2)["idem_key"], outbox.idem_key(self.aming, mid, 2))
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_unlock_requires_lock(self):
        with self.assertRaises(ValueError):
            outbox.unlock(self.db, self.cfg, self.clock, self.aming, sent=True)

    def test_unlock_sent_keeps_message_replied(self):
        mid, oid = self.unknown("send_timeout_not_persisted")
        outbox.unlock(self.db, self.cfg, self.clock, self.aming, sent=True)
        self.assertEqual(self.msg_status(mid), "replied")
        self.assertIsNotNone(outbox.live_for_message(self.db, mid))
        self.assertEqual(self.rec(), [])

    def test_lock_moves_to_remaining_open_send(self):
        a, oid_a = self.unknown("send_timeout_but_persisted", TEXT)
        b = self.incoming("还有一件事")
        self.world.set_fault("send_timeout_not_persisted", 1)
        _, oid_b = outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, b, [], PREFIX + "第二条")
        res = dict((o, s) for o, s, _ in self.rec())
        self.assertEqual(res[oid_a], "sent")
        self.assertEqual(self.lock()["outbox_id"], oid_b)


if __name__ == "__main__":
    unittest.main()
