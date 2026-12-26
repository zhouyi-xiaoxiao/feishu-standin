from tickkit import TickCase

DROP = {"mode": "exit", "code": 1, "stderr": "API Error: 502 Bad Gateway"}
CUT = {"mode": "exit", "code": 1, "stderr": "stream disconnected before completion"}
BAD = {"mode": "json", "output": "对不起，刚才 network error，connection closed"}


class TransientRetry(TickCase):
    def test_a_short_outage_does_not_use_up_the_attempts(self):
        self.script(DROP, CUT, {"mode": "auto"})
        mid = self.aming_says("在吗")
        self.tick()
        self.tick(advance=601)
        self.assertEqual((self.status(mid), self.attempts(mid)), ("new", 0))
        self.tick(advance=601)  # 第二次断线要等 20 分钟
        self.assertEqual(self.status(mid), "new")
        self.tick(advance=601)
        self.assertEqual(self.status(mid), "replied")
        self.assertEqual(self.notices("worker_failed"), [])

    def test_four_in_a_row_end_at_the_owner(self):
        self.script(DROP)
        mid = self.aming_says("在吗")
        self.tick()
        for advance in (601, 1201):
            self.tick(advance=advance)
        self.assertEqual(self.status(mid), "new")
        self.tick(advance=2401)
        self.assertEqual(self.status(mid), "failed")
        self.assertEqual(len(self.notices("worker_failed")), 1)
        self.tick(advance=9000)
        self.assertEqual(self.rows("SELECT count(*) FROM runs")[0][0], 4)

    def test_an_outage_before_the_last_good_run_is_not_counted(self):
        self.script(DROP, DROP, DROP, {"mode": "auto"}, DROP, {"mode": "auto", "text": "模板在共享盘第二层。"})
        self.aming_says("在吗")
        self.tick()
        for advance in (601, 1201, 2401):
            self.tick(advance=advance)
        mid = self.aming_says("还有一件事想问你")
        self.tick()
        self.assertEqual(self.status(mid), "new")
        self.tick(advance=601)
        self.assertEqual(self.status(mid), "replied")

    def test_the_same_words_in_a_normal_exit_are_a_malformed_answer(self):
        self.script(BAD)
        mid = self.aming_says("在吗")
        self.tick()
        self.assertEqual(self.attempts(mid), 1)
        self.tick(advance=601)
        self.assertEqual(self.status(mid), "failed")
