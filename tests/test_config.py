"""config：解析、默认值、全部拒绝启动的组合、只改一行的 update_key。"""

import os
import unittest

from base import ROOT, StandinTestCase
from standin import config


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class ExampleFileTest(unittest.TestCase):
    def test_example_ini_parses_and_lists_every_key(self):
        path = os.path.join(ROOT, "examples", "standin.ini")
        cfg = config.load(path)
        self.assertEqual(cfg.standin.mode, "dry-run")
        self.assertEqual(cfg.reply.disclose, "always")
        self.assertIsNone(cfg.reply.send_hours)
        self.assertIsNone(cfg.owner_aware.quiet_hours)
        text = _read(path)
        for section, keys in config.SCHEMA.items():
            self.assertIn("[%s]" % section, text)
            for key in keys:
                self.assertRegex(text, r"(?m)^%s =" % key, "examples/standin.ini 少了 %s" % key)

    def test_example_uses_only_full_line_comments(self):
        path = os.path.join(ROOT, "examples", "standin.ini")
        for line in _read(path).splitlines():
            if "=" in line and not line.lstrip().startswith((";", "#")):
                self.assertNotIn(" ;", line)
                self.assertNotIn(" #", line)


class ParseTest(StandinTestCase):
    def test_defaults(self):
        cfg = config.parse_text("[owner]\nname = 小周\n", "t.ini")
        self.assertEqual(cfg.reply.disclose, "always")
        self.assertEqual(cfg.reply.disclose_text, config.DISCLOSE_DEFAULT["zh"])
        self.assertEqual(cfg.agent.timeout_s, 300)
        self.assertEqual(cfg.owner_aware.wait_for_owner_s, 120)
        self.assertTrue(cfg.reply.commit_guard)
        self.assertTrue(cfg.reply.notify_each_send)
        self.assertEqual(cfg.standin.lark_cmd, ("lark-cli",))
        self.assertEqual(cfg.state_dir, os.path.join(self.home, ".standin"))
        self.assertTrue(cfg.db_path.endswith("standin.db"))

    def test_english_default_disclosure(self):
        cfg = config.parse_text("[standin]\nlanguage = en\n", "t.ini")
        self.assertIn("{name}", cfg.reply.disclose_text)
        self.assertTrue(cfg.reply.disclose_text.startswith("This is"))

    def test_unknown_section_reports_line(self):
        with self.assertRaises(config.ConfigError) as cm:
            config.parse_text("[owner]\nname = a\n\n[repley]\nallow = x\n", "t.ini")
        self.assertEqual(cm.exception.line, 4)
        self.assertIn("repley", str(cm.exception))

    def test_unknown_key_reports_line(self):
        with self.assertRaises(config.ConfigError) as cm:
            config.parse_text("[owner]\nname = a\n[reply]\nmax_char = 10\n", "t.ini")
        self.assertEqual(cm.exception.line, 4)
        self.assertIn("max_char", str(cm.exception))

    def test_default_section_is_not_special(self):
        with self.assertRaises(config.ConfigError):
            config.parse_text("[DEFAULT]\nmode = live\n", "t.ini")

    def test_inline_comment_is_part_of_value(self):
        with self.assertRaises(config.ConfigError) as cm:
            config.parse_text("[reply]\nmax_chars = 800 ; 上限\n", "t.ini")
        self.assertEqual(cm.exception.line, 2)

    def test_bad_values(self):
        cases = ["[reply]\nmax_chars = 5\n", "[reply]\ndisclose = sometimes\n", "[reply]\nsend_hours = 8-22\n",
                 "[reply]\ncommit_guard = yes\n", "[standin]\ntimezone = Mars/Base\n",
                 "[reply]\ndeny_patterns = (unclosed\n", "[agent]\ncommand = 'oops\n",
                 "[standin]\nlark_profile = a b\n", "[reply]\ndisclose_text = 我是{owner}\n",
                 "[agent]\nenv_passthrough = OK, 1BAD\n", "[standin]\nlark_cmd =\n"]
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaises(config.ConfigError):
                    config.parse_text(text, "t.ini")

    def test_hours(self):
        self.assertEqual(config.parse_hours("08:00-22:00"), (480, 1320))
        self.assertEqual(config.parse_hours("23:30 - 07:30"), (1410, 450))
        self.assertIsNone(config.parse_hours(""))
        for bad in ("24:00-01:00", "08:00-08:00", "8点-9点"):
            with self.assertRaises(ValueError):
                config.parse_hours(bad)

    def test_lists_and_multiline(self):
        cfg = config.parse_text("[reply]\nallow = oc_a, oc_b\n  oc_c\ndeny_patterns = foo\n  ba+r\n", "t.ini")
        self.assertEqual(cfg.reply.allow, ("oc_a", "oc_b", "oc_c"))
        self.assertEqual(cfg.reply.deny_patterns, ("foo", "ba+r"))
        self.assertTrue(cfg.reply.deny_res[1].search("baaar"))

    def test_mode_live_in_file_is_warned(self):
        cfg = config.parse_text("[standin]\nmode = live\n", "t.ini")
        self.assertEqual(cfg.standin.mode, "live")
        self.assertTrue(any("不生效" in w for w in cfg.warnings))

    def test_lark_cmd_multiword(self):
        cfg = config.parse_text("[standin]\nlark_cmd = npx --no-install @larksuite/cli\n", "t.ini")
        self.assertEqual(cfg.standin.lark_cmd, ("npx", "--no-install", "@larksuite/cli"))

    def test_windows_args_preserve_backslashes(self):
        got = config.split_args(r'"D:\Program Files\Python312\python.exe" D:\tools\lark-cli.cmd --dir "D:\my dir\\" --q "a\"b" --d "x""y" --flag ""', win=True)
        self.assertEqual(got, (r"D:\Program Files\Python312\python.exe", r"D:\tools\lark-cli.cmd", "--dir",
                               "D:\\my dir\\", "--q", 'a"b', "--d", 'x"y', "--flag", ""))
        with self.assertRaises(ValueError):
            config.split_args(r'"D:\unclosed\path', win=True)


class RefuseToStartTest(StandinTestCase):
    """这些组合一律拒绝启动。"""

    def test_disclose_off_needs_ack(self):
        with self.assertRaises(config.ConfigError) as cm:
            config.parse_text("[reply]\ndisclose = off\n", "t.ini")
        self.assertEqual(cm.exception.line, 2)
        with self.assertRaises(config.ConfigError):
            config.parse_text("[reply]\ndisclose = off\ndisclose_off_ack = yes\n", "t.ini")
        cfg = config.parse_text("[reply]\ndisclose = off\ndisclose_off_ack = I_UNDERSTAND\n", "t.ini")
        self.assertEqual(cfg.reply.disclose, "off")

    def test_knowledge_dir_too_wide(self):
        notes = os.path.join(self.home, "notes")
        os.makedirs(notes)
        link = os.path.join(self.tmp, "home-link")
        made_link = False
        try:
            os.symlink(self.home, link)
            made_link = True
        except OSError:
            pass
        root = os.path.splitdrive(self.home)[0] + os.sep if os.name == "nt" else "/"
        bads = [root, "~", self.home, self.home + os.sep, os.path.dirname(self.home), "~/.standin", "~/notes/.."]
        if made_link:
            bads.append(link)
        for bad in bads:
            with self.subTest(dir=bad):
                with self.assertRaises(config.ConfigError):
                    config.parse_text("[agent]\nknowledge_dir = %s\n" % bad, "t.ini")
        cfg = config.parse_text("[agent]\nknowledge_dir = ~/notes\n", "t.ini")
        self.assertEqual(cfg.agent.knowledge_dir, notes)

    def test_knowledge_dir_containing_state_dir(self):
        kd = os.path.join(self.tmp, "kb")
        with self.assertRaises(config.ConfigError):
            config.parse_text("[standin]\nstate_dir = %s/state\n[agent]\nknowledge_dir = %s\n" % (kd, kd), "t.ini")

    def test_dangerous_agent_flags(self):
        flags = ["--permission-mode bypassPermissions", "--permission-mode=bypassPermissions",
                 "-s danger-full-access", "--sandbox=danger-full-access", "--dangerously-skip-permissions",
                 "--dangerously-bypass-approvals-and-sandbox", "--allow-dangerously-skip-permissions",
                 "--approve-for-me", "--yolo", "--YOLO"]
        for f in flags:
            with self.subTest(flag=f):
                with self.assertRaises(config.ConfigError) as cm:
                    config.parse_text("[agent]\nextra_args = --model x %s\n" % f, "t.ini")
                self.assertEqual(cm.exception.line, 2)
                with self.assertRaises(config.ConfigError):
                    config.parse_text("[agent]\nruntime = command\ncommand = my-agent %s\n" % f, "t.ini")

    def test_extra_args_cannot_override_permissions(self):
        # extra_args 排在默认参数后面，同名参数后者生效，所以改工具、权限、沙箱、MCP、可写目录的都要拒
        for f in ("--tools default", "--allowedTools Bash", "--allowed-tools=Bash", "--permission-mode acceptEdits",
                  "--mcp-config x.json", "--add-dir /tmp", "-s workspace-write", "--sandbox=workspace-write",
                  "-c sandbox_mode=workspace-write", "--full-auto", "--settings s.json", "-p wide"):
            with self.subTest(flag=f), self.assertRaises(config.ConfigError):
                config.parse_text("[agent]\nextra_args = %s\n" % f, "t.ini")

    def test_safe_flags_pass(self):
        cfg = config.parse_text("[agent]\nextra_args = --model sonnet --max-budget-usd 1\n", "t.ini")
        self.assertEqual(cfg.agent.extra_args, ("--model", "sonnet", "--max-budget-usd", "1"))
        self.assertEqual(config.dangerous_flags(["--permission-mode", "dontAsk", "-s", "read-only"]), [])

    def test_extra_args_must_start_with_a_flag(self):
        # claude、codex 的默认参数后面紧跟 extra_args：开头的裸词会被当成前一个参数的值（claude 的 --tools 收多个值）
        for rt in ("claude", "codex"):
            with self.subTest(runtime=rt), self.assertRaises(config.ConfigError):
                config.parse_text("[agent]\nruntime = %s\nextra_args = Bash --max-turns 3\n" % rt, "t.ini")
        cfg = config.parse_text("[agent]\nruntime = command\ncommand = my-agent\nextra_args = --fast run\n", "t.ini")
        self.assertEqual(cfg.agent.extra_args, ("--fast", "run"))
        cfg = config.parse_text("[agent]\nruntime = command\ncommand = my-agent\nextra_args = sub --x\n", "t.ini")
        self.assertEqual(cfg.agent.extra_args, ("sub", "--x"))

    def test_command_runtime_needs_command(self):
        with self.assertRaises(config.ConfigError):
            config.parse_text("[agent]\nruntime = command\n", "t.ini")


class FileHelpersTest(StandinTestCase):
    def test_load_missing_file(self):
        with self.assertRaises(config.ConfigError) as cm:
            config.load(os.path.join(self.tmp, "nope.ini"))
        self.assertIn("init", str(cm.exception))

    def test_default_path_from_env(self):
        self.assertEqual(config.default_path(), self.ini_path)
        self.assertEqual(config.default_path({}), os.path.join(self.home, ".standin", "standin.ini"))

    def test_require_ready(self):
        cfg = self.write_config()
        config.require_ready(cfg)
        cfg = self.write_config(owner__open_id=None)
        with self.assertRaises(config.ConfigError):
            config.require_ready(cfg)

    def test_update_key_keeps_comments(self):
        path = os.path.join(self.tmp, "u.ini")
        with open(path, "w", encoding="utf-8") as f:
            f.write("; 头注释\n[reply]\n; 白名单\nallow = oc_a\n  oc_b\nothers = notify\n\n[agent]\nruntime = claude\n")
        config.update_key(path, "reply", "allow", "oc_a, oc_c")
        config.update_key(path, "agent", "model", "m1")
        config.update_key(path, "owner", "name", "小周")
        text = _read(path)
        self.assertIn("; 头注释", text)
        self.assertIn("; 白名单", text)
        self.assertNotIn("oc_b", text)
        cfg = config.load(path)
        self.assertEqual(cfg.reply.allow, ("oc_a", "oc_c"))
        self.assertEqual(cfg.reply.others, "notify")
        self.assertEqual(cfg.agent.model, "m1")
        self.assertEqual(cfg.owner.name, "小周")
        if os.name == "nt":
            from standin import store
            self.assertTrue(store.win_acl_private(path))
        else:
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            config.update_key(path, "reply", "allow", "a\nb")


if __name__ == "__main__":
    unittest.main()
