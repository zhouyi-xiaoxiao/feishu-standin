"""起草要花一会儿，对方可能已经改口：又说了话、把消息撤回了。这时旧回复不发，下一轮连同新消息一起重写。

人名和 ID 全部虚构（机主「小周」、同事「阿明」）。
"""

import json
from unittest import mock

from sendkit import SendCase
from standin import gate, store, worker
from tickkit import TickCase

WHERE = "合同在公共盘的合同目录里。"
FOUND = "不用了，我找到了"


class During(TickCase):
    """工人起草的那一会儿里发生点什么。"""

    def while_drafting(self, *steps):
        """第 n 次起工人时先做 steps[n]（函数），做完就不再管。每次给工人的那批消息记进 self.batches。"""
        real, left, self.batches = worker.run_batch, list(steps), []

        def run(cfg, db, clock, batch, prompt):
            self.batches.append([m["text"] for m in batch["messages"]])
            if left:
                left.pop(0)()
            return real(cfg, db, clock, batch, prompt)
        p = mock.patch.object(worker, "run_batch", run)
        p.start()
        self.addCleanup(p.stop)

    def recall(self, mid):
        self.world.edit(lambda w: [m.__setitem__("deleted", True) for m in w["messages"] if m["message_id"] == mid])

    def note(self, mid):
        return self.rows("SELECT result_note FROM messages WHERE id = ?", mid)[0][0]


class Live(During):
    def test_never_mind_while_drafting(self):
        self.script({"mode": "auto", "text": WHERE}, {"mode": "auto", "text": "好，找到就行。"})
        first = self.aming_says("合同放哪了？")
        self.while_drafting(lambda: self.aming_says(FOUND))
        self.tick()
        self.assertEqual(self.user_sends(), [])
        self.assertEqual((self.status(first), self.attempts(first)), ("new", 0))  # 不是工人的错，不计次
        self.assertEqual(self.drafts(), [])
        self.tick()  # 不退避：下一轮就连新消息一起重写
        self.assertEqual(self.batches, [["合同放哪了？"], ["合同放哪了？", FOUND]])
        sent = self.user_sends()
        self.assertEqual([s["stdin"].split("：", 1)[-1] for s in sent], ["好，找到就行。"])
        self.assertEqual({r[0] for r in self.rows("SELECT status FROM messages")}, {"replied"})

    def test_thanks_does_not_hold_the_reply(self):
        self.script({"mode": "auto", "text": WHERE})
        mid = self.aming_says("合同放哪了？")
        self.while_drafting(lambda: self.aming_says("谢谢"))
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_someone_who_keeps_talking_is_still_answered(self):
        """对方一直在补充：最多重写两次，第三次照发，不会一直拖着不回。"""
        self.script({"mode": "auto", "text": WHERE})
        self.aming_says("合同放哪了？")
        self.while_drafting(*[lambda n=n: self.aming_says("补充第 %d 点，见正文" % n) for n in range(4)])
        for sent in (0, 0, 1):
            self.tick(advance=300)
            self.assertEqual(len(self.user_sends()), sent)
        self.assertEqual(len(self.agent_calls()), 3)

    def test_malformed_answers_use_up_the_rewrites(self):
        """写坏、作废、作废、写坏：第三次跑完就不再等，回复照发，不会拖到第四次写坏时跟着算成没处理好。"""
        bad, good = {"mode": "garbage"}, {"mode": "auto", "text": WHERE}
        self.script(bad, good, good, bad)
        mid = self.aming_says("合同放哪了？")
        more = [lambda n=n: self.aming_says("再补一句，见正文第 %d 点" % n) for n in range(4)]
        self.while_drafting(*more)
        for advance in (60, 601, 60, 60):
            self.tick(advance=advance)
        self.assertEqual((self.status(mid), len(self.user_sends())), ("replied", 1))

    def test_lost_connections_do_not_use_up_the_rewrites(self):
        """断线的那几次什么都没写出来，不能算「已经重写过」：第一次写成时对方说了不用了，照样作废重写。"""
        self.script(*[{"mode": "exit", "code": 1, "stderr": "API Error: 502 Bad Gateway"}] * 3,
                    {"mode": "auto", "text": WHERE}, {"mode": "auto", "text": "好，找到就行。"})
        self.aming_says("合同放哪了？")
        nothing = lambda: None  # noqa: E731
        self.while_drafting(nothing, nothing, nothing, lambda: self.aming_says(FOUND))
        self.tick()
        for advance in (601, 1201, 2401):
            self.tick(advance=advance)
        self.assertEqual((len(self.agent_calls()), self.user_sends()), (4, []))
        self.tick()
        self.assertEqual([s["stdin"].split("：", 1)[-1] for s in self.user_sends()], ["好，找到就行。"])

    def test_recalled_message_is_not_answered(self):
        self.script({"mode": "auto", "text": WHERE})
        mid = self.aming_says("合同放哪了？")
        self.while_drafting(lambda: self.recall(mid))
        self.tick()
        self.assertEqual((self.user_sends(), self.drafts()), ([], []))
        self.assertEqual((self.status(mid), self.note(mid)), ("skipped", "recalled"))
        self.assertEqual(self.attempts(mid), 0)  # 撤回不是工人的错，起工人前记的那次还回去
        self.tick()
        self.assertEqual(len(self.agent_calls()), 1)  # 到此为止，不再起工人

    def test_one_of_two_recalled_answers_the_other(self):
        self.script({"mode": "auto", "text": WHERE})
        typo, mid = self.aming_says("河童放哪了？"), self.aming_says("合同放哪了？")
        self.while_drafting(lambda: self.recall(typo))
        self.tick()
        self.assertEqual(self.user_sends(), [])
        self.tick()
        self.assertEqual((self.status(typo), self.status(mid)), ("skipped", "replied"))
        self.assertEqual(len(self.world.replies_to(mid)), 1)
        self.assertEqual(self.batches[1], ["合同放哪了？"])

    def test_owner_reply_still_wins(self):
        self.script({"mode": "auto", "text": WHERE})
        mid = self.aming_says("合同放哪了？")
        self.while_drafting(lambda: (self.aming_says("急用"), self.world.owner_says(self.aming, "公共盘里")))
        self.tick()
        self.tick()
        self.assertEqual((self.user_sends(), self.status(mid), len(self.agent_calls())), ([], "yielded", 1))
        self.assertEqual(self.attempts(mid), 0)


class Notify(During):
    mode = "notify"

    def _draft(self, *texts):
        self.script({"mode": "auto", "text": WHERE})
        ids = [self.aming_says(t) for t in texts]
        self.tick()
        self.assertEqual([d["state"] for d in self.drafts()], ["open"])
        return ids

    def _approve(self):
        self.world.owner_commands_bot("发 %d" % self.drafts()[-1]["id"])
        self.tick()

    def test_recalled_before_the_owner_approves(self):
        mid, = self._draft("合同放哪了？")
        self.recall(mid)
        self._approve()
        self.assertEqual(self.user_sends(), [])
        self.assertEqual([d["state"] for d in self.drafts()], ["dropped"])  # 再批准也发不了，不留着
        self.assertIn("撤回", self.notices("approval_refused")[0]["text"])

    def test_approved_draft_is_not_held_by_newer_messages(self):
        mid, = self._draft("合同放哪了？")
        self.aming_says("另外周报也发我一份")
        self._approve()
        self.assertEqual(len(self.world.replies_to(mid)), 1)  # 机主看过才批准的，照发

    def test_approved_draft_only_needs_the_message_it_answers(self):
        typo, mid = self._draft("河童放哪了？", "合同放哪了？")
        self.recall(typo)
        self._approve()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_outdated_reply_never_becomes_a_draft(self):
        self.script({"mode": "auto", "text": WHERE}, {"mode": "auto", "text": "好，找到就行。"})
        self.aming_says("合同放哪了？")
        self.while_drafting(lambda: self.aming_says(FOUND))
        self.tick()
        self.tick()
        drafts = self.drafts()
        self.assertEqual(len(drafts), 1)
        self.assertIn("找到就行", drafts[0]["text"])
        self.assertEqual(len(json.loads(drafts[0]["covers"])), 1)


class Gate(SendCase):
    def _check(self, ids, to=None, **kw):
        to = to or ids[-1]
        return gate.check(self.db, self.cfg, self.lk, self.clock, self.batch(ids),
                          self.action(to, WHERE, [i for i in ids if i != to and kw.get("cover", True)]), "live")

    def test_new_message_sends_it_back(self):
        mid = self.incoming("合同放哪了？")
        self.world.post(self.aming, "ou_fake_aming", FOUND)
        v = self._check([mid])
        self.assertEqual((v.ok, v.code, v.disposition), (False, "peer_more", "again"))

    def test_attachment_counts_as_a_new_message(self):
        mid = self.incoming("合同放哪了？")
        self.world.post(self.aming, "ou_fake_aming", "", msg_type="file")
        self.assertEqual(self._check([mid]).code, "peer_more")

    def test_things_that_do_not_count(self):
        """本批的、已经处理过的、小词表里的、对方助手的自动回复、机器人发的、已经撤回的，都不算又说了话。"""
        a, b = self.incoming("合同放哪了？"), self.incoming("周报也要一份")
        done = self.incoming("昨天那件事")
        self.db.execute("UPDATE messages SET status = 'drafted' WHERE id = ?", (done,))
        for text in ("谢谢", "👌", "我是阿明的 AI 助手，先替阿明回一下：他在开会"):
            self.world.post(self.aming, "ou_fake_aming", text)
        self.world.post(self.aming, "bot", "日程提醒")
        gone = self.world.post(self.aming, "ou_fake_aming", "发错了")
        self.world.edit(lambda w: [m.__setitem__("deleted", True) for m in w["messages"] if m["message_id"] == gone])
        self.assertTrue(self._check([a, b], to=a, cover=False).ok)

    def test_waiting_ends_after_three_runs_however_slow(self):
        mid = self.incoming("合同放哪了？")
        for n in range(3):
            self.advance(1800)
            self.world.post(self.aming, "ou_fake_aming", "补充第 %d 点，见正文" % n)
            self.assertEqual(self._check([mid]).code, "peer_more", n)
            self.db.execute("INSERT INTO runs(chat_id, started, outcome) VALUES(?, ?, 'ok')", (self.aming, self.clock.now()))
        self.assertTrue(self._check([mid]).ok)

    def test_which_runs_count_towards_the_three(self):
        """跑完了的都算，写坏的也算；没登录、被停、断线、没起来、中途崩掉（没有结果）的不算。"""
        mid = self.incoming("合同放哪了？")
        self.world.post(self.aming, "ou_fake_aming", FOUND)
        for outcome, counts in (("ok", True), ("bad_output", True), ("error", True), ("timeout", True), ("transient", False),
                                ("unavailable", False), ("killed", False), ("spawn_failed", False), (None, False)):
            self.db.execute("DELETE FROM runs")
            for _ in range(3):
                self.db.execute("INSERT INTO runs(chat_id, started, outcome) VALUES(?, ?, ?)", (self.aming, self.clock.now(), outcome))
            self.assertEqual(self._check([mid]).ok, counts, outcome)

    def test_runs_before_this_message_do_not_count(self):
        for _ in range(5):
            self.db.execute("INSERT INTO runs(chat_id, started, outcome) VALUES(?, ?, 'ok')", (self.aming, self.clock.now() - 60))
        mid = self.incoming("合同放哪了？")
        self.world.post(self.aming, "ou_fake_aming", FOUND)
        self.assertEqual(self._check([mid]).code, "peer_more")

    def test_recall_names_the_recalled_ones(self):
        a = self.incoming("河童放哪了？")
        self.advance(1500)  # 攒了一会儿才起草：早先那条撤回了也看得见
        b = self.incoming("合同放哪了？")
        self.world.edit(lambda w: [m.__setitem__("deleted", True) for m in w["messages"] if m["message_id"] == a])
        v = self._check([a, b])
        self.assertEqual((v.code, v.disposition, set(v.gone)), ("recalled", "again", {a}))
        self.assertTrue(self._check([a, b], cover=False).ok)  # 这条动作没有引用撤回的那条

    def test_unreadable_chat_still_comes_first(self):
        mid = self.incoming("合同放哪了？")
        self.world.post(self.aming, "ou_fake_aming", FOUND)
        self.world.set_fault("list_partial")
        self.assertEqual(self._check([mid]).code, "read_failed")


class DryRun(During):
    mode = "dry-run"

    def test_nothing_is_sent(self):
        self.script({"mode": "auto", "text": WHERE})
        gone = self.aming_says("合同放哪了？")
        self.while_drafting(lambda: self.aming_says(FOUND), lambda: self.recall(gone))
        for _ in range(3):
            self.tick()
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])
        self.assertEqual([(d["reason_code"], d["covers"]) for d in self.drafts()], [("not_live", "[]")])
        self.assertEqual(self.status(gone), "skipped")
