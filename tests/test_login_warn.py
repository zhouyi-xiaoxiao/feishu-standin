"""登录到期提醒。"""

import unittest
from unittest import mock

from base import StandinTestCase
from standin import loop, store


class LoginWarnTest(StandinTestCase):
    def cfg(self, **over):
        return self.write_config(reply__allow=self.aming, **over)

    def check(self, cfg):
        db = self.open_db(cfg)
        try:
            loop._login_warn(db, cfg, self.lark(cfg), self.clock)
            return db.execute("SELECT * FROM alerts WHERE key = 'token_expiring'").fetchone()
        finally:
            db.close()

    def test_warns_once_and_reuses_success_for_24_hours(self):
        cfg = self.cfg(owner__login_warn_days=3)
        self.world.set_auth(refresh_expires_at=self.clock.now() + 2 * 86400)
        row = self.check(cfg)
        self.assertEqual(row["bad"], 1)
        self.world.reset_calls()
        self.advance(3600)
        self.check(cfg)
        self.assertEqual([c for c in self.world.calls() if c.get("sub") == "auth status"], [])

    def test_boundary_and_recovery(self):
        cfg = self.cfg(owner__login_warn_days=3)
        self.world.set_auth(refresh_expires_at=self.clock.now() + 3 * 86400)
        self.assertEqual(self.check(cfg)["bad"], 0)
        self.advance(86400)
        self.world.set_auth(refresh_expires_at=self.clock.now() + 3 * 86400 - 1)
        row = self.check(cfg)
        self.assertEqual(row["bad"], 1)
        self.advance(86400)
        self.world.set_auth(refresh_expires_at=self.clock.now() + 10 * 86400)
        row = self.check(cfg)
        self.assertEqual(row["bad"], 0)

    def test_failure_retries_after_one_hour(self):
        cfg = self.cfg(owner__login_warn_days=3)
        lk = self.lark(cfg)
        failed = mock.Mock(ok=False)
        with mock.patch.object(lk, "auth_status", return_value=failed) as call:
            db = self.open_db(cfg)
            loop._login_warn(db, cfg, lk, self.clock)
            db.close()
        self.world.reset_calls()
        self.advance(1800)
        self.check(cfg)
        self.assertEqual([c for c in self.world.calls() if c.get("sub") == "auth status"], [])
        self.advance(1801)
        with mock.patch.object(lk, "auth_status", return_value=failed) as call:
            db = self.open_db(cfg)
            loop._login_warn(db, cfg, lk, self.clock)
            db.close()
        self.assertEqual(call.call_count, 1)

    def test_unknown_expiry_and_disabled_do_not_call_alert(self):
        cfg = self.cfg(owner__login_warn_days=3)
        self.world.set_auth(refresh_token=False)
        self.assertIsNone(self.check(cfg))
        self.world.reset_calls()
        cfg = self.cfg(owner__login_warn_days=0)
        self.check(cfg)
        self.assertEqual([c for c in self.world.calls() if c.get("sub") == "auth status"], [])

    def test_expired_and_renewed_wording(self):
        cfg = self.cfg(owner__login_warn_days=3)
        self.world.set_auth(refresh_expires_at=self.clock.now() - 60)
        row = self.check(cfg)
        self.assertEqual(row["bad"], 1)
        self.assertIn("已在", row["text"])
        self.assertNotIn("还有", row["text"])
        self.advance(86400)
        self.world.set_auth(refresh_expires_at=self.clock.now() + 10 * 86400)
        row = self.check(cfg)
        self.assertEqual(row["bad"], 0)
        self.assertIn("已续上", row["text"])
        self.assertNotIn("重新登录", row["text"])

    def test_remaining_days_wording(self):
        cfg = self.cfg(owner__login_warn_days=3)
        self.advance(0.5)  # 现在带小数秒：还剩 2 天零半秒，向上取整是 3 天
        self.world.set_auth(refresh_expires_at=int(self.clock.now()) + 2 * 86400 + 1)
        row = self.check(cfg)
        self.assertIn("还有 3 天到期", row["text"])
        self.assertNotIn("  ", row["text"])

        cfg = self.cfg(owner__login_warn_days=3, standin__state_dir=self.state_dir + "-second")
        self.world.set_auth(refresh_expires_at=self.clock.now() + 12 * 3600)
        row = self.check(cfg)
        self.assertIn("还有不到 1 天到期", row["text"])
        self.assertNotIn("  ", row["text"])

    def test_config_default_and_range(self):
        self.assertEqual(self.cfg().owner.login_warn_days, 3)
        self.assertEqual(self.cfg(owner__login_warn_days=0).owner.login_warn_days, 0)
        self.assertEqual(self.cfg(owner__login_warn_days=30).owner.login_warn_days, 30)
        for bad in (31, -1):
            with self.assertRaises(Exception):
                self.cfg(owner__login_warn_days=bad)


if __name__ == "__main__":
    unittest.main()
