"""端到端：假飞书命令行 + 假代理，走完整的 tick。每个用例对应说明里的一条能力。人名和 ID 全部虚构。"""

import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import unittest
from unittest import mock

from base import ENTRY, gone, make_ready, read_pids, wait_ready
from standin import cli, config, lark as larkmod, loop, outbox, scan, store, worker
from tickkit import AMING, OWNER_ID, TickCase


def _quiet_cli(*args):
    """命令行的人话输出这里不看，只要退出码；不让它混进测试输出。"""
    with contextlib.redirect_stdout(io.StringIO()):
        return cli.main(list(args))


PREFIX = "我是小周的 AI 助手，先替小周回一下："


class DryRun(TickCase):
    mode = "dry-run"

    def test_dry_run_sends_nothing_and_keeps_drafts(self):
        mid = self.aming_says("周五的会改到几点？")
        self.world.post("oc_fake_x", "ou_fake_x", "陌生人")  # 白名单外也只入通知队列，不发
        rc, out = self.tick()
        self.assertEqual(rc, 0)
        self.assertEqual(self.world.send_calls(), [])  # 给机主的机器人私信也不发
        d = self.drafts("not_live")
        self.assertEqual(len(d), 1)
        self.assertTrue(d[0]["text"].startswith(PREFIX))
        self.assertEqual(self.status(mid), "drafted")
        self.assertIn("演练模式不发", out)

    def test_dry_run_refuses_approve(self):
        self.aming_says("在吗")
        self.tick()
        did = self.drafts()[0]["id"]
        with self.assertRaises(outbox.ApprovalRefused) as e:
            outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        self.assertEqual(e.exception.code, "dry_run")
        self.world.owner_commands_bot("发 %d" % did)  # 机器人私聊里的「发 N」同样被拒
        self.tick()
        self.assertEqual(self.world.send_calls(), [])
        self.assertEqual(self.rows("SELECT * FROM approvals"), [])


class NotifyMode(TickCase):
    mode = "notify"

    def test_only_bot_dm_to_owner(self):
        self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual(self.user_sends(), [])
        bot = self.bot_sends()
        self.assertEqual(len(bot), 1)
        self.assertEqual(bot[0]["flags"]["--user-id"], OWNER_ID)
        self.assertIn("草稿 1", bot[0]["stdin"])

    def test_restored_newlines_survive_draft_and_approval(self):
        self.script({"mode": "auto", "text": Live.LITERAL})
        mid = self.aming_says("两件事看一下")
        self.tick()
        self.assertEqual(self.drafts()[0]["text"], Live.RESTORED)
        self.world.owner_commands_bot("发 1")
        self.tick()
        self.assertEqual([m["text"] for m in self.world.replies_to(mid)], [Live.RESTORED])
        self.assertEqual((self.outbox_states(), self.locked()), (["sent"], False))

    def test_approve_sends_next_tick_once(self):
        mid = self.aming_says("周五的会改到几点？")
        self.tick()
        self.world.owner_commands_bot("发 1")
        self.tick()
        self.assertEqual(len(self.user_sends()), 1)
        self.assertEqual(len(self.world.replies_to(mid)), 1)
        self.assertEqual(self.drafts()[0]["state"], "sent")
        self.world.owner_commands_bot("发 1")  # 再批一次：草稿已经不是 open
        self.tick()
        self.tick()
        self.assertEqual(len(self.user_sends()), 1)


class Live(TickCase):
    def test_reply_once_with_disclosure(self):
        mid = self.aming_says("周五的会改到几点？")
        self.tick()
        self.tick()
        self.assertEqual(len(self.user_sends()), 1)
        r = self.world.replies_to(mid)
        self.assertEqual(len(r), 1)
        self.assertTrue(r[0]["text"].startswith(PREFIX))
        self.assertEqual(self.status(mid), "replied")
        self.assertEqual(self.outbox_states(), ["sent"])
        cc = [c for c in self.bot_sends() if "本轮代发" in c["stdin"]]
        self.assertEqual(len(cc), 1)  # 抄送机主一条

    # ---- 正文里的字面 \\n：还原成真换行再发，读回、对账、批准都拿还原后的正文比 ----

    LITERAL, RESTORED = "第一件：收到\\n第二件：小周回来后看", PREFIX + "第一件：收到\n第二件：小周回来后看"

    def test_restored_newlines_match_on_readback(self):
        self.script({"mode": "auto", "text": self.LITERAL})
        mid = self.aming_says("两件事看一下")
        self.tick()
        self.assertEqual([c["stdin"] for c in self.user_sends()], [self.RESTORED])
        self.assertEqual([m["text"] for m in self.world.replies_to(mid)], [self.RESTORED])
        self.assertEqual(self.outbox_states(), ["sent"])  # 读回一致才是 sent，不一致会是 sent_unverified 并锁会话
        self.assertFalse(self.locked())

    def test_restored_newlines_match_on_reconcile(self):
        self.script({"mode": "auto", "text": self.LITERAL})
        mid = self.aming_says("两件事看一下")
        self.world.set_fault("send_timeout_but_persisted", 1)
        self.tick()
        self.assertEqual(self.outbox_states(), ["unknown"])
        self.tick()
        self.assertEqual(self.outbox_states(), ["sent"])
        self.assertFalse(self.locked())
        self.assertEqual([m["text"] for m in self.world.replies_to(mid)], [self.RESTORED])

    def test_timeout_but_persisted_locks_then_reconciles(self):
        mid = self.aming_says("在吗")
        self.world.set_fault("send_timeout_but_persisted", 1)
        self.tick()
        self.assertEqual(self.outbox_states(), ["unknown"])
        self.assertTrue(self.locked())
        self.aming_says("还在吗")
        self.tick()
        self.assertEqual(self.outbox_states()[0], "sent")
        self.assertFalse(self.locked())
        self.assertEqual(len(self.world.replies_to(mid)), 1)
        self.tick()
        self.assertEqual(len([c for c in self.user_sends() if c["flags"]["--message-id"] == mid]), 1)

    def test_timeout_not_persisted_never_resent_then_not_found(self):
        mid = self.aming_says("在吗")
        self.world.set_fault("send_timeout_not_persisted", 1)
        self.tick()
        for _ in range(3):
            self.tick(advance=300)
        self.assertEqual(len(self.user_sends()), 1)
        self.assertEqual(self.outbox_states(), ["not_found"])
        self.assertFalse(self.locked())
        d = self.drafts("not_found")
        self.assertEqual(len(d), 1)
        self.assertIn("先在飞书里看一眼", d[0]["note"])
        self.assertEqual(len(self.notices("not_found")), 1)
        self.assertEqual(self.world.replies_to(mid), [])

    def test_partial_reads_keep_lock_notify_once_then_unlock_not_sent(self):
        mid = self.aming_says("在吗")
        self.world.set_fault("send_timeout_not_persisted", 1)
        self.tick()
        self.world.set_fault("list_partial")
        for _ in range(5):
            self.tick(advance=1800)
        self.assertTrue(self.locked())
        self.assertEqual(len(self.user_sends()), 1)
        self.assertEqual(len(self.notices("lock_2h")), 1)
        self.world.clear_faults()
        self.assertEqual(_quiet_cli("unlock", self.aming, "--not-sent"), 0)
        self.tick()
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)
        keys = {c["flags"]["--idempotency-key"] for c in self.user_sends()}
        self.assertEqual(len(keys), 2)  # 重新起草用的是新幂等键

    def test_crash_after_intent_not_resent(self):
        mid = self.aming_says("在吗")
        with mock.patch.dict(os.environ, {"STANDIN_TEST_CRASH_AT": "after_intent"}):
            with self.assertRaises(outbox.CrashForTest):
                self.tick()
        self.assertEqual(self.outbox_states(), ["pending"])
        for _ in range(4):
            self.tick(advance=300)
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(self.outbox_states(), ["not_found"])
        self.assertEqual(self.world.replies_to(mid), [])

    def test_delayed_visibility_unknown_then_sent(self):
        mid = self.aming_says("在吗")
        self.world.set_fault("delayed_visibility", 2)
        self.tick()
        self.assertEqual(self.outbox_states(), ["sent_unverified"])
        self.assertTrue(self.locked())
        self.world.clear_faults()
        self.tick()
        self.tick()
        self.assertEqual(self.outbox_states(), ["sent"])
        self.assertFalse(self.locked())
        self.assertEqual(len(self.user_sends()), 1)
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_strangers_and_group_mentions_only_notify(self):
        stranger = self.world.add_p2p("ou_fake_x", "路人")
        self.world.post(stranger, "ou_fake_x", "你好，请问……")
        grp = self.world.add_group("oc_fake_grp", "项目群", ["ou_fake_aming"])
        self.world.post(grp, "ou_fake_aming", "@小周 看一下", mentions=[OWNER_ID])
        self.tick()
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(self.agent_calls(), [])
        self.assertEqual(len(self.notices("other_chat")), 1)
        self.assertEqual(len(self.notices("group_at")), 1)

    def test_wrong_chat_refused(self):
        self.script({"mode": "wrong_chat"})
        mid = self.aming_says("在吗")
        _, out = self.tick()
        self.assertIn("wrong_chat", out)
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(self.status(mid), "new")  # 本批算失败，退避后重来

    def test_owner_replied_during_wait(self):
        cfg = self.write_config(reply__allow=self.aming, owner_aware__wait_for_owner_s="120")
        mid = self.aming_says("在吗")
        self.tick(cfg=cfg)
        self.world.owner_says(self.aming, "我在，稍等")
        self.tick(cfg=cfg)
        self.tick(cfg=cfg)
        self.assertEqual(self.agent_calls(), [])
        self.assertEqual(self.status(mid), "yielded")
        self.assertEqual(self.user_sends(), [])

    def test_owner_replied_while_worker_runs(self):
        mid = self.aming_says("在吗")
        real = worker.run_batch

        def owner_speaks_meanwhile(*a, **k):
            self.world.owner_says(self.aming, "我来回")
            return real(*a, **k)
        with mock.patch.object(worker, "run_batch", owner_speaks_meanwhile):
            _, out = self.tick()
        self.assertIn("owner_replied", out)
        self.assertEqual(self.status(mid), "yielded")
        self.assertEqual(self.user_sends(), [])

    def test_secret_in_text_becomes_draft(self):
        self.script({"mode": "secret"})
        mid = self.aming_says("服务地址发我一下")
        self.tick()
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(len(self.drafts("text_secret")), 1)
        self.assertEqual(self.status(mid), "drafted")

    def test_stop_and_start_from_bot_chat(self):
        self.world.owner_commands_bot("停")
        self.tick()
        self.assertTrue(os.path.exists(self.cfg.stop_path))
        mid = self.aming_says("在吗")
        self.tick()
        self.tick()
        self.assertEqual(self.agent_calls(), [])
        self.assertEqual(self.user_sends(), [])
        self.assertTrue(any("已停" in c["stdin"] for c in self.bot_sends()))  # 回执照发给机主
        self.world.owner_commands_bot("开")
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_stop_checked_again_before_send(self):
        mid = self.aming_says("在吗")
        real = worker.run_batch

        def stop_meanwhile(*a, **k):
            self.world.owner_commands_bot("停")
            self.advance(31)  # 发送前距上次读口令已满 30 秒，会再读一次
            return real(*a, **k)
        with mock.patch.object(worker, "run_batch", stop_meanwhile):
            _, out = self.tick()
        self.assertIn("stopped", out)
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(self.drafts()[0]["reason_code"], "stopped")
        self.assertEqual(self.status(mid), "drafted")

    def test_one_source_failing_does_not_block_others(self):
        hong = self.world.add_p2p("ou_fake_ahong", "阿红")
        cfg = self.write_config(reply__allow="%s, %s" % (self.aming, hong), owner_aware__wait_for_owner_s="0")
        self.world.set_fault_for("list_error_for", self.aming, True)
        a = self.aming_says("在吗")
        h = self.world.post(hong, "ou_fake_ahong", "在吗")
        self.tick(cfg=cfg)
        self.assertEqual(len(self.world.replies_to(h)), 1)
        self.assertIsNone(self.status(a))
        cur = self.rows("SELECT * FROM cursors WHERE source = ?", "chat:" + self.aming)[0]
        self.assertEqual(cur["fail_count"], 1)
        self.world.clear_faults()
        self.tick(cfg=cfg)
        self.assertEqual(len(self.world.replies_to(a)), 1)

    def test_cursor_older_than_24h_only_notifies(self):
        self.tick()
        self.advance(30 * 3600)
        old = self.world.post(self.aming, AMING, "很早的消息", ts=self.clock.now() - 25 * 3600)
        self.tick(advance=0)
        self.assertIsNone(self.status(old))
        self.assertEqual(self.agent_calls(), [])
        self.assertEqual(len([n for n in self.notices("truncated") if self.aming in n["text"]]), 1)

    def test_worker_timeout_kills_group_counts_attempt(self):
        pid_file = os.path.join(self.tmp, "pids")
        self.script({"mode": "hang", "grandchild": True, "ignore_term": True, "pid_file": pid_file})
        mid = self.aming_says("在吗")
        for n, limit, advance, status in ((1, 10, 60, "new"), (2, 120, 601, "failed")):
            self.cfg.agent.timeout_s = limit
            with mock.patch.object(worker, "KILL_GRACE_S", 1):
                self.tick(advance=advance)
            self.assertEqual((self.attempts(mid), self.status(mid)), (n, status))
            pids = read_pids(pid_file)
            if pids:  # 机器太慢、10 秒还没挂住时，才会多给时间再派一次
                break
        self.assertEqual(len(pids), 2)
        self.assertTrue(all(gone(p) for p in pids))
        self.assertIsNone(store.get_meta(self.db, "runtime_unavailable_until"))
        self.assertEqual({r[0] for r in self.rows("SELECT outcome FROM runs")}, {"timeout"})

    def test_not_logged_in_marks_unavailable_once(self):
        self.script({"mode": "not_logged_in"})
        mid = self.aming_says("在吗")
        self.tick()
        self.assertEqual(self.attempts(mid), 0)
        self.assertGreater(float(store.get_meta(self.db, "runtime_unavailable_until")), self.clock.now())
        self.tick()
        self.tick()
        self.assertEqual(len(self.agent_calls()), 1)  # 30 分钟内不再派
        self.assertEqual(len([n for n in self.notices("alert") if "不可用" in n["text"]]), 1)

    def test_attempts_exhausted_reports_to_owner(self):
        self.script({"mode": "garbage"})
        mid = self.aming_says("在吗")
        self.tick()
        self.tick(advance=601)
        self.assertEqual(self.status(mid), "failed")
        self.assertEqual(len(self.notices("worker_failed")), 1)
        self.assertEqual(self.user_sends(), [])

    def test_small_talk_skipped_without_worker(self):
        mid = self.aming_says("收到")
        self.tick()
        self.assertEqual(self.status(mid), "skipped")
        self.assertEqual(self.agent_calls(), [])

    def test_commitment_goes_to_owner(self):
        self.script({"mode": "auto", "text": "好的，明天下午三点开会，我答应你。"})
        mid = self.aming_says("明天能开会吗")
        self.tick()
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(len(self.drafts("needs_owner")), 1)
        self.assertEqual(self.status(mid), "escalated")

    def test_escalate_summary_ending_with_full_stop_has_one(self):
        mid = self.aming_says("下周哪天方便")
        self.script({"mode": "json", "output": {"actions": [{"type": "escalate", "to": mid, "covers": [],
                                                             "summary": "要你定时间。", "suggest": "回周四下午"}]}})
        self.tick()
        text = self.notices("escalate")[0]["text"]
        self.assertIn("要你定时间。建议：回周四下午", text)
        self.assertNotIn("。。", text)

    def test_wrapper_that_turns_sends_into_dry_runs_never_counts_as_sent(self):
        # 命令行外面套了只读壳：写命令都被改成 --dry-run，回执 ok true、dry_run true、data.message_id 是被回复的那条
        real = larkmod.default_runner
        def shell(argv, stdin, env, timeout):
            if any(a in argv for a in ("+messages-reply", "+messages-send")) and "--dry-run" not in argv:
                argv = argv + ["--dry-run"]
            return real(argv, stdin, env, timeout)
        larkmod.default_runner = shell
        self.addCleanup(setattr, larkmod, "default_runner", real)
        mid = self.aming_says("周五的会改到几点？")
        self.tick()
        self.assertEqual(self.world.replies_to(mid), [])
        self.assertEqual(self.outbox_states(), ["failed"])
        self.assertNotIn("sent", self.outbox_states())
        self.assertFalse(self.locked())
        self.assertEqual(len(self.drafts("send_failed")), 1)
        self.assertFalse(self.rows("SELECT 1 FROM notices WHERE state = 'sent'"))  # 机器人私信的演练回执也不算发出

    def test_verbose_tick_says_whether_others_were_read(self):
        _, out = self.tick()
        self.assertIn("白名单外私聊和群里 @我：本轮读了；每 300 秒读一次", out)
        _, out = self.tick()
        self.assertIn("本轮没读", out)

    def test_lark_auth_expired_stops_dispatch_and_alerts_once(self):
        self.world.set_fault("auth_expired")
        self.aming_says("在吗")
        self.tick()
        self.tick()
        self.assertEqual(self.agent_calls(), [])
        self.assertEqual(len([n for n in self.notices("alert") if "飞书" in n["text"]]), 1)
        self.world.clear_faults()
        self.tick()
        self.assertEqual(len(self.user_sends()), 1)


class Disclosure(TickCase):
    config = {"reply__disclose": "first"}

    def test_first_mode_only_first_reply_in_12h(self):
        # 中间那条要有内容：六小时里第二句「不在、回来会看」不会再发（见 test_repeat）
        self.script(*({"mode": "auto", "text": t} for t in ("小周暂时不在，回来后会看。", "第二件事照上次的办法做。", "小周暂时不在，回来后会看。")))
        a = self.aming_says("第一件事")
        self.tick()
        self.advance(3600)
        b = self.aming_says("第二件事")
        self.tick()
        self.assertTrue(self.world.replies_to(a)[0]["text"].startswith(PREFIX))
        self.assertFalse(self.world.replies_to(b)[0]["text"].startswith(PREFIX))
        self.advance(13 * 3600)
        c = self.aming_says("第三件事")
        self.tick()
        self.assertTrue(self.world.replies_to(c)[0]["text"].startswith(PREFIX))

    def test_off_needs_explicit_ack(self):
        with self.assertRaises(config.ConfigError):
            self.write_config(reply__disclose="off")
        cfg = self.write_config(reply__allow=self.aming, reply__disclose="off", reply__disclose_off_ack="I_UNDERSTAND",
                                owner_aware__wait_for_owner_s="0")
        mid = self.aming_says("在吗")
        self.tick(cfg=cfg)
        self.assertFalse(self.world.replies_to(mid)[0]["text"].startswith(PREFIX))


class Context(TickCase):
    """工人看得到双方的对话：派工人前现读会话，机主和助手的话标明身份，只当数据、不入库、不成批。"""

    def prompts_of_next_tick(self, **kw):
        seen, real = [], worker.run_batch

        def capture(cfg, db, clock, batch, prompt):
            seen.append(prompt)
            return real(cfg, db, clock, batch, prompt)
        with mock.patch.object(worker, "run_batch", capture):
            _, out = self.tick(**kw)
        return seen, out

    def ctx_lines(self, prompt):
        tag = re.search(r"<<<CTX-([0-9a-f]+)>>>", prompt).group(1)
        body = prompt.split("<<<CTX-%s>>>\n" % tag, 1)[1].split("<<<BATCH-%s>>>" % tag, 1)[0]
        return [json.loads(x) for x in body.split("\n") if x]

    def test_worker_sees_both_sides_in_order(self):
        first = self.aming_says("周五的会还开吗")
        self.tick()
        self.assertEqual(len(self.world.replies_to(first)), 1)
        self.advance(60)
        self.world.owner_says(self.aming, "照常开，三点，我会到")
        self.advance(60)
        self.world.owner_says(self.aming, "收到")  # 机主的小词也不入库、不触发什么
        self.tick()
        self.assertEqual(self.agent_calls()[1:], [])  # 只有机主说话：不派工人
        self.advance(60)
        second = self.aming_says("那我叫上阿红？")
        prompts, out = self.prompts_of_next_tick()
        self.assertEqual(len(prompts), 1)
        lines = self.ctx_lines(prompts[0])
        self.assertEqual([r["who"] for r in lines], ["peer", "standin", "owner", "owner"])
        self.assertEqual([r["text"] for r in lines][2:], ["照常开，三点，我会到", "收到"])
        self.assertTrue(lines[1]["text"].startswith(PREFIX))
        self.assertEqual([r["id"] for r in self.rows("SELECT id FROM messages ORDER BY ts")], [first, second])
        self.assertEqual(len(self.world.replies_to(second)), 1)
        for name in os.listdir(self.cfg.logs_dir):  # 日志不记正文
            with open(os.path.join(self.cfg.logs_dir, name), encoding="utf-8") as f:
                self.assertNotIn("我会到", f.read())

    def test_action_citing_owner_line_is_foreign(self):
        own = self.world.owner_says(self.aming, "我先说一句")
        self.advance(180)
        mid = self.aming_says("那后来呢")
        self.script({"mode": "json", "output": {"actions": [
            {"type": "reply", "to": own, "covers": [mid], "text": "好的"}]}})
        self.tick()
        self.assertEqual(self.rows("SELECT outcome FROM runs")[0][0], "bad_output")
        self.assertEqual(self.user_sends(), [])
        self.assertEqual((self.status(mid), self.attempts(mid)), ("new", 1))
        self.assertIsNone(self.status(own))

    def test_owner_spoke_after_scan_yields_without_worker(self):
        mid = self.aming_says("在吗")
        real = scan.scan

        def owner_speaks_after_scan(*a, **k):
            r = real(*a, **k)
            self.world.owner_says(self.aming, "我在")
            return r
        with mock.patch.object(scan, "scan", owner_speaks_after_scan):
            _, out = self.tick()
        self.assertIn("让路", out)
        self.assertEqual(self.agent_calls(), [])
        self.assertEqual(self.status(mid), "yielded")
        self.assertEqual(self.user_sends(), [])

    def test_read_failure_falls_back_to_peer_messages(self):
        old = self.aming_says("周五的会还开吗")
        self.tick()
        self.world.owner_says(self.aming, "照常开")
        self.advance(60)
        mid = self.aming_says("几点？")
        real = self.lk.list_messages

        def no_desc(chat_id, *a, **k):
            if k.get("order") == "desc":
                return larkmod.LarkResult(larkmod.UNKNOWN, reason="timeout")
            return real(chat_id, *a, **k)
        with mock.patch.object(self.lk, "list_messages", no_desc):
            prompts, out = self.prompts_of_next_tick()
        self.assertIn("没读到最近的聊天记录", out)
        self.assertEqual([(r["id"], r["who"]) for r in self.ctx_lines(prompts[0])], [(old, "peer")])
        self.assertEqual(len(self.world.replies_to(mid)), 1)


class Guards(TickCase):
    def test_busy_when_another_tick_holds_lock(self):
        with store.tick_lock(self.cfg.state_dir):
            rc, out = self.tick()
        self.assertEqual((rc, out.strip()), (0, "BUSY"))

    def test_broken_db_stops_and_uses_local_fallback(self):
        self.db.close()
        with open(self.cfg.db_path, "r+b") as f:
            f.write(b"this is not a database" * 100)
        for ext in ("-wal", "-shm"):
            if os.path.exists(self.cfg.db_path + ext):
                os.remove(self.cfg.db_path + ext)
        rc, out = self.tick()
        self.assertEqual(rc, 2)
        self.assertEqual(len(self.fallbacks), 1)
        self.assertEqual(self.world.send_calls(), [])

    def test_missing_db_is_not_recreated(self):
        self.db.close()
        for ext in ("", "-wal", "-shm"):
            if os.path.exists(self.cfg.db_path + ext):
                os.remove(self.cfg.db_path + ext)
        rc, _ = self.tick()
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(self.cfg.db_path))

    def test_cli_approve_concurrent_with_tick_sends_at_most_once(self):
        store.record_mode(self.db, "notify", self.clock.now(), "test")
        mid = self.aming_says("在吗")
        self.tick()
        did = self.drafts()[0]["id"]
        results = []

        def approve():
            results.append(_quiet_cli("approve", str(did)))
        t = threading.Thread(target=approve)
        with mock.patch.dict(os.environ, {"STANDIN_TEST_NOW": repr(self.clock.now())}):
            t.start()
            self.tick(advance=0)
            t.join()
            for _ in range(3):
                self.tick()
        self.assertEqual(results, [0])
        self.assertEqual(len(self.world.replies_to(mid)), 1)
        self.assertEqual(len(self.user_sends()), 1)

    def test_stop_command_terminates_running_worker(self):
        fifo = make_ready(self.tmp, "ready")
        pid_file = os.path.join(self.tmp, "pids")
        self.script({"mode": "hang", "ready_fifo": fifo, "pid_file": pid_file})
        self.aming_says("在吗")
        th = threading.Thread(target=self.tick)
        th.start()
        wait_ready(fifo)  # 工人挂住了
        with mock.patch.dict(os.environ, {"STANDIN_TEST_NOW": repr(self.clock.now())}):
            self.assertEqual(_quiet_cli("stop"), 0)
        th.join(180)
        self.assertFalse(th.is_alive())
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(self.rows("SELECT outcome FROM runs")[0][0], "killed")
        self.assertEqual(self.rows("SELECT attempts FROM messages")[0][0], 0)



class RunLoop(TickCase):
    """前台循环 ./standin run：一轮接一轮、不叠加，每轮一行摘要，SIGINT / SIGTERM 干净退出。"""

    def run_loop(self, **kw):
        out = io.StringIO()
        rc = loop.run(self.cfg, self.clock, self.lk, out=out, **kw)
        return rc, out.getvalue().splitlines()

    def test_one_summary_line_per_round(self):
        self.cfg.standin.tick_interval_s = 0
        mid = self.aming_says("周五的会改到几点？")
        rc, lines = self.run_loop(rounds=2)
        self.assertEqual(rc, 0)
        self.assertEqual(len(lines), 3)  # 开头一行说明，之后每轮一行
        self.assertIn("第 1 轮：新消息 1 条，派工人 1 批，发送 1 条", lines[1])
        self.assertIn("第 2 轮：新消息 0 条，派工人 0 批", lines[2])
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_round_skipped_while_another_tick_holds_lock(self):
        with store.tick_lock(self.cfg.state_dir):
            rc, lines = self.run_loop(rounds=1)
        self.assertEqual(rc, 0)
        self.assertIn("另一轮 tick 正在跑", lines[-1])

    @unittest.skipIf(os.name == "nt", "POSIX signal delivery test")
    def test_sigint_while_waiting_exits_cleanly(self):
        before, real = signal.getsignal(signal.SIGINT), loop.tick
        t = threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGINT))

        def tick_then_signal(*a, **k):  # 第一轮跑完再计时：早了处理函数还没装上，信号会打断整套测试
            try:
                return real(*a, **k)
            finally:
                t.start()
        with mock.patch.object(loop, "tick", tick_then_signal):
            rc, lines = self.run_loop()  # 间隔 60 秒：信号到的时候正在等下一轮
        t.join()
        self.assertEqual(rc, 0)
        self.assertEqual(len([x for x in lines if "轮：" in x]), 1)
        self.assertIn("已退出", lines[-1])
        self.assertIs(signal.getsignal(signal.SIGINT), before)  # 处理函数还原了

    @unittest.skipIf(os.name == "nt", "POSIX SIGTERM signal delivery test")
    def test_sigterm_kills_running_worker_and_exits(self):
        fifo, pid_file = os.path.join(self.tmp, "ready"), os.path.join(self.tmp, "pids")
        os.mkfifo(fifo)
        self.script({"mode": "hang", "grandchild": True, "ready_fifo": fifo, "pid_file": pid_file})
        mid = self.aming_says("在吗")
        proc = subprocess.Popen([sys.executable, ENTRY, "run"], env=self.subprocess_env(), cwd=self.tmp,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            wait_ready(fifo)  # 工人挂住了
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=180)
        finally:
            if proc.poll() is None:
                proc.kill()
        self.assertEqual(proc.returncode, 0, err)
        self.assertIn("第 1 轮：", out)
        self.assertIn("已退出", out)
        with open(pid_file) as f:
            self.assertTrue(all(gone(int(p)) for p in f.read().split()))
        self.assertEqual(self.rows("SELECT outcome FROM runs")[0][0], "killed")
        self.assertEqual((self.status(mid), self.attempts(mid)), ("new", 0))  # 不计次，下一轮重来
        self.assertEqual(self.user_sends(), [])

    def test_signal_after_drafting_keeps_reply_as_stopped_draft(self):
        # 信号到的时候这一批的回复已经起草好了：不再发出，存成草稿（拒绝码 stopped），和 ./standin stop 一样
        cancel, real = threading.Event(), worker.run_batch

        def then_signal(*a, **k):
            r = real(*a, **k)
            cancel.set()
            return r
        mid = self.aming_says("周五的会改到几点？")
        self.advance(60)
        with mock.patch.object(worker, "run_batch", then_signal):
            loop.tick(self.cfg, self.clock, self.lk, out=io.StringIO(), cancel=cancel)
        self.assertEqual(self.user_sends(), [])
        self.assertEqual([d["reason_code"] for d in self.drafts()], ["stopped"])
        self.assertEqual(self.status(mid), "drafted")

    def test_signal_before_approved_draft_is_sent_keeps_it_unsent(self):
        store.record_mode(self.db, "notify", self.clock.now(), "test")
        self.aming_says("周五的会改到几点？")
        self.tick()
        did = self.drafts()[0]["id"]
        outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        cancel = threading.Event()
        cancel.set()
        self.advance(60)
        loop.tick(self.cfg, self.clock, self.lk, out=io.StringIO(), cancel=cancel)
        self.assertEqual(self.user_sends(), [])
        self.assertEqual(tuple(self.rows("SELECT state, note FROM approvals")[0]), ("refused", "stopped"))

    @unittest.skipIf(os.name == "nt", "POSIX SIGINT signal delivery test")
    def test_sigint_with_one_reply_drafted_and_one_worker_hanging_sends_nothing(self):
        fifo, pid_file = os.path.join(self.tmp, "ready"), os.path.join(self.tmp, "pids")
        os.mkfifo(fifo)
        hong = self.world.add_p2p("ou_fake_ahong", "阿红")
        self.write_config(reply__allow="%s, %s" % (self.aming, hong), owner_aware__wait_for_owner_s="0",
                          agent__parallel="1")
        self.script({"mode": "auto", "text": "三点"},
                    {"mode": "hang", "grandchild": True, "ready_fifo": fifo, "pid_file": pid_file})
        self.aming_says("周五的会改到几点？")
        self.world.post(hong, "ou_fake_ahong", "周六呢？")
        proc = subprocess.Popen([sys.executable, ENTRY, "run"], env=self.subprocess_env(), cwd=self.tmp,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            wait_ready(fifo)  # 第一批已经起草好，第二批挂住了
            proc.send_signal(signal.SIGINT)
            out, err = proc.communicate(timeout=180)
        finally:
            if proc.poll() is None:
                proc.kill()
        self.assertEqual(proc.returncode, 0, err)
        self.assertIn("发送 0 条", out)
        self.assertEqual(self.user_sends(), [])
        self.assertEqual([d["reason_code"] for d in self.drafts()], ["stopped"])
        with open(pid_file) as f:
            self.assertTrue(all(gone(int(p)) for p in f.read().split()))

    def test_repeated_round_errors_alert_owner_once(self):
        self.cfg.standin.tick_interval_s = 0
        with mock.patch.object(loop, "_locked_tick", side_effect=RuntimeError("坏了 token=abcdef123456")), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            rc, lines = self.run_loop(rounds=5)
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.fallbacks), 1)
        self.assertIn("连续 3 轮出错", self.fallbacks[0])
        self.assertIn("Traceback", err.getvalue())
        self.assertNotIn("abcdef123456", "\n".join(lines) + err.getvalue() + self.fallbacks[0])
