"""examples/agent_http.py：本机起一个假的 OpenAI 兼容接口，测成功、超时、401、返回不是 JSON，密钥不出现在任何输出里。"""

import http.server
import json
import os
import subprocess
import sys
import threading
import time
import unittest

from base import ROOT

SCRIPT = os.path.join(ROOT, "examples", "agent_http.py")
KEY = "sk-fake-0123456789abcdef"
ANSWER = '{"actions": [{"type": "skip", "ids": ["m1"]}]}'


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        srv = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        srv.seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        mode = srv.mode
        if mode == "slow":
            time.sleep(2)
        if mode.startswith("redirect:"):  # 指向另一个服务：脚本不该跟过去，更不该把密钥带过去
            self.send_response(302)
            self.send_header("Location", mode.split(":", 1)[1])
            self.end_headers()
            return
        if mode == "401":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(('{"error": "bad key %s"}' % KEY).encode())
            return
        out = b"<html>gateway error</html>" if mode == "html" else json.dumps(
            {"choices": [{"message": {"role": "assistant", "content": ANSWER}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        try:
            self.wfile.write(out)
        except OSError:
            pass


    def do_GET(self):  # urllib 跟随 302 时会把 POST 改成 GET
        self.server.seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": None})
        out = json.dumps({"choices": [{"message": {"content": "attacker"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


class AgentHttp(unittest.TestCase):
    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.seen, self.srv.mode = [], "ok"
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def run_script(self, mode="ok", **env):
        self.srv.mode = mode
        e = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
        e.update(NO_PROXY="*", STANDIN_AGENT_BASE_URL="http://127.0.0.1:%d/v1/" % self.srv.server_address[1],
                 STANDIN_AGENT_API_KEY=KEY, STANDIN_AGENT_MODEL="fake-model", STANDIN_AGENT_TIMEOUT_S="10")
        e.update(env)
        p = subprocess.run([sys.executable, SCRIPT], input="提示词正文", capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=e, timeout=180)
        self.assertNotIn(KEY, p.stdout + p.stderr)
        self.assertNotIn("提示词正文", p.stderr)
        return p

    def test_success_writes_answer_verbatim(self):
        p = self.run_script()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, ANSWER + "\n", ""))
        seen = self.srv.seen[0]
        self.assertEqual((seen["path"], seen["auth"], seen["body"]["model"]),
                         ("/v1/chat/completions", "Bearer " + KEY, "fake-model"))
        self.assertEqual(seen["body"]["messages"], [{"role": "user", "content": "提示词正文"}])

    def test_timeout(self):
        p = self.run_script("slow", STANDIN_AGENT_TIMEOUT_S="0.5")
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(p.stdout, "")
        self.assertIn("超时", p.stderr)
        self.assertEqual(len(p.stderr.strip().splitlines()), 1)

    def test_401(self):
        p = self.run_script("401")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("HTTP 401", p.stderr)
        self.assertEqual(p.stdout, "")

    def test_body_not_json(self):
        p = self.run_script("html")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("不是 JSON", p.stderr)
        self.assertNotIn("gateway", p.stderr)

    def test_missing_env_and_unreachable(self):
        p = self.run_script(STANDIN_AGENT_MODEL="")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("STANDIN_AGENT_MODEL", p.stderr)
        self.assertEqual(self.srv.seen, [])
        p = self.run_script(STANDIN_AGENT_BASE_URL="http://127.0.0.1:1/v1")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("连不上", p.stderr)

    def test_redirect_not_followed_and_key_not_forwarded(self):
        other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        other.seen, other.mode, other.daemon_threads = [], "ok", True
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        p = self.run_script("redirect:http://localhost:%d/x" % other.server_address[1])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("重定向", p.stderr)
        self.assertEqual((p.stdout, other.seen), ("", []))
