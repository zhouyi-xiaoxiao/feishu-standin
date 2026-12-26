"""对方也用 AI 助手代回时不接话：两个助手互相回，会没完没了。对方助手带来的内容转告机主，不会石沉大海。

人名和 ID 全部虚构（机主「小周」、同事「阿明」「阿红」）。
"""

from tickkit import TickCase

PEER = "我是阿明的 AI 助手，先替阿明回一下："


class Live(TickCase):
    def test_declared_assistant_gets_no_reply_and_no_worker(self):
        mid = self.aming_says(PEER + "合同已经发到你邮箱了，附件两份。")
        self.tick()
        self.assertEqual(self.agent_calls(), [])
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(tuple(self.rows("SELECT status, result_note FROM messages WHERE id = ?", mid)[0]),
                         ("skipped", "peer_assistant"))
        notes = self.notices("peer_assistant")
        self.assertEqual(len(notes), 1)
        for part in ("阿明", "合同已经发到你邮箱了", "没有回"):
            self.assertIn(part, notes[0]["text"])
        self.assertIn("合同已经发到你邮箱了", self.bot_sends()[0]["stdin"])
        self.tick()  # 重叠读到同一条：不再转告
        self.assertEqual(len(self.notices("peer_assistant")), 1)

    def test_empty_words_from_an_assistant_are_not_forwarded(self):
        for text in (PEER + "阿明在开会，稍后回复你。", "我是阿明的AI助手。", "（我是阿明的 AI 助手）收到，谢谢"):
            self.aming_says(text)
        self.tick()
        self.assertEqual((self.agent_calls(), self.user_sends(), self.notices()), ([], [], []))

    def test_same_line_over_and_over_is_forwarded_once_a_day(self):
        """对方的助手对每条消息都回同一句：一天只转告一次；换了内容的另外转告，第二天又说的也转告。"""
        for text in ["合同已经发到你邮箱了。"] * 4 + ["合同改了一版，也发过去了。"]:
            self.aming_says(PEER + text)
            self.tick(advance=600)
        self.assertEqual(len(self.notices("peer_assistant")), 2)
        self.advance(86400)
        self.aming_says(PEER + "合同已经发到你邮箱了。")
        self.tick()
        self.assertEqual(len(self.notices("peer_assistant")), 3)

    def test_two_assistants_do_not_ping_pong(self):
        """对方的助手每收到一条就回一条：我们这边一条都不接。"""
        for hello in (PEER, "我是阿明AI助手，", "【自动回复】", "此消息由阿明的AI助手自动发送："):  # 声明有好几种写法
            self.aming_says(hello + "阿明在开会，稍后回复你。")
            self.tick(advance=300)
        self.assertEqual(self.user_sends(), [])

    def test_the_person_is_still_answered(self):
        self.aming_says(PEER + "阿明在开会，稍后回复你。")
        self.tick()
        self.script({"mode": "auto", "text": "合同在公共盘的合同目录里。"})
        mid = self.aming_says("我开完会了，合同放哪了？")
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_quoting_our_own_reply_is_answered(self):
        """对方贴回我们自己的声明来问：名字是机主，不是对方的助手。"""
        self.script({"mode": "auto", "text": "是助手代发的，内容小周看过。"})
        mid = self.aming_says("我是小周的 AI 助手，先替小周回一下：三点。——这是你本人发的吗？")
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_talking_about_assistants_is_answered(self):
        self.script({"mode": "auto", "text": "装法在公共盘的说明里。"})
        mid = self.aming_says("我是想问你的 AI 助手，怎么装的？")
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)


class DryRun(TickCase):
    mode = "dry-run"

    def test_nothing_is_sent(self):
        self.aming_says(PEER + "合同已经发到你邮箱了。")
        self.tick()
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])
        self.assertEqual(len(self.notices("peer_assistant")), 1)  # 留在库里，切到 notify 后一起告诉机主
