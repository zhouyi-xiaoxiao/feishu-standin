"""命令行：init 非交互、样例配置能解析、白名单维护、切到 live 的前置条件、草稿和批准、状态和日志。
在本进程里调 cli.main，输出用 redirect_stdout 收；时间靠 STANDIN_TEST_NOW。人名和 ID 全部虚构。"""

import contextlib
import io
import os
import shlex
import sys
from unittest import mock

from base import FAKE_AGENT, ROOT, StandinTestCase
from standin import cli, config, lark as larkmod, store
from tickkit import TickCase
from world import BOT_CHAT, FAKE_LARK, OWNER_ID


class CliCase(StandinTestCase):
    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {"STANDIN_TEST_NOW": repr(self.clock.now())}):
            rc = cli.main(list(args))
        return rc, out.getvalue()


class Init(CliCase):
    def test_example_ini_parses(self):
        cfg = config.load(os.path.join(ROOT, "examples", "standin.ini"))
        self.assertEqual((cfg.standin.mode, cfg.reply.disclose, cfg.agent.runtime), ("dry-run", "always", "claude"))
        self.assertEqual(cfg.warnings, [])

    def test_init_non_interactive(self):
        rc, out = self.cli("init", "--yes", "--name", "小周", "--lark-cmd", shlex.quote(FAKE_LARK),
                           "--runtime", "command", "--command", FAKE_AGENT, "--state-dir", self.state_dir,
                           "--timezone", "UTC")
        self.assertEqual(rc, 0, out)
        cfg = config.load(self.ini_path)
        self.assertEqual((cfg.owner.name, cfg.owner.open_id, cfg.owner.bot_chat_id), ("小周", OWNER_ID, BOT_CHAT))
        if os.name == "nt":
            self.assertTrue(store.win_acl_private(self.ini_path))
        else:
            self.assertEqual(os.stat(self.ini_path).st_mode & 0o777, 0o600)
        self.assertTrue(os.path.exists(cfg.db_path))
        self.assertIn("下一步", out)

    def test_fresh_install_is_dry_run_and_sends_nothing(self):
        """刚装好、没切过模式：白名单里来了消息也只起草，一次发送命令都不调用（给机主的私信也不发）。"""
        cmd = '"%s" "%s"' % (sys.executable, FAKE_AGENT) if os.name == "nt" else shlex.quote(FAKE_AGENT)
        rc, out = self.cli("init", "--yes", "--name", "小周", "--lark-cmd", shlex.quote(FAKE_LARK),
                           "--runtime", "command", "--command", cmd, "--state-dir", self.state_dir, "--timezone", "UTC")
        self.assertEqual(rc, 0, out)
        config.update_key(self.ini_path, "owner_aware", "wait_for_owner_s", "0")
        self.assertEqual(self.cli("allow", self.aming)[0], 0)
        cfg = config.load(self.ini_path)
        self.advance(60)
        self.world.post(self.aming, "ou_fake_aming", "周五的会改到几点？")
        self.advance(60)
        with mock.patch.dict(os.environ, {"STANDIN_TEST_NOW": repr(self.clock.now())}):
            self.assertEqual(self.cli("tick")[0], 0)
        db = self.open_db(cfg, create=False)
        self.addCleanup(db.close)
        self.assertEqual(store.current_mode(db, cfg), "dry-run")
        self.assertEqual([r[0] for r in db.execute("SELECT reason_code FROM drafts")], ["not_live"])  # 确实走到了起草
        self.assertEqual(self.world.send_calls(include_dry_run=True), [])

    def test_init_with_two_bot_chats_needs_bot_chat_flag(self):
        # 自己应用的机器人私聊不在列表里（还没给它发过话），只有一个对不上的旧机器人：不猜，列出候选并要求指定
        self.world.edit(lambda w: w["chats"].pop(BOT_CHAT))
        self.world.add_system_bot("oc_fake_bot2", "旧助手", "ou_fake_old_bot")
        args = ("init", "--yes", "--name", "小周", "--lark-cmd", shlex.quote(FAKE_LARK),
                "--runtime", "command", "--command", FAKE_AGENT, "--state-dir", self.state_dir)
        rc, out = self.cli(*args)
        self.assertEqual(rc, 1)
        self.assertIn("--bot-chat", out)
        self.assertIn("旧助手（oc_fake_bot2）", out)
        self.assertIn("先在飞书里给你的应用机器人发一句话", out)
        rc, out = self.cli(*args, "--bot-chat", "oc_fake_bot2")
        self.assertEqual(rc, 0)
        self.assertIn("用 --bot-chat 指定", out)
        self.assertEqual(config.load(self.ini_path).owner.bot_chat_id, "oc_fake_bot2")

    def _init_with_system_bots(self):
        for i, name in enumerate(("审批", "日历助手", "会议助手", "代回助手 旧版")):
            self.world.add_system_bot("oc_fake_sys%d" % i, name, "ou_fake_sys%d" % i)
        return self.cli("init", "--yes", "--name", "小周", "--lark-cmd", shlex.quote(FAKE_LARK),
                        "--runtime", "command", "--command", FAKE_AGENT, "--state-dir", self.state_dir)

    def test_init_picks_own_bot_among_system_bots_by_open_id(self):
        rc, out = self._init_with_system_bots()
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).owner.bot_chat_id, BOT_CHAT)
        self.assertIn("按机器人 openId 认出", out)

    def test_init_falls_back_to_app_name(self):
        # auth status 里没有机器人的 openId，私聊列表读全了，名字和应用名一致的只有一个：按应用名认
        self.world.edit(lambda w: (w["chats"][BOT_CHAT].update(bot_peer="ou_fake_other_id"), w["bot"].update(open_id="")))
        rc, out = self._init_with_system_bots()
        self.assertEqual(rc, 0, out)
        self.assertEqual(config.load(self.ini_path).owner.bot_chat_id, BOT_CHAT)
        self.assertIn("按应用名认出", out)
        self.assertIn("代回助手", out)

    def test_init_with_known_open_id_does_not_fall_back_to_app_name(self):
        # 拿到了机器人 openId 却对不上任何私聊（还没聊过，或别人建了同名应用）：同名的那个可能是别人的机器人，不按名字认
        self.world.edit(lambda w: w["chats"][BOT_CHAT].update(bot_peer="ou_fake_other_id"))
        rc, out = self._init_with_system_bots()
        self.assertEqual(rc, 1, out)
        self.assertFalse(os.path.exists(self.ini_path))
        self.assertIn("没有私聊对象是 ou_fake_app_bot 的", out)
        self.assertIn("代回助手（%s）" % BOT_CHAT, out)

    def test_init_reports_timeout_not_missing(self):
        real = larkmod.default_runner
        def slow(argv, stdin, env, timeout):
            raise larkmod.LarkTimeout()
        larkmod.default_runner = slow
        try:
            rc, out = self.cli("init", "--yes", "--name", "小周", "--lark-cmd", "npx @larksuite/cli")
        finally:
            larkmod.default_runner = real
        self.assertEqual(rc, 1)
        self.assertIn("30 秒没有返回", out)
        self.assertNotIn("找不到飞书命令行", out)
        self.assertIn("npm i -g @larksuite/cli", out)
        rc, out = self.cli("init", "--yes", "--name", "小周", "--lark-cmd", "/nonexistent/lark-cli-missing")
        self.assertIn("找不到飞书命令行", out)

    def test_init_without_login_says_how_to_fix(self):
        self.world.set_fault("auth_expired")
        rc, out = self.cli("init", "--yes", "--name", "小周", "--lark-cmd", shlex.quote(FAKE_LARK))
        self.assertEqual(rc, 1)
        self.assertIn("auth login", out)
        self.assertFalse(os.path.exists(self.ini_path))

    def test_missing_config_points_to_init(self):
        rc, out = self.cli("status")
        self.assertEqual(rc, 2)
        self.assertIn("./standin init", out)


class Commands(TickCase, CliCase):
    mode = "dry-run"

    def test_round_checks_bot_chat_peer_once_and_keeps_running(self):
        # 每轮核对机器人私聊的对象是应用机器人：对上了不停机，应用机器人的 openId 记在库里，不每轮多调一次 auth status
        self.aming_says("周五的会改到几点？")
        for _ in range(3):
            self.tick()
        self.assertFalse(os.path.exists(self.cfg.stop_path))
        self.assertEqual(len([c for c in self.world.calls() if c.get("sub") == "auth status"]), 1)

    def test_allow_by_name_deny_and_ambiguous(self):
        self.cfg = self.write_config()
        hong = self.world.add_p2p("ou_fake_ahong", "阿红")
        self.assertEqual(self.cli("allow", "阿红")[0], 0)
        self.assertIn(hong, config.load(self.ini_path).reply.allow)
        self.assertEqual(self.cli("deny", hong)[0], 0)
        self.assertNotIn(hong, config.load(self.ini_path).reply.allow)
        self.world.add_p2p("ou_fake_ahong2", "阿红")
        rc, out = self.cli("allow", "阿红")
        self.assertEqual(rc, 1)
        self.assertIn("chat_id", out)
        rc, out = self.cli("chats")
        self.assertIn("阿明", out)

    def test_mode_live_preconditions(self):
        self.write_config()  # 白名单为空
        rc, out = self.cli("mode", "live")
        self.assertEqual(rc, 1)
        self.assertIn("白名单是空的", out)
        self.assertIn("自检", out)
        self.write_config(reply__allow=self.aming)
        store.set_meta(self.db, "doctor_last_at", self.clock.now() - 3600)
        store.set_meta(self.db, "doctor_last_status", "fail")
        self.assertEqual(self.cli("mode", "live")[0], 1)
        store.set_meta(self.db, "doctor_last_status", "warn")
        self.world.set_auth(refresh_token=False)
        rc, out = self.cli("mode", "live")
        self.assertIn("refresh token", out)
        self.world.set_auth(refresh_token=True)
        self.assertEqual(self.cli("mode", "live")[0], 0)
        self.assertEqual(store.current_mode(self.db, self.cfg), "live")

    def test_live_in_config_file_does_not_count(self):
        cfg = self.write_config(standin__mode="live")
        self.assertEqual(store.current_mode(self.db, cfg), "dry-run")
        self.assertTrue(cfg.warnings)

    def test_drafts_approve_drop(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        rc, out = self.cli("drafts")
        self.assertIn("#1", out)
        self.assertIn("not_live", out)
        rc, out = self.cli("approve", "1")
        self.assertEqual(rc, 1)
        self.assertIn("mode notify", out)
        self.assertEqual(self.cli("mode", "notify")[0], 0)
        rc, out = self.cli("approve", "1")
        self.assertEqual(rc, 0)
        self.assertIn("下一轮", out)
        self.assertEqual(self.world.send_calls(as_="user"), [])  # approve 本身不发
        self.assertEqual(self.cli("drop", "1")[0], 0)
        self.tick()
        self.assertEqual(self.world.send_calls(as_="user"), [])  # 草稿已丢弃，票据作废

    def test_status_shows_next_read_of_others(self):
        self.write_config(reply__allow=self.aming)
        rc, out = self.cli("status")
        self.assertIn("白名单外私聊和群里 @我：每 300 秒读一次，下一轮就读", out)
        self.tick()
        rc, out = self.cli("status")
        self.assertRegex(out, r"每 300 秒读一次，下次在 \d\d-\d\d \d\d:\d\d:\d\d 之后")

    def test_status_collapses_ignored_other_chat_cursors(self):
        others = [self.world.add_p2p("ou_fake_oth%d" % i, "同事%d" % i) for i in range(4)]
        self.tick()
        before = self.db.execute("SELECT count(*) FROM cursors").fetchone()[0]
        rc, out = self.cli("status")
        self.assertEqual(rc, 0)
        self.assertIn("chat:" + self.aming, out)
        for cid in others:
            self.assertIn("chat:" + cid, out)
        self.assertNotIn("已收起", out)
        self.write_config(reply__allow=self.aming, reply__others="ignore")
        rc, out = self.cli("status")
        self.assertEqual(rc, 0)
        for keep in ("chat:" + self.aming, "p2p_list", "bot", "at_me"):
            self.assertIn(keep, out)
        for cid in others:
            self.assertNotIn("chat:" + cid, out)
        self.assertIn("来源 白名单外私聊：已收起 4 个（others = ignore，不读）", out)
        self.assertEqual(self.db.execute("SELECT count(*) FROM cursors").fetchone()[0], before)
        self.write_config(reply__allow=self.aming, reply__others="notify")
        rc, out = self.cli("status")
        self.assertEqual(rc, 0)
        for cid in others:
            self.assertIn("chat:" + cid, out)
        self.assertNotIn("已收起", out)

    def test_status_omits_collapse_line_when_no_ignored_cursors(self):
        self.world.add_p2p("ou_fake_oth0", "同事0")
        cfg = self.write_config(reply__allow=self.aming, reply__others="ignore")
        self.tick(cfg=cfg)
        rc, out = self.cli("status")
        self.assertEqual(rc, 0)
        self.assertIn("chat:" + self.aming, out)
        self.assertNotIn("已收起", out)

    def test_status_and_log(self):
        self.aming_says("在吗")
        self.tick()
        rc, out = self.cli("status")
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith("模式：dry-run"))
        self.assertIn("来源", out)
        self.db.execute("INSERT INTO chat_locks(chat_id, outbox_id, since, reason) VALUES(?, 1, ?, 'duplicate')",
                        (self.aming, self.clock.now()))
        rc, out = self.cli("status")
        self.assertTrue(out.startswith("‼"))
        rc, out = self.cli("log", "--chat", self.aming)
        self.assertIn("gate", out)
        self.assertNotIn("在吗", out)  # 日志不记正文

    def test_stop_start_and_unlock(self):
        self.assertEqual(self.cli("stop")[0], 0)
        self.assertTrue(os.path.exists(self.cfg.stop_path))
        self.assertIn("已停机", self.cli("status")[1])
        self.assertEqual(self.cli("start")[0], 0)
        self.assertFalse(os.path.exists(self.cfg.stop_path))
        rc, out = self.cli("unlock", self.aming, "--sent")
        self.assertEqual(rc, 1)
        self.assertIn("没有被锁", out)

    def test_allow_refuses_bot_chat_group_and_typo(self):
        self.cfg = self.write_config()
        self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        for who in (BOT_CHAT, "oc_fake_team", "oc_fake_typo"):
            with self.subTest(who=who):
                self.assertEqual(self.cli("allow", who)[0], 1)
        self.assertEqual(config.load(self.ini_path).reply.allow, ())
        self.assertEqual(self.cli("allow", self.aming)[0], 0)

    def test_chats_header_and_all(self):
        for i in range(55):
            self.world.add_p2p("ou_fake_p%02d" % i, "同事%02d" % i)
        _, short = self.cli("chats")
        _, full = self.cli("chats", "--all")
        self.assertTrue(short.startswith("chat_id"))
        self.assertEqual((len(short.splitlines()), len(full.splitlines())), (51, 58))  # 表头 + 50 / 表头 + 全部 57 个

    def test_chats_groups_lists_groups_with_watch_mark(self):
        self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        self.world.add_group("oc_fake_news", "通知群", ["ou_fake_aming"])
        self.cfg = self.write_config(reply__watch_groups="oc_fake_team")
        rc, out = self.cli("chats", "--groups")
        lines = out.splitlines()
        self.assertEqual(rc, 0)
        self.assertTrue(lines[0].startswith("chat_id") and "旁听" in lines[0])
        self.assertIn("✓", next(l for l in lines if l.startswith("oc_fake_team")))
        self.assertNotIn("✓", next(l for l in lines if l.startswith("oc_fake_news")))
        self.assertNotIn(self.aming, out)  # 私聊不在群列表里
        self.assertFalse(self.cli("chats")[1].startswith("chat_id" + " " * 27 + "旁听"))  # 不带 --groups 还是原来的私聊表
        self.world.set_fault("chat_list_error")
        rc, out = self.cli("chats", "--groups")
        self.assertEqual(rc, 1)
        self.assertIn("读不到群列表", out)

    def test_drafts_show_incoming_text_and_approval(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        _, out = self.cli("drafts", "--all")
        self.assertIn("对方：周五的会改到几点？", out)
        self.assertIn("live 模式下会发出", out)
        self.cli("mode", "notify")
        self.cli("approve", "1")
        self.assertIn("已批准，下一轮发", self.cli("drafts")[1])

    def test_sent_draft_no_longer_says_it_would_be_sent_in_live(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.cli("mode", "notify")
        self.cli("approve", "1")
        self.tick()
        _, out = self.cli("drafts", "--all")
        self.assertIn("[已发]", out)
        self.assertNotIn("live 模式下会发出", out)

    def test_attachment_tells_owner(self):
        mid = self.world.post(self.aming, "ou_fake_aming", "img_v2_fake", msg_type="image")
        self.tick()
        self.assertEqual([n["key"] for n in self.notices("attachment")], ["attachment:" + mid])

    def test_unlock_waits_for_running_tick(self):
        self.db.execute("INSERT INTO chat_locks(chat_id, outbox_id, since, reason) VALUES(?, 1, ?, 'unknown')",
                        (self.aming, self.clock.now()))
        with store.tick_lock(self.cfg.state_dir):
            rc, out = self.cli("unlock", self.aming, "--not-sent")
        self.assertEqual(rc, 1)
        self.assertIn("tick 正在跑", out)

    def test_service_install_only_prints_by_default(self):
        rc, out = self.cli("service", "install", "--cron")
        self.assertEqual(rc, 0)
        self.assertIn("--apply", out)
        self.assertIn("PATH=", out)
