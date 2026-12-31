"""认得出「不在、回来会看」这类没有内容的话、对方的 AI 助手代回的话，又不把别的话当成它们。人名全部虚构。"""

import unittest

from base import SRC  # noqa: F401  把 src 放进 sys.path
from standin import phrases


class Holding(unittest.TestCase):
    EMPTY = ("小周暂时不在，回来后会看。", "小周晚点回你。", "他还没回来，看到后会回复你。", "收到，小周这会儿不在，等他回来会看你的消息。",
             "小周正在忙，稍后会回复您～", "好的，我先记下，等小周回来转告他。", "小周暂时没空看消息，晚点会回你。",
             "收到，已经记下了，小周回来后会第一时间看。", "小周目前不方便回复，稍后联系你。", "我会转告小周，请稍等。",
             "小周他现在在开会，会后回你哈", "不好意思，小周还没看到消息，看到后会尽快回复你 🙏", "我是小周的AI助手，他不在，回来后会看。",
             "嗯嗯，小周在忙，忙完会看的。",
             # 代理有时用「我」来说
             "我不在，回来后会看。", "我暂时不在，回来会看", "我在开会，稍后回你", "等我回来再回你。", "我这会儿没空，晚点看", "我先记下，等我忙完联系你。",
             "不好意思我在忙，忙完回复您")
    CONTENT = ("小周看了", "他回来了", "他忙完了", "小周在看了", "他回复了", "小周现在有空", "他不回来", "小周不会回来看",
               "等他回来再定", "这个要等小周本人来定，他回来后会回你。", "小周不在，你先看", "小周不在，合同在公共盘的合同目录里。",
               "小周不在，先找阿红。", "小周下午三点回来。", "小周明天回你。", "小周今天不在。", "小周在出差，回来后会看。",
               "他马上回来。", "不用等他回来。", "小周回来后你再联系他。", "小周说可以，回来后签。", "你稍后再试一次。",
               "合同的事小周回来后会看。", "小周不在吗？你打他电话。",
               "我看了，没问题。", "我下午三点回来。", "我不在公司，合同在公共盘。", "我回来后把合同发你。", "有事告诉我", "你不在的时候告诉我一声",
               "我们不在一个会上", "稍后让我看看合同", "他稍后会联系阿红。", "好的", "收到，谢谢。", "", "。。。", "👌")

    def test_empty_lines(self):
        for t in self.EMPTY:
            self.assertTrue(phrases.is_holding(t, "小周"), t)

    def test_lines_with_content(self):
        for t in self.CONTENT:
            self.assertFalse(phrases.is_holding(t, "小周"), t)

    def test_english(self):
        me = "Xiao Zhou"
        for t in ("Xiao Zhou is away right now and will get back to you later.", "He's in a meeting. He'll reply when he's back.",
                  "I am away, I will reply later.", "I'm away, I'll reply later.", "I’m in a meeting and will respond when I'm back.",
                  "Sorry, I haven't seen this yet, I'll get back to you when I get back.", "Thanks, I'll let him know.", "Xiao Zhou is busy, she will reply to you as soon as possible."):
            self.assertTrue(phrases.is_holding(t, me), t)
        for t in ("He is back.", "Xiao Zhou will call you at 3.", "He is away, ask Amy.", "It is in the shared folder.",
                  "I'm away until Monday.", "I will reply after the release.", "I'm back.", "Let me know when you are back.",
                  "He will reply after the release.", "Please get back to him."):
            self.assertFalse(phrases.is_holding(t, me), t)

    def test_name_can_be_empty_or_odd(self):
        self.assertTrue(phrases.is_holding("他暂时不在，回来后会看。", ""))
        self.assertTrue(phrases.is_holding("Z.(x) 暂时不在，回来后会看。", "Z.(x)"))
        self.assertFalse(phrases.is_holding("周五不在", "周"))

    def test_long_text_is_quick(self):
        self.assertFalse(phrases.is_holding("看看" * 2000 + "合同", "小周"))


class Promises(unittest.TestCase):
    def test_words_that_leave_something_for_the_owner(self):
        for t in ("小周暂时不在，回来后会看。", "这个要小周来定，他回来后会回你。", "合同的事小周晚点看。", "我转告小周。", "先记下了，明天给你。",
                  "合同在公共盘，别的小周稍后回你。"):
            self.assertTrue(phrases.promises(t, "小周"), t)
        for t in ("Xiao Zhou will get back to you later.", "I'll let him know about the contract."):
            self.assertTrue(phrases.promises(t, "Xiao Zhou"), t)

    def test_words_that_do_not(self):
        for t in ("合同在公共盘的合同目录里。", "你稍后再试一次。", "请稍后再点一下链接。", "您晚点再来问阿红也行。", "可以的，三点。", "小周看过了，没问题。",
                  "麻烦告诉我地址。", "到了提醒我一下", "先让我看一下", ""):
            self.assertFalse(phrases.promises(t, "小周"), t)
        for t in ("The bilateral meeting notes are in the shared folder.", "It is in the shared folder.", "Please try again.",
                  "Let me know the address."):
            self.assertFalse(phrases.promises(t, "Xiao Zhou"), t)


class AutoReply(unittest.TestCase):
    DECLARED = {  # 消息 -> 去掉声明以后剩下的内容
        "我是阿明的 AI 助手，先替阿明回一下：合同已经发到你邮箱了。": "合同已经发到你邮箱了。",
        "（我是阿明的AI助手）合同已经发了": "合同已经发了",
        "你好，我是阿明的智能助理，他现在不在": "他现在不在",
        "您好！这里是阿明的人工智能助手。阿明在开会": "阿明在开会",
        "我是 AI 助手，代阿明回复：三点见": "三点见",
        "我是阿明的AI助手替他回一下：三点见": "三点见",
        "我是阿明的 AI 助手": "",
        "我是阿明的 AI 助手，合同我已经回给你了，地址：公共盘": "合同我已经回给你了，地址：公共盘",
        "我是阿明的 AI 助手，阿明说合同 10:30 前发你": "阿明说合同 10:30 前发你",
        "【自动回复】我正在休假，下周一回来": "我正在休假，下周一回来",
        "自动回复：我不在工位": "我不在工位",
        "我是阿明 AI 助手，合同已发": "合同已发",
        "我是阿明AI助手，先替阿明回一下：三点见": "三点见",
        "你好，这里是阿明的AI小助手：他在开会": "他在开会",
        "我是 Li Lei 的 AI 助手，合同已发": "合同已发",
        "【自动答复】我在开会": "我在开会",
        "此消息由阿明的 AI 助手自动发送：合同已发": "合同已发",
        "本条回复由AI助手代发，合同已发": "合同已发",
        "I'm the AI assistant for Aming, he is in a meeting": "he is in a meeting",
        "[Automated response] I am on leave": "I am on leave",
        "This is an automated reply. I am on leave": "I am on leave",
        "This is Aming's AI assistant, replying for Aming: he is in a meeting": "he is in a meeting",
        "Hi, I’m Aming's AI assistant. The contract is signed.": "The contract is signed.",
        "I am an AI assistant.": "",
        "Auto-reply: I am on leave": "I am on leave",
    }
    PEOPLE = (
        "我是想问你的 AI 助手，怎么装", "你的 AI 助手回我说你在开会，什么时候有空？", "我们的 AI 助手项目什么时候上线？",
        "这是我写的 AI 助手，你看看", "这是新的 AI 助手，你试试", "我是 AI 助手项目的负责人阿红", "我是负责 AI 助手的阿红",
        "我是做 AI 助手的，想聊聊合作", "我是阿明的 AI 助手吗？", "我是你的 AI 助手，有什么可以帮你", "我是智能助手产品经理阿红",
        "我是小周的 AI 助手，先替小周回一下：三点。——这是你本人发的吗？", "自动回复怎么关？", "我是阿明的助理阿红，找小周对一下时间",
        "我是阿明", "我是新来的，AI 助手怎么用", "我是想问问阿红的 AI 助手，怎么装的", "你好，AI 助手那个需求排期了吗",
        "我是 AI 助手代表处的阿红", "我是看了你写的 AI 助手，觉得不错", "", "This is my AI assistant, what do you think?",
        "我是 AI 助手自动化项目的负责人", "我是阿明AI助手先导项目的阿红",
        "我是小周AI助手，他不在。这是你发的吗？", "我是负责AI助手，也管客服", "我是阿明AI助手项目的负责人", "这条消息由AI助手自动发送吗？",
        "这条消息是 AI 助手自动发的？", "【AI助手】项目周会改到周四", "自动答复怎么设置？", "This is an automated response template, please review",
        "This is the AI assistant for our team, any thoughts?", "Automated reply is broken",
        "This is Bob's AI assistant project, any thoughts?", "I'm an AI assistant developer",
    )

    def test_declared_assistants(self):
        for t, rest in self.DECLARED.items():
            got = phrases.auto_reply(t, "小周")
            self.assertIsNotNone(got, t)
            self.assertEqual(got[1], rest, t)
        for t in ("我是阿明的 AI 助手，先替阿明回一下：好", "我是阿明AI助手：好", "此消息由阿明的AI助手代发：好"):
            self.assertEqual(phrases.auto_reply(t, "小周")[0], "阿明", t)

    def test_people_talking_about_assistants(self):
        for t in self.PEOPLE:
            self.assertIsNone(phrases.auto_reply(t, "小周"), t)
        self.assertIsNone(phrases.auto_reply("This is Xiao Zhou's AI assistant, replying for Xiao Zhou: 3pm. Did you send this?", "Xiao Zhou"))

    def test_long_text_is_quick(self):
        for t in ("我是" + "阿" * 20000 + "的 AI 助手", "this is " + "a b " * 5000, "我是阿明的 AI 助手，" + "回" * 20000):
            phrases.auto_reply(t, "小周")
        phrases.auto_reply("我是" + "阿 " * 20000, "小周")


if __name__ == "__main__":
    unittest.main()
