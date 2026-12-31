from tickkit import TickCase
from standin import worker


class SurrogateOutput(TickCase):
    def test_surrogate_in_any_worker_string_is_a_batch_failure(self):
        mid = self.aming_says("在吗")
        self.script({"mode": "json", "output": {"actions": [{
            "type": "reply", "to": mid, "covers": [], "text": "好的 " + chr(0xD83D) + " 收到了",
            "note": "正常字段也不能带半代理字符 " + chr(0xD83D)
        }]}})
        rc, _ = self.tick()
        self.assertEqual(rc, 0)
        self.assertEqual(self.attempts(mid), 1)
        self.assertEqual(self.status(mid), "new")


class TooDeep(TickCase):
    def test_deeply_nested_output_is_bad_json(self):
        deep = []
        for _ in range(3000):
            deep = [deep]
        self.assertEqual(worker.validate({"actions": [], "extra": deep}, {"message_ids": []}), (None, "bad_json"))
