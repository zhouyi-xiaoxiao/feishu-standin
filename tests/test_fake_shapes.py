"""假命令行每条命令的输出结构，逐键等于真实 lark-cli 1.0.100 的输出结构。

下面每份期望都按真实输出的形态手写（键名、嵌套、驼峰或蛇形、值的类型和格式），值全是虚构的。
比较的是「结构签名」：字典比键和每个值的签名，列表比第一项的签名，字符串按格式归类
（ou_/oc_/om_/cli_ 开头的 id、「YYYY-MM-DD HH:MM」、ISO 8601 的 …Z、纯数字串、空串、其他），
枚举类的字段（identity、status、msg_type 这些）连值一起比。真实输出多一个键、少一个键、
驼峰写成蛇形、数字写成字符串，签名都会不一样。
"""

import json
import os
import re
import unittest

from base import BOT_CHAT, OWNER_ID, StandinTestCase
from world import fakelark

ENUMS = {"identity", "tokenStatus", "status", "brand", "defaultAs", "identitySource", "chat_mode", "chat_status",
         "msg_type", "sender_type", "id_type", "method", "p2p_target_type", "chat_type", "owner_id_type"}
FORMATS = (("id:ou", r"ou_\w+"), ("id:oc", r"oc_\w+"), ("id:om", r"om_\w+"), ("id:cli", r"cli_\w+"),
           ("minute", r"\d{4}-\d\d-\d\d \d\d:\d\d"), ("isoz", r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"),
           ("digits", r"\d+"), ("empty", r""))


def sig(v, key=""):
    if isinstance(v, dict):
        return {k: sig(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [sig(v[0], key)] if v else []
    if isinstance(v, bool) or v is None:
        return type(v).__name__
    if isinstance(v, (int, float)):
        return type(v).__name__
    if key in ENUMS:
        return "enum:" + v
    return next((name for name, rx in FORMATS if re.fullmatch(rx, v)), "str")


SENDER = {"id": "ou_example_peer", "id_type": "open_id", "name": "示例", "sender_i18n_names": {"zh_cn": "示例"},
          "sender_type": "user", "tenant_key": "tenant_x"}
MESSAGE = {"chat_id": "oc_example", "content": "示例正文", "create_time": "2026-01-02 03:04", "deleted": False,
           "message_app_link": "https://example.invalid/m", "message_id": "om_example", "message_position": "12",
           "msg_type": "text", "sender": SENDER, "updated": False}
PAGINATION = {"complete": True, "pages": 1, "items": 1, "next_token": ""}

EXPECTED = {
    "whoami_user": {"profile": "p", "appId": "cli_example", "brand": "feishu", "defaultAs": "auto", "identity": "user",
                    "identitySource": "flag", "available": True, "tokenStatus": "ready", "message": "m",
                    "onBehalfOf": {"userName": "示例", "openId": "ou_example"}},
    "whoami_bot": {"profile": "p", "appId": "cli_example", "brand": "feishu", "defaultAs": "auto", "identity": "bot",
                   "identitySource": "flag", "available": True, "tokenStatus": "ready", "message": "m"},
    "auth_status": {"appId": "cli_example", "brand": "feishu", "credentialSource": "s", "defaultAs": "auto",
                    "dpopMode": "d", "identity": "user", "tokenType": "t", "verified": True,
                    "identities": {
                        "bot": {"status": "ready", "available": True, "verified": True, "message": "m",
                                "openId": "ou_example_bot", "appName": "示例应用"},
                        "user": {"status": "ready", "available": True, "verified": True, "message": "m",
                                 "openId": "ou_example", "userName": "示例", "tokenStatus": "valid",
                                 "scope": "a b c", "expiresAt": "2026-01-02T03:04:05Z",
                                 "refreshExpiresAt": "2026-01-09T03:04:05Z", "grantedAt": "2025-12-01T00:00:00Z"}}},
    "auth_check": {"granted": ["im:chat:read"], "missing": None, "ok": True},
    "doctor": {"checks": [{"name": "cli_example", "status": "pass", "message": "m"}], "ok": True, "workspace": "w"},
    "chat_list_p2p": {"ok": True, "identity": "user",
                      "data": {"chats": [{"chat_app_link": "https://example.invalid/c", "chat_id": "oc_example",
                                          "chat_mode": "p2p", "chat_status": "normal", "external": False,
                                          "name": "示例", "owner_id": "ou_example", "owner_id_type": "open_id",
                                          "p2p_target_id": "ou_example_peer", "p2p_target_type": "user",
                                          "tenant_key": "tenant_x"}],
                               "has_more": False, "page_token": ""},
                      "meta": {"pagination": PAGINATION}},
    "messages_list": {"ok": True, "identity": "user",
                      "data": {"has_more": False, "messages": [dict(MESSAGE, sender=dict(SENDER, is_agent=False))],
                               "page_token": "", "total": 1},
                      "meta": {"pagination": PAGINATION}},
    "mget": {"ok": True, "identity": "user", "data": {"messages": [MESSAGE], "total": 1}},
    "search_at_me": {"ok": True, "identity": "user",
                     "data": {"has_more": False, "page_token": "", "total": 1,
                              "messages": [dict(MESSAGE, chat_name="示例群", chat_type="group")]}},
    "reply_dryrun": {"ok": True, "identity": "user", "dry_run": True,
                     "data": {"api": [{"method": "POST", "url": "/x",
                                       "body": {"content": '{"text": "示例"}', "msg_type": "text", "uuid": "u"}}],
                              "context": {"app_id": "cli_example", "user_open_id": "ou_example"},
                              "message_id": "om_example"}},
    "send_bot_dryrun": {"ok": True, "identity": "bot", "dry_run": True,
                        "data": {"api": [{"method": "POST", "url": "/x", "params": {"receive_id_type": "open_id"},
                                          "body": {"content": '{"text": "示例"}', "msg_type": "text",
                                                   "receive_id": "ou_example", "uuid": "u"}}],
                                 "context": {"app_id": "cli_example", "user_open_id": "ou_example"}}},
    # 群信息：人数类是字符串；restricted_mode_setting 里面的键真实输出没有记下来，这里只要求它是个对象
    "chat_get": {"ok": True, "identity": "user",
                 "data": {"add_member_permission": "all_members", "agent_count": "0", "at_all_permission": "all_members",
                          "avatar": "https://example.invalid/a", "bot_count": "0", "bot_manager_id_list": [],
                          "chat_mode": "group", "chat_status": "normal", "chat_tag": "inner", "chat_type": "private",
                          "description": "", "edit_permission": "all_members", "external": False,
                          "group_message_type": "chat", "hide_member_count_setting": "all_members",
                          "i18n_names": {"en_us": "示例", "ja_jp": "示例", "zh_cn": "示例"},
                          "join_message_visibility": "all_members", "leave_message_visibility": "all_members",
                          "membership_approval": "no_approval_required", "moderation_permission": "all_members",
                          "name": "示例", "owner_id": "ou_example", "owner_id_type": "open_id",
                          "pin_manage_setting": "all_members", "restricted_mode_setting": {"status": False},
                          "share_card_permission": "allowed", "tenant_key": "tenant_x", "urgent_setting": "all_members",
                          "user_count": "1", "user_manager_id_list": [], "video_conference_setting": "all_members"}},
}


class FakeShapeTest(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.src = self.world.post(self.aming, "ou_fake_aming", "明天几点")
        g = self.world.add_group("oc_fake_grp", "项目群", ["ou_fake_aming"])
        self.at = self.world.post(g, "ou_fake_aming", "@小周 看下", mentions=[OWNER_ID])
        self.world.add_solo_group()

    def run_fake(self, *args, stdin=None):
        rc, out, err = fakelark.main(["--profile", "standin"] + list(args), stdin, dict(os.environ, TZ="UTC"))
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def outputs(self):
        start = "2000-01-01T00:00:00+00:00"
        return {
            "whoami_user": self.run_fake("whoami", "--as", "user"),
            "whoami_bot": self.run_fake("whoami", "--as", "bot"),
            "auth_status": self.run_fake("auth", "status", "--json", "--verify"),
            "auth_check": self.run_fake("auth", "check", "--json", "--scope", "im:message:readonly im:chat:read"),
            "doctor": self.run_fake("doctor"),
            "chat_list_p2p": self.run_fake("im", "+chat-list", "--types", "p2p", "--sort", "active_time",
                                           "--page-size", "50", "--as", "user"),
            "messages_list": self.run_fake("im", "+chat-messages-list", "--chat-id", self.aming, "--order", "asc",
                                           "--page-size", "50", "--no-reactions", "--start", start, "--as", "user"),
            "mget": self.run_fake("im", "+messages-mget", "--message-ids", self.src, "--no-reactions", "--as", "user"),
            "search_at_me": self.run_fake("im", "+messages-search", "--is-at-me", "--start", start, "--page-size", "50",
                                          "--no-reactions", "--as", "user"),
            "reply_dryrun": self.run_fake("im", "+messages-reply", "--message-id", self.src, "--text", "-",
                                          "--idempotency-key", "sd-0", "--dry-run", "--as", "user", stdin="示例"),
            "chat_get": self.run_fake("im", "chats", "get", "--params", '{"chat_id": "oc_fake_solo"}', "--as", "user"),
            "send_bot_dryrun": self.run_fake("im", "+messages-send", "--user-id", OWNER_ID, "--text", "-",
                                             "--idempotency-key", "sd-1", "--dry-run", "--as", "bot", stdin="示例"),
        }

    def test_every_command_matches_real_structure(self):
        got = self.outputs()
        self.assertEqual(set(got), set(EXPECTED))
        for name, want in EXPECTED.items():
            with self.subTest(name):
                self.assertEqual(sig(got[name]), sig(want))

    def test_signature_catches_drift(self):
        # 自检比较方法本身：蛇形键、多一个键、数字写成字符串、时间格式不对，都要比得出来
        base = EXPECTED["whoami_user"]
        for bad in (dict(base, open_id="ou_x"), {**{k: v for k, v in base.items() if k != "appId"}, "app_id": "cli_x"},
                    dict(base, available="true"), dict(base, tokenStatus="expired")):
            self.assertNotEqual(sig(bad), sig(base))
        msg = EXPECTED["mget"]["data"]["messages"][0]
        self.assertNotEqual(sig(dict(msg, create_time="2026-01-02T03:04:05Z")), sig(msg))
        self.assertNotEqual(sig(dict(msg, message_position=12)), sig(msg))

    def test_values_that_the_code_relies_on(self):
        got = self.outputs()
        self.assertNotIn("ok", got["whoami_user"])  # 看状态的命令没有 ok 字段
        self.assertNotIn("ok", got["auth_status"])
        self.assertEqual(got["whoami_user"]["onBehalfOf"]["openId"], OWNER_ID)
        bot = got["auth_status"]["identities"]["bot"]
        mine = next(c for c in got["chat_list_p2p"]["data"]["chats"] if c["chat_id"] == BOT_CHAT)
        self.assertEqual((mine["p2p_target_type"], mine["p2p_target_id"], mine["name"]), ("bot", bot["openId"], bot["appName"]))
        self.assertEqual(got["reply_dryrun"]["data"]["message_id"], self.src)  # 演练回执里是被回复的那条
        self.assertIsNone(got["auth_check"]["missing"])
        self.assertEqual(got["search_at_me"]["data"]["messages"][0]["message_id"], self.at)

    def test_auth_status_without_verify_has_no_bot_identity(self):
        # 真实的命令行不带 --verify 时不联网核对：没有 verified，bot 一节没有 openId 和 appName，所以认机器人私聊必须带 --verify
        plain, full = self.run_fake("auth", "status", "--json"), self.run_fake("auth", "status", "--json", "--verify")
        self.assertEqual(set(full) - set(plain), {"verified"})
        self.assertEqual(set(full["identities"]["bot"]) - set(plain["identities"]["bot"]), {"verified", "openId", "appName"})
        self.assertEqual(set(full["identities"]["user"]) - set(plain["identities"]["user"]), {"verified"})
        self.assertEqual(plain["identities"]["user"]["openId"], OWNER_ID)

    def test_search_update_time_only_on_edited_messages(self):
        # 真实搜索结果里 update_time 只出现在 updated 为 true 的消息上
        self.world.edit(lambda w: next(m for m in w["messages"] if m["message_id"] == self.at).update(
            edited_ts=w["now"] + 60))
        m = self.outputs()["search_at_me"]["data"]["messages"][0]
        self.assertEqual(sig(m), sig(dict(MESSAGE, chat_name="示例群", chat_type="group", updated=True,
                                          update_time="2026-01-02 03:05")))
        plain = self.world.post("oc_fake_grp", "ou_fake_aming", "@小周 再看下", mentions=[OWNER_ID])
        got = {x["message_id"]: x for x in self.outputs()["search_at_me"]["data"]["messages"]}
        self.assertNotIn("update_time", got[plain])
        self.assertFalse(got[plain]["updated"])


if __name__ == "__main__":
    unittest.main()
