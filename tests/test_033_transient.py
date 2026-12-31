import os
import subprocess
import sys
import time
import unittest

from base import ROOT
from standin import runtimes, worker
from tickkit import TickCase

DROP = {"mode": "exit", "code": 1, "stderr": "API Error: 502 Bad Gateway"}
CUT = {"mode": "exit", "code": 1, "stderr": "stream disconnected before completion"}
BAD = {"mode": "json", "output": "对不起，刚才 network error，connection closed"}


class TransientRetry(TickCase):
    def test_a_short_outage_does_not_use_up_the_attempts(self):
        self.script(DROP, CUT, {"mode": "auto"})
        mid = self.aming_says("在吗")
        self.tick()
        self.tick(advance=601)
        self.assertEqual((self.status(mid), self.attempts(mid)), ("new", 0))
        self.tick(advance=601)  # 第二次断线要等 20 分钟
        self.assertEqual(self.status(mid), "new")
        self.tick(advance=601)
        self.assertEqual(self.status(mid), "replied")
        self.assertEqual(self.notices("worker_failed"), [])

    def test_four_in_a_row_end_at_the_owner(self):
        self.script(DROP)
        mid = self.aming_says("在吗")
        self.tick()
        for advance in (601, 1201):
            self.tick(advance=advance)
        self.assertEqual(self.status(mid), "new")
        self.tick(advance=2401)
        self.assertEqual(self.status(mid), "failed")
        self.assertEqual(len(self.notices("worker_failed")), 1)
        self.tick(advance=9000)
        self.assertEqual(self.rows("SELECT count(*) FROM runs")[0][0], 4)

    def test_an_outage_before_the_last_good_run_is_not_counted(self):
        self.script(DROP, DROP, DROP, {"mode": "auto"}, DROP, {"mode": "auto", "text": "模板在共享盘第二层。"})
        self.aming_says("在吗")
        self.tick()
        for advance in (601, 1201, 2401):
            self.tick(advance=advance)
        mid = self.aming_says("还有一件事想问你")
        self.tick()
        self.assertEqual(self.status(mid), "new")
        self.tick(advance=601)
        self.assertEqual(self.status(mid), "replied")

    def test_the_same_words_in_a_normal_exit_are_a_malformed_answer(self):
        self.script(BAD)
        mid = self.aming_says("在吗")
        self.tick()
        self.assertEqual(self.attempts(mid), 1)
        self.tick(advance=601)
        self.assertEqual(self.status(mid), "failed")

    def test_other_wordings_do_not_use_up_the_attempts_either(self):
        self.script(*[{"mode": "exit", "code": 1, "stderr": t} for t in ("502", "read ECONNRESET", "网络断线了，请稍后再试")],
                    {"mode": "auto"})
        mid = self.aming_says("在吗")
        self.tick()
        for advance in (601, 1201):
            self.tick(advance=advance)
        self.assertEqual((self.status(mid), self.attempts(mid)), ("new", 0))
        self.tick(advance=2401)
        self.assertEqual(self.status(mid), "replied")

    def test_what_the_other_person_wrote_is_not_an_outage(self):
        """codex 会把整份提示词回显到 stderr：对方消息里的「断线了」「502」不能当成断线。"""
        mid = self.aming_says("我这边断线了，页面报 HTTP 502，connection reset")
        real = worker._spawn_and_wait

        def echo(cfg, db, spec, prompt, run_id):
            res = real(cfg, db, spec, prompt, run_id)
            res.stderr = "--------\nuser\n%s\n%s" % (prompt, res.stderr)
            return res
        self.addCleanup(setattr, worker, "_spawn_and_wait", real)
        worker._spawn_and_wait = echo
        self.script({"mode": "exit", "code": 1, "stderr": "ERROR: something else"}, CUT)
        self.tick()
        self.assertEqual((self.status(mid), self.attempts(mid)), ("new", 1))
        self.tick(advance=601)  # 真断线照样认得出
        self.assertEqual((self.status(mid), self.attempts(mid)), ("new", 1))


class Wording(unittest.TestCase):
    def test_outages(self):
        for want, texts in {
            "http_502": ("502", "\n 502 \n", "HTTP/1.1 502", "HTTP 502", "API Error: 502 <html>", "接口返回HTTP 502", "状态码：502",
                         "unexpected status 502 Bad Gateway", "502 网关错误", "502：错误网关", "502 Server Error: Bad Gateway for url", "502错误\n502"),
            "http_503": ("503", "status code: 503", "503 服务不可用", "接口报 503，服务暂时不可用", "503 Service Temporarily Unavailable",
                         "exceeded retry limit, last status: 503 Service Unavailable"),
            "http_504": ("504", "HTTP/2 504", "504 网关超时", "504 Gateway Time-out"),
            "disconnected": (
                "ECONNRESET", "read ECONNRESET", "connect ETIMEDOUT 192.0.2.1:443", "getaddrinfo ENOTFOUND api.example.com",
                "ConnectionResetError: [Errno 54] Connection reset by peer", "API Error: Connection error.",
                "API Error: Unable to connect to API (ConnectionRefused)", "Unable to connect to API. Check your internet connection",
                "Connection lost mid-response", "stream disconnected before completion", "stream closed before response.completed",
                "error sending request for url (https://api.example.com/)", "socket hang up", "Network is unreachable",
                "agent_http: 连不上接口（ConnectionResetError）", "agent_http: 连不上接口（gaierror）",
                "agent_http: 请求失败（RemoteDisconnected）", "断线", "网络断开了", "连接被重置", "连接已中断", "连接超时",
                "curl: (7) Failed to connect to api.example.com port 443", "Could not connect to server", "couldn't connect to host",
                "Cannot connect to host api.example.com:443", "openai.APIConnectionError: Connection error.",
                "requests.exceptions.ConnectionError: Max retries exceeded", "agent_http: 连不上接口（OSError）",
                "无法连接到接口", "连接失败", "连接不上", "网络连接失败"),
        }.items():
            for text in texts:
                self.assertEqual(runtimes.transient_reason("", text), want, text)
                self.assertEqual(runtimes.transient_reason(text, ""), want, text)

    def test_ordinary_failures(self):
        for text in ("", "HTTP 500 internal error", "error 404 not found", "processed 502 rows", "port 5020", "code: 5021",
                     '{"type":"result","is_error":true,"duration_ms":502,"num_turns":503,"result":"boom"}', '  "duration_ms": 502,',
                     "ValueError: 502x", "Request timed out", "agent_http: 请求超时（120 秒）",  # 答得太慢，和工人超时一样算普通失败
                     "Unable to connect to API: SSL certificate verification failed",  # 证书不对，等也等不好
                     "agent_http: 连不上接口（SSLCertVerificationError）", "Killed: 9",
                     "Failed to connect: certificate has expired", "无法连接：证书不受信任"):
            self.assertIsNone(runtimes.transient_reason("", text), text)

    def test_only_the_echoed_prompt_is_left_out(self):
        """去掉的是整段回显，不是凡是和提示词某一行相同的都去掉：备注里正好有一行 ECONNRESET，真报错照样认。"""
        prompt = "备注\nECONNRESET\n502\n对方：断线了\n"
        self.assertIsNone(runtimes.transient_reason("", "user\n" + prompt + "\nERROR: boom", prompt))
        self.assertIsNone(runtimes.transient_reason("", ("user\n" + prompt + "\nERROR: boom").replace("\n", "\r\n"), prompt))
        self.assertEqual(runtimes.transient_reason("", "ECONNRESET", prompt), "disconnected")
        self.assertEqual(runtimes.transient_reason("", "user\n" + prompt + "\n502\n", prompt), "http_502")

    def test_the_example_agent_with_nothing_listening(self):
        env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
        env.update(STANDIN_AGENT_BASE_URL="http://127.0.0.1:1/v1", STANDIN_AGENT_API_KEY="k", STANDIN_AGENT_MODEL="m",
                   STANDIN_AGENT_TIMEOUT_S="5")
        p = subprocess.run([sys.executable, os.path.join(ROOT, "examples", "agent_http.py")], input=b"hi", env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        err = p.stderr.decode("utf-8")
        self.assertEqual(p.returncode, 1, err)
        self.assertEqual(runtimes.transient_reason("", err), "disconnected", err)

    def test_long_output_is_scanned_quickly(self):
        t0 = time.monotonic()
        for ch in ("\n", " ", "5", "HTTP ", "连接"):
            runtimes.transient_reason(ch * (1_000_000 // len(ch)), "")
        self.assertLess(time.monotonic() - t0, 20)
