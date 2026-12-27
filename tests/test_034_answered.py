"""机主自己回过了：同一个会话里更早的、还挂着等批的草稿作废。之后新生成的、别的会话的、还有一条没答到的都不动。

人名和 ID 全部虚构（机主「小周」、同事「阿明」「阿红」）。
"""

import contextlib
import io
from unittest import mock

from tickkit import TickCase
from sendkit import SendCase
from standin import cli, gate, outbox, owner, store

AHONG = "ou_fake_ahong"


class Answered(TickCase):
    mode = "notify"

    def states(self):
        return [d["state"] for d in self.drafts()]

    def draft_for(self, text, **kw):
        mid = self.aming_says(text, **kw)
        self.tick()
        return mid


class Notify(Answered):
    def test_earlier_draft_is_dropped_once_the_owner_has_answered(self):
        self.draft_for("周五的会改到几点？")
        self.assertEqual(self.states(), ["open"])
        self.advance(120)
        self.world.owner_says(self.aming, "改到三点")
        self.tick()
        self.assertEqual(self.states(), ["dropped"])
        self.assertEqual(self.user_sends(), [])
        n = len(self.agent_calls())
        self.tick()
        self.assertEqual(len(self.agent_calls()), n)  # 作废不会让消息重新起草

    def test_every_earlier_draft_in_the_chat_goes(self):
        self.draft_for("周五的会改到几点？")
        self.draft_for("会议室订在哪？")
        self.world.owner_says(self.aming, "三点，老地方")
        self.tick()
        self.assertEqual(self.states(), ["dropped", "dropped"])

    def test_draft_made_after_the_owner_spoke_is_kept(self):
        self.draft_for("周五的会改到几点？")
        self.world.owner_says(self.aming, "改到三点")
        self.aming_says("那地点呢？")  # 和机主那句在同一分钟里，靠顺序号分先后
        self.tick()
        self.assertEqual(self.states(), ["dropped", "open"])
        for _ in range(3):
            self.tick()
        self.assertEqual(self.states(), ["dropped", "open"])

    def test_draft_written_after_the_owner_spoke_is_kept_even_if_the_message_is_older(self):
        """消息在机主说话之前，草稿在那以后才写出来：是新草稿，不动。"""
        self.draft_for("周五的会改到几点？")
        self.world.owner_says(self.aming, "改到三点")
        self.advance(600)
        self.db.execute("UPDATE drafts SET created_at = ?", (self.clock.now(),))
        self.tick()
        self.assertEqual(self.states(), ["open"])

    def _same_minute(self, code, **cfg):
        """小周说完话 20 秒后（同一分钟）才写成、答的是更早那条消息的草稿。飞书给的发言时间只到分钟。"""
        self.advance(-self.clock.now() % 60)
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.advance(-self.clock.now() % 60)
        self.world.owner_says(self.aming, "改到三点")
        self.db.execute("UPDATE drafts SET created_at = ?, reason_code = ?", (self.clock.now() + 20, code))
        self.tick()
        return self.states()

    def test_same_minute_is_kept_when_nothing_shows_which_came_first(self):
        for code in ("outside_hours", "text_secret", "rate_limited", "needs_owner"):  # 闸门还没现读会话就拒了
            with self.subTest(code):
                self.assertEqual(self._same_minute(code)[-1], "open")
                self.db.execute("DELETE FROM drafts")

    def test_same_minute_goes_when_the_gate_had_just_seen_no_answer(self):
        """这几种草稿写成之前，闸门刚现读过会话、小周还没说话：他那句一定在后面。"""
        for code in owner.LOOKED:
            with self.subTest(code):
                self.assertEqual(self._same_minute(code)[-1], "dropped")
                self.db.execute("DELETE FROM drafts")

    def test_owner_speaks_between_the_last_look_and_the_draft(self):
        """正文起草好、闸门刚看过会话，小周这时说了话，草稿随后才入库：早一瞬间就是让路、没有草稿，所以下一轮作废，不挂着。"""
        self.advance(-self.clock.now() % 60)
        self.aming_says("周五的会改到几点？")
        real = gate.check

        def check(*a, **kw):
            v = real(*a, **kw)
            self.world.owner_says(self.aming, "改到三点")
            return v
        with mock.patch.object(gate, "check", check):
            self.tick(advance=0)
        self.assertEqual([(d["state"], d["reason_code"]) for d in self.drafts()], [("open", "not_live")])
        self.tick()
        self.assertEqual(self.states(), ["dropped"])
        self.aming_says("那地点呢？")  # 之后新来的照样有新草稿，不受影响
        self.tick(advance=5)
        self.tick(advance=5)
        self.assertEqual(self.states(), ["dropped", "open"])

    def test_other_chats_are_left_alone(self):
        ahong = self.world.add_p2p(AHONG, "阿红")
        self.cfg = self.write_config(reply__allow="%s %s" % (self.aming, ahong), owner_aware__wait_for_owner_s="0")
        self.aming_says("周五的会改到几点？")
        self.aming_says("合同放哪了？", ahong, AHONG)
        self.tick()
        self.advance(120)
        self.world.owner_says(self.aming, "改到三点")
        self.tick()
        self.assertEqual({d["chat_id"]: d["state"] for d in self.drafts()}, {self.aming: "dropped", ahong: "open"})

    def test_draft_that_also_answers_a_later_message_is_kept(self):
        """一份草稿答了两条，机主的话夹在中间：后一条还没人答，不动。"""
        first = self.draft_for("周五的会改到几点？")
        self.world.owner_says(self.aming, "改到三点")
        last = self.aming_says("那地点呢？")
        self.db.execute("UPDATE drafts SET covers = ? WHERE source_msg_id = ?", ('["%s"]' % last, first))
        self.tick()
        self.assertEqual(self.states()[0], "open")

    def test_assistant_reply_does_not_count_as_the_owner(self):
        self.draft_for("周五的会改到几点？")
        self.draft_for("会议室订在哪？")
        self.world.owner_commands_bot("发 2")
        self.tick()
        self.tick()
        self.assertEqual(len(self.user_sends()), 1)
        self.assertEqual(self.states(), ["open", "sent"])

    def test_without_position_numbers_the_same_minute_is_kept(self):
        """没有顺序号时同一分钟里分不清先后：不动，等机主下次说话再说。"""
        self.draft_for("周五的会改到几点？")
        ts = self.rows("SELECT ts FROM messages")[0][0]
        self.db.execute("UPDATE messages SET pos = NULL")
        owner.record_activity(self.db, self.aming, ts)
        self.assertEqual(owner.drop_answered(self.db), 0)
        owner.record_activity(self.db, self.aming, ts + 120)
        self.assertEqual(owner.drop_answered(self.db), 1)

    def test_approving_after_answering_says_why(self):
        self.draft_for("周五的会改到几点？")
        self.advance(120)
        self.world.owner_says(self.aming, "改到三点")
        self.tick()
        self.world.owner_commands_bot("发 1")
        self.tick()
        self.assertEqual(self.user_sends(), [])
        self.assertIn("你自己回过", self.notices("command_reply")[-1]["text"])

    def test_approved_just_before_the_owner_answered(self):
        """先批准、又自己回了：不发，告诉他一次，草稿不留着。"""
        self.draft_for("周五的会改到几点？")
        outbox.create_approval(self.db, self.cfg, self.clock, 1, "cli")
        self.world.owner_says(self.aming, "改到三点")
        self.tick()
        self.assertEqual((self.user_sends(), self.states()), ([], ["dropped"]))
        refused = self.notices("approval_refused")
        self.assertEqual(len(refused), 1)
        self.assertIn("你自己回过", refused[0]["text"])

    def test_ticket_waiting_for_a_full_read_is_left_to_the_approval(self):
        """票据因为读不全还留着：草稿由票据那条路定，不在这里抢先作废。"""
        self.draft_for("周五的会改到几点？")
        outbox.create_approval(self.db, self.cfg, self.clock, 1, "cli")
        owner.record_activity(self.db, self.aming, self.clock.now() + 60, 10 ** 9)
        self.assertEqual(owner.drop_answered(self.db), 0)
        self.assertEqual(self.states(), ["open"])

    def test_drafts_all_says_why_it_is_gone(self):
        self.draft_for("周五的会改到几点？")
        self.advance(120)
        self.world.owner_says(self.aming, "改到三点")
        self.tick()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict("os.environ", {"STANDIN_TEST_NOW": repr(self.clock.now())}):
            cli.main(["drafts", "--all"])
        self.assertIn("你自己回过", out.getvalue())


class Live(Answered):
    mode = "live"

    def test_same_in_live_mode(self):
        self.script({"mode": "auto", "text": "好的，我答应你明天下午三点开会。"})
        self.draft_for("明天三点能开会吗")
        self.assertEqual([d["reason_code"] for d in self.drafts()], ["needs_owner"])
        self.advance(120)
        self.world.owner_says(self.aming, "三点不行，四点")
        self.tick()
        self.assertEqual((self.states(), self.user_sends()), (["dropped"], []))


class DryRun(Answered):
    mode = "dry-run"

    def test_rehearsal_drafts_stay_to_be_looked_at(self):
        """演练时每条都是机主自己回的：都作废的话，./standin drafts 里就什么都看不到了。切到 notify 后再收。"""
        self.draft_for("周五的会改到几点？")
        self.advance(120)
        self.world.owner_says(self.aming, "改到三点")
        self.tick()
        self.assertEqual(self.states(), ["open"])
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])
        store.record_mode(self.db, "notify", self.clock.now(), "test")
        self.tick()
        self.assertEqual((self.states(), self.user_sends()), (["dropped"], []))


if __name__ == "__main__":
    import unittest
    unittest.main()


class Looked(SendCase):
    """owner.LOOKED 里的拒绝码都排在现读会话之后：小周回过的，一定先让路，写不出这样的草稿。"""

    def test_owner_reply_comes_before_every_one_of_them(self):
        ahong = self.world.add_p2p(AHONG, "阿红")
        self.add_chat(ahong, "阿红")
        away = "小周暂时不在，回来后会看。"
        self.cfg = self.write_config(reply__allow=self.aming + " " + ahong, reply__per_chat_per_hour="60")
        first = self.incoming("在吗")
        outbox.deliver(self.db, self.cfg, self.lk, self.clock, self.aming, first, [], away)
        self.advance(300)
        texts = {"repeat_reply": (away, "live"), "claim_done": ("报价单已经发给你了。", "live"), "owner_status": ("小周在路上。", "live"),
                 "wrong_name": ("阿红，小周晚点回你。", "live"), "not_live": ("接口文档在公共盘的接口目录里，看第三节。", "notify")}
        self.assertEqual(set(texts) | {"missing_scope"}, set(owner.LOOKED))
        for code, (text, mode) in texts.items():
            with self.subTest(code):
                mid = self.incoming("报价单呢")
                ask = lambda: gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([mid]), self.action(mid, text), mode).code  # noqa: E731
                self.assertEqual(ask(), code)
                self.owner_says("我来处理")
                self.assertEqual(ask(), "owner_replied")
                self.db.execute("DELETE FROM owner_activity")
                self.advance(120)
