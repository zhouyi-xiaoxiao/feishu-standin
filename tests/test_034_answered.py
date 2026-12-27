"""机主自己回过了：同一个会话里更早的、还挂着等批的草稿作废。之后新生成的、别的会话的、还有一条没答到的都不动。

人名和 ID 全部虚构（机主「小周」、同事「阿明」「阿红」）。
"""

import contextlib
import io
from unittest import mock

from tickkit import TickCase
from standin import cli, outbox, owner, store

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
