"""认得出「不在、回来会看」这类没有内容的话，又不把有内容的话当成它。人名全部虚构。"""

import unittest

from base import SRC  # noqa: F401  把 src 放进 sys.path
from standin import phrases


class Holding(unittest.TestCase):
    EMPTY = ("小周暂时不在，回来后会看。", "小周晚点回你。", "他还没回来，看到后会回复你。", "收到，小周这会儿不在，等他回来会看你的消息。",
             "小周正在忙，稍后会回复您～", "好的，我先记下，等小周回来转告他。", "小周暂时没空看消息，晚点会回你。",
             "收到，已经记下了，小周回来后会第一时间看。", "小周目前不方便回复，稍后联系你。", "我会转告小周，请稍等。",
             "小周他现在在开会，会后回你哈", "不好意思，小周还没看到消息，看到后会尽快回复你 🙏", "我是小周的AI助手，他不在，回来后会看。",
             "嗯嗯，小周在忙，忙完会看的。")
    CONTENT = ("小周看了", "他回来了", "他忙完了", "小周在看了", "他回复了", "小周现在有空", "他不回来", "小周不会回来看",
               "等他回来再定", "这个要等小周本人来定，他回来后会回你。", "小周不在，你先看", "小周不在，合同在公共盘的合同目录里。",
               "小周不在，先找阿红。", "小周下午三点回来。", "小周明天回你。", "小周今天不在。", "小周在出差，回来后会看。",
               "他马上回来。", "不用等他回来。", "小周回来后你再联系他。", "小周说可以，回来后签。", "你稍后再试一次。",
               "合同的事小周回来后会看。", "小周不在吗？你打他电话。", "他稍后会联系阿红。", "好的", "收到，谢谢。", "", "。。。", "👌")

    def test_empty_lines(self):
        for t in self.EMPTY:
            self.assertTrue(phrases.is_holding(t, "小周"), t)

    def test_lines_with_content(self):
        for t in self.CONTENT:
            self.assertFalse(phrases.is_holding(t, "小周"), t)

    def test_english(self):
        me = "Xiao Zhou"
        for t in ("Xiao Zhou is away right now and will get back to you later.", "He's in a meeting. He'll reply when he's back.",
                  "Thanks, I'll let him know.", "Xiao Zhou is busy, she will reply to you as soon as possible."):
            self.assertTrue(phrases.is_holding(t, me), t)
        for t in ("He is back.", "Xiao Zhou will call you at 3.", "He is away, ask Amy.", "It is in the shared folder.",
                  "He will reply after the release.", "Please get back to him."):
            self.assertFalse(phrases.is_holding(t, me), t)

    def test_name_can_be_empty_or_odd(self):
        self.assertTrue(phrases.is_holding("他暂时不在，回来后会看。", ""))
        self.assertTrue(phrases.is_holding("Z.(x) 暂时不在，回来后会看。", "Z.(x)"))
        self.assertFalse(phrases.is_holding("周五不在", "周"))

    def test_long_text_is_quick(self):
        self.assertFalse(phrases.is_holding("看看" * 2000 + "合同", "小周"))


if __name__ == "__main__":
    unittest.main()
