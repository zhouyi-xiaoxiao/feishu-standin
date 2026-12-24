"""同样的话不翻来覆去地说：没有内容的「不在、回来会看」六小时里只说一遍，一字不差的同一句最多说两遍。

拦下来的不丢：存成草稿并告诉机主对方又说了什么，机主一条口令就能放行。
人名和 ID 全部虚构（机主「小周」、同事「阿明」「阿红」）。
"""

from sendkit import AMING, SendCase
from standin import gate, outbox, owner, store
from tickkit import TickCase

AWAY = "小周暂时不在，回来后会看。"
REWORDED = "他还没回来，看到后会回复你。"
FACT = "接口文档在公共盘的接口目录里，看第三节。"


class Gate(SendCase):
    config = {"reply__per_chat_per_hour": "60"}

    def _sent(self, text, chat_id=None, sender=AMING):
        """对方来一条，我们已经回了 text。"""
        mid = self.incoming("在吗？合同的事", chat_id, sender)
        state, _ = outbox.deliver(self.db, self.cfg, self.lk, self.clock, chat_id or self.aming, mid, [], text)
        self.assertEqual(state, "sent")
        self.advance(300)

    def _check(self, text, say="急，客户在催", mode="live", **kw):
        mid = self.incoming(say)
        return gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([mid]), self.action(mid, text), mode, **kw)

    def test_same_empty_line_is_not_sent_twice(self):
        self._sent(gate.disclosure(self.cfg) + AWAY)  # 发出去的带着身份声明，比的时候要去掉
        v = self._check(AWAY)
        self.assertEqual((v.ok, v.code, v.disposition), (False, "repeat_reply", "draft"))

    def test_reworded_empty_line_is_still_empty(self):
        self._sent(AWAY)
        self.assertEqual(self._check(REWORDED).code, "repeat_reply")

    def test_first_empty_line_is_sent(self):
        self.assertTrue(self._check(AWAY).ok)

    def test_anything_with_content_is_sent_after_an_empty_line(self):
        self._sent(AWAY)
        for text in (FACT, "小周不在，合同先找阿红要。", "小周下午三点回来。", "小周看了，说可以。", "他回来了，稍等。", "三点。"):
            self.assertTrue(self._check(text).ok, text)

    def test_empty_line_is_sent_after_one_with_content(self):
        self._sent(FACT)
        self.assertTrue(self._check(AWAY).ok)

    def test_empty_line_allowed_again_after_six_hours(self):
        self._sent(AWAY)
        self.advance(6 * 3600 - 600)
        self.assertEqual(self._check(AWAY).code, "repeat_reply")
        self.advance(600)
        self.assertTrue(self._check(AWAY).ok)

    def test_owner_speaking_in_between_starts_over(self):
        self._sent(AWAY)
        self.owner_says("看到了，晚点改")
        owner.record_activity(self.db, self.aming, self.clock.now())
        self.advance(300)
        self.assertTrue(self._check(AWAY).ok)

    def test_other_chats_do_not_count(self):
        ahong = self.world.add_p2p("ou_fake_ahong", "阿红")
        self.add_chat(ahong, "阿红")
        self._sent(AWAY, ahong, "ou_fake_ahong")
        self.assertTrue(self._check(AWAY).ok)

    def test_same_sentence_twice_is_fine_third_goes_to_owner(self):
        self._sent(FACT)
        self.assertTrue(self._check(FACT, "接口文档在哪来着").ok)  # 对方又问了一次：再说一遍是应该的
        self._sent(FACT)
        v = self._check(FACT, "还是没找到")
        self.assertEqual((v.code, v.disposition), ("repeat_reply", "draft"))
        self.assertTrue(self._check("接口文档在公共盘的接口目录里，看第四节。").ok)  # 差一个字就不是同一句

    def test_short_answers_never_count(self):
        for _ in range(3):
            self._sent("可以的，三点。")
        self.assertTrue(self._check("可以的，三点。", "那周六也是三点吗").ok)

    def test_failed_sends_do_not_count(self):
        self.world.set_fault("send_business_error", 1)
        mid = self.incoming("在吗？合同的事")
        self.assertEqual(outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, mid, [], AWAY)[0], "failed")
        self.world.clear_faults()
        self.assertTrue(self._check(AWAY).ok)

    def test_owner_reply_still_wins(self):
        """机主自己已经回了：照旧让路，不是存草稿再去打扰他。"""
        self._sent(AWAY)
        mid = self.incoming("急，客户在催")
        self.owner_says("我来处理")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([mid]), self.action(mid, AWAY), "live")
        self.assertEqual((v.code, v.disposition), ("owner_replied", "yield"))

    def test_owner_can_release_the_draft(self):
        self._sent(AWAY)
        mid = self.incoming("急，客户在催")
        did = self.db.execute("INSERT INTO drafts(chat_id, source_msg_id, covers, text, text_hash, reason_code, created_at) "
                              "VALUES(?, ?, '[]', ?, ?, 'repeat_reply', ?)",
                              (self.aming, mid, AWAY, store.text_hash(AWAY), self.clock.now())).lastrowid
        outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        batch, action = outbox.approval_batch(self.db, outbox.due_approvals(self.db, self.clock)[0])
        self.assertTrue(gate.check(self.db, self.cfg, self.lk, self.clock, batch, action, "live", True).ok)

    def test_not_sent_in_dry_run_or_notify_either(self):
        self._sent(AWAY)
        for mode in ("dry-run", "notify"):
            self.assertFalse(self._check(AWAY, mode=mode).ok, mode)
            self.assertFalse(self._check(FACT, mode=mode).ok, mode)


class Live(TickCase):
    def test_second_empty_line_becomes_a_draft_the_owner_can_release(self):
        self.script({"mode": "auto", "text": AWAY}, {"mode": "auto", "text": REWORDED}, {"mode": "auto", "text": FACT})
        first = self.aming_says("在吗？合同的事")
        self.tick()
        second = self.aming_says("急，客户在催")
        self.tick(advance=600)
        self.assertEqual(len(self.user_sends()), 1)
        self.assertEqual((self.status(first), self.status(second)), ("replied", "drafted"))
        d = self.drafts("repeat_reply")
        self.assertEqual(len(d), 1)
        note = self.notices("draft")[0]["text"]
        for part in ("阿明", "急，客户在催", "看到后会回复你", "发 %d" % d[0]["id"]):
            self.assertIn(part, note)  # 机主要看得到对方又说了什么，不然以为已经回过了
        # 有内容的照常回
        self.aming_says("接口文档在哪")
        self.tick()
        self.assertEqual(len(self.user_sends()), 2)
        # 机主觉得该回，一条口令就发出
        self.world.owner_commands_bot("发 %d" % d[0]["id"])
        self.tick()
        self.assertEqual(len(self.world.replies_to(second)), 1)


class DryRun(TickCase):
    mode = "dry-run"

    def test_nothing_is_sent(self):
        self.script({"mode": "auto", "text": AWAY})
        for text in ("在吗？合同的事", "急，客户在催"):
            self.aming_says(text)
            self.tick(advance=300)
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])
        self.assertEqual([d["reason_code"] for d in self.drafts()], ["not_live", "not_live"])  # 没真发过，不算重复
