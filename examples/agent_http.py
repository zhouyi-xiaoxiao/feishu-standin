#!/usr/bin/env python3
"""把 standin 的提示词发给任意 OpenAI 兼容的 chat completions 接口，把模型的回答原样写到标准输出。

配置（standin.ini）：
    [agent]
    runtime = command
    command = python3 /绝对路径/examples/agent_http.py
    env_passthrough = STANDIN_AGENT_BASE_URL STANDIN_AGENT_API_KEY STANDIN_AGENT_MODEL

环境变量：
    STANDIN_AGENT_BASE_URL  接口地址，到 /v1 这一级，例如 https://api.example.com/v1（会在后面接 /chat/completions）
    STANDIN_AGENT_API_KEY   密钥（以 Authorization: Bearer 发出；不写日志、不回显）
    STANDIN_AGENT_MODEL     型号名
    STANDIN_AGENT_TIMEOUT_S 可选，单次请求超时秒数，默认 120

这个接法没有读文件的工具：knowledge_dir 用不上，背景只来自提示词里带的那几层。
出错时退出码非 0，标准错误里一句话原因（不带密钥、不带请求体）。不跟随重定向。只用标准库。
"""

import json
import os
import socket
import sys
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向：跟随时 urllib 会把 Authorization 头带到新地址（哪怕换了主机或降成 http）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect", headers, fp)


def fail(why):
    sys.stderr.write("agent_http: %s\n" % why)
    return 1


def main():
    for s in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure") and (s.encoding or "").lower().replace("_", "-") != "utf-8":
            s.reconfigure(encoding="utf-8", errors="replace")
    base = os.environ.get("STANDIN_AGENT_BASE_URL", "").strip().rstrip("/")
    key = os.environ.get("STANDIN_AGENT_API_KEY", "").strip()
    model = os.environ.get("STANDIN_AGENT_MODEL", "").strip()
    missing = [n for n, v in (("STANDIN_AGENT_BASE_URL", base), ("STANDIN_AGENT_API_KEY", key),
                              ("STANDIN_AGENT_MODEL", model)) if not v]
    if missing:
        return fail("缺环境变量 %s（记得写进 [agent] env_passthrough）" % " ".join(missing))
    if not base.startswith(("https://", "http://")):
        return fail("STANDIN_AGENT_BASE_URL 要以 https:// 或 http:// 开头")
    try:
        timeout = float(os.environ.get("STANDIN_AGENT_TIMEOUT_S") or 120)
    except ValueError:
        return fail("STANDIN_AGENT_TIMEOUT_S 不是数字")
    prompt = sys.stdin.read()
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
    req = urllib.request.Request(base + "/chat/completions", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            return fail("接口返回重定向（HTTP %d），不跟随：把 STANDIN_AGENT_BASE_URL 改成最终地址" % e.code)
        return fail("接口返回 HTTP %d" % e.code)
    except (socket.timeout, TimeoutError):
        return fail("请求超时（%g 秒）" % timeout)
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return fail("请求超时（%g 秒）" % timeout)
        return fail("连不上接口（%s）" % type(reason).__name__)
    except OSError as e:
        return fail("请求失败（%s）" % type(e).__name__)
    try:
        text = json.loads(raw.decode("utf-8"))["choices"][0]["message"]["content"]
    except (ValueError, UnicodeDecodeError):
        return fail("接口返回的不是 JSON")
    except (KeyError, IndexError, TypeError):
        return fail("接口返回里没有 choices[0].message.content")
    if not isinstance(text, str) or not text.strip():
        return fail("模型的回答是空的")
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
