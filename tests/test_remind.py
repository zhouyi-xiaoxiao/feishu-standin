"""答应了「回来会看」、转给机主的，过几个小时他还没回：提醒他一次，只提醒他，不给对方发。

人名和 ID 全部虚构（机主「小周」、同事「阿明」「阿红」）。
"""

from standin import store
from tickkit import TickCase

AWAY = "小周暂时不在，回来后会看。"
FACT = "合同在公共盘的合同目录里。"
HOUR = 3600


class Remind(TickCase):
    def setUp(self):
        super().setUp()
        self.advance(12 * HOUR + 33 * 60 + 20)  # 拨到第二天 09:00（测试时区 UTC）

    def hours(self, n):
        for _ in range(n):
            self.tick(advance=HOUR)

    def reminders(self):
        return [r["text"] for r in self.notices("follow_up")]

    def escalate(self, mid):
        return {"mode": "json", "output": {"actions": [
            {"type": "escalate", "to": mid, "covers": [], "summary": "问预算能不能批", "suggest": "先看报价"}]}}


class Live(Remind):
    def test_promise_is_followed_up_once(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(3)
        self.assertEqual(self.reminders(), [])  # 才过三小时
        self.hours(1)
        self.assertEqual(len(self.reminders()), 1)
        for part in ("阿明", "1 条", "05-29 09:00", "周五的方案你看一下", "回来后会看"):
            self.assertIn(part, self.reminders()[0])
        self.assertIn("周五的方案你看一下", self.bot_sends()[-1]["stdin"])
        self.hours(20)
        self.assertEqual(len(self.reminders()), 1)  # 只提醒一次
        self.assertEqual(len(self.user_sends()), 1)  # 没有再给对方发任何东西

    def test_owner_has_spoken_since(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(1)
        self.world.owner_says(self.aming, "看了，第三页改一下")
        self.hours(8)
        self.assertEqual(self.reminders(), [])

    def test_owner_spoke_in_the_very_round_it_is_due(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(3)
        self.world.owner_says(self.aming, "看了，第三页改一下")
        self.hours(1)
        self.assertEqual(self.reminders(), [])

    def test_complete_answer_needs_nothing(self):
        self.script({"mode": "auto", "text": FACT})
        self.aming_says("合同放哪了？")
        self.tick()
        self.hours(8)
        self.assertEqual(self.reminders(), [])

    def test_handed_to_the_owner(self):
        self.script(self.escalate(self.aming_says("预算能批吗")))
        self.tick()
        self.hours(4)
        self.assertEqual(len(self.reminders()), 1)
        self.assertIn("转给你", self.reminders()[0])

    def test_open_draft_names_the_command_and_a_dropped_one_is_left_alone(self):
        for drop in (False, True):
            self.script({"mode": "auto", "text": "好的，我答应你明天下午三点开会。"})
            self.aming_says("明天三点能开会吗")
            self.tick()
            did = self.drafts("needs_owner")[-1]["id"]
            if drop:
                self.world.owner_commands_bot("不发 %d" % did)
            self.hours(4)
            self.assertEqual(len(self.reminders()), 1)  # 第二轮机主已经丢弃，没有新的提醒
            self.assertIn("发 1", self.reminders()[0])

    def test_message_the_agent_could_not_handle(self):
        self.script({"mode": "garbage"})
        mid = self.aming_says("周五的方案你看一下")
        self.tick()
        self.tick(advance=900)
        self.assertEqual(self.status(mid), "failed")
        self.hours(4)
        self.assertEqual(len(self.reminders()), 1)

    def test_later_messages_get_their_own_reminder(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(4)
        self.aming_says("报价单也看一下")  # 又许不了同样的话：存成草稿
        self.aming_says("急")
        self.tick()
        self.hours(3)
        self.assertEqual(len(self.reminders()), 1)
        self.hours(1)
        self.assertEqual(len(self.reminders()), 2)
        self.assertIn("2 条", self.reminders()[1])
        self.assertIn("报价单也看一下", self.reminders()[1])
        self.assertNotIn("方案", self.reminders()[1])

    def test_message_that_came_in_just_before_a_reminder_is_not_lost(self):
        """提醒的那一轮才读到、提醒之后才处理的一条：下次照样提醒。"""
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(3)
        self.aming_says("报价单也看一下")
        self.hours(1)
        self.assertEqual(len(self.reminders()), 1)
        self.assertNotIn("报价单", self.reminders()[0])
        self.hours(3)
        self.assertEqual(len(self.reminders()), 1)
        self.hours(1)
        self.assertEqual(len(self.reminders()), 2)
        self.assertIn("报价单", self.reminders()[1])

    def test_not_at_night(self):
        self.advance(10 * HOUR)  # 19:00
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(12)  # 到第二天 07:01
        self.assertEqual(self.reminders(), [])
        self.hours(1)
        self.assertEqual(len(self.reminders()), 1)

    def test_chat_that_was_not_read_this_round_waits(self):
        """这一轮没读到这个会话：机主可能刚回过，先不提醒。"""
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(3)
        self.world.set_fault("list_partial")
        self.hours(2)
        self.assertEqual(self.reminders(), [])
        self.world.clear_faults()
        self.world.owner_says(self.aming, "看了，第三页改一下")
        self.hours(1)
        self.assertEqual(self.reminders(), [])

    def test_two_days_later_it_is_not_dug_up(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.advance(48 * HOUR)
        self.hours(1)
        self.assertEqual(self.reminders(), [])

    def test_quiet_hours_hold_it_back(self):
        cfg = self.write_config(reply__allow=self.aming, owner_aware__wait_for_owner_s="0",
                                owner_aware__quiet_hours="12:00-14:00")
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick(cfg=cfg)
        for _ in range(4):
            self.tick(advance=HOUR, cfg=cfg)
        self.assertEqual([r["state"] for r in self.notices("follow_up")], ["digest"])


class TwoChats(Remind):
    def setUp(self):
        super().setUp()
        self.ahong = self.world.add_p2p("ou_fake_ahong", "阿红")
        self.cfg = self.write_config(reply__allow="%s, %s" % (self.aming, self.ahong), owner_aware__wait_for_owner_s="0")

    def test_each_chat_on_its_own(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.aming_says("合同也看一下", self.ahong, "ou_fake_ahong")
        self.tick()
        self.world.owner_says(self.ahong, "看了")
        self.hours(4)
        self.assertEqual(len(self.reminders()), 1)
        self.assertIn("阿明", self.reminders()[0])


class Off(Remind):
    config = {"owner_aware__remind_after_h": "0"}

    def test_zero_turns_it_off(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(8)
        self.assertEqual(self.reminders(), [])


class Notify(Remind):
    mode = "notify"

    def test_open_draft_then_approved(self):
        self.script({"mode": "auto", "text": FACT})
        self.aming_says("合同放哪了？")
        self.tick()
        self.hours(4)
        self.assertEqual(len(self.reminders()), 1)
        self.assertIn("草稿 1", self.reminders()[0])
        self.world.owner_commands_bot("发 1")
        self.hours(8)
        self.assertEqual((len(self.reminders()), len(self.user_sends())), (1, 1))

    def test_promise_in_an_approved_draft_counts_from_when_it_went_out(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(4)
        self.world.owner_commands_bot("发 1")
        self.tick()
        self.assertEqual((len(self.user_sends()), len(self.reminders())), (1, 1))  # 刚批准，不马上又提醒
        self.hours(3)
        self.assertEqual(len(self.reminders()), 1)
        self.hours(1)
        self.assertEqual(len(self.reminders()), 2)
        self.assertIn("回来后会看", self.reminders()[1])


class DryRun(Remind):
    mode = "dry-run"

    def test_nothing_is_queued_or_sent(self):
        self.script({"mode": "auto", "text": AWAY})
        self.aming_says("周五的方案你看一下")
        self.tick()
        self.hours(8)
        self.assertEqual((self.reminders(), self.world.send_calls(include_dry_run=True)), ([], []))
        store.record_mode(self.db, "notify", self.clock.now(), "test")
        self.hours(1)
        self.assertEqual(len(self.reminders()), 1)  # 切到 notify：这条真的还没人回过
        self.assertEqual(self.user_sends(), [])
