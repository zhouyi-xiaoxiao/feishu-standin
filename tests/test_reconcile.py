"""对账：结果不明的发送怎么收尾。四种结局（sent、duplicate、not_found、读不全一直锁着）、
重复判定、延迟可见、人工 unlock，以及任何结局下都不自动重发。"""

import unittest

from sendkit import SendCase
from standin import outbox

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

    def test_read_error_counts_as_partial(self):
        mid, oid = self.unknown("send_timeout_but_persisted")
        self.world.set_fault_for("list_error_for", self.aming, 1)
        self.assertEqual(self.rec(), [(oid, None, "partial")])
        self.assertEqual(self.rec(), [(oid, "sent", "found")])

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
