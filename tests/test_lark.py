"""lark：组参（--profile、--as、正文走 stdin）、五类归类、字段宽松解析、分页读。"""

import json
import os
import unittest

from base import BOT_CHAT, OWNER_ID, StandinTestCase
from standin import lark as L


def env_ok(data):
    return json.dumps({"ok": True, "identity": "user", "data": data})


def env_err(etype, code=None):
    e = {"type": etype, "message": "x"}
    if code is not None:
        e["code"] = code
    return json.dumps({"ok": False, "identity": "user", "error": e})


class ClassifyTest(unittest.TestCase):
    def test_table(self):
        cases = [
            ((0, env_ok({"a": 1}), ""), L.OK),
            ((1, "", env_err("api", 230020)), L.BUSINESS),
            ((1, "", env_err("permission", 99991679)), L.AUTH),
            ((1, "", env_err("api", 99991677)), L.AUTH),
            ((1, "", env_err("auth")), L.AUTH),
            ((1, "", env_err("validation")), L.LOCAL),
            ((1, "", env_err("validation", 1234)), L.BUSINESS),
            ((1, "", env_err("network")), L.UNKNOWN),
            ((1, "", "Error: unknown flag: --oops\n"), L.LOCAL),
            ((1, "", "Error: required flag(s) \"chat-id\" not set\n"), L.LOCAL),
            ((2, "panic: runtime error\n", "goroutine 1\n"), L.UNKNOWN),
            ((0, "not json", ""), L.UNKNOWN),
            ((1, env_ok({}), ""), L.UNKNOWN),
            ((0, "", ""), L.UNKNOWN),
            ((0, "log line\n" + env_ok({"x": 1}), ""), L.OK),
        ]
        for (rc, out, err), kind in cases:
            with self.subTest(out=out, err=err):
                self.assertEqual(L.classify(rc, out, err).kind, kind)

    def test_status_commands_need_no_ok_field(self):
        # whoami、auth status 的真实输出没有 ok 字段：看状态的命令 rc 0 的 JSON 对象就算成功
        who = json.dumps({"appId": "cli_x", "identity": "user", "available": True,
                          "onBehalfOf": {"userName": "小周", "openId": "ou_fake_owner"}})
        r = L.classify(0, who, "", status=True)
        self.assertEqual(r.kind, L.OK)
        self.assertEqual(L.user_identity(r.envelope), "ou_fake_owner")
        self.assertEqual(L.classify(0, "log\n" + who, "", status=True).kind, L.OK)
        self.assertEqual(L.classify(1, who, "", status=True).kind, L.UNKNOWN)  # rc 不是 0 不算
        self.assertEqual(L.classify(0, "[1, 2]", "", status=True).kind, L.UNKNOWN)
        # 读消息、发消息仍然只认 ok == true
        self.assertEqual(L.classify(0, who, "").kind, L.UNKNOWN)
        self.assertEqual(L.classify(0, json.dumps({"data": {"message_id": "om_1"}}), "").kind, L.UNKNOWN)
        # 有 ok 字段时照旧按 ok 判断
        self.assertEqual(L.classify(1, json.dumps({"ok": False, "missing": ["a"]}), "", status=True).kind, L.UNKNOWN)
        self.assertIsNone(L.user_identity({"available": False, "onBehalfOf": {"openId": "ou_x"}}))
        self.assertEqual(L.user_identity({"data": {"user": {"open_id": "ou_old"}}}), "ou_old")  # 宽松查找兜底

    def test_dry_run_echo_is_never_sent(self):
        # 真实的 +messages-reply --dry-run：ok true、dry_run true、data.message_id 是被回复的那条
        echo = json.dumps({"ok": True, "identity": "user", "dry_run": True,
                           "data": {"api": [], "context": {}, "message_id": "om_src"}})
        lk = L.Lark(["x"], "p", runner=lambda *a: (0, echo, ""))
        r = lk.reply("om_src", "好的", "k1")
        self.assertEqual((r.kind, r.reason, r.ok), (L.LOCAL, "dry_run_echo", False))
        self.assertEqual(lk.send_to_user("ou_x", "通知", "n1").kind, L.LOCAL)
        self.assertTrue(lk.reply("om_src", "好的", "k1", dry_run=True).ok)  # 自己要的演练照常算通过

    def test_message_position(self):
        self.assertEqual(L.position({"message_position": "2240"}), 2240)
        for bad in ({}, {"message_position": ""}, {"message_position": "x1"}, {"message_position": None}):
            self.assertIsNone(L.position(bad))

    def test_version_says_timeout_apart_from_missing(self):
        def timeout(*a):
            raise L.LarkTimeout()
        lk = L.Lark(["npx", "@larksuite/cli"], "p", runner=timeout)
        self.assertIsNone(lk.version())
        self.assertEqual(lk.version_error, "timeout")
        lk = L.Lark(["/nonexistent/lark-cli-missing"], "p", runner=L.subprocess_runner)
        self.assertIsNone(lk.version())
        self.assertEqual(lk.version_error, "missing")

    def test_runner_exceptions(self):
        def timeout(*a):
            raise L.LarkTimeout()

        def missing(*a):
            raise FileNotFoundError("lark-cli")

        self.assertEqual(L.Lark(["x"], "p", runner=timeout).mget(["om_1"]).kind, L.UNKNOWN)
        self.assertEqual(L.Lark(["x"], "p", runner=timeout).mget(["om_1"]).reason, "timeout")
        self.assertEqual(L.Lark(["x"], "p", runner=missing).mget(["om_1"]).kind, L.LOCAL)

    def test_real_missing_binary_is_local_error(self):
        lk = L.Lark(["/nonexistent/lark-cli-missing"], "p", runner=L.subprocess_runner)
        r = lk.reply("om_1", "hi", "k")
        self.assertEqual(r.kind, L.LOCAL)


class ArgvTest(unittest.TestCase):
    def setUp(self):
        self.seen = []

        def runner(argv, stdin, env, timeout):
            self.seen.append((argv, stdin, env, timeout))
            return 0, env_ok({"message_id": "om_x"}), ""
        self.lk = L.Lark(["npx", "--no-install", "@larksuite/cli"], "standin", 7, runner)

    def test_profile_as_and_stdin(self):
        self.lk.reply("om_src", "第一行\n第二行", "sd-abc")
        argv, stdin, env, timeout = self.seen[-1]
        self.assertEqual(argv[:5], ["npx", "--no-install", "@larksuite/cli", "--profile", "standin"])
        self.assertEqual(argv[-2:], ["--as", "user"])
        self.assertIn("--text", argv)
        self.assertEqual(argv[argv.index("--text") + 1], "-")
        self.assertNotIn("第一行", " ".join(argv))
        self.assertEqual(stdin, "第一行\n第二行")
        self.assertEqual(env["TZ"], "UTC")
        self.assertEqual(timeout, 7)

    def test_every_im_call_has_as(self):
        self.lk.list_p2p_chats()
        self.lk.list_messages("oc_x", 1.0)
        self.lk.search_at_me(1.0)
        self.lk.mget(["om_1", "om_2"])
        self.lk.send_to_user("ou_x", "hi", "k")
        self.lk.send_to_user("ou_x", "hi", "k", as_="user", dry_run=True)
        self.lk.whoami()
        for argv, _, _, _ in self.seen:
            self.assertIn("--as", argv)
            self.assertIn("--profile", argv)
        self.assertEqual(self.seen[3][0][self.seen[3][0].index("--message-ids") + 1], "om_1,om_2")
        self.assertEqual(self.seen[4][0][-1], "bot")
        self.assertIn("--dry-run", self.seen[5][0])

    def test_auth_and_doctor_have_no_as(self):
        self.lk.auth_status()
        self.lk.auth_check(["im:chat:read", "search:message"])
        self.lk.doctor(offline=True)
        for argv, _, _, _ in self.seen:
            self.assertNotIn("--as", argv)
        self.assertIn("im:chat:read search:message", self.seen[1][0])

    def test_idem_key_limit(self):
        r = self.lk.reply("om_src", "hi", "k" * 51)
        self.assertEqual(r.kind, L.LOCAL)
        self.assertEqual(self.seen, [])
        self.assertTrue(self.lk.reply("om_src", "hi", "k" * 50).ok)

    def test_bad_identity(self):
        with self.assertRaises(ValueError):
            self.lk.call(["whoami"], as_="admin")


class ParseTest(unittest.TestCase):
    def test_parse_time(self):
        t = 1_780_000_000
        self.assertEqual(L.parse_time(t), t)
        self.assertEqual(L.parse_time(str(t)), t)
        self.assertEqual(L.parse_time(str(t * 1000)), t)
        self.assertEqual(L.parse_time(L.iso(t)), t)
        self.assertEqual(L.parse_time("2026-05-28 20:26"), L.parse_time("2026-05-28T20:26:00Z"))
        self.assertEqual(L.parse_time("2026-05-28T20:26:00+08:00"), L.parse_time("2026-05-28T12:26:00Z"))
        for bad in (None, "", "yesterday", {}):
            self.assertIsNone(L.parse_time(bad))

    def test_message_fields(self):
        self.assertEqual(L.message_text({"content": "你好"}), "你好")
        self.assertEqual(L.message_text({"content": {"text": "你好"}}), "你好")
        self.assertEqual(L.message_text({"content": '{"text":"你好"}'}), "你好")
        self.assertEqual(L.message_text({"content": "{不是 json"}), "{不是 json")
        self.assertEqual(L.message_text({}), "")
        m = {"sender": {"id": "ou_fake_a", "sender_type": "user"}}
        self.assertEqual(L.sender_id(m), "ou_fake_a")
        self.assertEqual(L.sender_type(m), "user")
        self.assertEqual(L.sender_id({"sender": None}), "")

    def test_find_key(self):
        obj = {"data": {"profile": "p", "user": {"open_id": "ou_fake_me", "name": ""}}}
        self.assertEqual(L.find_key(obj, ("open_id", "user_open_id")), "ou_fake_me")
        self.assertIsNone(L.find_key(obj, ("missing",)))

    def test_paginate(self):
        pages = {None: (True, ["a", "b"], "p1"), "p1": (True, ["c"], "")}

        def fetch(tok):
            more, items, nxt = pages[tok]
            return L.LarkResult(L.OK, {"ok": True, "data": {"messages": [{"id": i} for i in items],
                                                            "has_more": more, "page_token": nxt}})
        items, complete, err = L.paginate(fetch, "messages")
        self.assertEqual([x["id"] for x in items], ["a", "b", "c"])
        self.assertFalse(complete)  # has_more 却没给 page_token
        pages["p1"] = (False, ["c"], "")
        self.assertTrue(L.paginate(fetch, "messages")[1])
        self.assertFalse(L.paginate(fetch, "messages", max_pages=1)[1])


class AgainstFakeTest(StandinTestCase):
    """对着假命令行跑：参数形态被严格检查，所以这里也验证了 lark.py 只用 lark-cli 帮助里列出的参数。"""

    def setUp(self):
        super().setUp()
        self.cfg = self.write_config()
        self.lk = self.lark(self.cfg)

    def test_read_chat_and_time_roundtrip(self):
        t0 = self.clock.now()
        ids = [self.world.post(self.aming, "ou_fake_aming", "消息 %d" % i, ts=t0 - 600 + i * 30) for i in range(5)]
        msgs, complete, err = self.lk.read_chat(self.aming, t0 - 590)
        self.assertTrue(complete)
        self.assertIsNone(err)
        self.assertEqual([m["message_id"] for m in msgs], ids[1:])
        for m in msgs:
            ts = L.parse_time(m["create_time"])
            self.assertLessEqual(ts, t0)
            self.assertEqual(ts % 60, 0)  # 读到的时间只精确到分钟

    def test_read_chat_partial_and_error(self):
        self.world.post(self.aming, "ou_fake_aming", "在吗")
        self.world.set_fault("list_partial", True)
        msgs, complete, err = self.lk.read_chat(self.aming, 0, max_pages=3)
        self.assertFalse(complete)
        self.assertEqual(len(msgs), 1)
        self.world.clear_faults()
        self.world.set_fault_for("list_error_for", self.aming, 1)
        msgs, complete, err = self.lk.read_chat(self.aming, 0)
        self.assertFalse(complete)
        self.assertEqual(err.kind, L.UNKNOWN)
        self.assertTrue(self.lk.read_chat(self.aming, 0)[1])

    def test_reply_and_readback(self):
        src = self.world.post(self.aming, "ou_fake_aming", "周三能交吗")
        r = self.lk.reply(src, "我是小周的 AI 助手：周三前给你答复。", "sd-1")
        self.assertTrue(r.ok)
        mid = r.data["message_id"]
        self.assertAlmostEqual(L.parse_time(r.data["create_time"]), self.clock.now(), delta=1)
        got = self.lk.mget([mid])
        self.assertTrue(got.ok)
        m = got.data["messages"][0]
        self.assertEqual(L.sender_id(m), OWNER_ID)
        self.assertEqual(L.message_text(m), "我是小周的 AI 助手：周三前给你答复。")
        call = self.world.send_calls()[-1]
        self.assertEqual(call["stdin"], "我是小周的 AI 助手：周三前给你答复。")
        self.assertEqual(call["as"], "user")

    def test_classification_against_fake(self):
        src = self.world.post(self.aming, "ou_fake_aming", "hi")
        self.world.set_fault("send_business_error", 1)
        self.assertEqual(self.lk.reply(src, "a", "k1").kind, L.BUSINESS)
        self.world.set_fault("send_timeout_not_persisted", 1)
        self.assertEqual(self.lk.reply(src, "a", "k2").kind, L.UNKNOWN)
        self.world.set_fault("send_crash_after_persist", 1)
        self.assertEqual(self.lk.reply(src, "a", "k3").kind, L.UNKNOWN)
        self.world.set_fault("auth_expired", True)
        self.assertEqual(self.lk.reply(src, "a", "k4").kind, L.AUTH)
        self.assertEqual(self.lk.list_p2p_chats().kind, L.AUTH)
        self.assertTrue(self.lk.send_to_user(OWNER_ID, "提醒", "n1").ok)  # 机器人身份不受影响

    def test_bot_dm_and_version(self):
        r = self.lk.send_to_user(OWNER_ID, "有 1 条草稿", "n-1")
        self.assertTrue(r.ok)
        self.assertEqual(r.data["chat_id"], BOT_CHAT)
        self.assertEqual(self.lk.version(), (1, 0, 100))
        lk = L.Lark(["/nonexistent/lark-cli-missing"], "standin")
        self.assertIsNone(lk.version())

    def test_whoami_and_auth(self):
        r = self.lk.whoami()
        self.assertTrue(r.ok)
        self.assertEqual(L.user_identity(r.envelope), OWNER_ID)
        st = self.lk.auth_status()
        self.assertTrue(st.ok)  # 没有 ok 字段，rc 0 的 JSON 对象就算成功
        self.assertTrue(L.identity(st.envelope, "user")["refreshExpiresAt"])
        chk = self.lk.auth_check(["im:chat:read", "contact:user.base:readonly"])
        self.assertFalse(chk.ok)
        self.assertEqual(L.find_key(chk.envelope, ("missing",)), None)  # 列表值不被 find_key 取
        self.assertEqual(chk.envelope["missing"], ["contact:user.base:readonly"])
        self.assertTrue(self.lk.doctor(offline=True).ok)


class SubprocessPathTest(StandinTestCase):
    """真实子进程路径：和进程内快路径同一份逻辑，这里只验证脚本本身能跑、超时会被归成 unknown。"""
    use_subprocess = True

    def test_script_runs_and_hang_is_unknown(self):
        src = self.world.post(self.aming, "ou_fake_aming", "hi")
        self.assertTrue(self.lark(self.write_config()).reply(src, "好的，收到", "k1").ok)
        for limit in (3, 60):  # 机器太慢、3 秒还没写进世界时，多给时间再来一次
            self.world.set_fault("send_timeout_but_persisted", 1)
            r = self.lark(self.write_config(standin__lark_timeout_s=limit)).reply(src, "第二条", "k2")
            self.assertEqual((r.kind, r.reason), (L.UNKNOWN, "timeout"))
            if len(self.world.replies_to(src)) == 2:
                break
        self.assertEqual(len(self.world.replies_to(src)), 2)  # 挂住之前已经写进世界
        self.assertEqual(os.path.basename(self.world.calls()[0]["argv"][0]), "--profile")


if __name__ == "__main__":
    unittest.main()
