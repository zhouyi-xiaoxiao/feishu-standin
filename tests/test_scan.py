"""扫描：分来源游标、去重、零 token 分类、白名单外和群里 @ 只转通知。"""

import json
import os
import unittest
from unittest import mock

from base import START, StandinTestCase
from standin import notify, scan, store, worker
from world import BOT_CHAT, OWNER_ID

FRAME = json.loads(worker._static("frame.json"))["zh"]


class ScanCase(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.notes, self.alerts = [], []
        patches = [mock.patch.object(notify, "enqueue", self._enqueue),
                   mock.patch.object(notify, "alert", self._alert)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.cfg = self.write_config(reply__allow=self.aming)
        self.db = self.open_db(self.cfg)
        self.addCleanup(self.db.close)
        self.lk = self.lark(self.cfg)

    def _enqueue(self, db, now, kind, key, text, urgent=False):
        if any(n[1] == key for n in self.notes):
            return False
        self.notes.append((kind, key, text))
        return True

    def _alert(self, db, now, key, bad, text):
        self.alerts.append((key, bad))
        return True

    def scan(self, **over):
        if over:
            self.cfg = self.write_config(**dict({"reply__allow": self.aming}, **over))
        return scan.scan(self.db, self.cfg, self.lk, self.clock)

    def msg(self, mid):
        return self.db.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()

    def cursor(self, source):
        return self.db.execute("SELECT * FROM cursors WHERE source = ?", (source,)).fetchone()

    def kinds(self):
        return [n[0] for n in self.notes]

    def chat_reads(self, cid):
        return [c for c in self.world.calls() if c.get("sub") == "im +chat-messages-list"
                and (c.get("flags") or {}).get("--chat-id") == cid]


class ClassifyTest(ScanCase):
    def test_allowed_message_becomes_new(self):
        mid = self.world.post(self.aming, "ou_fake_aming", "明天的评审几点开始？")
        r = self.scan()
        row = self.msg(mid)
        self.assertEqual((row["status"], row["kind"], row["sender_name"]), ("new", "text", "阿明"))
        self.assertEqual(r["new"], 1)
        self.assertEqual(self.world.send_calls(), [])

    def test_small_talk_skipped_without_model(self):
        ids = {t: self.world.post(self.aming, "ou_fake_aming", t)
               for t in ("好的", "好的，谢谢", "OK!", "👍👍", "[微笑]", "好？", "收到，明天下午谁来开会")}
        self.scan()
        st = {t: self.msg(i)["status"] for t, i in ids.items()}
        for t in ("好的", "好的，谢谢", "OK!", "👍👍", "[微笑]"):
            self.assertEqual(st[t], "skipped", t)
        self.assertEqual(st["好？"], "new")
        self.assertEqual(st["收到，明天下午谁来开会"], "new")

    def test_small_talk_word_list_is_configurable(self):
        path = os.path.join(self.tmp, "words.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# 自定义\n了解\nthank you\n")
        cfg = self.write_config(reply__skip_words_file=path)
        self.assertTrue(scan.is_small_talk(cfg, "了解"))
        self.assertTrue(scan.is_small_talk(cfg, "Thank you!"))
        self.assertFalse(scan.is_small_talk(cfg, "好的"))
        self.assertFalse(scan.is_small_talk(cfg, ""))
        self.assertFalse(scan.is_small_talk(cfg, "了解了解了解了解了解"))  # 超过 8 个字

    def test_owner_message_recorded_as_activity_not_message(self):
        mid = self.world.owner_says(self.aming, "我晚点回你")
        r = self.scan()
        self.assertIsNone(self.msg(mid))
        self.assertEqual(r["owner_spoke"], [self.aming])
        act = self.db.execute("SELECT last_ts FROM owner_activity WHERE chat_id = ?", (self.aming,)).fetchone()
        self.assertIsNotNone(act)

    def test_assistant_reply_is_not_owner_activity(self):
        sent = self.world.owner_says(self.aming, "[代回] 我看一下再回复你")
        pending_text = "[代回] 收到，稍后答复"
        self.world.owner_says(self.aming, pending_text)
        now = self.clock.now()
        with store.tx(self.db):
            self.db.execute("INSERT INTO outbox(chat_id, source_msg_id, idem_key, text_hash, state, sent_msg_id, "
                            "created_at, updated_at) VALUES(?, 'om_x1', 'k1', 'h', 'sent', ?, ?, ?)",
                            (self.aming, sent, now, now))
            # 结果不明、id 还没回填：按对账窗口内正文哈希一致排除
            self.db.execute("INSERT INTO outbox(chat_id, source_msg_id, idem_key, text_hash, state, "
                            "created_at, updated_at) VALUES(?, 'om_x2', 'k2', ?, 'unknown', ?, ?)",
                            (self.aming, store.text_hash(pending_text), now, now))
        r = self.scan()
        self.assertEqual(r["owner_spoke"], [])
        self.assertIsNone(self.db.execute("SELECT 1 FROM owner_activity").fetchone())

    def test_bot_system_deleted_ignored_and_non_text_marked_other(self):
        self.world.post(self.aming, "bot", "机器人消息")
        sysm = self.world.post(self.aming, "ou_fake_aming", "系统", msg_type="system")
        gone = self.world.post(self.aming, "ou_fake_aming", "撤回了")
        self.world.edit(lambda w: [m.__setitem__("deleted", True) for m in w["messages"] if m["message_id"] == gone])
        img = self.world.post(self.aming, "ou_fake_aming", '{"image_key":"img_fake"}', msg_type="image")
        r = self.scan()
        self.assertEqual(r["new"], 1)
        self.assertIsNone(self.msg(sysm))
        self.assertIsNone(self.msg(gone))
        self.assertEqual((self.msg(img)["kind"], self.msg(img)["status"]), ("other", "new"))

    def test_post_message_is_read_as_text(self):
        # 真实输出里富文本（post）的 content 是可读的纯文本串：按文本处理，不当附件
        mid = self.world.post(self.aming, "ou_fake_aming", "周五评审 改到下午三点 可以吗", msg_type="post")
        self.assertEqual(self.scan()["new"], 1)
        self.assertEqual((self.msg(mid)["kind"], self.msg(mid)["text"]), ("text", "周五评审 改到下午三点 可以吗"))
        line = worker._line(self.cfg, {"message_id": mid, "msg_type": "post", "content": "富文本正文",
                                       "sender": {"id": "ou_fake_aming", "name": "阿明"}}, FRAME, "小周", "peer")
        self.assertEqual(json.loads(line)["text"], "富文本正文")

    def test_overlap_reads_dedup_by_message_id(self):
        mid = self.world.post(self.aming, "ou_fake_aming", "在吗")
        self.assertEqual(self.scan()["new"], 1)
        self.advance(30)
        self.assertEqual(self.scan()["new"], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE id = ?", (mid,)).fetchone()[0], 1)

    def test_chats_table_records_kind_and_peer(self):
        self.scan()
        rows = {r["chat_id"]: r for r in self.db.execute("SELECT * FROM chats")}
        self.assertEqual((rows[self.aming]["kind"], rows[self.aming]["peer_id"]), ("p2p", "ou_fake_aming"))
        self.assertEqual(rows[BOT_CHAT]["kind"], "bot")


class OutsideWhitelistTest(ScanCase):
    def test_other_p2p_only_notifies(self):
        other = self.world.add_p2p("ou_fake_xiaohong", "小红")
        mid = self.world.post(other, "ou_fake_xiaohong", "周五的材料发我一下，谢谢" * 4)
        self.world.owner_says(other, "好")
        r = self.scan()
        self.assertEqual(self.kinds(), ["other_chat"])
        kind, key, text = self.notes[0]
        self.assertEqual(key, "other:%s:%s" % (other, mid))
        self.assertTrue(text.startswith("小红找你："))
        self.assertLessEqual(len(text.split("：", 1)[1]), scan.PREVIEW + 1)
        self.assertIsNone(self.msg(mid))
        self.assertEqual(r["new"], 0)
        self.assertEqual(self.world.send_calls(), [])
        self.assertIsNone(self.db.execute("SELECT 1 FROM owner_activity").fetchone())
        self.advance(60)
        self.scan()
        self.assertEqual(len(self.notes), 1)  # 同一条只转告一次

    def test_other_p2p_ignored_when_configured(self):
        other = self.world.add_p2p("ou_fake_xiaohong", "小红")
        self.world.post(other, "ou_fake_xiaohong", "在吗")
        self.scan(reply__others="ignore")
        self.assertEqual(self.notes, [])
        self.assertEqual(self.chat_reads(other), [])

    def test_bot_chat_is_never_scanned_as_other(self):
        self.world.owner_commands_bot("状态")
        self.scan()
        self.assertEqual(self.chat_reads(BOT_CHAT), [])
        self.assertEqual(self.notes, [])

    def test_group_at_me_only_notifies(self):
        g = self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        mid = self.world.post(g, "ou_fake_aming", "@小周 这个怎么看", mentions=[OWNER_ID])
        self.world.post(g, "ou_fake_aming", "大家早")
        r = self.scan()
        self.assertEqual(self.kinds(), ["group_at"])
        self.assertEqual(self.notes[0][1], "at:%s:%s" % (g, mid))
        self.assertIsNone(self.msg(mid))
        self.assertEqual(r["new"], 0)
        self.assertEqual(self.world.send_calls(), [])

    def test_post_outside_whitelist_forwarded_with_text(self):
        other = self.world.add_p2p("ou_fake_xiaohong", "小红")
        self.world.post(other, "ou_fake_xiaohong", "材料在这里 你看下", msg_type="post")
        g = self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        self.world.post(g, "ou_fake_aming", "@小周 方案见下", mentions=[OWNER_ID], msg_type="post")
        self.scan()
        texts = sorted(n[2] for n in self.notes)
        self.assertEqual(texts, ["小红找你：材料在这里 你看下", "阿明在群「项目群」里 @了你：@小周 方案见下"])

    def test_at_me_in_p2p_outside_chat_table_is_not_called_group(self):
        # 会话表只登记私聊列表第一页；搜索结果自带 chat_type，私聊里的 @ 不能说成「在群里 @了你」
        other = self.world.add_p2p("ou_fake_xiaohong", "小红")
        self.world.post(other, "ou_fake_xiaohong", "@小周 在吗", mentions=[OWNER_ID])
        self.world.set_fault("chat_list_error", 1)  # 列表没读到：会话表里没有这个私聊
        self.scan()
        self.assertEqual([n for n in self.notes if n[0] == "group_at"], [])

    def test_others_and_at_me_read_on_interval_not_every_round(self):
        other = self.world.add_p2p("ou_fake_xiaohong", "小红")
        g = self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        self.assertEqual(self.cfg.reply.others_interval_s, 300)  # 默认 300 秒
        searches = lambda: len([c for c in self.world.calls() if c.get("sub") == "im +messages-search"])  # noqa: E731
        self.assertTrue(self.scan()["others_read"])
        self.assertEqual((len(self.chat_reads(other)), searches()), (1, 1))
        self.world.post(other, "ou_fake_xiaohong", "在吗")
        self.world.post(g, "ou_fake_aming", "@小周 看下", mentions=[OWNER_ID])
        self.world.post(self.aming, "ou_fake_aming", "白名单照常每轮读")
        for _ in range(4):  # 之后 4 分钟：白名单会话每轮读，白名单外私聊和搜索都不读
            self.advance(60)
            r = self.scan()
            self.assertFalse(r["others_read"])
        self.assertEqual((len(self.chat_reads(other)), searches()), (1, 1))
        self.assertEqual(len(self.chat_reads(self.aming)), 5)
        self.assertEqual(self.notes, [])
        self.advance(60)  # 满 300 秒：游标留在原处，这段时间的消息一条不落
        self.assertTrue(self.scan()["others_read"])
        self.assertEqual(sorted(self.kinds()), ["group_at", "other_chat"])
        self.assertIn("下次在", scan.others_line(self.db, self.cfg, self.clock.now(), True))

    def test_others_interval_zero_reads_every_round(self):
        other = self.world.add_p2p("ou_fake_xiaohong", "小红")
        self.scan(reply__others_interval_s="0")
        self.advance(60)
        self.assertTrue(self.scan(reply__others_interval_s="0")["others_read"])
        self.assertEqual(len(self.chat_reads(other)), 2)

    def test_group_ignored_when_configured(self):
        g = self.world.add_group("oc_fake_team", "项目群", ["ou_fake_aming"])
        self.world.post(g, "ou_fake_aming", "@小周", mentions=[OWNER_ID])
        self.scan(reply__groups="ignore")
        self.assertEqual(self.notes, [])
        self.assertFalse([c for c in self.world.calls() if c.get("sub") == "im +messages-search"])


class CursorTest(ScanCase):
    def test_first_read_does_not_backfill_history(self):
        old = self.world.post(self.aming, "ou_fake_aming", "很久以前", ts=START - 7200)
        recent = self.world.post(self.aming, "ou_fake_aming", "刚才", ts=START - 300)
        self.scan()
        self.assertIsNone(self.msg(old))
        self.assertIsNotNone(self.msg(recent))

    def test_complete_read_moves_cursor_to_now_minus_overlap(self):
        self.scan()
        self.assertEqual(self.cursor("chat:" + self.aming)["from_ts"], START - scan.OVERLAP_S)
        self.advance(60)
        self.scan()
        self.assertEqual(self.cursor("chat:" + self.aming)["from_ts"], START + 60 - scan.OVERLAP_S)

    def test_failure_keeps_cursor_and_other_sources_advance(self):
        other = self.world.add_p2p("ou_fake_xiaohong", "小红")
        self.cfg = self.write_config(reply__allow="%s,%s" % (self.aming, other))
        self.scan()
        before = self.cursor("chat:" + self.aming)["from_ts"]
        self.world.set_fault_for("list_error_for", self.aming)
        self.advance(60)
        self.world.post(other, "ou_fake_xiaohong", "在吗")
        r = self.scan()
        c = self.cursor("chat:" + self.aming)
        self.assertEqual((c["from_ts"], c["fail_count"], c["first_fail_at"]), (before, 1, START + 60))
        self.assertIn("chat:" + self.aming, r["errors"])
        self.assertEqual(self.cursor("chat:" + other)["from_ts"], START + 60 - scan.OVERLAP_S)
        self.assertEqual(r["new"], 1)
        self.advance(60)
        self.scan()
        self.assertEqual(self.cursor("chat:" + self.aming)["fail_count"], 2)
        self.world.clear_faults()
        self.advance(60)
        self.scan()
        c = self.cursor("chat:" + self.aming)
        self.assertEqual((c["fail_count"], c["first_fail_at"]), (0, None))

    def test_list_failure_does_not_block_allowed_chats(self):
        self.world.set_fault("chat_list_error", 1)
        self.world.post(self.aming, "ou_fake_aming", "在吗")
        r = self.scan()
        self.assertIn("p2p_list", r["errors"])
        self.assertEqual(r["new"], 1)

    def test_search_failure_keeps_at_me_cursor(self):
        self.scan()
        before = self.cursor("at_me")["from_ts"]
        self.world.set_fault("search_error", 1)
        self.advance(300)  # 群里 @我 每 others_interval_s（默认 300 秒）读一次
        r = self.scan()
        self.assertIn("at_me", r["errors"])
        self.assertEqual(self.cursor("at_me")["from_ts"], before)
        self.assertEqual(self.cursor("chat:" + self.aming)["from_ts"], START + 300 - scan.OVERLAP_S)

    def test_page_limit_advances_only_to_last_minute_read(self):
        self.world.post(self.aming, "ou_fake_aming", "第一条", ts=START - 400)
        last = self.world.post(self.aming, "ou_fake_aming", "第二条", ts=START - 130)
        self.world.set_fault("list_partial")
        r = self.scan()
        lt = START - 130
        self.assertEqual(self.cursor("chat:" + self.aming)["from_ts"], lt - lt % 60)
        self.assertIsNotNone(self.msg(last))
        self.assertEqual(r["truncated"], [])
        self.assertEqual(len(self.chat_reads(self.aming)), scan.MAX_PAGES)

    def test_full_minute_is_skipped_with_notice(self):
        m0 = START - START % 60 - 300
        with store.tx(self.db):
            self.db.execute("INSERT INTO cursors(source, from_ts) VALUES(?, ?)", ("chat:" + self.aming, m0 + 10))
        for i in range(3):
            self.world.post(self.aming, "ou_fake_aming", "刷屏 %d" % i, ts=m0 + 20 + i)
        self.world.set_fault("list_partial")
        r = self.scan()
        self.assertEqual(self.cursor("chat:" + self.aming)["from_ts"], m0 + 60)
        self.assertEqual(r["truncated"], ["chat:" + self.aming])
        self.assertIn("truncated", self.kinds())

    def test_lookback_capped_at_24h_with_notice(self):
        with store.tx(self.db):
            self.db.execute("INSERT INTO cursors(source, from_ts) VALUES(?, ?)",
                            ("chat:" + self.aming, START - 30 * 3600))
        too_old = self.world.post(self.aming, "ou_fake_aming", "太早了", ts=START - 25 * 3600)
        kept = self.world.post(self.aming, "ou_fake_aming", "还在窗口里", ts=START - 23 * 3600)
        r = self.scan()
        self.assertIsNone(self.msg(too_old))
        self.assertIsNotNone(self.msg(kept))
        self.assertIn("chat:" + self.aming, r["truncated"])
        self.assertEqual(self.kinds().count("truncated"), 1)
        self.assertEqual(self.cursor("chat:" + self.aming)["from_ts"], START - scan.OVERLAP_S)

    def test_lookback_notice_not_repeated_while_read_fails(self):
        with store.tx(self.db):
            self.db.execute("INSERT INTO cursors(source, from_ts) VALUES(?, ?)",
                            ("chat:" + self.aming, START - 30 * 3600))
        self.world.set_fault_for("list_error_for", self.aming)
        self.scan()
        self.advance(60)
        self.scan()
        self.assertEqual(self.kinds().count("truncated"), 1)

    def test_abandon_after_three_days_of_failures(self):
        self.world.set_fault_for("list_error_for", self.aming)
        self.scan()
        self.advance(2 * 86400)
        r = self.scan()
        self.assertEqual(r["abandoned"], [])
        self.advance(86400)
        r = self.scan()
        self.assertEqual(r["abandoned"], ["chat:" + self.aming])
        self.assertEqual(self.cursor("chat:" + self.aming)["abandoned"], 1)
        self.assertEqual(self.alerts, [("source_abandoned:chat:" + self.aming, True)])
        reads = len(self.chat_reads(self.aming))
        self.advance(60)
        r = self.scan()
        self.assertEqual(len(self.chat_reads(self.aming)), reads)  # 放弃后不再读
        self.assertEqual(r["abandoned"], ["chat:" + self.aming])
        self.assertEqual(len(self.alerts), 1)

    def test_auth_failure_stops_round_and_does_not_count_toward_abandon(self):
        self.world.set_fault("auth_expired")
        r = self.scan()
        self.assertEqual(r["errors"], {"p2p_list": "auth"})
        self.assertIsNotNone(store.get_meta(self.db, "lark_unavailable_since"))
        self.assertEqual(self.alerts, [("lark_unavailable", True)])
        self.assertIsNone(self.cursor("p2p_list"))
        self.assertEqual(self.chat_reads(self.aming), [])


if __name__ == "__main__":
    unittest.main()
