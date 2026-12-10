"""定时服务：只测生成的内容和要执行的命令，不真的加载任何服务（_run 被换成记录器）。"""

import io
import os
import plistlib
import shlex
import sys
import unittest
from unittest import mock

from base import StandinTestCase
from standin import service


class FakeSystem:
    """记录 service._run 的调用；crontab 内容放在内存里。"""

    def __init__(self, crontab=None, fail=()):
        self.calls, self.crontab, self.fail = [], crontab, set(fail)

    def __call__(self, argv, stdin=None):
        self.calls.append((list(argv), stdin))
        if argv[0] in self.fail or " ".join(argv[:2]) in self.fail:
            return 1, "boom"
        if argv[:2] == ["crontab", "-l"]:
            return (0, self.crontab) if self.crontab is not None else (1, "no crontab for user")
        if argv[:2] == ["crontab", "-"]:
            self.crontab = stdin
        return 0, ""


class ServiceTest(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = self.write_config()
        self.env = {"PATH": "/opt/tools/bin:/usr/bin:/bin", "HOME": self.home, "USER": "xiaozhou"}
        self.sys = FakeSystem()
        self._p = mock.patch.object(service, "_run", self.sys)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        super().tearDown()

    def render(self, kind, cfg=None):
        return service.render(cfg or self.cfg, kind, "/opt/feishu-standin/standin", "/usr/bin/python3", self.env)

    def test_launchd_plist(self):
        [(path, content)] = self.render("launchd")
        self.assertEqual(path, os.path.join(self.home, "Library", "LaunchAgents", "io.github.standin.plist"))
        p = plistlib.loads(content.encode())
        self.assertEqual(p["ProgramArguments"], ["/usr/bin/python3", "/opt/feishu-standin/standin",
                                                 "--config", self.cfg.path, "tick"])
        self.assertEqual(p["StartInterval"], 60)
        self.assertEqual(p["EnvironmentVariables"], self.env)
        self.assertTrue(p["StandardErrorPath"].startswith(self.cfg.logs_dir))

    def test_systemd_units(self):
        cfg = self.write_config(standin__tick_interval_s="120")
        self.env["PATH"] = "/opt/my tools/bin:/usr/bin"
        files = dict(self.render("systemd", cfg))
        d = os.path.join(self.home, ".config", "systemd", "user")
        svc, timer = files[os.path.join(d, "standin.service")], files[os.path.join(d, "standin.timer")]
        self.assertIn('Environment="PATH=/opt/my tools/bin:/usr/bin"', svc)
        self.assertIn("Environment=%s" % service._sd_quote("HOME=" + self.home), svc)
        self.assertIn("Environment=USER=xiaozhou", svc)
        self.assertIn("Type=oneshot", svc)
        self.assertIn("ExecStart=/usr/bin/python3 /opt/feishu-standin/standin --config", svc)
        self.assertTrue(svc.rstrip().endswith(" tick"))
        self.assertIn("OnUnitActiveSec=120", timer)
        self.assertIn("WantedBy=timers.target", timer)

    def test_systemd_percent_escaped(self):
        self.env["PATH"] = "/opt/100%/bin"
        svc = self.render("systemd")[0][1]
        self.assertIn("PATH=/opt/100%%/bin", svc)

    def test_cron_line(self):
        [(target, line)] = self.render("cron")
        self.assertEqual(target, "crontab")
        self.assertTrue(line.startswith("* * * * * "))
        for part in ("PATH=/opt/tools/bin:/usr/bin:/bin", "HOME=" + shlex.quote(self.home), "USER=xiaozhou",
                     "/usr/bin/python3 /opt/feishu-standin/standin --config", " tick >> "):
            self.assertIn(part, line)
        self.assertTrue(line.endswith("# feishu-standin " + self.cfg.path))
        cfg = self.write_config(standin__tick_interval_s="300")
        self.assertTrue(self.render("cron", cfg)[0][1].startswith("*/5 * * * * "))

    def test_cron_percent_escaped(self):
        self.env["PATH"] = "/opt/100%/bin"
        line = self.render("cron")[0][1]
        self.assertIn("100\\%", line)
        self.assertNotIn("100%/", line)

    def test_unknown_kind(self):
        with self.assertRaises(ValueError):
            self.render("windows-task")

    def test_detect_kind(self):
        with mock.patch.object(service.sys, "platform", "win32"):
            self.assertEqual(service.detect_kind(), "schtasks")
        with mock.patch.object(service.sys, "platform", "darwin"):
            self.assertEqual(service.detect_kind(), "launchd")
        with mock.patch.object(service.sys, "platform", "linux"):
            with mock.patch.object(service.shutil, "which", return_value="/usr/bin/systemctl"):
                self.assertEqual(service.detect_kind(), "systemd")
            with mock.patch.object(service.shutil, "which", return_value=None):
                self.assertEqual(service.detect_kind(), "cron")

    def test_schtasks_windows(self):
        env_with_secret = dict(self.env, OPENAI_API_KEY="fake-secret-do-not-persist")
        [(path, content)] = service.render(self.cfg, "schtasks", "/opt/feishu-standin/standin", "/usr/bin/python3", env_with_secret)
        self.assertTrue(path.endswith("service_tick.py"))
        self.assertIn("CREATE_NO_WINDOW", content)
        self.assertNotIn("fake-secret-do-not-persist", content)
        self.assertEqual(service.install(self.cfg, "schtasks", apply=True, out=io.StringIO(), environ=self.env), 0)
        self.assertTrue(os.path.exists(path))
        self.assertEqual(self.sys.calls[0][0][:8],
                         ["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", "1", "/TN"])
        with mock.patch.object(service, "detect_kind", return_value="schtasks"):
            self.assertTrue(service.installed(self.cfg))
        self.sys.calls.clear()
        self.assertEqual(service.uninstall(self.cfg, "schtasks", apply=True, out=io.StringIO(), environ=self.env), 0)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(self.sys.calls[0][0], ["schtasks", "/Delete", "/F", "/TN", "feishu-standin"])

    def test_preview_writes_nothing(self):
        for kind in service.KINDS:
            out = io.StringIO()
            self.assertEqual(service.install(self.cfg, kind, apply=False, out=out, environ=self.env), 0)
            self.assertIn("--apply", out.getvalue())
        self.assertEqual(self.sys.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.home, "Library")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".config")))

    @unittest.skipIf(not hasattr(os, "getuid"), "launchd uses POSIX getuid")
    def test_apply_launchd(self):
        out = io.StringIO()
        self.assertEqual(service.install(self.cfg, "launchd", apply=True, out=out, environ=self.env), 0)
        path = self.render("launchd")[0][0]
        with open(path, "rb") as f:
            self.assertEqual(plistlib.load(f)["Label"], "io.github.standin")
        argvs = [c[0] for c in self.sys.calls]
        self.assertEqual(argvs[0][:2], ["launchctl", "bootout"])
        self.assertEqual(argvs[1], ["launchctl", "bootstrap", "gui/%d" % os.getuid(), path])

    @unittest.skipIf(not hasattr(os, "getuid"), "launchd uses POSIX getuid")
    def test_apply_launchd_failure_returns_1(self):
        self.sys.fail.add("launchctl bootstrap")
        out = io.StringIO()
        self.assertEqual(service.install(self.cfg, "launchd", apply=True, out=out, environ=self.env), 1)
        self.assertIn("boom", out.getvalue())

    def test_apply_systemd_and_uninstall(self):
        out = io.StringIO()
        self.assertEqual(service.install(self.cfg, "systemd", apply=True, out=out, environ=self.env), 0)
        self.assertIn(["systemctl", "--user", "enable", "--now", "standin.timer"], [c[0] for c in self.sys.calls])
        self.assertIn("enable-linger", out.getvalue())
        paths = [p for p, _ in self.render("systemd")]
        self.assertTrue(all(os.path.exists(p) for p in paths))
        with mock.patch.object(service, "detect_kind", return_value="systemd"):
            self.assertTrue(service.installed(self.cfg))
        # 预览不删
        service.uninstall(self.cfg, "systemd", apply=False, out=io.StringIO(), environ=self.env)
        self.assertTrue(all(os.path.exists(p) for p in paths))
        self.sys.calls.clear()
        self.assertEqual(service.uninstall(self.cfg, "systemd", apply=True, out=io.StringIO(), environ=self.env), 0)
        self.assertFalse(any(os.path.exists(p) for p in paths))
        self.assertEqual(self.sys.calls[0][0], ["systemctl", "--user", "disable", "--now", "standin.timer"])

    def test_apply_cron_merges_and_replaces(self):
        mine = service.render(self.cfg, "cron", service.ENTRY, sys.executable, self.env)[0][1]
        self.sys.crontab = "0 3 * * * /usr/bin/backup\n*/9 * * * * old-standin-line %s\n" % (
            "# feishu-standin " + self.cfg.path)
        self.assertEqual(service.install(self.cfg, "cron", apply=True, out=io.StringIO(), environ=self.env), 0)
        lines = self.sys.crontab.splitlines()
        self.assertEqual(lines, ["0 3 * * * /usr/bin/backup", mine])
        with mock.patch.object(service, "detect_kind", return_value="cron"):
            self.assertTrue(service.installed(self.cfg))
        service.uninstall(self.cfg, "cron", apply=True, out=io.StringIO(), environ=self.env)
        self.assertEqual(self.sys.crontab.splitlines(), ["0 3 * * * /usr/bin/backup"])

    def test_apply_cron_without_existing_crontab(self):
        self.assertEqual(service.install(self.cfg, "cron", apply=True, out=io.StringIO(), environ=self.env), 0)
        mine = service.render(self.cfg, "cron", service.ENTRY, sys.executable, self.env)[0][1]
        self.assertEqual(self.sys.crontab.splitlines(), [mine])
        self.assertIn("%s --config" % shlex.quote(service.ENTRY), mine)
