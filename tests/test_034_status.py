"""替机主编近况（在睡觉、在路上、在开会）：存成草稿交给机主批，不直接发；机主自己说过的照发。

例句的来历见 tests/fact_cases/README.md。人名和 ID 全部虚构（机主「小周」、同事「阿明」）。
"""

from factkit import STATUS, FactGate, score
from tickkit import TickCase
from standin import facts

CLAIM = "小周在路上，到了回你。"
AWAY = "小周暂时不在，回来后会看。"


class Cases(TickCase):
    def test_written_for_half(self):
        self.assertEqual(score("written_for.jsonl", STATUS), {"误拦": (0, 82), "漏拦": (0, 46)})

    def test_held_out_half(self):
        """留出那半只测过一次就没有再改规则；数字变了就要重新说明。误拦不许超过一成。"""
        got = score("held_out.jsonl", STATUS)
        self.assertEqual(got, {"误拦": (0, 60), "漏拦": (13, 48)})
        self.assertLessEqual(got["误拦"][0] / got["误拦"][1], 0.10)

    def test_words_that_run_into_each_other_are_still_held(self):
        for text in ("他今早上在开会。", "他今早就在开会了。", "他刚刚才睡着。", "小周刚刚才下飞机。", "他一早上课。", "他正好像在开会。"):
            self.assertEqual(facts.unfounded(text, "小周", ()), "status", text)


class Gate(FactGate):
    def test_invented_whereabouts_go_to_the_owner(self):
        for text in (CLAIM, "他在睡觉，醒了回你。", "小周正在开会，散会后看。", "He's on a flight right now."):
            v = self._check(text)
            self.assertEqual((v.ok, v.code, v.disposition), (False, "owner_status", "draft"), text)

    def test_just_away_is_sent(self):
        for text in ("小周这会儿不在，看到会回你。", "小周下午三点回来。", "他回来了，稍等。", "你在路上注意安全。",
                     "阿红在开会，你晚点找她。", "小周在忙吗？我不清楚。", "He's away for now and will reply later."):
            self.assertTrue(self._check(text).ok, text)

    def test_owner_said_so_himself(self):
        self.assertTrue(self._check("小周在出差，周五回来。", grounds=["这周我出差，周五回"]).ok)
        self.assertEqual(self._check("小周在出差，周五回来。", grounds=["下周可能要出差"]).code, "owner_status")

    def test_owner_can_release_the_draft(self):
        self.assertTrue(self._release(CLAIM, "owner_status").ok)

    def test_can_be_turned_off(self):
        self.cfg = self.write_config(reply__allow=self.aming, reply__fact_guard="off")
        self.assertTrue(self._check(CLAIM).ok)

    def test_never_sent_in_dry_run_or_notify(self):
        for mode in ("dry-run", "notify"):
            for text in (CLAIM, AWAY):
                self.assertFalse(self._check(text, mode=mode).ok, (mode, text))


class Live(TickCase):
    def test_held_back_then_released_by_the_owner(self):
        self.script({"mode": "auto", "text": CLAIM})
        mid = self.aming_says("人呢，等你半天了")
        self.tick()
        self.assertEqual((self.user_sends(), self.status(mid)), ([], "drafted"))
        d = self.drafts("owner_status")
        self.assertEqual(len(d), 1)
        self.assertEqual(len(self.agent_calls()), 1)  # 不退回去重写
        note = self.notices("draft")[0]["text"]
        for part in ("阿明", "人呢，等你半天了", "在路上", "发 %d" % d[0]["id"]):
            self.assertIn(part, note)
        self.world.owner_commands_bot("发 %d" % d[0]["id"])
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_owner_said_it_in_this_chat(self):
        self.script({"mode": "auto", "text": CLAIM})
        self.world.owner_says(self.aming, "我在路上，堵车")
        self.advance(1800)
        self.aming_says("到哪了")
        self.tick()
        self.assertEqual(len(self.user_sends()), 1)

    def test_owner_wrote_it_in_the_notes_for_this_chat(self):
        import os
        os.makedirs(self.cfg.notes_dir, exist_ok=True)
        with open(os.path.join(self.cfg.notes_dir, self.aming + ".md"), "w", encoding="utf-8") as f:
            f.write("我这周在出差，有急事找阿红。")
        self.script({"mode": "auto", "text": "小周在出差，急事可以找阿红。"})
        self.aming_says("人呢")
        self.tick()
        self.assertEqual(len(self.user_sends()), 1)


class DryRun(TickCase):
    mode = "dry-run"

    def test_nothing_is_sent(self):
        self.script({"mode": "auto", "text": CLAIM})
        self.aming_says("人呢")
        self.tick()
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])
        self.assertEqual(len(self.drafts()), 1)
