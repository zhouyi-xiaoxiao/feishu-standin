"""三种运行时（claude、codex、command）的命令行和「不可用」识别。

管：只用 claude --help 和 codex exec --help 里列出的参数生成命令行、cwd、环境变量白名单；识别明确的不可用信号。
不管：起进程和超时（worker）、权限参数的配置校验（config.dangerous_flags）。
"""

import os, re, shlex, types

# 帮助里没写清楚行为的参数一律不用；提示词走 stdin 不放 argv：进程列表里看得到 argv。
CLAUDE_BASE = ("-p", "--output-format", "json", "--no-session-persistence", "--permission-mode", "dontAsk",
               "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}')
CODEX_BASE = ("exec", "-", "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config")
KNOWLEDGE_TOOLS = "Read,Grep,Glob"  # 只读三件套；没有知识目录时一个工具都不给
ENV_ALWAYS = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR")
ENV_RUNTIME = {"claude": ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"),
               "codex": ("OPENAI_API_KEY", "CODEX_HOME"), "command": ()}

def build(cfg, workdir, out_file, dry_run=True, environ=None):
    """返回 Spec(argv, env, cwd, out_file, runtime)；env 只含白名单里实际存在的变量。dry_run 默认按演练算，宁可少做。"""
    a, rt = cfg.agent, cfg.agent.runtime
    if rt == "claude":
        argv = ["claude", *CLAUDE_BASE, "--tools", KNOWLEDGE_TOOLS if a.knowledge_dir else ""]
        argv += [] if a.user_settings else ["--setting-sources", ""]  # 不读用户级设置和全局说明文件（CLAUDE.md）
        argv += ["--model", a.model] if a.model else []
    elif rt == "codex":
        argv = ["codex", *CODEX_BASE, "-C", workdir, "-o", out_file]
        argv += ["-m", a.model] if a.model else []
    else:
        argv = list(a.command)
    argv += list(a.extra_args)
    environ = os.environ if environ is None else environ
    env = {k: environ[k] for k in ENV_ALWAYS + ENV_RUNTIME.get(rt, ()) + tuple(a.env_passthrough) if k in environ}
    if rt == "command":
        env["STANDIN_DRY_RUN"] = "1" if dry_run else "0"
    return types.SimpleNamespace(argv=argv, env=env, cwd=workdir, out_file=out_file, runtime=rt)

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

def describe(cfg):
    """doctor 用：实际会执行的命令行。工作目录写成 <workdir>，codex 的结果文件写成 <tmp>/last.txt。"""
    return shlex.join(build(cfg, "<workdir>", "<tmp>/last.txt").argv)
