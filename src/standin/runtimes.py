"""三种运行时（claude、codex、command）的命令行和「不可用」识别。

管：只用 claude --help 和 codex exec --help 里列出的参数生成命令行、cwd、环境变量白名单；识别明确的不可用信号。
不管：起进程和超时（worker）、权限参数的配置校验（config.dangerous_flags）。
"""

import contextlib, os, re, shlex, shutil, types

# 帮助里没写清楚行为的参数一律不用；提示词走 stdin 不放 argv：进程列表里看得到 argv。
CLAUDE_BASE = ("-p", "--output-format", "json", "--no-session-persistence", "--permission-mode", "dontAsk",
               "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}')
CODEX_BASE = ("exec", "-", "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "-c", "mcp_servers={}")
KNOWLEDGE_TOOLS = "Read,Grep,Glob"  # 只读三件套；没有知识目录时一个工具都不给
ENV_WIN = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
           "HOMEDRIVE", "HOMEPATH", "USERNAME", "PROGRAMDATA", "TEMP", "TMP", "PYTHONUTF8", "PYTHONIOENCODING")
ENV_ALWAYS = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR") + ENV_WIN
ENV_RUNTIME = {"claude": ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"),
               "codex": ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_HOME"), "command": ()}
_CODEX_CFG_RE = re.compile(
    r"^\s*(model_provider|\[model_providers\b|base_url\s*=|chatgpt_base_url\s*=|responses_websockets\w*\s*=|"
    r"wire_api\s*=|env_key\s*=|http_headers\s*=|env_http_headers\s*=|experimental_bearer_token\s*=|oss_provider\s*=)",
    re.M)

def build(cfg, workdir, out_file, dry_run=True, environ=None):
    """返回 Spec(argv, env, cwd, out_file, runtime)；env 只含白名单里实际存在的变量。dry_run 默认按演练算，宁可少做。"""
    a, rt = cfg.agent, cfg.agent.runtime
    if rt == "claude":
        argv = ["claude", *CLAUDE_BASE, "--tools", KNOWLEDGE_TOOLS if a.knowledge_dir else ""]
        argv += [] if a.user_settings else ["--setting-sources", ""]  # 不读用户级设置和全局说明文件（CLAUDE.md）
        argv += ["--model", a.model] if a.model else []
    elif rt == "codex":
        argv = ["codex", *CODEX_BASE] + ([] if a.user_settings else ["--ignore-user-config"]) + ["-C", workdir, "-o", out_file]
        argv += ["-m", a.model] if a.model else []
    else:
        argv = list(a.command)
    argv += list(a.extra_args)
    environ = os.environ if environ is None else environ
    env = {k: environ[k] for k in ENV_ALWAYS + ENV_RUNTIME.get(rt, ()) + tuple(a.env_passthrough) if k in environ}
    if rt == "command":
        env["STANDIN_DRY_RUN"] = "1" if dry_run else "0"
    return types.SimpleNamespace(argv=argv, env=env, cwd=workdir, out_file=out_file, runtime=rt)

def resolve_argv(argv, env=None):
    """Windows 上 CreateProcess 不会自动按 PATHEXT 解析 .cmd/.bat（npm 全局装的命令行都是 .cmd），先用 which 解析成完整路径。"""
    if os.name != "nt" or not argv:
        return list(argv)
    exe = shutil.which(argv[0], path=(env or os.environ).get("PATH")) or shutil.which(argv[0])
    return [exe, *argv[1:]] if exe else list(argv)

def codex_custom_config(environ=None):
    """检测 $CODEX_HOME/config.toml 是否配置了自定义服务商或传输参数（开了 --ignore-user-config 会跳过它）。"""
    env = os.environ if environ is None else environ
    home = env.get("CODEX_HOME") or os.path.join(env.get("USERPROFILE") or os.path.expanduser("~"), ".codex")
    p = os.path.join(home, "config.toml")
    with contextlib.suppress(OSError), open(p, encoding="utf-8", errors="replace") as f:
        clean = "\n".join(ln for ln in f.read().splitlines() if not ln.lstrip().startswith("#"))
        return p if _CODEX_CFG_RE.search(clean) else ""
    return ""

# 只认明确的文案。超时、崩溃、其他 4xx 都按普通失败算，免得一次偶发错误让整个助手停 30 分钟。
_UNAVAILABLE = [
    ("not_logged_in", re.compile(r"(?i)not logged in|please run /login|未登录|invalid api key")),
    ("http_401", re.compile(r"(?i)(\b(http|status|api error|error|code)\W{0,3}401\b|\b401 unauthorized)")),
    ("http_403", re.compile(r"(?i)(\b(http|status|api error|error|code)\W{0,3}403\b|\b403 forbidden)")),
    ("http_429", re.compile(r"(?i)(\b(http|status|api error|error|code)\W{0,3}429\b|\b429 too many requests)")),
    ("quota", re.compile(r"(?i)rate[ _-]limit|usage limit|quota|credit balance|额度(已)?用完|用量上限"))]

def unavailable_reason(stdout, stderr):
    """返回短原因（not_logged_in、http_401、http_403、http_429、quota）或 None。"""
    text = "%s\n%s" % (stdout or "", stderr or "")
    return next((reason for reason, rx in _UNAVAILABLE if rx.search(text)), None)

# 网络或上游暂时中断：和「代理写得不对」分开计次。答得太慢（request timed out）、证书不对不在内：前者按普通失败算，后者等也等不好
def _http(code, words, zh):
    return "http_%d" % code, re.compile(
        r"(?im)(?<![a-z])(?:http(?:/[\d.]+)?|status|api error|error|code|状态码|错误码?)[^\w\n]{0,3}%d(?!\d)|"
        r"\b%d (?:%s|server error)\b|(?<!\d)%d[^\w\n]{0,3}(?:%s)|^[^\w\n]{0,9}%d[^\w\n]{0,9}$" % (code, code, words, code, zh, code))

_TRANSIENT = [
    _http(502, "bad gateway", "网关错误|错误网关"), _http(503, "service (?:temporarily )?unavailable", "服务(?:暂时)?不可用"),
    _http(504, "gateway time-?out", "网关超时"),
    ("disconnected", re.compile(
        r"(?i)\b(?:ECONNRESET|ECONNREFUSED|ECONNABORTED|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ENETDOWN|ENETUNREACH|EHOSTUNREACH|EPIPE|"
        r"(?:API)?Connection(?:Reset|Refused|Aborted)?Error|BrokenPipeError|RemoteDisconnected|IncompleteRead|gaierror)\b|"
        r"stream (?:disconnected|closed before)|connection (?:error|reset|closed|lost|aborted|refused|interrupted|timed out)|"
        r"network (?:is )?(?:error|unreachable|down)|error sending request|"
        r"(?:failed|unable) to connect|(?:could not|couldn't|cannot|can't) connect|"
        r"socket hang up|fetch failed|broken pipe|bad gateway|could not resolve host|"
        r"断线|断网|断流|掉线|(?:连接|网络)(?:已|被|已被)?(?:断开|中断|重置|关闭|拒绝)|连接(?:超时|失败|不上)|连不上|无法连接|网络(?:错误|异常|不可用)"))]
_CERT = re.compile(r"(?i)certificate|SSLCert|证书")

def transient_reason(stdout, stderr, prompt=""):
    """临时断线的原因；不是就返回 None，按普通失败算。只在工人没正常退出时看，免得模型正文里碰巧写了这些词。
    codex 会把整份提示词原样回显到 stderr，先整段去掉：对方消息里的「断线了」不能算。写明是证书问题的行也不看。"""
    text = "\n".join(("%s\n%s" % (stdout or "", stderr or "")).splitlines())
    echo = "\n".join(prompt.strip().splitlines())
    text = text.replace(echo, "") if echo else text
    text = "\n".join(ln for ln in text.splitlines() if not _CERT.search(ln))
    return next((reason for reason, rx in _TRANSIENT if rx.search(text)), None)

def describe(cfg):
    """doctor 用：实际会执行的命令行。工作目录写成 <workdir>，codex 的结果文件写成 <tmp>/last.txt。"""
    return shlex.join(build(cfg, "<workdir>", "<tmp>/last.txt").argv)
