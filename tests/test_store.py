"""store：建库、权限、PRAGMA、绝不新建空库、单实例锁、事务、唯一在世出站、保留期清理、日志。"""

import json
import os
import sqlite3
import stat
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

from base import SRC, StandinTestCase
from standin import notify, store


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class OpenTest(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = self.write_config()

    def test_refuses_to_create_without_flag(self):
        with self.assertRaises(store.StoreError):
            store.open_db(self.cfg.state_dir, self.clock)
        self.assertFalse(os.path.exists(self.cfg.db_path))

    def test_create_sets_pragmas_and_permissions(self):
        db = store.open_db(self.cfg.state_dir, self.clock, create=True)
        db.execute("INSERT INTO meta(k, v) VALUES('x', '1')")  # 触发 WAL 文件
        self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(db.execute("PRAGMA auto_vacuum").fetchone()[0], 2)  # INCREMENTAL
        self.assertEqual(db.execute("PRAGMA secure_delete").fetchone()[0], 1)
        store.fix_perms(self.cfg.state_dir)
        if os.name == "nt":
            self.assertTrue(store.win_acl_private(self.cfg.state_dir))
        else:
            self.assertEqual(mode_of(self.cfg.state_dir), 0o700)
        for name in ("standin.db", "standin.db-wal", "standin.db-shm", store.MARKER):
            p = os.path.join(self.cfg.state_dir, name)
            self.assertTrue(os.path.exists(p), name)
            if os.name == "nt":
                self.assertTrue(store.win_acl_private(p), name)
            else:
                self.assertEqual(mode_of(p), 0o600, name)
        self.assertEqual(store.installed_at(db), self.clock.now())
        db.close()

    def test_reopen_keeps_data_and_version(self):
        db = store.open_db(self.cfg.state_dir, self.clock, create=True)
        store.set_meta(db, "k", "v")
        db.close()
        db = store.open_db(self.cfg.state_dir, self.clock, create=True)
        self.assertEqual(store.get_meta(db, "k"), "v")
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(store.MIGRATIONS))
        db.close()

    def test_never_recreates_lost_db(self):
        db = store.open_db(self.cfg.state_dir, self.clock, create=True)
        db.close()
        for suffix in ("", "-wal", "-shm"):
            p = self.cfg.db_path + suffix
            if os.path.exists(p):
                os.remove(p)
        with self.assertRaises(store.StoreError) as cm:
            store.open_db(self.cfg.state_dir, self.clock, create=True)
        self.assertIn("被删", str(cm.exception))
        self.assertFalse(os.path.exists(self.cfg.db_path))

    def test_corrupt_db_raises_and_is_left_alone(self):
        store.ensure_state_dir(self.cfg.state_dir)
        with open(self.cfg.db_path, "wb") as f:
            f.write(b"this is not a database" * 100)
        with open(self.cfg.db_path, "rb") as f:
            before = f.read()
        with self.assertRaises(store.StoreError):
            store.open_db(self.cfg.state_dir, self.clock, create=True)
        with open(self.cfg.db_path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_quick_check_runs_every_six_hours(self):
        db = store.open_db(self.cfg.state_dir, self.clock, create=True)
        first = float(store.get_meta(db, "last_quick_check"))
        self.advance(3600)
        store.quick_check(db, self.clock)
        self.assertEqual(float(store.get_meta(db, "last_quick_check")), first)
        self.advance(6 * 3600)
        store.quick_check(db, self.clock)
        self.assertEqual(float(store.get_meta(db, "last_quick_check")), self.clock.now())
        db.close()


class WindowsAclText(unittest.TestCase):
    """win_acl_private 的判断部分（SDDL 文本），在哪个系统上都能测。"""

    ACE = "standin.db\nD:PAI(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;%s)"

    def test_current_user_only(self):
        me = "S-1-5-21-1-2-3-1001"
        self.assertTrue(store.sddl_private(self.ACE % me, me))
        for other in ("S-1-5-21-1-2-3-1002", "WD", "BU", "AU"):
            self.assertFalse(store.sddl_private(self.ACE % other, me), other)
        self.assertFalse(store.sddl_private("", me))
        self.assertFalse(store.sddl_private("乱码", me))

    def test_builtin_administrator_is_exported_as_la(self):
        def private(name, sid):
            return store.sddl_private(self.ACE % "LA", sid, store.local_admin(name, sid, "MYPC"))
        self.assertTrue(private("mypc\\administrator", "S-1-5-21-1-2-3-500"))
        self.assertTrue(private("mypc\\改过名的管理员", "S-1-5-21-1-2-3-500"))
        self.assertFalse(private("mypc\\xiaozhou", "S-1-5-21-1-2-3-1001"))  # 别的用户名下出现内置管理员：不算
        self.assertFalse(private("corp\\administrator", "S-1-5-21-9-9-9-500"))  # 域管理员末段也是 500，但 LA 不是他
        self.assertFalse(private("", "S-1-5-21-1-2-3-500"))
        self.assertFalse(store.local_admin("\\administrator", "S-1-5-21-1-2-3-500", ""))  # 本机名读不出：不算

    def test_whoami_output_is_parsed(self):
        for out, want in (('"mypc\\administrator","S-1-5-21-1-2-3-500"\r\n', ("mypc\\administrator", "S-1-5-21-1-2-3-500")),
                          ('"mypc\\a,b","S-1-5-21-1-2-3-1001"\r\n', ("mypc\\a,b", "S-1-5-21-1-2-3-1001")),
                          ("ERROR: x, y\r\n", ("", ""))):
            with mock.patch.object(store.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=out)):
                store._win_user.cache_clear()
                self.addCleanup(store._win_user.cache_clear)
                self.assertEqual(store._win_user(), want)


class SchemaTest(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = self.write_config()
        self.db = self.open_db(self.cfg)

    def tearDown(self):
        self.db.close()
        super().tearDown()

    def test_tx_rolls_back(self):
        with self.assertRaises(RuntimeError):
            with store.tx(self.db):
                store.set_meta(self.db, "a", "1")
                raise RuntimeError("boom")
        self.assertIsNone(store.get_meta(self.db, "a"))
        with store.tx(self.db):
            store.set_meta(self.db, "a", "2")
        self.assertEqual(store.get_meta(self.db, "a"), "2")

    def test_one_live_outbox_link_per_message(self):
        ins = "INSERT INTO outbox_links(outbox_id, msg_id, live) VALUES(?, ?, ?)"
        self.db.execute(ins, (1, "om_fake_src", 1))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(ins, (2, "om_fake_src", 1))
        self.db.execute(ins, (3, "om_fake_src", 0))
        self.db.execute("UPDATE outbox_links SET live = 0 WHERE outbox_id = 1")
        self.db.execute(ins, (4, "om_fake_src", 1))

    def test_idem_key_unique(self):
        ins = ("INSERT INTO outbox(chat_id, source_msg_id, idem_key, text_hash, state, created_at, updated_at) "
               "VALUES('oc_fake_x', ?, 'sd-k', 'h', 'pending', 0, 0)")
        self.db.execute(ins, ("om_1",))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(ins, ("om_2",))

    def test_current_mode(self):
        self.assertEqual(store.current_mode(self.db, self.cfg), "dry-run")
        cfg_live = self.write_config(standin__mode="live")
        self.assertEqual(store.current_mode(self.db, cfg_live), "dry-run")
        cfg_notify = self.write_config(standin__mode="notify")
        self.assertEqual(store.current_mode(self.db, cfg_notify), "notify")
        store.record_mode(self.db, "live", self.clock.now(), "cli")
        self.assertEqual(store.current_mode(self.db, cfg_notify), "live")
        store.record_mode(self.db, "dry-run", self.clock.now(), "cli")
        self.assertEqual(store.current_mode(self.db, cfg_notify), "dry-run")

    def test_purge_clears_old_text_keeps_hash(self):
        now = self.clock.now()
        old, new = now - 20 * 86400, now - 3600
        q = ("INSERT INTO messages(id, chat_id, ts, text, status, created_at, updated_at) "
             "VALUES(?, 'oc_fake_x', ?, ?, ?, ?, ?)")
        self.db.execute(q, ("om_old", old, "旧消息", "replied", old, old))
        self.db.execute(q, ("om_new", new, "新消息", "replied", new, new))
        self.db.execute(q, ("om_waiting", old, "还没处理", "new", old, old))
        q2 = ("INSERT INTO outbox(id, chat_id, source_msg_id, idem_key, text_hash, text, state, created_at, "
              "updated_at) VALUES(?, ?, ?, ?, 'h', '正文', ?, ?, ?)")
        self.db.execute(q2, (1, "oc_fake_x", "om_old", "k1", "sent", old, old))
        self.db.execute(q2, (2, "oc_fake_y", "om_y", "k2", "unknown", old, old))
        self.db.execute("INSERT INTO chat_locks(chat_id, outbox_id, since) VALUES('oc_fake_y', 2, ?)", (old,))
        self.db.execute("INSERT INTO drafts(chat_id, text, reason_code, created_at) VALUES('oc_fake_x', '草稿', "
                        "'not_live', ?)", (old,))
        self.db.execute("INSERT INTO runs(chat_id, started, ended) VALUES('oc_fake_x', ?, ?)", (old, old))
        counts = store.purge(self.db, 14, now)
        text = lambda t, k, v: self.db.execute("SELECT text FROM %s WHERE %s = ?" % (t, k), (v,)).fetchone()[0]
        self.assertIsNone(text("messages", "id", "om_old"))
        self.assertEqual(text("messages", "id", "om_new"), "新消息")
        self.assertEqual(text("messages", "id", "om_waiting"), "还没处理")
        self.assertIsNone(text("outbox", "id", 1))
        self.assertEqual(text("outbox", "id", 2), "正文")  # 锁着的会话还要对账
        self.assertEqual(self.db.execute("SELECT text_hash FROM outbox WHERE id = 1").fetchone()[0], "h")
        self.assertEqual(counts["drafts"], 1)
        self.assertEqual(counts["runs"], 1)

    def test_purge_clears_unsent_notices_too(self):
        # 演练模式（带机器人）下通知一直排着队；里面有别人消息的前 40 字，过了保留期也要清掉，不再发
        now = self.clock.now()
        for key, at in (("old", now - 20 * 86400), ("new", now - 3600)):
            notify.enqueue(self.db, at, "other_chat", key, "阿红：有空吗")
        store.purge(self.db, 14, now)
        rows = dict(self.db.execute("SELECT key, state || ':' || coalesce(text, '-') FROM notices").fetchall())
        self.assertEqual(rows, {"old": "dropped:-", "new": "queued:阿红：有空吗"})


class LockTest(StandinTestCase):
    def test_second_holder_is_busy(self):
        with store.tick_lock(self.state_dir):
            with self.assertRaises(store.Busy):
                with store.tick_lock(self.state_dir):
                    pass
        with store.tick_lock(self.state_dir):
            pass

    def test_lock_held_across_processes(self):
        code = textwrap.dedent("""
            import sys; sys.path.insert(0, %r)
            from standin import store
            try:
                with store.tick_lock(%r):
                    print("GOT")
            except store.Busy:
                print("BUSY")
        """ % (SRC, self.state_dir))
        with store.tick_lock(self.state_dir):
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.stdout.strip(), "BUSY")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.stdout.strip(), "GOT")


class TextAndLogTest(StandinTestCase):
    def test_normalize_and_hash(self):
        a = "第一行  有空格\r\n第二行　\n\n"
        b = " 第一行 有空格\n第二行"
        self.assertEqual(store.normalize_text(a), store.normalize_text(b))
        self.assertEqual(store.text_hash(a), store.text_hash(b))
        self.assertNotEqual(store.text_hash("好的"), store.text_hash("好的。"))
        self.assertNotEqual(store.text_hash("a\nb"), store.text_hash("a b"))

    def test_redact(self):
        s = ("token=abcdef1234567890 Authorization: Bearer abc.def.ghijklmnop "
             "sk-abcdefghijklmnopqrstuv u-ABCDEFGHIJKLMNOPQRSTUVWX "
             "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIB\n-----END RSA " + "PRIVATE KEY----- "
             + "a" * 48)
        out = store.redact(s)
        for secret in ("abcdef1234567890", "ghijklmnop", "sk-abcdefghijklmnopqrstuv", "u-ABCDEFGHIJ", "MIIB",
                       "a" * 48):
            self.assertNotIn(secret, out)
        self.assertEqual(len(store.redact("x" * 10000)), 4096)

    def test_log_event_has_no_text_and_is_private(self):
        path = store.log_event(self.state_dir, self.clock.now(), "send", chat="oc_fake_x", hash="h", length=3,
                               code="ok")
        if os.name == "nt":
            store.ensure_state_dir(self.state_dir)
            self.assertTrue(store.win_acl_private(path))
        else:
            self.assertEqual(mode_of(path), 0o600)
        with open(path, encoding="utf-8") as f:
            rec = json.loads(f.readline())
        self.assertEqual(rec["event"], "send")
        self.assertEqual(rec["length"], 3)
        self.assertTrue(os.path.basename(path).endswith(".jsonl"))
        for k in ("text", "body", "prompt", "content"):
            with self.assertRaises(ValueError):
                store.log_event(self.state_dir, self.clock.now(), "x", **{k: "正文"})


if __name__ == "__main__":
    unittest.main()
