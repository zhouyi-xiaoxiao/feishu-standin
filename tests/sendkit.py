"""发送相关测试（闸门、出站、对账）共用的造数工具。

通知模块单独测；这里把 notify 换成只往 notices 表里按 key 去重写一行的替身，断言只看库。
人名和 ID 全部虚构。
"""

from unittest import mock

from base import StandinTestCase
from standin import notify, store
from world import OWNER_ID

AMING = "ou_fake_aming"


class SendCase(StandinTestCase):
    mode = "live"
    config = {}

    def setUp(self):
        super().setUp()
        over = {"reply__allow": self.aming}
        over.update(self.config)
        self.cfg = self.write_config(**over)
        self.db = self.open_db(self.cfg)
        self.lk = self.lark(self.cfg)
        self.alerts = []
        for name, fn in (("enqueue", self._enqueue), ("alert", self._alert), ("cc_line", self._cc_line)):
            p = mock.patch.object(notify, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.add_chat(self.aming, "阿明")
        if self.mode != "dry-run":
            store.record_mode(self.db, self.mode, self.clock.now(), "test")

    def tearDown(self):
        self.db.close()
        super().tearDown()

    # ---- notify 替身 ----

    def _enqueue(self, db, now, kind, key, text, urgent=False):
        self.assertFalse(db.in_transaction, "通知要在事务提交后再入队")
        cur = db.execute("INSERT OR IGNORE INTO notices(kind, key, text, urgent, created_at) VALUES(?,?,?,?,?)",
                         (kind, key, text, int(urgent), now))
        return cur.rowcount == 1

    def _alert(self, db, now, key, bad, text):
        self.alerts.append((key, bad))
        return True

    def _cc_line(self, chat_name, incoming, reply):
        return "%s：%s → %s" % (chat_name, incoming[:40], reply)

    def notices(self, kind=None):
        rows = self.db.execute("SELECT * FROM notices ORDER BY id").fetchall()
        return [r for r in rows if kind is None or r["kind"] == kind]

    # ---- 造数 ----

    def add_chat(self, chat_id, name, kind="p2p"):
        self.db.execute("INSERT OR REPLACE INTO chats(chat_id, name, kind, updated_at) VALUES(?,?,?,?)",
                        (chat_id, name, kind, self.clock.now()))

    def incoming(self, text, chat_id=None, sender=AMING):
        """对方在世界里发一条，并按扫描的方式登记进 messages 表。返回消息号。"""
        chat_id = chat_id or self.aming
        mid = self.world.post(chat_id, sender, text)
        now = self.clock.now()
        self.db.execute("INSERT INTO messages(id, chat_id, sender_id, sender_name, ts, text, text_len, status,"
                        " created_at, updated_at) VALUES(?,?,?,?,?,?,?,'new',?,?)",
                        (mid, chat_id, sender, "阿明", now, text, len(text), now, now))
        return mid

    def batch(self, ids, chat_id=None):
        chat_id = chat_id or self.aming
        q = ",".join("?" * len(ids))
        msgs = [dict(r) for r in self.db.execute("SELECT * FROM messages WHERE id IN (%s)" % q, ids)]
        return {"chat_id": chat_id, "chat_name": "阿明", "peer_id": AMING, "kind": "p2p",
                "message_ids": list(ids), "messages": msgs}

    def action(self, to, text, covers=(), **extra):
        a = {"type": "reply", "to": to, "covers": list(covers), "text": text, "reason": "",
             "summary": "", "suggest": ""}
        a.update(extra)
        return a

    def msg_status(self, mid):
        return self.db.execute("SELECT status FROM messages WHERE id = ?", (mid,)).fetchone()[0]

    def outbox_row(self, oid):
        return self.db.execute("SELECT * FROM outbox WHERE id = ?", (oid,)).fetchone()

    def lock(self, chat_id=None):
        return self.db.execute("SELECT * FROM chat_locks WHERE chat_id = ?",
                               (chat_id or self.aming,)).fetchone()

    def drafts(self, code=None):
        rows = self.db.execute("SELECT * FROM drafts ORDER BY id").fetchall()
        return [r for r in rows if code is None or r["reason_code"] == code]

    def sends(self):
        return self.world.send_calls(as_="user")

    def owner_says(self, text, chat_id=None):
        return self.world.owner_says(chat_id or self.aming, text)


OWNER = OWNER_ID
