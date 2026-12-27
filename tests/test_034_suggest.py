"""转给机主时要带建议。代理没给，也马上转：不重写、不多起一次模型，通知里写明没有建议，附上对方的原话。

人名和 ID 全部虚构（机主「小周」、同事「阿明」）。
"""

import unittest

from tickkit import TickCase
from standin import worker

ASK = "预算能批吗，客户等着"


class Escalate(TickCase):
    def escalate(self, *said, **over):
        mids = [self.aming_says(t) for t in said or (ASK,)]
        act = {"type": "escalate", "to": mids[-1], "covers": mids[:-1], "summary": "问预算能不能批"}
        self.script({"mode": "json", "output": {"actions": [dict(act, **over)]}})
        self.tick()
        return mids


class Live(Escalate):
    def test_missing_suggestion_is_told_with_the_original_words(self):
        for i, empty in enumerate(("", "  ", "无", "没有。", "暂无建议", "None", "N/A", "-", None)):
            mid, = self.escalate(suggest=empty)
            self.assertEqual(self.status(mid), "escalated", empty)  # 有人管：已经转给机主
            text = self.notices("escalate")[i]["text"]
            for part in ("阿明", "问预算能不能批", "没有给建议", ASK):
                self.assertIn(part, text, empty)
            self.assertEqual(len(self.agent_calls()), i + 1)  # 不为这个多起一次模型
        for _ in range(3):
            self.tick(advance=900)
        self.assertEqual(len(self.agent_calls()), i + 1)
        self.assertEqual(self.user_sends(), [])
        self.assertTrue(any("没有给建议" in s["stdin"] for s in self.bot_sends()))

    def test_no_suggest_field_at_all(self):
        mid, = self.escalate()
        self.assertEqual((self.status(mid), len(self.agent_calls())), ("escalated", 1))
        self.assertIn("没有给建议", self.notices("escalate")[0]["text"])

    def test_several_messages_are_all_quoted(self):
        self.escalate("预算能批吗", "客户等着", suggest="")
        self.assertIn("预算能批吗 客户等着", self.notices("escalate")[0]["text"])

    def test_a_real_suggestion_is_passed_on_as_before(self):
        self.escalate(suggest="先看报价再定")
        self.assertEqual(self.notices("escalate")[0]["text"], "阿明：问预算能不能批。建议：先看报价再定")

    def test_short_or_negative_suggestions_are_real(self):
        for i, s in enumerate(("批", "不批", "没有预算就先不批", "none of the three, ask for a new quote")):
            self.escalate(suggest=s)
            self.assertTrue(self.notices("escalate")[i]["text"].endswith("建议：" + s), s)


class DryRun(Escalate):
    mode = "dry-run"

    def test_nothing_is_sent(self):
        self.escalate(suggest="")
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])


class Prompt(unittest.TestCase):
    def test_both_languages_ask_for_a_suggestion(self):
        zh, en = worker._static("p2p.zh.md"), worker._static("p2p.en.md")
        self.assertIn("`suggest` 必填", zh)
        self.assertNotIn("没有就留空", zh)
        self.assertIn("`suggest` is required", en)
        self.assertNotIn("leave it empty", en)


if __name__ == "__main__":
    unittest.main()
