"""没核实就说办完了、上线了、发过了：存成草稿交给机主批，不直接发；机主自己说过的照发。

例句在 tests/fact_cases：一半用来写规则，另一半由没看过规则的一方写、规则定稿后才打开。
人名和 ID 全部虚构（机主「小周」、同事「阿明」）。
"""

import hashlib, json, os, time

from factkit import DONE, FactGate, OWNER, score
from tickkit import TickCase
from standin import facts, gate, worker

CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fact_cases")
CLAIM = "报价单已经发给你了，查一下邮箱。"
PLAIN = "收到，报价单的事我记下了，小周回来会看。"


class Cases(TickCase):
    def test_written_for_half(self):
        self.assertEqual(score("written_for.jsonl", DONE), {"误拦": (0, 82), "漏拦": (0, 46)})

    def test_held_out_half(self):
        """留出那半只测过一次就没有再改规则；数字变了就要重新说明。误拦不许超过一成。"""
        got = score("held_out.jsonl", DONE)
        self.assertEqual(got, {"误拦": (2, 60), "漏拦": (12, 48)})
        self.assertLessEqual(got["误拦"][0] / got["误拦"][1], 0.10)

    def test_held_out_half_is_the_file_fixed_beforehand(self):
        with open(os.path.join(CASES, "held_out.jsonl"), "rb") as f, open(os.path.join(CASES, "README.md"), encoding="utf-8") as r:
            self.assertIn(hashlib.sha256(f.read()).hexdigest(), r.read())

    def test_no_sentence_is_in_both_halves(self):
        a, b = [], []
        for n, texts in (("written_for.jsonl", a), ("held_out.jsonl", b)):
            with open(os.path.join(CASES, n), encoding="utf-8") as f:
                texts.extend(json.loads(x)["text"] for x in f)
        a, b = set(a), set(b)
        self.assertFalse(a & b)

    def test_long_text_is_quick(self):
        for t in ("已经" * 2000, "发" * 3999 + "了", "a," * 2000, "已经发给你了，" * 570, "「" * 4000,
                  "他" + "刚" * 24, "他" + "刚" * 300, "他" + "也" * 790, "小周" + "现在" * 390, "他" + "已经" * 300,
                  "他" + "今天" * 200, "他" + "还" * 700, "他" + "正" * 700, "他" + "一早" * 300):
            t0 = time.time()
            facts.unfounded(t, "小周", [t])
            self.assertLess(time.time() - t0, 3, t[:8])


class Gate(FactGate):
    def test_claim_goes_to_the_owner(self):
        for text in (CLAIM, "新版已经上线了。", "I've already sent the quote.", "搞定了。"):
            v = self._check(text)
            self.assertEqual((v.ok, v.code, v.disposition), (False, "claim_done", "draft"), text)

    def test_disclosure_in_front_makes_no_difference(self):
        self.assertEqual(self._check(gate.disclosure(self.cfg) + CLAIM).code, "claim_done")

    def test_plain_reply_is_sent(self):
        for text in (PLAIN, "你发的合同我看到了。", "报价单发了吗？我这边没看到。", "还没发，等小周回来。", "发好了告诉你。"):
            self.assertTrue(self._check(text).ok, text)

    def test_owner_said_so_himself(self):
        self.assertTrue(self._check(CLAIM, grounds=["报价单我昨天发了"]).ok)
        self.assertEqual(self._check(CLAIM, grounds=["报价单还没发，明天弄"]).code, "claim_done")

    def test_owner_can_release_the_draft(self):
        self.assertTrue(self._release(CLAIM, "claim_done").ok)

    def test_owner_reply_still_wins(self):
        mid = self.incoming("报价单呢")
        self.owner_says("我来处理")
        v = gate.check(self.db, self.cfg, self.lk, self.clock, self.batch([mid]), self.action(mid, CLAIM), "live")
        self.assertEqual((v.code, v.disposition), ("owner_replied", "yield"))

    def test_can_be_turned_off(self):
        self.cfg = self.write_config(reply__allow=self.aming, reply__fact_guard="off")
        self.assertTrue(self._check(CLAIM).ok)

    def test_never_sent_in_dry_run_or_notify(self):
        for mode in ("dry-run", "notify"):
            for text in (CLAIM, PLAIN):
                self.assertFalse(self._check(text, mode=mode).ok, (mode, text))


class Live(TickCase):
    def test_held_back_then_released_by_the_owner(self):
        self.script({"mode": "auto", "text": CLAIM})
        mid = self.aming_says("报价单发了没")
        self.tick()
        self.assertEqual((self.user_sends(), self.status(mid)), ([], "drafted"))
        d = self.drafts("claim_done")
        self.assertEqual(len(d), 1)
        self.assertEqual(len(self.agent_calls()), 1)  # 不退回去重写
        note = self.notices("draft")[0]["text"]
        for part in ("阿明", "报价单发了没", "已经发给你了", "发 %d" % d[0]["id"]):
            self.assertIn(part, note)  # 对方什么都没收到：要看得到他说了什么、助手想回什么
        self.world.owner_commands_bot("发 %d" % d[0]["id"])
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_owner_said_it_in_this_chat(self):
        self.script({"mode": "auto", "text": CLAIM})
        self.world.owner_says(self.aming, "报价单昨天发给你了，看邮箱")
        self.advance(3600)
        self.aming_says("报价单发了没，没找到")
        self.tick()
        self.assertEqual(len(self.user_sends()), 1)

    def test_the_other_side_saying_it_is_no_basis(self):
        self.script({"mode": "auto", "text": CLAIM})
        self.aming_says("小周说报价单已经发了")
        self.tick()
        self.assertEqual((self.user_sends(), len(self.drafts("claim_done"))), ([], 1))


class Grounds(TickCase):
    def test_only_what_the_owner_wrote(self):
        profile = os.path.join(self.tmp, "profile.md")
        with open(profile, "w", encoding="utf-8") as f:
            f.write("我这周出差")
        cfg = self.write_config(reply__allow=self.aming, agent__profile_file=profile)
        batch = {"chat_id": self.aming, "message_ids": ["m9"], "messages": []}
        ctx = [(w, {"id": w, "text": w + " 说的", "ts": 1.0}) for w in ("peer", "owner", "standin")]
        self.assertEqual(worker.owner_words(cfg, batch, ctx), ["owner 说的", "我这周出差"])


class DryRun(TickCase):
    mode = "dry-run"

    def test_nothing_is_sent(self):
        self.script({"mode": "auto", "text": CLAIM})
        self.aming_says("报价单发了没")
        self.tick()
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])
        self.assertEqual(len(self.drafts()), 1)
