"""免机器人选项（bot = off）和口令群：init、整轮不碰机器人、本机通知和本地记录、按需权限、口令群核对、
口令、通知只进口令群、全自动的前提和降级。人名和 ID 全部虚构（机主「小周」、同事「阿明」）。"""

import json
import os
import re
import shlex
from unittest import mock

from base import FAKE_AGENT, SRC, StandinTestCase
from standin import config, doctor, gate, lark as larkmod, notify, owner, store, worker
from test_cli import CliCase
import test_doctor
import tickkit
from tickkit import TickCase
from world import BOT_CHAT, FAKE_LARK, OWNER_ID

SOLO = "oc_fake_solo"
REPLY, SEND = "im +messages-reply", "im +messages-send"


def no_bot_calls(test):
    """整段调用里没有任何 --as bot，也没读过机器人私聊。"""
    calls = test.world.calls()
    test.assertEqual([c for c in calls if c.get("as") == "bot"], [])
    test.assertEqual([c for c in calls if BOT_CHAT in json.dumps(c.get("flags") or {})], [])


class InitNoBot(CliCase):
    def setUp(self):
        super().setUp()
        # 照 README 1A：不带 --profile 登录，用的是飞书命令行当前默认的 profile。假命令行严格核对传进来的 profile 名
        self.world.edit(lambda w: w.__setitem__("profile", ""))

    def init(self, *extra):
        return self.cli("init", "--yes", "--no-bot", "--name", "小周", "--lark-cmd", shlex.quote(FAKE_LARK),
                        "--runtime", "command", "--command", FAKE_AGENT, "--state-dir", self.state_dir,
                        "--timezone", "UTC", *extra)

    def test_init_no_bot_writes_config_and_never_touches_bot(self):
        rc, out = self.init()
        self.assertEqual(rc, 0, out)
        cfg = config.load(self.ini_path)
        self.assertEqual((cfg.owner.bot, cfg.owner.bot_chat_id, cfg.owner.control_chat_id, cfg.reply.groups),
                         (False, "", "", "ignore"))
        self.assertIn("免机器人选项", out)
        config.require_ready(cfg)  # 不要求机器人私聊
        no_bot_calls(self)

    def test_init_login_hint_only_asks_for_what_is_used(self):
        self.world.set_fault("auth_expired")
        rc, out = self.init()
        self.assertEqual(rc, 1)
        line = next(x for x in out.splitlines() if "auth login" in x)
        self.assertIn("im:message:readonly im:chat:read", line)
        for s in ("search:message", "im:message.send_as_user", " im:message "):
            self.assertNotIn(s, line + " ")

    def test_empty_profile_means_cli_default(self):
        rc, out = self.init("--profile", "")
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).standin.lark_profile, "")
        self.assertTrue(all("--profile" not in c["argv"] for c in self.world.calls()))

    def test_readme_1a_as_written_uses_cli_default_profile(self):
        # README 1A 原样：先 lark-cli auth login（默认 profile），再 ./standin init --no-bot，不给 --profile
        rc, out = self.init()
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).standin.lark_profile, "")
        self.assertTrue(self.world.calls())
        self.assertTrue(all("--profile" not in c["argv"] for c in self.world.calls()))
        rc, out = self.cli("doctor")  # 之后的调用也不带 --profile
        self.assertTrue(all("--profile" not in c["argv"] for c in self.world.calls()))

    def test_existing_named_profile_and_strict_fake(self):
        self.world.edit(lambda w: w.__setitem__("profile", "mine"))
        rc, out = self.init()  # 默认 profile 里没登录：读不到身份，修法里不出现一个不存在的 profile 名
        self.assertEqual(rc, 1)
        self.assertNotIn("--profile", out)
        rc, out = self.init("--profile", "mine")
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).standin.lark_profile, "mine")
        self.assertTrue(all(c["argv"][c["argv"].index("--profile") + 1] == "mine" for c in self.world.calls()
                            if "--profile" in c["argv"]))

    def test_bot_on_init_default_profile_unchanged(self):
        self.world.edit(lambda w: w.__setitem__("profile", "standin"))
        rc, out = self.cli("init", "--yes", "--name", "小周", "--lark-cmd", shlex.quote(FAKE_LARK), "--runtime", "command",
                           "--command", FAKE_AGENT, "--state-dir", self.state_dir, "--bot-chat", BOT_CHAT)
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).standin.lark_profile, "standin")

    def test_init_with_control_chat_by_name(self):
        self.world.add_solo_group(SOLO, "我的口令群")
        rc, out = self.init("--control-chat", "我的口令群")
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).owner.control_chat_id, SOLO)
        self.assertIn("核对通过", out)
        no_bot_calls(self)

    def test_init_control_chat_name_clash_and_bad_group(self):
        self.world.add_solo_group(SOLO, "口令")
        self.world.add_solo_group("oc_fake_solo2", "口令")
        rc, out = self.init("--control-chat", "口令")
        self.assertEqual(rc, 1)
        self.assertIn("重名", out)
        self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        rc, out = self.init("--control-chat", "oc_fake_team")
        self.assertEqual(rc, 1)
        self.assertIn("群里有 2 个人", out)
        self.assertFalse(os.path.exists(self.ini_path))


class ScopesTest(StandinTestCase):
    def test_scopes_follow_usage(self):
        cfg = self.write_config()
        self.assertEqual(larkmod.scopes_for(cfg, False), ("im:message:readonly", "im:chat:read", "search:message"))
        cfg = self.write_config(reply__groups="ignore")
        self.assertEqual(larkmod.scopes_for(cfg, False), ("im:message:readonly", "im:chat:read"))
        self.assertEqual(larkmod.scopes_for(cfg, True)[-2:], ("im:message", "im:message.send_as_user"))


class DoctorNoBot(StandinTestCase):
    D = test_doctor.DoctorTest
    ready, run_doctor, status = D.ready, D.run_doctor, D.status

    def setUp(self):
        super().setUp()
        p = mock.patch.object(doctor.service, "installed", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def off(self, **over):
        return self.ready(owner__bot="off", owner__bot_chat_id="", reply__groups="ignore", **over)

    def test_bot_items_are_not_enabled_and_send_scopes_by_mode(self):
        cfg = self.off()
        self.world.edit(lambda w: w.__setitem__("scopes", ["im:message:readonly", "im:chat:read"]))
        rc, res, by = self.run_doctor(cfg)
        self.assertEqual([c["status"] for c in by["机器人私聊"] + by["机器人发私信"]], ["ok", "ok"])
        self.assertIn("未启用（免机器人选项）", by["机器人私聊"][0]["detail"])
        self.assertEqual(self.status(by, "权限"), "ok")  # 演练模式用不上发送权限
        self.assertIn("要真发时再补", by["权限"][0]["detail"])
        no_bot_calls(self)
        db = self.open_db(cfg)
        store.record_mode(db, "notify", self.clock.now(), "test")
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "权限"), "warn")
        store.record_mode(db, "live", self.clock.now(), "test")
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "权限"), "fail")
        db.close()

    def test_control_chat_checked_and_send_test(self):
        cfg = self.off()
        _, _, by = self.run_doctor(cfg, send_test=True, confirm=lambda q: self.fail("没有口令群时不该问"))
        self.assertEqual(self.status(by, "口令群"), "ok")
        self.assertIn("不适用", by["测试消息"][0]["detail"])
        self.world.add_solo_group(SOLO)
        cfg = self.off(owner__control_chat_id=SOLO)
        _, _, by = self.run_doctor(cfg, send_test=True, confirm=lambda q: True)
        self.assertEqual((self.status(by, "口令群"), self.status(by, "测试消息")), ("ok", "ok"))
        sends = self.world.send_calls()
        self.assertEqual([(c["as"], c["flags"].get("--chat-id")) for c in sends], [("user", SOLO)])
        self.world.edit(lambda w: w["chats"][SOLO]["members"].append("bot"))
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "口令群"), "fail")
        self.assertIn("群里有机器人", by["口令群"][0]["detail"])
        no_bot_calls(self)


class ControlCheck(StandinTestCase):
    """独群核对：每一项不满足都拒；读不到算 unread。"""

    def check(self, allow=()):
        return owner.check_control(self.lark(self.write_config()), SOLO, OWNER_ID, allow)

    def test_solo_group_passes(self):
        self.world.add_solo_group(SOLO)
        self.assertEqual(self.check(), ("ok", ""))

    def test_each_problem_is_rejected(self):
        cases = {"群里有 2 个人": dict(members=[OWNER_ID, "ou_fake_aming"]), "群里有机器人": dict(members=[OWNER_ID, "bot"]),
                 "是外部群": dict(external=True), "群主不是你": dict(owner="ou_fake_aming"),
                 "群状态是 dissolved": dict(status="dissolved"), "群里有智能体": dict(agents=1)}
        for why, extra in cases.items():
            with self.subTest(why):
                self.world.add_solo_group(SOLO, **extra)
                state, got = self.check()
                self.assertEqual(state, "bad")
                self.assertIn(why, got)
        self.world.add_solo_group(SOLO)
        self.assertEqual(self.check(allow=(SOLO,))[0], "bad")

    def test_public_group_rejected_and_missing_chat_type_unread(self):
        self.world.add_solo_group(SOLO, chat_type="public")
        state, why = self.check()
        self.assertEqual(state, "bad")
        self.assertIn("公开群", why)
        self.world.add_solo_group(SOLO, chat_type=None)
        self.assertEqual(self.check()[0], "unread")

    def test_p2p_and_unreadable(self):
        self.world.add_solo_group(SOLO)
        self.world.set_fault("chat_info_error")
        self.assertEqual(self.check()[0], "unread")
        self.world.clear_faults()
        self.assertEqual(owner.check_control(self.lark(self.write_config()), self.aming, OWNER_ID, ())[0], "bad")
        self.assertEqual(owner.check_control(self.lark(), "oc_fake_nowhere", OWNER_ID, ())[0], "unread")


class OffTick(TickCase, CliCase):
    """没有口令群的免机器人选项。"""
    mode = "notify"
    config = {"owner__bot": "off", "owner__bot_chat_id": "", "reply__groups": "ignore"}

    def test_round_never_uses_bot_and_notices_go_local(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertTrue(self.drafts())
        self.assertTrue(self.fallbacks)  # 本机通知
        with open(self.cfg.notices_path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertTrue(any("./standin approve 1" in ln for ln in lines))
        self.assertEqual(self.world.send_calls(), [])
        no_bot_calls(self)

    def test_status_counts_unseen_local_notices(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        rc, out = self.cli("status")
        self.assertRegex(out, r"本机通知：\d+ 条没看")
        self.assertIn("notices.txt", out)
        rc, out = self.cli("status")
        self.assertIn("本机通知：0 条没看", out)

    def test_dry_run_notices_also_local(self):
        store.record_mode(self.db, "dry-run", self.clock.now(), "test")
        self.world.add_p2p("ou_fake_ahong", "阿红")
        self.world.post("oc_fake_ahong", "ou_fake_ahong", "有空吗")
        self.tick(advance=400)
        self.assertTrue(self.notices("other_chat"))
        self.assertTrue(self.fallbacks)
        self.assertEqual(self.world.send_calls(), [])

    def test_notice_file_follows_retention(self):
        self.aming_says("在吗，问个事")
        self.tick()
        self.assertTrue(os.path.getsize(self.cfg.notices_path))
        self.advance(15 * 86400)
        notify.trim_local(self.cfg, self.clock.now())
        self.assertEqual(os.path.getsize(self.cfg.notices_path), 0)

    def test_cli_approve_sends_in_notify_without_control_chat(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual(self.cli("approve", "1")[0], 0)
        self.tick()
        self.assertEqual(len(self.world.send_calls(as_="user")), 1)
        no_bot_calls(self)

    def test_approve_refused_without_send_scope(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.world.edit(lambda w: w["scopes"].remove("im:message.send_as_user"))
        rc, out = self.cli("approve", "1")
        self.assertEqual(rc, 1)
        self.assertIn("im:message.send_as_user", out)

    def test_gate_refuses_send_without_scope(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.cli("approve", "1")
        self.world.edit(lambda w: w["scopes"].remove("im:message"))
        self.tick()
        self.assertEqual(self.world.send_calls(), [])
        self.assertEqual(self.rows("SELECT note FROM approvals")[0][0], "missing_scope")
        self.assertTrue(any("im:message" in (n["text"] or "") for n in self.notices("approval_refused")))

    def test_live_refused_and_forced_live_is_downgraded(self):
        rc, out = self.cli("mode", "live")
        self.assertEqual(rc, 1)
        self.assertIn("口令群", out)
        store.record_mode(self.db, "live", self.clock.now(), "test")  # 绕过命令行直接写库
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual(store.current_mode(self.db, self.cfg), "notify")
        self.assertEqual(self.world.send_calls(), [])
        self.assertTrue(any("降回 notify" in t for t in self.fallbacks))
        self.tick()
        self.assertEqual(self.world.send_calls(), [])


class ControlTick(TickCase, CliCase):
    """配了口令群的免机器人选项。"""
    mode = "live"
    config = {"owner__bot": "off", "owner__bot_chat_id": "", "reply__groups": "ignore",
              "owner__control_chat_id": SOLO}

    def setUp(self):
        super().setUp()
        self.world.add_solo_group(SOLO)

    def replies(self):
        return [c for c in self.world.send_calls() if c["sub"] == REPLY]

    def group_sends(self):
        return [c for c in self.world.send_calls() if c["sub"] == SEND]

    def test_live_replies_and_cc_goes_to_control_chat_only(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual(len(self.replies()), 1)
        self.tick()
        sends = self.group_sends()
        self.assertTrue(sends)
        self.assertEqual({(c["as"], c["flags"].get("--chat-id"), c["flags"].get("--user-id")) for c in sends},
                         {("user", SOLO, None)})
        self.assertFalse(self.fallbacks)
        no_bot_calls(self)

    def test_stop_from_control_chat_and_strangers_ignored(self):
        self.world.post(SOLO, "ou_fake_aming", "停")  # 不是机主发的（不该出现在独群里，出现了也不认）
        self.tick()
        self.assertFalse(os.path.exists(self.cfg.stop_path))
        self.world.owner_says(SOLO, "停")
        self.tick()
        self.assertTrue(os.path.exists(self.cfg.stop_path))
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual(self.replies(), [])

    def test_own_notice_is_never_a_command(self):
        # 通知全文恰好等于一句口令：按消息 id 认出是自己发的，不执行
        self.aming_says("周五的会改到几点？")
        with mock.patch.object(notify, "compose", lambda cfg, rows: "停"):
            self.tick()
            self.assertTrue(self.group_sends())
            self.tick()
            self.tick()
        self.assertFalse(os.path.exists(self.cfg.stop_path))

    def test_approve_from_control_chat_in_notify(self):
        store.record_mode(self.db, "notify", self.clock.now(), "test")
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual(self.replies(), [])
        self.world.owner_says(SOLO, "发 1")
        self.tick()
        self.assertEqual(len(self.replies()), 1)

    def test_group_gets_a_member_then_downgrade(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual(len(self.replies()), 1)
        self.world.edit(lambda w: w["chats"][SOLO]["members"].append("ou_fake_aming"))
        self.aming_says("那周六呢？")
        self.tick(advance=owner.CTL_TTL_S + 1)
        self.assertEqual(len(self.replies()), 1)  # 这一轮什么都没发
        self.assertEqual(store.current_mode(self.db, self.cfg), "notify")
        self.assertEqual(store.get_meta(self.db, "ctl_off"), SOLO)
        self.assertTrue(any("群里有 2 个人" in t for t in self.fallbacks))  # 本机告警写明原因
        n = len(self.group_sends())
        for _ in range(3):
            self.aming_says("在吗")
            self.tick(advance=200)
        self.assertEqual((len(self.replies()), len(self.group_sends())), (1, n))  # 之后也不再往这个群发

    def test_unreadable_control_chat_holds_the_round(self):
        self.aming_says("周五的会改到几点？")
        self.world.set_fault("chat_info_error")
        self.tick()
        self.tick()
        self.assertEqual(self.world.send_calls(), [])
        self.assertEqual(store.current_mode(self.db, self.cfg), "live")
        self.assertEqual(sum("口令群读不到" in t for t in self.fallbacks), 1)  # 只告警一次
        self.world.clear_faults()
        self.tick()
        self.assertEqual(len(self.replies()), 1)

    def test_post_control_refuses_any_other_chat(self):
        self.tick()
        self.assertTrue(owner.control_ok(self.db, self.cfg, None, self.clock.now()))
        team = self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        for chat in (team, self.aming):
            cfg = self.write_config(owner__bot="off", owner__bot_chat_id="", owner__control_chat_id=chat,
                                    reply__allow=self.aming)
            r = owner.post_control(self.db, cfg, self.lk, self.clock, "测试", "nt-x")
            self.assertFalse(r.ok)
        self.assertEqual([c["flags"].get("--chat-id") for c in self.group_sends()], [SOLO] * len(self.group_sends()))

    def test_only_one_code_path_sends_to_a_chat(self):
        hits = []
        for name in os.listdir(os.path.join(SRC, "standin")):
            if name.endswith(".py"):
                with open(os.path.join(SRC, "standin", name), encoding="utf-8") as f:
                    hits += [(name, ln.strip()) for ln in f if re.search(r"send_to_chat\(|messages-send\", \"--chat-id", ln)]
        self.assertEqual(sorted(n for n, _ in hits), ["lark.py", "lark.py", "owner.py"], hits)

    def test_gate_live_needs_fresh_control_check(self):
        self.tick()
        self.db.execute("DELETE FROM meta WHERE k = 'ctl_ok_at'")
        self.assertEqual(gate._live(self.db, self.cfg, None, "live", self.clock.now())[0], "not_live")  # 只看缓存
        self.assertEqual(gate._live(self.db, self.cfg, self.lk, "notify", self.clock.now())[0], "not_live")
        self.assertIsNone(gate._live(self.db, self.cfg, self.lk, "live", self.clock.now()))  # 过期就现核
        self.db.execute("DELETE FROM meta WHERE k = 'ctl_ok_at'")
        self.world.set_fault("chat_info_error")
        self.assertEqual(gate._live(self.db, self.cfg, self.lk, "live", self.clock.now())[0], "read_failed")

    def test_cache_expiring_between_commands_and_gate_still_sends(self):
        # 上一轮核对过；590 秒后的这一轮读口令时缓存还有效，工人起草花了 20 秒，过闸门时缓存刚好过期：现核，照常发
        self.tick()
        self.aming_says("周五的会改到几点？")
        slow = lambda *a: (self.advance(20), tickkit.inproc_spawn(*a))[1]  # noqa: E731
        with mock.patch.object(worker, "_spawn_and_wait", slow):
            self.tick(advance=owner.CTL_TTL_S - 10)
        self.assertEqual(len(self.replies()), 1)
        self.assertEqual(self.drafts(), [])
        self.assertEqual(store.current_mode(self.db, self.cfg), "live")

    def test_stranger_message_triggers_recheck_at_once(self):
        self.tick()
        sends = len(self.group_sends())
        self.world.edit(lambda w: w["chats"][SOLO]["members"].append("ou_fake_aming"))  # 有人加进了群
        self.world.post(SOLO, "ou_fake_aming", "大家好")
        self.aming_says("周五的会改到几点？")
        self.tick(advance=60)  # 缓存还在有效期内
        self.assertEqual(store.get_meta(self.db, "ctl_off"), SOLO)
        self.assertEqual(store.current_mode(self.db, self.cfg), "notify")
        self.assertEqual((self.replies(), len(self.group_sends())), ([], sends))
        self.assertTrue(any("群里有 2 个人" in t for t in self.fallbacks))

    def test_unreadable_auth_check_alerts_once(self):
        with mock.patch.object(larkmod, "missing_scopes", return_value=None):
            for _ in range(2):
                self.aming_says("周五的会改到几点？")
                self.tick(advance=owner.SCOPE_TTL_S + 1)
        self.assertEqual(sum("发送权限读不出" in (n["text"] or "") for n in self.notices("alert")), 1)

    def test_live_refused_when_auth_check_unreadable(self):
        self.cli("doctor")
        with mock.patch("standin.cli.missing_scopes", return_value=None):
            rc, out = self.cli("mode", "live")
        self.assertEqual(rc, 1)
        self.assertIn("看不懂 auth check", out)


class ControlCommand(CliCase):
    def test_set_and_clear_control_chat_later(self):
        self.write_config(owner__bot="off", owner__bot_chat_id="", reply__groups="ignore")
        self.world.add_solo_group(SOLO, "我的口令群")
        rc, out = self.cli("control", "我的口令群")
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).owner.control_chat_id, SOLO)
        rc, out = self.cli("control", "off")
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).owner.control_chat_id, "")
        self.write_config()
        rc, out = self.cli("control", SOLO)
        self.assertEqual(rc, 1)
        self.assertIn("bot = on", out)
        no_bot_calls(self)
