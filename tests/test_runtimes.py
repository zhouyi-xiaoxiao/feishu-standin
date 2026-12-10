"""运行时命令行：只用帮助里列出的参数、不放开权限、提示词不进 argv、环境变量按白名单、不可用只认明确信号。"""

import os
import shlex
import unittest

from base import StandinTestCase
from standin import config, runtimes

CLAUDE_FLAGS = {"-p", "--output-format", "--no-session-persistence", "--permission-mode", "--strict-mcp-config",
                "--mcp-config", "--tools", "--model", "--setting-sources"}
CODEX_FLAGS = {"-", "-s", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "-c", "-C", "-o", "-m"}

ENV = {"PATH": "/usr/bin:/bin", "HOME": "/h/fake", "USER": "fake", "LANG": "C.UTF-8",
       "ANTHROPIC_API_KEY": "fake-a", "OPENAI_API_KEY": "fake-o", "CODEX_HOME": "/h/fake/.codex",
       "LARK_SECRET": "fake-lark", "AWS_SECRET_ACCESS_KEY": "fake-aws", "MY_VAR": "1"}


class BuildTest(StandinTestCase):
    def cfg(self, **over):
        return self.write_config(**over)

    def test_claude_no_tools_without_knowledge_dir(self):
        spec = runtimes.build(self.cfg(agent__runtime="claude"), "/tmp/w", "/tmp/o/last.txt", environ=ENV)
        a = spec.argv
        self.assertEqual(a[0], "claude")
        self.assertEqual(a[a.index("--tools") + 1], "")
        self.assertEqual(a[a.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(a[a.index("--mcp-config") + 1], '{"mcpServers":{}}')
        self.assertIn("--strict-mcp-config", a)
        self.assertIn("--no-session-persistence", a)
        self.assertEqual(spec.cwd, "/tmp/w")
        self.assertNotIn("--model", a)

    def test_claude_read_only_tools_with_knowledge_dir_and_model(self):
        kb = os.path.join(self.tmp, "kb")
        os.makedirs(kb)
        spec = runtimes.build(self.cfg(agent__runtime="claude", agent__knowledge_dir=kb, agent__model="m-fake"),
                              kb, "/tmp/o/last.txt", environ=ENV)
        a = spec.argv
        self.assertEqual(a[a.index("--tools") + 1], "Read,Grep,Glob")
        self.assertEqual(a[a.index("--model") + 1], "m-fake")
        self.assertEqual(spec.cwd, kb)

    def test_codex_read_only_sandbox(self):
        spec = runtimes.build(self.cfg(agent__runtime="codex", agent__model="m-fake"), "/tmp/w", "/tmp/o/last.txt",
                              environ=ENV)
        a = spec.argv
        self.assertEqual(a[:3], ["codex", "exec", "-"])
        self.assertEqual(a[a.index("-s") + 1], "read-only")
        self.assertEqual(a[a.index("-c") + 1], "mcp_servers={}")
        self.assertEqual(a[a.index("-C") + 1], "/tmp/w")
        self.assertEqual(a[a.index("-o") + 1], "/tmp/o/last.txt")
        self.assertEqual(a[a.index("-m") + 1], "m-fake")
        self.assertNotIn("--add-dir", a)
        self.assertNotIn("--trust", a)

    def test_only_verified_flags_and_none_dangerous(self):
        for rt, allowed in (("claude", CLAUDE_FLAGS), ("codex", CODEX_FLAGS)):
            spec = runtimes.build(self.cfg(agent__runtime=rt, agent__model="m"), "/tmp/w", "/tmp/o", environ=ENV)
            flags = {t for t in spec.argv[1:] if t.startswith("-")}
            self.assertLessEqual(flags, allowed, rt)
            self.assertEqual(config.dangerous_flags(spec.argv), [], rt)

    def test_claude_skips_user_settings_by_default(self):
        spec = runtimes.build(self.cfg(agent__runtime="claude"), "/tmp/w", "/tmp/o", environ=ENV)
        i = spec.argv.index("--setting-sources")
        self.assertEqual(spec.argv[i + 1], "")  # 不读用户级设置和全局说明文件
        self.assertIn("--setting-sources ''", runtimes.describe(self.cfg(agent__runtime="claude")))
        spec = runtimes.build(self.cfg(agent__runtime="claude", agent__user_settings="on"), "/tmp/w", "/tmp/o", environ=ENV)
        self.assertNotIn("--setting-sources", spec.argv)
        spec = runtimes.build(self.cfg(agent__runtime="codex"), "/tmp/w", "/tmp/o", environ=ENV)
        self.assertNotIn("--setting-sources", spec.argv)
        self.assertIn("--ignore-user-config", spec.argv)
        spec_on = runtimes.build(self.cfg(agent__runtime="codex", agent__user_settings="on"), "/tmp/w", "/tmp/o", environ=ENV)
        self.assertNotIn("--ignore-user-config", spec_on.argv)
        self.assertEqual(spec_on.argv[spec_on.argv.index("-s") + 1], "read-only")

    def test_codex_custom_config_detection_and_windows_env(self):
        chome = os.path.join(self.tmp, "codex-home")
        os.makedirs(chome)
        self.assertEqual(runtimes.codex_custom_config({"CODEX_HOME": chome}), "")
        cpath = os.path.join(chome, "config.toml")
        with open(cpath, "w", encoding="utf-8") as f:
            f.write('model_provider = "custom"\n[model_providers.custom]\nbase_url = "https://api.example.com/v1"\n')
        self.assertEqual(runtimes.codex_custom_config({"CODEX_HOME": chome}), cpath)
        wenv = dict(ENV, SYSTEMROOT="C:\\Windows", APPDATA="D:\\appdata", OPENAI_BASE_URL="https://api.example.com/v1")
        env = runtimes.build(self.cfg(agent__runtime="codex"), "/tmp/w", "/tmp/o", environ=wenv).env
        self.assertIn("SYSTEMROOT", env)
        self.assertIn("APPDATA", env)
        self.assertEqual(env["OPENAI_BASE_URL"], "https://api.example.com/v1")
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)

    def test_extra_args_cannot_bring_user_settings_back(self):
        for bad in ("--setting-sources user", "--setting-sources=user,project", "--setting-sources ''"):
            with self.assertRaises(config.ConfigError, msg=bad):
                self.cfg(agent__runtime="claude", agent__extra_args=bad)

    def test_extra_args_appended_last(self):
        spec = runtimes.build(self.cfg(agent__runtime="claude", agent__extra_args="--max-budget-usd 1"),
                              "/tmp/w", "/tmp/o", environ=ENV)
        self.assertEqual(spec.argv[-2:], ["--max-budget-usd", "1"])

    def test_prompt_never_in_argv(self):
        # 提示词走 stdin：claude 不带位置参数，codex 用「-」
        spec = runtimes.build(self.cfg(agent__runtime="codex"), "/tmp/w", "/tmp/o", environ=ENV)
        self.assertEqual(spec.argv.count("-"), 1)
        spec = runtimes.build(self.cfg(agent__runtime="claude"), "/tmp/w", "/tmp/o", environ=ENV)
        self.assertEqual([t for t in spec.argv[1:] if not t.startswith("-")],
                         ["json", "dontAsk", '{"mcpServers":{}}', "", ""])  # 最后一个是 --setting-sources 的空值

    def test_command_runtime_and_dry_run_flag(self):
        cfg = self.cfg(agent__command="/opt/fake/agent --fast", agent__extra_args="--x")
        spec = runtimes.build(cfg, "/tmp/w", "/tmp/o", environ=ENV)
        self.assertEqual(spec.argv, ["/opt/fake/agent", "--fast", "--x"])
        self.assertEqual(spec.env["STANDIN_DRY_RUN"], "1")
        spec = runtimes.build(cfg, "/tmp/w", "/tmp/o", dry_run=False, environ=ENV)
        self.assertEqual(spec.env["STANDIN_DRY_RUN"], "0")

    def test_env_whitelist(self):
        cfg = self.cfg(agent__runtime="claude", agent__env_passthrough="MY_VAR NOT_SET")
        env = runtimes.build(cfg, "/tmp/w", "/tmp/o", environ=ENV).env
        self.assertEqual(set(env), {"PATH", "HOME", "USER", "LANG", "ANTHROPIC_API_KEY", "MY_VAR"})
        env = runtimes.build(self.cfg(agent__runtime="codex"), "/tmp/w", "/tmp/o", environ=ENV).env
        self.assertEqual(set(env), {"PATH", "HOME", "USER", "LANG", "OPENAI_API_KEY", "CODEX_HOME"})
        env = runtimes.build(self.cfg(agent__env_passthrough=None), "/tmp/w", "/tmp/o", environ=ENV).env
        self.assertEqual(set(env), {"PATH", "HOME", "USER", "LANG", "STANDIN_DRY_RUN"})

    def test_describe_is_the_real_command_line(self):
        cfg = self.cfg(agent__runtime="claude")
        line = runtimes.describe(cfg)
        self.assertTrue(line.startswith("claude -p --output-format json"))
        self.assertEqual(shlex.split(line), runtimes.build(cfg, "<workdir>", "<tmp>/last.txt").argv)
        self.assertIn("'<workdir>'", runtimes.describe(self.cfg(agent__runtime="codex")))


class UnavailableTest(unittest.TestCase):
    def test_explicit_signals(self):
        cases = {
            ("", "Not logged in · Please run /login"): "not_logged_in",
            ("", "错误：未登录"): "not_logged_in",
            ("Invalid API key · Fix external API key", ""): "not_logged_in",
            ("", "API Error: 401 {\"type\":\"authentication_error\"}"): "http_401",
            ("", "HTTP 403 Forbidden"): "http_403",
            ("", "status: 429"): "http_429",
            ("", "429 Too Many Requests"): "http_429",
            ("", "You've hit your usage limit"): "quota",
            ("Credit balance is too low", ""): "quota",
            ("", "rate_limit_error"): "quota",
            ("", "exceeded your current quota"): "quota",
        }
        for (out, err), want in cases.items():
            self.assertEqual(runtimes.unavailable_reason(out, err), want, (out, err))

    def test_other_failures_are_not_unavailable(self):
        for out, err in (("", ""), ("", "Request timed out"), ("", "HTTP 500 internal error"),
                         ("", "error 404 not found"), ("processed 4290 rows", ""), ("", "Killed: 9"),
                         ("", "Traceback (most recent call last):\n  ValueError: 401x")):
            self.assertIsNone(runtimes.unavailable_reason(out, err), (out, err))


if __name__ == "__main__":
    unittest.main()
