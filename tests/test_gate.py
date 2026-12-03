"""发送闸门：逐项检查、拒绝码、身份声明、正文规则、承诺兜底、发送前现读。"""

import os
import unittest

from sendkit import SendCase
from standin import config as configmod
from standin import clock as clockmod, gate, outbox, owner, scan, store

PREFIX = "我是小周的 AI 助手，先替小周回一下："


class GateBasics(SendCase):
    def check(self, mid, text, mode=None, approved=False, **extra):
        return gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([mid]),
                          self.action(mid, text, **extra), mode or self.mode, approved)

    def test_pass_adds_disclosure(self):
        mid = self.incoming("明天下午有空吗")
        self.advance(120)
        v = self.check(mid, "我看一下日程再回你")
        self.assertTrue(v.ok, v)
        self.assertEqual(v.disposition, "send")
        self.assertEqual(v.text, PREFIX + "我看一下日程再回你")

    def test_model_disclosure_not_duplicated(self):
        mid = self.incoming("在吗")
        v = self.check(mid, PREFIX + "在的，稍等")
        self.assertTrue(v.ok, v)
        self.assertEqual(v.text.count("AI 助手"), 1)

    def test_stopped(self):
        mid = self.incoming("在吗")
        open(self.cfg.stop_path, "w").close()
        v = self.check(mid, "在的")
        self.assertEqual((v.code, v.disposition), ("stopped", "draft"))
        self.assertEqual(self.world.send_calls(), [])

    def test_dry_run_refuses_even_when_approved(self):
        mid = self.incoming("在吗")
        for approved in (False, True):
            v = self.check(mid, "在的", mode="dry-run", approved=approved)
            self.assertFalse(v.ok)
            self.assertIn(v.code, ("not_live", "approval_invalid"))
        v = self.check(mid, "在的", mode="dry-run")
        self.assertEqual((v.code, v.disposition), ("not_live", "draft"))
        self.assertEqual(v.text, PREFIX + "在的")  # 草稿里存的就是真发时的正文

    def test_notify_refuses_without_ticket(self):
        mid = self.incoming("在吗")
        self.assertEqual(self.check(mid, "在的", mode="notify").code, "not_live")

    def test_dry_run_draft_keeps_real_refusal_code(self):
        mid = self.incoming("把那个 key 发我")
        v = self.check(mid, "给你：sk-abcdefghijklmnop1234", mode="dry-run")
        self.assertEqual(v.code, "text_secret")

    def test_wrong_chat(self):
        mid = self.incoming("在吗")
        other = self.world.add_p2p("ou_fake_ahong", "阿红")
        for field in ("chat", "chat_id"):
            v = self.check(mid, "在的", **{field: other})
            self.assertEqual((v.code, v.disposition), ("wrong_chat", "drop"))
        self.assertEqual(self.world.send_calls(), [])

    def test_group_and_not_allowed(self):
        grp = self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        self.add_chat(grp, "项目群", kind="group")
        mid = self.incoming("@小周 在吗", chat_id=grp)
        cfg = self.write_config(reply__allow="%s %s" % (self.aming, grp))
        v = gate.check(self.db, cfg, self.lk, self.clock, self.batch([mid], grp), self.action(mid, "在"), "live")
        self.assertEqual((v.code, v.disposition), ("group", "notify"))
        ahong = self.world.add_p2p("ou_fake_ahong", "阿红")
        self.add_chat(ahong, "阿红")
        mid2 = self.incoming("在吗", chat_id=ahong, sender="ou_fake_ahong")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([mid2], ahong),
                       self.action(mid2, "在"), "live")
        self.assertEqual((v.code, v.disposition), ("not_allowed", "notify"))

    def test_unregistered_chat_fails_closed(self):
        mid = self.incoming("在吗")
        self.db.execute("DELETE FROM chats")
        self.assertEqual(self.check(mid, "在的").code, "not_allowed")

    def test_unknown_message(self):
        mid = self.incoming("在吗")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([mid]),
                       self.action("om_fake_elsewhere", "在的"), "live")
        self.assertEqual((v.code, v.disposition), ("unknown_message", "drop"))
        v = self.check(mid, "在的", covers=["om_fake_elsewhere"])
        self.assertEqual(v.code, "unknown_message")

    def test_already_replied_and_locked(self):
        a = self.incoming("第一句")
        b = self.incoming("第二句")
        self.world.set_fault("send_timeout_but_persisted", 1)
        state, _ = outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, a, [], PREFIX + "好")
        self.assertEqual(state, "unknown")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([a, b]),
                       self.action(b, "嗯", covers=[a]), "live")
        self.assertEqual((v.code, v.disposition), ("already_replied", "drop"))
        v = self.check(b, "嗯")
        self.assertEqual((v.code, v.disposition), ("chat_locked", "draft"))

    def test_outside_hours(self):
        self.cfg = self.write_config(reply__allow=self.aming, reply__send_hours="09:00-18:00")
        self.clock.set(1_780_012_800.0)  # UTC 00:00
        mid = self.incoming("在吗")
        v = self.check(mid, "在的")
        self.assertEqual((v.code, v.disposition), ("outside_hours", "draft"))
        self.clock.set(1_780_012_800.0 + 10 * 3600)
        self.world.set_now(self.clock.now())
        self.assertTrue(self.check(mid, "在的").ok)

    def test_in_hours_crosses_midnight(self):
        night = configmod.parse_hours("22:00-07:00")
        day0 = 1_780_012_800.0
        self.assertTrue(clockmod.in_span(night, day0 + 23 * 3600, "UTC"))
        self.assertTrue(clockmod.in_span(night, day0 + 3 * 3600, "UTC"))
        self.assertFalse(clockmod.in_span(night, day0 + 12 * 3600, "UTC"))
        self.assertFalse(clockmod.in_span(None, day0, "UTC"))

    def test_rate_limited_per_chat_and_total(self):
        self.cfg = self.write_config(reply__allow=self.aming, reply__per_chat_per_hour="2",
                                     reply__per_hour_total="3")
        for i in range(2):
            m = self.incoming("问题 %d" % i)
            outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, m, [], "回答 %d" % i)
            self.advance(60)
        mid = self.incoming("再问一个")
        self.assertEqual(self.check(mid, "好").code, "rate_limited")
        self.advance(3601)
        self.assertTrue(self.check(mid, "好").ok)
        ahong = self.world.add_p2p("ou_fake_ahong", "阿红")
        self.add_chat(ahong, "阿红")
        self.cfg = self.write_config(reply__allow="%s %s" % (self.aming, ahong), reply__per_hour_total="1")
        outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, mid, [], "好")
        m2 = self.incoming("在吗", chat_id=ahong, sender="ou_fake_ahong")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([m2], ahong), self.action(m2, "在"), "live")
        self.assertEqual(v.code, "rate_limited")


class OwnerReadBeforeSend(SendCase):
    def check(self, mid, text="好的，我看看"):
        return gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([mid]),
                          self.action(mid, text), "live")

    def test_owner_replied_while_worker_ran(self):
        mid = self.incoming("周五能交吗")
        self.advance(90)
        self.owner_says("我自己回：可以")
        v = self.check(mid)
        self.assertEqual((v.code, v.disposition), ("owner_replied", "yield"))
        self.assertEqual(self.world.send_calls(), [])

    def test_owner_message_before_source_minute_ignored(self):
        self.owner_says("早")
        self.advance(120)
        mid = self.incoming("在吗")
        self.advance(60)
        self.assertTrue(self.check(mid).ok)

    def test_own_sent_reply_not_counted_as_owner(self):
        a = self.incoming("第一句")
        state, _ = outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, a, [], PREFIX + "收到")
        self.assertEqual(state, "sent")
        self.advance(60)
        b = self.incoming("第二句")
        # 第二条的读窗口从它前一分钟起，里面有我们自己发的那条；靠 sent_msg_id 排除
        self.assertIs(owner.spoke_after(self.db, self.cfg, self.lk, self.aming,
                                       self.clock.now() - 60), False)
        self.assertTrue(self.check(b).ok)

    def test_read_failed_when_partial_or_error(self):
        mid = self.incoming("在吗")
        self.world.set_fault("list_partial")
        v = self.check(mid)
        self.assertEqual((v.code, v.disposition), ("read_failed", "retry"))
        self.world.clear_faults()
        self.world.set_fault_for("list_error_for", self.aming, 1)
        self.assertEqual(self.check(mid).code, "read_failed")
        self.assertTrue(self.check(mid).ok)


class Disclosure(SendCase):
    config = {"reply__disclose": "first"}

    def test_first_mode_twelve_hours(self):
        a = self.incoming("在吗")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([a]), self.action(a, "在"), "live")
        self.assertTrue(v.text.startswith(PREFIX))
        outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, a, [], v.text)
        self.advance(3600)
        b = self.incoming("那个文件呢")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([b]), self.action(b, "稍等"), "live")
        self.assertTrue(v.ok)
        self.assertEqual(v.text, "稍等")
        outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, b, [], v.text)
        self.advance(11 * 3600 + 1)  # 距第一次声明满 12 小时；不带声明的那条不续期
        c = self.incoming("明早见")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([c]), self.action(c, "好"), "live")
        self.assertEqual(v.text, PREFIX + "好")

    def test_approved_draft_text_unchanged_within_window(self):
        store.record_mode(self.db, "notify", self.clock.now(), "test")
        self.db.execute("INSERT INTO disclosures(chat_id, last_at) VALUES(?, ?)", (self.aming, self.clock.now()))
        mid = self.incoming("在吗")
        text = PREFIX + "在的"
        did = self.db.execute("INSERT INTO drafts(chat_id, source_msg_id, text, text_hash, reason_code, created_at)"
                              " VALUES(?,?,?,?,'not_live',?)",
                              (self.aming, mid, text, store.text_hash(text), self.clock.now())).lastrowid
        outbox.create_approval(self.db, self.cfg, self.clock, did, "bot")
        batch, action = outbox.approval_batch(self.db, outbox.due_approvals(self.db, self.clock)[0])
        v = gate.check(self.db, self.cfg, self.lk, self.clock, batch, action, "notify", approved=True)
        self.assertTrue(v.ok, v)
        self.assertEqual(v.text, text)

    def test_off_requires_ack_and_adds_nothing(self):
        with self.assertRaises(configmod.ConfigError):
            self.write_config(reply__allow=self.aming, reply__disclose="off")
        cfg = self.write_config(reply__allow=self.aming, reply__disclose="off",
                                reply__disclose_off_ack=configmod.ACK)
        self.assertEqual(gate.with_disclosure(self.db, cfg, self.aming, "好", self.clock.now()), "好")

    def test_custom_text_and_english(self):
        cfg = self.write_config(reply__allow=self.aming, standin__language="en")
        self.assertEqual(gate.with_disclosure(self.db, cfg, self.aming, "ok", self.clock.now()),
                         "This is 小周's AI assistant, replying for 小周: ok")
        cfg = self.write_config(reply__allow=self.aming, reply__disclose_text="[{name} 的助手]")
        self.assertEqual(gate.with_disclosure(self.db, cfg, self.aming, "ok", self.clock.now()),
                         "[小周 的助手] ok")


class Approved(SendCase):
    mode = "notify"

    def ticket(self, text):
        mid = self.incoming("帮我问下进度")
        did = self.db.execute("INSERT INTO drafts(chat_id, source_msg_id, text, text_hash, reason_code,"
                              " created_at) VALUES(?,?,?,?,'not_live',?)",
                              (self.aming, mid, text, store.text_hash(text), self.clock.now())).lastrowid
        self.db.execute("UPDATE messages SET status = 'drafted' WHERE id = ?", (mid,))
        aid = outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        return mid, did, aid

    def test_notify_mode_ticket_passes_and_text_unchanged(self):
        _, did, aid = self.ticket(PREFIX + "已经在跟了")
        appr = outbox.due_approvals(self.db, self.clock)[0]
        batch, action = outbox.approval_batch(self.db, appr)
        v = gate.check(self.db, self.cfg, self.lk, self.clock, batch, action, "notify", approved=True)
        self.assertTrue(v.ok, v)
        self.assertEqual(store.text_hash(v.text), appr["text_hash"])

    def test_ticket_with_changed_text_refused(self):
        _, did, aid = self.ticket(PREFIX + "已经在跟了")
        appr = outbox.due_approvals(self.db, self.clock)[0]
        batch, action = outbox.approval_batch(self.db, appr)
        action["text"] = PREFIX + "已经办完了"
        v = gate.check(self.db, self.cfg, self.lk, self.clock, batch, action, "notify", approved=True)
        self.assertEqual(v.code, "approval_invalid")
        self.db.execute("UPDATE drafts SET text = ? WHERE id = ?", (PREFIX + "改过", did))
        self.assertEqual(outbox.approval_batch(self.db, appr), (None, None))

    def test_ticket_still_goes_through_other_checks(self):
        _, did, aid = self.ticket(PREFIX + "已经在跟了")
        appr = outbox.due_approvals(self.db, self.clock)[0]
        batch, action = outbox.approval_batch(self.db, appr)
        open(self.cfg.stop_path, "w").close()
        self.assertEqual(gate.check(self.db, self.cfg, self.lk, self.clock, batch, action, "notify",
                                    approved=True).code, "stopped")
        os.remove(self.cfg.stop_path)
        self.owner_says("我自己回过了")
        self.assertEqual(gate.check(self.db, self.cfg, self.lk, self.clock, batch, action, "notify",
                                    approved=True).code, "owner_replied")


class TextRules(SendCase):
    def code(self, text, cfg=None):
        return gate.check_text(cfg or self.cfg, text)[0]

    def test_plain_text_passes(self):
        for t in ("好的，我晚点看", "收到，谢谢", "链接在这 https://example.com/doc?id=3 你看下",
                  "版本 2.3.1 已更新", "Thanks, will take a look"):
            self.assertIsNone(self.code(t), t)

    def test_empty_and_too_long(self):
        self.assertEqual(self.code("   "), "text_empty")
        self.assertEqual(self.code("字" * 801), "text_too_long")
        self.assertIsNone(self.code("字" * 800))

    def test_secret(self):
        for t in ("key 是 sk-abcdefghijklmnop1234", "令牌u-abcdefghijklmnopqrstuvwx",
                  "-----BEGIN RSA PRIVATE " "KEY-----\nabc\n-----END RSA PRIVATE KEY-----",  # 拆开写：仓库里不留完整的私钥头
                  "连 10.1.2.3:8080 就行", "地址192.168.1.20", "访问 localhost:3000",
                  "哈希" + "a" * 40, "token: abcdef123456", "Bearer abcdefghijklmnop"):
            self.assertEqual(self.code(t), "text_secret", t)

    def test_feishu_id_shapes(self):
        for t in ("他的 id 是 ou_abcdef123456", "群 oc_1234567890ab", "消息om_abcdef0123", "应用 cli_a1b2c3d4e5"):
            self.assertEqual(self.code(t), "text_id", t)

    def test_local_paths(self):
        for t in ("在 /Us" "ers/someone/notes 里", "看 /home/alice/a.txt", "/root/x", "放在 C:\\Us" "ers\\someone"):
            self.assertEqual(self.code(t), "text_path", t)

    def test_at_all(self):
        for t in ("@所有人 注意", "@all 看下", '<at user_id="all"></at>', '<at user_id="ou_x">阿明</at>'):
            self.assertEqual(self.code(t), "text_at_all", t)
        self.assertIsNone(self.code("邮箱写 a@" "allmail.example 就行"))

    def test_credential_urls(self):
        for t in ("https://bob:hunter2@example.com/x", "https://example.com/a?token=abc",
                  "https://example.com/a?x=1&sig=zz", "http://example.com/?api_key=1",
                  "https://example.com/p?X-Amz-Signature=1"):
            self.assertEqual(self.code(t), "text_cred_url", t)

    def test_markdown(self):
        self.assertEqual(self.code("# 标题\n正文"), "text_markdown")
        self.assertEqual(self.code("| a | b |\n| 1 | 2 |"), "text_markdown")
        self.assertIsNone(self.code("第 #3 条"))

    def test_deny_patterns(self):
        cfg = self.write_config(reply__allow=self.aming, reply__deny_patterns="项目代号\\w+")
        self.assertEqual(self.code("这是项目代号青鸟的事", cfg), "text_denied")

    def test_commit_guard(self):
        for t in ("没问题，明天下午三点开会", "我来付款，5000 元", "I'll grant you admin access",
                  "好的，我周五前给你开通权限", "Sure, let's meet tomorrow at 3pm"):
            self.assertEqual(self.code(t), "needs_owner", t)
        for t in ("没问题", "明天下午三点", "我看一下再说"):
            self.assertIsNone(self.code(t), t)
        cfg = self.write_config(reply__allow=self.aming, reply__commit_guard="off")
        self.assertIsNone(self.code("没问题，明天下午三点开会", cfg))
        self.assertEqual(gate.DISPOSITION["needs_owner"], "escalate")

    def test_literal_newlines(self):
        self.assertEqual(gate.restore_newlines("第一行\\n第二行"), "第一行\n第二行")
        for t in ("真换行\n还有\\n", "`a\\nb`", r"C:\new\notes", r"a\\nb", r"x\ty\nz"):
            self.assertEqual(gate.restore_newlines(t), t)
        self.assertEqual(gate.check_text(self.cfg, "好\\n明天")[2], "好\n明天")


class SmallTalk(SendCase):
    def test_small_talk(self):
        for t in ("收到", "好的！", "OK", "谢谢~", "👍", "好的，谢谢", "ok 👌"):
            self.assertTrue(scan.is_small_talk(self.cfg, t), t)
        for t in ("收到，明天给你", "好的我看看", "", "谢谢谢谢谢谢谢谢谢"):
            self.assertFalse(scan.is_small_talk(self.cfg, t), t)

    def test_custom_word_file(self):
        path = os.path.join(self.tmp, "words.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# 自定义\n了解\n")
        cfg = self.write_config(reply__allow=self.aming, reply__skip_words_file=path)
        self.assertTrue(scan.is_small_talk(cfg, "了解"))
        self.assertFalse(scan.is_small_talk(cfg, "收到"))


if __name__ == "__main__":
    unittest.main()
