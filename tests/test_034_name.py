"""开头叫错人：在阿明的会话里开头喊「阿红，……」。只在认得准的时候拦，退回去重写，写不对就存草稿。

认得准：知道对方叫什么；喊的是白名单里另一个联系人；聊天里谁都没提过这个名字；后面是在跟这个人说话。人名和 ID 全部虚构。
"""

from sendkit import SendCase
from standin import gate
from tickkit import TickCase

WRONG = "阿红，小周晚点回你。"
RIGHT = "阿明，小周晚点回你。"


class Gate(SendCase):
    config = {"reply__per_chat_per_hour": "60"}

    def setUp(self):
        super().setUp()
        self.others = [self.world.add_p2p("ou_fake_%d" % i, n) for i, n in enumerate(("阿红", "王小明", "Amy Lin", "阿明明"))]
        for cid, name in zip(self.others, ("阿红", "王小明", "Amy Lin", "阿明明")):
            self.add_chat(cid, name)
        self.cfg = self.write_config(reply__allow=" ".join([self.aming] + self.others), reply__per_chat_per_hour="60")

    def _check(self, text, say="合同的事怎么样了", heard=(), mode="live"):
        mid = self.incoming(say)
        return gate.check(self.db, self.cfg, self.lk, self.clock, dict(self.batch([mid]), heard=list(heard)),
                          self.action(mid, text), mode)

    def test_calling_someone_else_is_sent_back(self):
        for text in (WRONG, "阿红你好，小周暂时不在。", "你好阿红，小周暂时不在。", "Hi Amy, he will reply later.", "小明，你的消息我记下了。",
                     "Amy Lin, your message is noted.", gate.disclosure(self.cfg) + WRONG):
            v = self._check(text)
            self.assertEqual((v.ok, v.code, v.disposition), (False, "wrong_name", "redo"), text)
            self.assertIn("阿明", v.hint)  # 重写时知道对方是谁

    def test_everything_else_is_sent(self):
        for text in (RIGHT, "你好，小周晚点回你。", "阿红在负责合同，你问问她。", "阿红，她负责合同，你直接找她。", "阿红、小明都在公司。", "合同在阿红那边，你找她。",
                     "Amy has the file.", "Amy, who runs the project, has the file.", "阿强，小周晚点回你。", "阿明明，小周晚点回你。", "小周暂时不在。"):
            self.assertTrue(self._check(text).ok, text)

    def test_name_already_came_up(self):
        self.assertTrue(self._check("阿红，你直接联系就行。", say="合同找谁？").ok)
        self.assertTrue(self._check(WRONG, say="我是阿红，借阿明的号问一下").ok)
        self.assertTrue(self._check(WRONG, heard=["我是阿红，借用一下阿明的号"]).ok)

    def test_contact_outside_the_allowlist_is_not_known(self):
        self.cfg = self.write_config(reply__allow=self.aming)
        self.assertTrue(self._check(WRONG).ok)

    def test_nobody_is_blamed_when_the_name_of_this_chat_is_unknown(self):
        self.db.execute("UPDATE chats SET name = '' WHERE chat_id = ?", (self.aming,))
        self.assertTrue(self._check(WRONG).ok)

    def test_never_sent_in_dry_run_or_notify(self):
        for mode in ("dry-run", "notify"):
            for text in (WRONG, RIGHT):
                self.assertFalse(self._check(text, mode=mode).ok, (mode, text))


class Live(TickCase):
    def setUp(self):
        super().setUp()
        self.ahong = self.world.add_p2p("ou_fake_ahong", "阿红")
        self.cfg = self.write_config(reply__allow=self.aming + " " + self.ahong, owner_aware__wait_for_owner_s="0")

    def test_rewritten_once_then_sent(self):
        self.script({"mode": "auto", "text": WRONG}, {"mode": "auto", "text": RIGHT})
        mid = self.aming_says("合同的事怎么样了")
        self.tick()
        self.assertEqual((self.user_sends(), self.status(mid)), ([], "new"))
        self.tick()
        self.assertEqual((len(self.user_sends()), self.status(mid), len(self.agent_calls())), (1, "replied", 2))

    def test_still_wrong_becomes_a_draft(self):
        self.script({"mode": "auto", "text": WRONG})
        mid = self.aming_says("合同的事怎么样了")
        for _ in range(4):
            self.tick()
        self.assertEqual((self.user_sends(), self.status(mid), len(self.agent_calls())), ([], "drafted", 2))
        self.assertEqual(len(self.drafts("wrong_name")), 1)
