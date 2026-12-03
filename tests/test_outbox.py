"""出站：意图先落盘、发送结果三分类、读回核对、failed 的边界、批准票据、崩溃点。"""

import json
import os
import unittest
from unittest import mock

from sendkit import SendCase
from standin import lark as larkmod
from standin import outbox, store

PREFIX = "我是小周的 AI 助手，先替小周回一下："


class Deliver(SendCase):
    def send(self, mid, text=PREFIX + "收到，我晚点看", covers=(), lk=None, **kw):
        return outbox.deliver(self.db, self.cfg, lk or self.lk, self.clock, self.aming, mid, list(covers), text, **kw)

    def test_idem_key(self):
        k = outbox.idem_key("oc_a", "om_b", 1)
        self.assertEqual(len(k), 43)
        self.assertTrue(k.startswith("sd-"))
        self.assertEqual(k, outbox.idem_key("oc_a", "om_b", 1))
        self.assertNotEqual(k, outbox.idem_key("oc_a", "om_b", 2))

    def test_sent_and_read_back(self):
        a = self.incoming("在吗")
        b = self.incoming("想问个事")
        state, oid = self.send(b, covers=[a])
        self.assertEqual(state, "sent")
        row = self.outbox_row(oid)
        self.assertEqual(row["sent_msg_id"], self.world.replies_to(b)[0]["message_id"])
        self.assertEqual(json.loads(row["covers"]), [a])
        self.assertEqual((self.msg_status(a), self.msg_status(b)), ("replied", "replied"))
        self.assertIsNone(self.lock())
        calls = self.sends()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["sub"], "im +messages-reply")
        self.assertEqual(calls[0]["stdin"], PREFIX + "收到，我晚点看")  # 正文走 stdin
        self.assertEqual(calls[0]["flags"]["--idempotency-key"], outbox.idem_key(self.aming, b, 1))
        self.assertIsNotNone(outbox.live_for_message(self.db, a))
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM disclosures WHERE chat_id = ?", (self.aming,)).fetchone())

    def test_readback_mismatch_is_sent_unverified_and_locks(self):
        mid = self.incoming("在吗")
        self.world.set_fault("send_ok_readback_mismatch", 1)
        state, oid = self.send(mid)
        self.assertEqual(state, "sent_unverified")
        self.assertEqual(self.lock()["reason"], "sent_unverified")
        self.assertTrue(outbox.is_locked(self.db, self.aming))
        self.assertEqual(len(self.sends()), 1)

    def test_readback_failure_is_sent_unverified(self):
        mid = self.incoming("在吗")
        self.world.set_fault("mget_error", 1)
        self.assertEqual(self.send(mid)[0], "sent_unverified")

    def test_unknown_outcomes_lock_and_never_retry(self):
        for fault in ("send_timeout_but_persisted", "send_timeout_not_persisted", "send_crash_after_persist"):
            with self.subTest(fault=fault):
                self.db.execute("DELETE FROM chat_locks")
                mid = self.incoming("问 " + fault)
                self.world.reset_calls()
                self.world.set_fault(fault, 1)
                state, oid = self.send(mid)
                self.assertEqual(state, "unknown")
                self.assertEqual(self.lock()["outbox_id"], oid)
                self.assertEqual(self.msg_status(mid), "replied")
                self.assertEqual(len(self.sends()), 1)
                self.assertEqual(self.drafts(), [])

    def test_business_error_is_failed_and_drafted(self):
        a = self.incoming("在吗")
        b = self.incoming("想问个事")
        self.world.set_fault("send_business_error", 1)
        state, oid = self.send(b, covers=[a])
        self.assertEqual(state, "failed")
        self.assertIsNone(self.lock())
        self.assertEqual((self.msg_status(a), self.msg_status(b)), ("drafted", "drafted"))
        self.assertIsNone(outbox.live_for_message(self.db, b))
        d = self.drafts("send_failed")
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]["text"], PREFIX + "收到，我晚点看")
        self.assertEqual(len(self.notices("send_failed")), 1)
        self.assertEqual(len(self.sends()), 1)  # 不自动重发

    def test_local_error_is_failed(self):
        mid = self.incoming("在吗")
        broken = larkmod.Lark([os.path.join(self.tmp, "no-such-lark-cli")], "standin")
        state, oid = self.send(mid, lk=broken)
        self.assertEqual(state, "failed")
        self.assertEqual(len(self.drafts("send_failed")), 1)

    def test_auth_failure_is_failed_and_marks_lark_unavailable(self):
        mid = self.incoming("在吗")
        self.world.set_fault("auth_expired")
        state, _ = self.send(mid)
        self.assertEqual(state, "failed")
        self.assertIsNotNone(store.get_meta(self.db, "lark_unavailable_since"))
        self.assertEqual(self.alerts, [("lark_unavailable", True)])
        self.assertEqual(len(self.drafts("send_failed")), 1)

    def test_ok_without_code_but_nonzero_exit_is_unknown(self):
        mid = self.incoming("在吗")
        fake = mock.Mock()
        fake.reply.return_value = larkmod.classify(3, '{"ok": true, "data": {"message_id": "om_x"}}', "")
        self.assertEqual(self.send(mid, lk=fake)[0], "unknown")
        fake.mget.assert_not_called()

    def test_network_error_without_code_is_unknown(self):
        mid = self.incoming("在吗")
        fake = mock.Mock()
        fake.reply.return_value = larkmod.classify(1, "", '{"ok": false, "error": {"type": "network"}}')
        self.assertEqual(self.send(mid, lk=fake)[0], "unknown")

    def test_second_intent_for_same_message_rejected(self):
        mid = self.incoming("在吗")
        self.send(mid)
        with self.assertRaises(outbox.AlreadyLive):
            self.send(mid, text="又一条")
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 1)

    def test_cc_only_in_live_with_notify_each_send(self):
        mid = self.incoming("在吗")
        self.send(mid)
        self.assertEqual(len(self.notices("cc")), 1)
        store.record_mode(self.db, "notify", self.clock.now(), "test")
        self.send(self.incoming("还在吗"))
        self.assertEqual(len(self.notices("cc")), 1)
        store.record_mode(self.db, "live", self.clock.now(), "test")
        self.cfg = self.write_config(reply__allow=self.aming, reply__notify_each_send="off")
        self.send(self.incoming("再问"))
        self.assertEqual(len(self.notices("cc")), 1)

    def test_log_has_no_body(self):
        mid = self.incoming("在吗")
        self.send(mid, text=PREFIX + "独特正文甲乙丙")
        logs = os.path.join(self.cfg.state_dir, "logs")
        blob = ""
        for f in os.listdir(logs):
            with open(os.path.join(logs, f), encoding="utf-8") as fh:
                blob += fh.read()
        self.assertIn("send_result", blob)
        self.assertNotIn("独特正文甲乙丙", blob)


class CrashPoints(SendCase):
    def crash(self, point):
        mid = self.incoming("在吗")
        with mock.patch.dict(os.environ, {"STANDIN_TEST_CRASH_AT": point}):
            with self.assertRaises(outbox.CrashForTest):
                outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, mid, [], PREFIX + "在的")
        row = self.db.execute("SELECT * FROM outbox").fetchone()
        self.assertEqual(row["state"], "pending")
        self.assertEqual(self.msg_status(mid), "replied")
        return mid, row["id"]

    def test_crash_after_intent_never_sends(self):
        mid, oid = self.crash("after_intent")
        self.assertEqual(self.sends(), [])
        res = outbox.reconcile(self.db, self.cfg, self.lk, self.clock)
        self.assertEqual(res, [(oid, None, "not_seen_yet")])
        self.assertEqual(self.lock()["reason"], "pending")
        self.advance(600)
        outbox.reconcile(self.db, self.cfg, self.lk, self.clock)
        self.advance(300)
        res = outbox.reconcile(self.db, self.cfg, self.lk, self.clock)
        self.assertEqual(res, [(oid, "not_found", "two_full_reads")])
        self.assertEqual(self.sends(), [])  # 全程没有发送调用
        self.assertEqual(self.drafts("not_found")[0]["note"], outbox.NOT_FOUND_NOTE)

    def test_crash_after_call_reconciles_to_sent(self):
        mid, oid = self.crash("after_call")
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(outbox.reconcile(self.db, self.cfg, self.lk, self.clock), [(oid, "sent", "found")])
        self.assertIsNone(self.lock())
        self.assertEqual(len(self.sends()), 1)

    def test_crash_before_record_reconciles_to_sent(self):
        mid, oid = self.crash("before_record")
        self.assertEqual(outbox.reconcile(self.db, self.cfg, self.lk, self.clock), [(oid, "sent", "found")])
        self.assertEqual(self.outbox_row(oid)["sent_msg_id"], self.world.replies_to(mid)[0]["message_id"])
        self.assertEqual(len(self.world.replies_to(mid)), 1)


class Approvals(SendCase):
    mode = "notify"

    def draft(self, text=PREFIX + "下周给你"):
        mid = self.incoming("什么时候能好")
        self.db.execute("UPDATE messages SET status = 'drafted' WHERE id = ?", (mid,))
        return mid, self.db.execute(
            "INSERT INTO drafts(chat_id, source_msg_id, text, text_hash, reason_code, created_at)"
            " VALUES(?,?,?,?,'not_live',?)", (self.aming, mid, text, store.text_hash(text), self.clock.now())).lastrowid

    def refused(self, did, code):
        with self.assertRaises(outbox.ApprovalRefused) as cm:
            outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        self.assertEqual(cm.exception.code, code)

    def test_ticket_only_no_send(self):
        _, did = self.draft()
        aid = outbox.create_approval(self.db, self.cfg, self.clock, did, "bot")
        row = self.db.execute("SELECT * FROM approvals WHERE id = ?", (aid,)).fetchone()
        self.assertEqual(row["expires_at"] - row["created_at"], 86400)
        self.assertEqual(row["text_hash"], store.text_hash(PREFIX + "下周给你"))
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])

    def test_refusals(self):
        _, did = self.draft()
        self.refused(999, "no_draft")
        outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        self.refused(did, "duplicate_ticket")
        _, d2 = self.draft()
        self.db.execute("UPDATE drafts SET text = NULL WHERE id = ?", (d2,))
        self.refused(d2, "text_gone")
        _, d3 = self.draft()
        self.db.execute("UPDATE drafts SET state = 'dropped' WHERE id = ?", (d3,))
        self.refused(d3, "not_open")
        store.record_mode(self.db, "dry-run", self.clock.now(), "test")
        _, d4 = self.draft()
        self.refused(d4, "dry_run")

    def test_expiry(self):
        _, did = self.draft()
        aid = outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        self.advance(86401)
        self.assertEqual(outbox.due_approvals(self.db, self.clock), [])
        st = self.db.execute("SELECT state FROM approvals WHERE id = ?", (aid,)).fetchone()[0]
        self.assertEqual(st, "expired")
        outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")  # 过期后可以重新批

    def test_approved_send_marks_draft(self):
        mid, did = self.draft()
        outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        appr = outbox.due_approvals(self.db, self.clock)[0]
        batch, action = outbox.approval_batch(self.db, appr)
        self.assertEqual((batch["chat_id"], batch["message_ids"]), (self.aming, [mid]))
        state, oid = outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, mid, [], action["text"],
                                    via="approve", draft_id=did)
        self.assertEqual(state, "sent")
        self.assertEqual(self.db.execute("SELECT state FROM drafts WHERE id = ?", (did,)).fetchone()[0], "sent")
        self.assertEqual(self.world.replies_to(mid)[0]["text"], PREFIX + "下周给你")  # 正文原样

    def test_approved_send_failure_marks_draft_failed(self):
        mid, did = self.draft()
        self.world.set_fault("send_business_error", 1)
        state, _ = outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, mid, [], PREFIX + "下周给你",
                                  via="approve", draft_id=did)
        self.assertEqual(state, "failed")
        self.assertEqual(self.db.execute("SELECT state FROM drafts WHERE id = ?", (did,)).fetchone()[0], "failed")
        self.assertEqual(len(self.drafts("send_failed")), 1)


if __name__ == "__main__":
    unittest.main()
