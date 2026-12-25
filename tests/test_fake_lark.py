"""假飞书命令行本身：严格性、各子命令语义、全部故障注入、两条执行路径一致、并发安全。"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from base import BOT_CHAT, OWNER_ID, StandinTestCase, TEST_TMP
from world import FAKE_LARK, World, fakelark

P = ["--profile", "standin"]


class FakeCase(StandinTestCase):
    def run_fake(self, *args, stdin=None):
        env = dict(os.environ, TZ="UTC")
        try:
            rc, out, err = fakelark.main(P + list(args), stdin, env)
        except fakelark.Hang:
            return "HANG", None, ""
        body = out or err
        try:
            return rc, json.loads(body), body
        except ValueError:
            return rc, None, body


class StrictnessTest(FakeCase):
    def test_unknown_subcommand_and_flag(self):
        rc, _, err = self.run_fake("im", "+chat-lists", "--as", "user")
        self.assertNotEqual(rc, 0)
        self.assertIn("unknown command", err)
        rc, _, err = self.run_fake("im", "+chat-list", "--as", "user", "--jq", ".")
        self.assertNotEqual(rc, 0)
        self.assertIn("unknown flag: --jq", err)
        rc, _, err = self.run_fake("im", "+messages-reply", "--as", "user", "--message-id", "om_1",
                                   "--markdown", "x")
        self.assertNotEqual(rc, 0)

    def test_standin_contract_profile_and_as(self):
        env = dict(os.environ, TZ="UTC")
        rc, _, err = fakelark.main(["im", "+chat-list", "--as", "user"], None, env)
        self.assertNotEqual(rc, 0)
        self.assertIn("--profile", err)
        rc, _, err = self.run_fake("im", "+chat-list")
        self.assertNotEqual(rc, 0)
        self.assertIn("--as is required", err)
        rc, _, _ = self.run_fake("auth", "status", "--json", "--as", "user")
        self.assertNotEqual(rc, 0)
        rc, _, _ = self.run_fake("im", "+chat-list", "--as", "admin")
        self.assertNotEqual(rc, 0)
        rc, body, _ = fakelark.main(["--profile", "other", "whoami", "--as", "user"], None, env)[0], None, None
        self.assertNotEqual(rc, 0)
        rc, _, err = fakelark.main(["whoami", "--as", "user", "--profile", "standin"], None, env)
        self.assertNotEqual(rc, 0)  # --profile 只认放在命令词前面
        self.assertIn("--profile", err)

    def test_value_checks(self):
        bad = [
            ("im", "+chat-messages-list", "--as", "user", "--no-reactions"),
            ("im", "+chat-messages-list", "--as", "user", "--no-reactions", "--chat-id", "oc_a", "--user-id", "ou_b"),
            ("im", "+chat-messages-list", "--as", "user", "--no-reactions", "--chat-id", self.aming, "--order", "up"),
            ("im", "+chat-messages-list", "--as", "user", "--no-reactions", "--chat-id", self.aming,
             "--page-size", "51"),
            ("im", "+chat-messages-list", "--as", "user", "--no-reactions", "--chat-id", self.aming,
             "--start", "yesterday"),
            ("im", "+chat-list", "--as", "bot", "--types", "p2p"),
            ("im", "+chat-list", "--as", "user", "--sort", "name"),
            ("im", "+messages-send", "--as", "user", "--text", "x"),
            ("im", "+messages-send", "--as", "user", "--chat-id", self.aming, "--text", "x",
             "--idempotency-key", "k" * 51),
            ("im", "+messages-search", "--as", "bot", "--is-at-me"),
            ("im", "+messages-mget", "--as", "user", "--no-reactions"),
        ]
        for args in bad:
            with self.subTest(args=args):
                self.assertNotEqual(self.run_fake(*args)[0], 0)

    def test_reactions_need_scope_unless_skipped(self):
        rc, body, _ = self.run_fake("im", "+chat-messages-list", "--as", "user", "--chat-id", self.aming)
        self.assertNotEqual(rc, 0)
        self.assertEqual(body["error"]["code"], 99991679)
        rc, body, _ = self.run_fake("im", "+chat-messages-list", "--as", "user", "--chat-id", self.aming,
                                    "--no-reactions")
        self.assertEqual(rc, 0)

    def test_version(self):
        rc, out, err = fakelark.main(["--version"], None, dict(os.environ))
        self.assertEqual(rc, 0)
        self.assertIn("1.0.100", out)


class SemanticsTest(FakeCase):
    def test_chat_list_p2p_sorted_by_activity(self):
        bo = self.world.add_p2p("ou_fake_bo", "阿博")
        self.world.add_group("oc_fake_grp", "项目群", ["ou_fake_aming"])
        self.world.post(self.aming, "ou_fake_aming", "早", ts=self.clock.now() - 300)
        self.world.post(bo, "ou_fake_bo", "在吗", ts=self.clock.now() - 60)
        rc, body, _ = self.run_fake("im", "+chat-list", "--as", "user", "--types", "p2p", "--sort", "active_time",
                                    "--page-size", "50")
        self.assertEqual(rc, 0)
        chats = body["data"]["chats"]
        self.assertEqual([c["chat_id"] for c in chats][:2], [bo, self.aming])
        self.assertNotIn("oc_fake_grp", [c["chat_id"] for c in chats])
        self.assertIn(BOT_CHAT, [c["chat_id"] for c in chats])
        am = next(c for c in chats if c["chat_id"] == self.aming)
        self.assertEqual((am["chat_mode"], am["p2p_target_id"], am["name"]), ("p2p", "ou_fake_aming", "阿明"))

    def test_messages_list_pagination_and_order(self):
        t0 = self.clock.now()
        ids = [self.world.post(self.aming, "ou_fake_aming", str(i), ts=t0 - 100 + i) for i in range(5)]
        base = ("im", "+chat-messages-list", "--as", "user", "--chat-id", self.aming, "--no-reactions",
                "--order", "asc", "--page-size", "2")
        got, tok = [], None
        for _ in range(5):
            rc, body, _ = self.run_fake(*(base + (("--page-token", tok) if tok else ())))
            got += [m["message_id"] for m in body["data"]["messages"]]
            if not body["data"]["has_more"]:
                break
            tok = body["data"]["page_token"]
        self.assertEqual(got, ids)
        rc, body, _ = self.run_fake("im", "+chat-messages-list", "--as", "user", "--chat-id", self.aming,
                                    "--no-reactions", "--page-size", "1")
        self.assertEqual(body["data"]["messages"][0]["message_id"], ids[-1])  # 默认倒序
        rc, body, _ = self.run_fake("im", "+chat-messages-list", "--as", "user", "--user-id", "ou_fake_aming",
                                    "--no-reactions", "--order", "asc")
        self.assertEqual(len(body["data"]["messages"]), 5)
        m = body["data"]["messages"][0]
        self.assertEqual(m["sender"], {"id": "ou_fake_aming", "id_type": "open_id", "is_agent": False, "name": "阿明",
                                       "sender_i18n_names": {"zh_cn": "阿明"}, "sender_type": "user",
                                       "tenant_key": "fake_tenant"})
        self.assertEqual([x["message_position"] for x in body["data"]["messages"]], ["1", "2", "3", "4", "5"])
        self.assertFalse(m["deleted"])

    def test_not_member_cannot_read(self):
        self.world.edit(lambda w: w["chats"].__setitem__(
            "oc_fake_other", {"type": "p2p", "name": "x", "members": ["ou_fake_x", "ou_fake_y"]}))
        rc, body, _ = self.run_fake("im", "+chat-messages-list", "--as", "user", "--chat-id", "oc_fake_other",
                                    "--no-reactions")
        self.assertNotEqual(rc, 0)
        self.assertEqual(body["error"]["type"], "api")

    def test_reply_idempotency_and_dry_run(self):
        src = self.world.post(self.aming, "ou_fake_aming", "能帮我看下吗")
        a = self.run_fake("im", "+messages-reply", "--as", "user", "--message-id", src, "--text", "-",
                          "--idempotency-key", "sd-1", stdin="好的")
        b = self.run_fake("im", "+messages-reply", "--as", "user", "--message-id", src, "--text", "-",
                          "--idempotency-key", "sd-1", stdin="好的")
        self.assertEqual(a[1]["data"]["message_id"], b[1]["data"]["message_id"])
        self.assertEqual(len(self.world.replies_to(src)), 1)
        reply = self.world.replies_to(src)[0]
        self.assertEqual((reply["sender"], reply["text"], reply["chat_id"]), (OWNER_ID, "好的", self.aming))
        rc, body, _ = self.run_fake("im", "+messages-reply", "--as", "user", "--message-id", src, "--text", "-",
                                    "--idempotency-key", "sd-2", "--dry-run", stdin="不该发出")
        self.assertEqual(rc, 0)
        self.assertTrue(body["dry_run"])
        self.assertEqual(len(self.world.replies_to(src)), 1)
        self.assertEqual(len(self.world.send_calls()), 2)
        self.assertEqual(len(self.world.send_calls(include_dry_run=True)), 3)

    def test_bot_dm_and_bot_reads_bot_chat(self):
        rc, body, _ = self.run_fake("im", "+messages-send", "--as", "bot", "--user-id", OWNER_ID, "--text", "-",
                                    "--idempotency-key", "n1", stdin="有 2 条草稿")
        self.assertEqual(rc, 0)
        self.assertEqual(body["data"]["chat_id"], BOT_CHAT)
        self.assertEqual([m["text"] for m in self.world.bot_dms()], ["有 2 条草稿"])
        self.world.owner_commands_bot("停")
        rc, body, _ = self.run_fake("im", "+chat-messages-list", "--as", "bot", "--chat-id", BOT_CHAT,
                                    "--no-reactions", "--order", "asc")
        self.assertEqual([m["content"] for m in body["data"]["messages"]], ["有 2 条草稿", "停"])
        self.assertEqual(body["data"]["messages"][0]["sender"]["sender_type"], "app")
        rc, _, _ = self.run_fake("im", "+chat-messages-list", "--as", "bot", "--chat-id", self.aming,
                                 "--no-reactions")
        self.assertNotEqual(rc, 0)  # 机器人不在阿明的私聊里

    def test_search_at_me(self):
        self.world.add_group("oc_fake_grp", "项目群", ["ou_fake_aming"])
        hit = self.world.post("oc_fake_grp", "ou_fake_aming", "@小周 看下", mentions=[OWNER_ID])
        self.world.post("oc_fake_grp", "ou_fake_aming", "大家好")
        rc, body, _ = self.run_fake("im", "+messages-search", "--as", "user", "--is-at-me", "--no-reactions",
                                    "--start", "2020-01-01T00:00:00+08:00", "--page-size", "50")
        self.assertEqual(rc, 0)
        self.assertEqual([m["message_id"] for m in body["data"]["messages"]], [hit])
        self.assertEqual(body["data"]["messages"][0]["chat_id"], "oc_fake_grp")
        self.assertEqual((body["data"]["messages"][0]["chat_type"], body["data"]["messages"][0]["chat_name"]),
                         ("group", "项目群"))
        self.assertEqual((body["data"]["page_token"], body["data"]["total"]), ("", 1))  # 读完时是空串

    def test_auth_commands(self):
        rc, body, _ = self.run_fake("auth", "status", "--json", "--verify")
        self.assertEqual(rc, 0)
        self.assertNotIn("ok", body)  # 真实的 auth status、whoami 都没有 ok 字段
        self.assertIn("refreshExpiresAt", body["identities"]["user"])
        self.world.set_auth(refresh_token=False)
        rc, body, _ = self.run_fake("auth", "status", "--json")
        self.assertNotIn("refreshExpiresAt", body["identities"]["user"])
        rc, body, _ = self.run_fake("whoami", "--as", "user")
        self.assertEqual(body["onBehalfOf"]["openId"], OWNER_ID)
        self.assertNotIn("onBehalfOf", self.run_fake("whoami", "--as", "bot")[1])
        rc, body, _ = self.run_fake("doctor")
        self.assertEqual(rc, 0)


class FaultTest(FakeCase):
    def setUp(self):
        super().setUp()
        self.src = self.world.post(self.aming, "ou_fake_aming", "明天的材料呢")

    def reply(self, key, text="材料今晚发你"):
        return self.run_fake("im", "+messages-reply", "--as", "user", "--message-id", self.src, "--text", "-",
                             "--idempotency-key", key, stdin=text)

    def test_send_timeout_but_persisted(self):
        self.world.set_fault("send_timeout_but_persisted", 1)
        self.assertEqual(self.reply("k1")[0], "HANG")
        self.assertEqual(len(self.world.replies_to(self.src)), 1)
        self.assertNotIn("send_timeout_but_persisted", self.world.load()["faults"])  # 次数用完自动清掉
        rc, body, _ = self.reply("k1")
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.world.replies_to(self.src)), 1)  # 同一幂等键不会生第二条

    def test_send_timeout_not_persisted(self):
        self.world.set_fault("send_timeout_not_persisted", 1)
        self.assertEqual(self.reply("k1")[0], "HANG")
        self.assertEqual(self.world.replies_to(self.src), [])

    def test_business_error(self):
        self.world.set_fault("send_business_error", True)
        for k in ("k1", "k2"):
            rc, body, _ = self.reply(k)
            self.assertNotEqual(rc, 0)
            self.assertEqual(body["ok"], False)
            self.assertIsInstance(body["error"]["code"], int)
        self.assertEqual(self.world.replies_to(self.src), [])

    def test_crash_after_persist(self):
        self.world.set_fault("send_crash_after_persist", 1)
        rc, body, raw = self.reply("k1")
        self.assertNotEqual(rc, 0)
        self.assertIsNone(body)
        self.assertEqual(len(self.world.replies_to(self.src)), 1)

    def test_readback_mismatch(self):
        self.world.set_fault("send_ok_readback_mismatch", 1)
        rc, body, _ = self.reply("k1")
        mid = body["data"]["message_id"]
        rc, got, _ = self.run_fake("im", "+messages-mget", "--as", "user", "--message-ids", mid, "--no-reactions")
        self.assertNotEqual(got["data"]["messages"][0]["content"], "材料今晚发你")
        rc, lst, _ = self.run_fake("im", "+chat-messages-list", "--as", "user", "--chat-id", self.aming,
                                   "--no-reactions", "--order", "asc")
        self.assertEqual(lst["data"]["messages"][-1]["content"], "材料今晚发你")

    def test_delayed_visibility(self):
        self.world.set_fault("delayed_visibility", 2)
        rc, body, _ = self.reply("k1")
        mid = body["data"]["message_id"]

        def visible():
            rc, got, _ = self.run_fake("im", "+messages-mget", "--as", "user", "--message-ids", mid,
                                       "--no-reactions")
            return bool(got["data"]["messages"])
        self.assertFalse(visible())
        self.world.bump_round()
        self.assertFalse(visible())
        self.world.bump_round()
        self.assertTrue(visible())

    def test_list_faults(self):
        bo = self.world.add_p2p("ou_fake_bo", "阿博")
        self.world.set_fault_for("list_error_for", self.aming, True)
        args = ("im", "+chat-messages-list", "--as", "user", "--no-reactions", "--chat-id")
        self.assertNotEqual(self.run_fake(*(args + (self.aming,)))[0], 0)
        self.assertEqual(self.run_fake(*(args + (bo,)))[0], 0)
        self.world.clear_faults()
        self.world.set_fault("list_partial", True)
        rc, body, _ = self.run_fake(*(args + (self.aming, "--page-size", "50")))
        self.assertTrue(body["data"]["has_more"])
        rc, body, _ = self.run_fake(*(args + (self.aming, "--page-token", body["data"]["page_token"])))
        self.assertTrue(body["data"]["has_more"])  # 永远读不完：调用方只能停在页数上限
        self.assertEqual(body["data"]["messages"], [])

    def test_other_read_faults(self):
        for fault, args in (("chat_list_error", ("im", "+chat-list", "--as", "user", "--types", "p2p")),
                            ("search_error", ("im", "+messages-search", "--as", "user", "--is-at-me",
                                              "--no-reactions")),
                            ("mget_error", ("im", "+messages-mget", "--as", "user", "--message-ids", self.src,
                                            "--no-reactions"))):
            self.world.set_fault(fault, 1)
            self.assertNotEqual(self.run_fake(*args)[0], 0, fault)
            self.assertEqual(self.run_fake(*args)[0], 0, fault)

    def test_auth_expired(self):
        self.world.set_fault("auth_expired", True)
        rc, body, _ = self.reply("k1")
        self.assertEqual(body["error"]["code"], 99991677)
        rc, body, _ = self.run_fake("auth", "status", "--json")
        self.assertEqual(body["identities"]["user"]["tokenStatus"], "expired")
        self.assertFalse(body["identities"]["user"]["available"])
        self.assertNotEqual(self.run_fake("doctor")[0], 0)


class PathParityTest(StandinTestCase):
    """同一串调用分别走子进程和进程内，输出、世界终态、calls.jsonl 都必须一样。"""

    SCRIPT = [
        (["im", "+chat-list", "--as", "user", "--types", "p2p", "--sort", "active_time"], None),
        (["im", "+chat-messages-list", "--as", "user", "--chat-id", "oc_fake_aming", "--no-reactions",
          "--order", "asc"], None),
        (["im", "+messages-reply", "--as", "user", "--message-id", "om_fake000002", "--text", "-",
          "--idempotency-key", "sd-1"], "好的，周三前给你"),
        (["im", "+messages-reply", "--as", "user", "--message-id", "om_fake000002", "--text", "-",
          "--idempotency-key", "sd-1"], "好的，周三前给你"),
        (["im", "+messages-send", "--as", "bot", "--user-id", "ou_fake_owner", "--text", "-",
          "--idempotency-key", "n-1", "--dry-run"], "抄送"),
        (["im", "+messages-reply", "--as", "user", "--message-id", "om_fake000002", "--text", "-",
          "--idempotency-key", "sd-2"], "第二条"),
        (["im", "+chat-list", "--as", "user", "--bogus"], None),
        (["auth", "status", "--json", "--verify"], None),
    ]

    def make_world(self, d):
        w = World.create(d, now=self.clock.now())
        w.add_p2p("ou_fake_aming", "阿明")
        w.post("oc_fake_aming", "ou_fake_aming", "周三能交吗")
        w.set_fault("send_business_error", 1)
        return w

    def test_same_behavior(self):
        results = {}
        for mode in ("inproc", "subprocess"):
            d = tempfile.mkdtemp(prefix="standin-parity-", dir=TEST_TMP)
            self.addCleanup(shutil.rmtree, d, True)
            w = self.make_world(d)
            env = dict(os.environ, FAKE_LARK_WORLD=w.path, TZ="UTC")
            outs = []
            for args, stdin in self.SCRIPT:
                argv = P + args
                if mode == "inproc":
                    outs.append(fakelark.main(argv, stdin, env))
                else:
                    cmd = [sys.executable, FAKE_LARK] if os.name == "nt" else [FAKE_LARK]
                    p = subprocess.run(cmd + argv, input=stdin or "", capture_output=True, text=True,
                                       encoding="utf-8", errors="replace", env=env, timeout=180)
                    outs.append((p.returncode, p.stdout, p.stderr))
            world = w.load()
            results[mode] = (outs, world, w.calls())
        a, b = results["inproc"], results["subprocess"]
        self.assertEqual(a[0], b[0])
        self.assertEqual(a[1], b[1])
        self.assertEqual(a[2], b[2])
        self.assertEqual(a[0][2][0], 1)  # 第一次发送吃到业务错误，没写进世界
        self.assertEqual(a[0][3][0], 0)
        self.assertEqual(len([m for m in a[1]["messages"] if m.get("parent_id")]), 2)
        self.assertEqual(len(a[2]), len(self.SCRIPT))


class ConcurrencyTest(StandinTestCase):
    def test_parallel_sends_do_not_lose_writes(self):
        src = self.world.post(self.aming, "ou_fake_aming", "hi")
        env = dict(os.environ, TZ="UTC")
        errors = []

        def worker(n):
            for i in range(10):
                rc, out, err = fakelark.main(P + ["im", "+messages-reply", "--as", "user", "--message-id", src,
                                                  "--text", "-", "--idempotency-key", "t%d-%d" % (n, i)],
                                             "x", env)
                if rc != 0:
                    errors.append(err)
        threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(self.world.replies_to(src)), 40)
        self.assertEqual(len(self.world.send_calls()), 40)

    def test_inproc_call_is_cheap(self):
        """性质测试要跑几万次调用；这里只防止快路径意外退化成每次几十毫秒。"""
        for i in range(30):
            self.world.post(self.aming, "ou_fake_aming", "m%d" % i)
        lk = self.lark(self.write_config())
        t = time.perf_counter()
        for _ in range(50):
            self.assertTrue(lk.read_chat(self.aming, 0)[1])
        per_call = (time.perf_counter() - t) / 50
        self.assertLess(per_call, 0.05)


if __name__ == "__main__":
    unittest.main()
