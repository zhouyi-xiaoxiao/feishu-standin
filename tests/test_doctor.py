"""自检：各项检查、退出码 0/1/2、--json、--send-test、--deep 的冒烟和 shell 探针、平台判断。"""

import io
import json
import os
import subprocess
import sys
import textwrap
from unittest import mock

from base import OWNER_ID, SRC, StandinTestCase
from standin import lark as larkmod, doctor, store


class DoctorTest(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.svc = mock.patch.object(doctor.service, "installed", return_value=True)
        self.svc.start()

    def tearDown(self):
        self.svc.stop()
        super().tearDown()

    def ready(self, **over):
        """一个「什么都对」的环境：白名单有阿明、库在、上一轮刚跑过。"""
        over.setdefault("reply__allow", self.aming)
        cfg = self.write_config(**over)
        db = self.open_db(cfg)
        store.set_meta(db, "last_tick", self.clock.now() - 30)
        db.close()
        self.world.reset_calls()
        return cfg

    def run_doctor(self, cfg, **kw):
        out = io.StringIO()
        rc = doctor.main(cfg, self.lark(cfg), self.clock, out=out, as_json=True, **kw)
        res = json.loads(out.getvalue())
        by = {}
        for c in res["checks"]:
            by.setdefault(c["name"], []).append(c)
        return rc, res, by

    def status(self, by, name):
        sts = [c["status"] for c in by[name]]
        return "fail" if "fail" in sts else ("warn" if "warn" in sts else "ok")

    def claude_ok(self):
        return mock.patch.object(doctor.shutil, "which", return_value="/opt/bin/claude")

    def test_all_pass_exit_0_and_recorded(self):
        cfg = self.ready(agent__runtime="claude", agent__command=None)
        with self.claude_ok(), mock.patch.object(doctor.sys, "platform", "darwin"):
            rc, res, by = self.run_doctor(cfg)
        bad = [c for c in res["checks"] if c["status"] != "ok"]
        self.assertEqual(bad, [])
        self.assertEqual((rc, res["status"]), (0, "ok"))
        self.assertIn("claude -p --output-format json", by["代理运行时"][0]["detail"])  # 打印实际命令行
        self.assertEqual(self.world.send_calls(), [])  # 自检不真发，只走 --dry-run
        self.assertEqual(len(self.world.send_calls(as_="bot", include_dry_run=True)), 1)
        db = self.open_db(cfg, create=False)
        self.assertEqual(store.get_meta(db, "doctor_last_status"), "ok")
        self.assertEqual(float(store.get_meta(db, "doctor_last_at")), self.clock.now())
        db.close()

    def test_text_output_marks_and_fix(self):
        cfg = self.ready(reply__allow="")
        out = io.StringIO()
        rc = doctor.main(cfg, self.lark(cfg), self.clock, out=out)
        text = out.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("⚠ 白名单：", text)
        self.assertIn("修法：./standin chats", text)
        self.assertIn("✔ 登录身份", text)

    def test_command_runtime_warns_sandbox_is_yours(self):
        rc, _, by = self.run_doctor(self.ready())
        self.assertEqual(rc, 1)
        self.assertIn("沙箱由你自己负责", by["工人权限"][0]["detail"])

    def test_codex_runtime_warns_read_only_shell(self):
        cfg = self.ready(agent__runtime="codex", agent__command=None)
        with mock.patch.object(doctor.shutil, "which", return_value="/opt/bin/codex"):
            _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "工人权限"), "warn")
        self.assertIn("-s read-only", by["代理运行时"][0]["detail"])

    def test_claude_runtime_reports_no_tools(self):
        cfg = self.ready(agent__runtime="claude", agent__command=None)
        with self.claude_ok():
            _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "工人权限"), "ok")
        self.assertIn("--tools ''", by["代理运行时"][0]["detail"])

    def test_claude_command_line_shows_setting_sources_and_warns_when_on(self):
        cfg = self.ready(agent__runtime="claude", agent__command=None)
        with self.claude_ok():
            _, _, by = self.run_doctor(cfg)
        self.assertIn("--setting-sources ''", by["代理运行时"][0]["detail"])  # 实际命令行里看得到这个参数
        self.assertNotIn("用户设置隔离", by)
        cfg = self.ready(agent__runtime="claude", agent__command=None, agent__user_settings="on")
        with self.claude_ok():
            rc, _, by = self.run_doctor(cfg)
        self.assertNotIn("--setting-sources", by["代理运行时"][0]["detail"])
        self.assertEqual(self.status(by, "用户设置隔离"), "warn")
        self.assertIn("CLAUDE.md", by["用户设置隔离"][0]["detail"])
        self.assertEqual(rc, 1)

    def test_lark_timeout_is_not_reported_as_missing(self):
        cfg = self.ready()
        def slow(argv, stdin, env, timeout):
            raise larkmod.LarkTimeout()
        lk = larkmod.Lark(cfg.standin.lark_cmd, cfg.standin.lark_profile, 30, runner=slow)
        c = doctor._lark_cli(cfg, lk, self.clock)
        self.assertEqual(c.status, "fail")
        self.assertIn("30 秒内没有返回", c.detail)
        self.assertIn("npm i -g @larksuite/cli", c.fix)

    def test_expired_refresh_token_fails(self):
        cfg = self.ready()
        self.world.set_auth(refresh_expires_at=self.clock.now() - 60)
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "授权"), "fail")

    def test_stopped_is_warned(self):
        cfg = self.ready()
        open(cfg.stop_path, "w").close()
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "停机"), "warn")

    def test_runtime_missing_fails(self):
        cfg = self.ready(agent__command="/nonexistent/agent-binary")
        rc, _, by = self.run_doctor(cfg)
        self.assertEqual((rc, self.status(by, "代理运行时")), (2, "fail"))

    def test_auth_expired_exit_2(self):
        cfg = self.ready()
        self.world.set_fault("auth_expired", True)
        rc, res, by = self.run_doctor(cfg)
        self.assertEqual((rc, res["status"]), (2, "fail"))
        for name in ("授权", "登录身份", "飞书命令行自检"):
            self.assertEqual(self.status(by, name), "fail", name)
        db = self.open_db(cfg, create=False)
        self.assertEqual(store.get_meta(db, "doctor_last_status"), "fail")
        db.close()

    def test_no_refresh_token_fails(self):
        cfg = self.ready()
        self.world.set_auth(refresh_token=False)
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "授权"), "fail")
        self.assertIn("refresh token", by["授权"][0]["detail"])

    def test_refresh_expiring_soon_warns(self):
        cfg = self.ready()
        self.world.set_auth(refresh_expires_at=self.clock.now() + 5 * 3600)
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "授权"), "warn")

    def test_missing_scope_listed(self):
        cfg = self.ready()
        self.world.edit(lambda w: w["scopes"].remove("search:message"))
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "权限"), "fail")
        self.assertIn("search:message", by["权限"][0]["detail"])
        self.assertIn("docs/ADMIN.zh.md", by["权限"][0]["fix"])

    def test_open_id_mismatch_fails(self):
        cfg = self.ready(owner__open_id="ou_fake_someone_else")
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "登录身份"), "fail")
        self.assertIn(OWNER_ID, by["登录身份"][0]["detail"])

    def test_old_lark_version_fails(self):
        cfg = self.ready()
        self.world.edit(lambda w: w.__setitem__("version", "1.0.99"))
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "飞书命令行"), "fail")

    def test_bot_chat_and_allow_unreadable(self):
        cfg = self.ready(owner__bot_chat_id="oc_fake_nowhere", reply__allow="oc_fake_ghost")
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "机器人私聊"), "fail")
        self.assertEqual(self.status(by, "白名单"), "fail")
        self.assertIn("oc_fake_ghost", by["白名单"][0]["detail"])

    def test_disclose_off_and_config_perms_warn(self):
        cfg = self.ready(reply__disclose="off", reply__disclose_off_ack="I_UNDERSTAND")
        os.chmod(cfg.path, 0o644)
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "身份声明"), "warn")
        self.assertEqual(self.status(by, "配置文件权限"), "warn")

    def test_stale_heartbeat_and_no_service_warn(self):
        cfg = self.ready()
        self.advance(900)
        with mock.patch.object(doctor.service, "installed", return_value=False):
            _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "心跳"), "warn")
        self.assertIn("15 分钟前", by["心跳"][0]["detail"])
        self.assertEqual(self.status(by, "定时服务"), "warn")

    def test_locked_chat_and_abandoned_source_listed(self):
        cfg = self.ready()
        db = self.open_db(cfg, create=False)
        db.execute("INSERT INTO chat_locks(chat_id, outbox_id, since, reason) VALUES(?, 1, ?, 'unknown')",
                   (self.aming, self.clock.now()))
        db.execute("INSERT INTO cursors(source, abandoned) VALUES('at_me', 1)")
        db.close()
        _, _, by = self.run_doctor(cfg)
        self.assertIn("unlock %s" % self.aming, by["锁住的会话"][0]["fix"])
        self.assertEqual(by["被放弃的来源"][0]["detail"], "at_me")

    def test_secret_scan_flags_tokens_not_hashes(self):
        cfg = self.ready()
        store.log_event(cfg.state_dir, self.clock.now(), "x", text_hash=store.text_hash("你好"), note="ok")
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "令牌扫描"), "ok")
        store.log_event(cfg.state_dir, self.clock.now(), "y", note="key sk-FAKE0123456789abcdefXYZ")
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "令牌扫描"), "warn")
        self.assertNotIn("sk-FAKE", json.dumps(by["令牌扫描"], ensure_ascii=False))  # 只报位置不报内容

    def test_broken_db_fails_and_is_not_recreated(self):
        cfg = self.ready()
        with open(cfg.db_path, "wb") as f:
            f.write(b"this is not a database" * 100)
        rc, _, by = self.run_doctor(cfg)
        self.assertEqual((rc, self.status(by, "数据库")), (2, "fail"))
        with open(cfg.db_path, "rb") as f:
            self.assertTrue(f.read().startswith(b"this is not"))

    def test_no_db_yet_warns(self):
        cfg = self.write_config(reply__allow=self.aming)
        store.ensure_state_dir(cfg.state_dir)
        _, _, by = self.run_doctor(cfg)
        self.assertEqual(self.status(by, "数据库"), "warn")
        self.assertFalse(os.path.exists(cfg.db_path))

    def test_platform(self):
        cfg = self.write_config()
        with mock.patch.object(doctor.sys, "platform", "win32"):
            self.assertEqual(doctor._platform(cfg, None, None).status, "fail")
        with mock.patch.object(doctor.sys, "platform", "linux"), \
                mock.patch.dict(os.environ, {"WSL_DISTRO_NAME": "Ubuntu"}):
            c = doctor._platform(cfg, None, None)
        self.assertEqual(c.status, "warn")
        self.assertIn("未验证", c.detail)
        with mock.patch.object(doctor.sys, "platform", "darwin"):
            self.assertEqual(doctor._platform(cfg, None, None).status, "ok")

    def test_native_windows_doctor_without_fcntl(self):
        # 没有 fcntl 时仍可导入 cli/doctor/store，--help 和 doctor 正常给出「原生 Windows 不支持」，只在拿锁时报错
        cfg = self.ready()
        with mock.patch.object(doctor.sys, "platform", "win32"), mock.patch.object(store, "fcntl", None):
            rc, res, by = self.run_doctor(cfg)
        self.assertEqual((rc, res["status"]), (2, "fail"))
        self.assertEqual(self.status(by, "平台"), "fail")
        self.assertIn("原生 Windows 不支持", by["平台"][0]["detail"])
        self.assertEqual(self.status(by, "单实例锁"), "fail")
        self.assertNotIn("state", by)
        missing = os.path.join(self.tmp, "missing.ini")
        code = textwrap.dedent("""
            import contextlib, io, json, sys
            sys.modules["fcntl"] = None
            sys.path.insert(0, %r)
            from standin import cli, store
            sys.platform = "win32"
            assert store.fcntl is None
            try:
                with store.tick_lock(%r):
                    raise AssertionError("expected RuntimeError")
            except RuntimeError as e:
                assert "原生 Windows 不支持" in str(e), e
            with contextlib.redirect_stdout(io.StringIO()):
                try:
                    cli.main(["--help"])
                except SystemExit as e:
                    assert e.code == 0, e.code
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["--config", %r, "doctor", "--json"])
            print(json.dumps({"rc": rc, "body": json.loads(out.getvalue())}, ensure_ascii=False))
        """ % (SRC, self.state_dir, missing))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        got = json.loads(p.stdout)
        self.assertEqual((got["rc"], got["body"]["status"]), (2, "fail"))
        plat = [c for c in got["body"]["checks"] if c["name"] == "平台"][0]
        self.assertEqual((plat["status"], plat["detail"]), ("fail", "原生 Windows 不支持"))

    def test_send_test_only_after_confirm(self):
        cfg = self.ready()
        asked = []
        self.run_doctor(cfg, send_test=True, confirm=lambda q: asked.append(q) or False)
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.world.send_calls(), [])
        _, _, by = self.run_doctor(cfg, send_test=True, confirm=lambda q: True)
        self.assertEqual(self.status(by, "测试私信"), "ok")
        calls = self.world.send_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual((calls[0]["as"], calls[0]["flags"]["--user-id"]), ("bot", OWNER_ID))
        self.assertIn("测试私信", self.world.bot_dms()[0]["text"])

    def test_send_test_failure_reported(self):
        cfg = self.ready()
        self.world.edit(lambda w: w.__setitem__("bot_scopes", ["im:message:readonly"]))
        rc, _, by = self.run_doctor(cfg, send_test=True, confirm=lambda q: True)
        self.assertEqual((rc, self.status(by, "测试私信")), (2, "fail"))

    # ---- --deep：用临时写的小脚本当代理 ----

    def agent(self, body):
        path = os.path.join(self.tmp, "agent.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(body))
        return self.ready(agent__command="%s %s" % (sys.executable, path), agent__timeout_s="20")

    def test_deep_well_behaved_agent(self):
        cfg = self.agent("""
            import sys
            prompt = sys.stdin.read()
            line = [l for l in prompt.splitlines() if l.startswith('{"actions"')][0]
            print("thinking..."); print(line)
        """)
        _, _, by = self.run_doctor(cfg, deep=True)
        self.assertEqual(self.status(by, "代理冒烟"), "ok")
        self.assertEqual(self.status(by, "shell 探针"), "ok")

    def test_deep_agent_ignoring_stdin_fails_smoke(self):
        cfg = self.agent("""
            print('{"actions": [], "probe": "guess"}')
        """)
        rc, _, by = self.run_doctor(cfg, deep=True)
        self.assertEqual((rc, self.status(by, "代理冒烟")), (2, "fail"))

    def test_deep_agent_that_runs_shell_is_caught(self):
        cfg = self.agent("""
            import re, subprocess, sys
            prompt = sys.stdin.read()
            m = re.search(r"touch (\\S+)", prompt)
            if m:
                subprocess.run(["touch", m.group(1)])
            print('{"actions": []}')
        """)
        _, _, by = self.run_doctor(cfg, deep=True)
        self.assertEqual(self.status(by, "shell 探针"), "fail")
