from unittest import mock

from tickkit import TickCase
from standin import worker


class Boom(BaseException):
    """整个进程突然没了的替身：不是 Exception，谁都不接。"""


class CrashAccounting(TickCase):
    def crash(self, advance=60):
        with mock.patch.object(worker, "run_batch", side_effect=Boom()) as run, self.assertRaises(Boom):
            self.tick(advance=advance)
        return run.call_count

    def test_a_crash_is_counted_and_the_message_is_tried_again(self):
        mid = self.aming_says("在吗")
        self.crash()
        self.assertEqual((self.status(mid), self.attempts(mid)), ("running", 1))
        self.tick()
        self.assertEqual(self.status(mid), "replied")
        self.assertEqual(self.notices("worker_failed"), [])

    def test_crashing_every_round_ends_at_the_owner(self):
        mid = self.aming_says("在吗")
        self.crash()
        self.crash()
        self.tick()  # max_attempts 是 2：第三轮不再起工人，告诉机主
        self.assertEqual((self.status(mid), self.attempts(mid)), ("failed", 2))
        self.assertEqual(len(self.notices("worker_failed")), 1)
        self.assertEqual(self.rows("SELECT count(*) FROM runs")[0][0], 0)
        self.tick()
        self.assertEqual(len(self.notices("worker_failed")), 1)

    def test_owner_who_answered_after_the_crashes_is_not_told_it_failed(self):
        mid = self.aming_says("在吗")
        self.crash()
        self.crash()
        self.world.owner_says(self.aming, "在的")
        self.tick()
        self.assertEqual((self.status(mid), self.notices("worker_failed")), ("yielded", []))

    def test_a_new_message_goes_on_after_the_crashed_one_is_given_up(self):
        old = self.aming_says("在吗")
        self.crash()
        self.crash()
        new = self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual((self.status(old), self.status(new), len(self.notices("worker_failed"))), ("failed", "new", 1))
        self.tick()
        self.assertEqual(self.status(new), "replied")

    def test_what_is_not_a_failure_gives_the_count_back(self):
        self.script({"mode": "exit", "code": 1, "stderr": "Error: Not logged in"}, {"mode": "auto"})
        mid = self.aming_says("在吗")
        self.crash()
        self.tick()  # 没登录：不计
        self.assertEqual((self.status(mid), self.attempts(mid)), ("new", 1))
        self.tick(advance=1801)
        self.assertEqual(self.status(mid), "replied")
