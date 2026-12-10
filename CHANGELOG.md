# 更新记录 / Changelog

## 0.3.0（2026-12-09）

### 新增

- **原生 Windows 支持（与 macOS / Linux 双端兼容）**：提供 `standin.cmd` 入口（PowerShell / CMD 可直接跑 `.\standin.cmd` 或 `python standin`），支持 Windows 单实例文件锁（`msvcrt`）、状态目录与配置文件 NTFS 权限收紧与检查（`icacls`）、无系统 `tzdata` 时的常见时区回退、npm 全局 `.cmd`/`.bat` 命令自动解析、超时与停机时的子进程树清理（`taskkill /T /F`）、Windows 路径反斜杠参数拆分，以及基于 `schtasks` + `pythonw.exe` 的无黑框后台定时任务（`standin service install --apply`）。
- **Codex 完整兼容与 AI 辅助上手**：`codex` 运行时默认加 `-c mcp_servers={}` 阻断外部 MCP 工具加载；`[agent] user_settings = on` 现同时支持 `codex`（关闭 `--ignore-user-config` 以加载 `config.toml` 里的自定义服务商与连接设置，同时保留 `-s read-only` 强制只读沙箱；`standin init --runtime codex` 检测到自定义服务商配置时会自动开启），并在真实 `codex-cli` 上完成 `doctor --deep` 验证；仓库根目录新增 `AGENTS.md`，可直接把仓库交给 Codex 自动完成环境检查、初始化和演练。
- **旁听群**：在 `[reply] watch_groups` 里写上要旁听的群（最多 10 个；`./standin chats --groups` 会列出群和它们的 `chat_id`）。新消息只转告你：每群每次最新 3 条逐条转告，其余只报条数。不在群里发言，内容不进消息表。
- **登录到期提前提醒**：默认提前 3 天提醒你一次，每天检查一次登录状态；在 `[owner]` 下设 `login_warn_days = 0` 可以关掉。
- **对账退避和每轮上限**：结果不明的发送读不全或读失败时，隔 1、2、4、8 分钟再试，之后每 15 分钟一次；每轮最多读 5 条，排不上的下一轮接着读。会话卡住时不再每分钟都去读一遍。读不全满 2 小时的那条提醒，从最近一段连续读不全开始算；中间读全过一次就重新计时。

### 升级时注意

升级后默认每天检查一次登录状态；不想要提醒，在 `[owner]` 下设 `login_warn_days = 0`。对账的退避和每轮上限升级后自动生效。其余默认行为不变，数据库结构不变。

## 0.2.2（2026-12-05）

- `./standin update --check` 现在只报告有没有新版本。以前它还会记下检查时间，结果下一次自动升级要再等满一个间隔（默认 24 小时）。

## 0.2.1（2026-12-04）

- `./standin status`：`[reply] others = ignore` 时，白名单外的私聊合并成一行显示，不再逐个列出。
- 原生 Windows 上 `--help` 和 `doctor` 会明确提示「不支持，请用 WSL2」，不再在导入时报错；控制台默认不是 UTF-8 时强制用 UTF-8 输出。
- 测试不再依赖具体平台。

## 0.2.0（2026-12-03）

- **免机器人**（`[owner] bot = off`，`./standin init --no-bot`）：只用你登录的飞书命令行用户身份就能跑，不需要机器人，也不用发布应用。
- **口令群**（`[owner] control_chat_id`）：一个只有你自己的群代替机器人私聊，用来发口令和收通知。
- **自动升级**（`[update] auto = on`）：`git clone` 装的会跟着 `origin` 上的 `vX.Y.Z` 标签升级，只快进，升级后自检，失败自动回退。
- **通用代理示例** `examples/agent_http.py`：把 `runtime = command` 接到任何兼容 OpenAI 接口的服务。
- 权限只在用到时检查；过了保留期的通知直接丢弃，不再补发。

## 0.1.0（2026-12-03）

第一版。

---

## English

### 0.3.0 (2026-12-09)

#### Added

- **Native Windows support (alongside macOS and Linux)**: includes `standin.cmd` for PowerShell and CMD (`.\standin.cmd` or `python standin`), a single-instance file lock via `msvcrt`, NTFS ACL tightening and audit (`icacls`) for the state directory and config file, a `tzdata`-free fallback for common fixed timezones, automatic resolution of npm `.cmd`/`.bat` shims, process-tree termination via `taskkill /T /F`, Windows backslash-preserving argument parsing, and a windowless background Scheduled Task (`schtasks` + `pythonw.exe` via `standin service install --apply`).
- **Full Codex compatibility and agent-assisted setup**: the `codex` runtime now passes `-c mcp_servers={}` to prevent external MCP servers from loading; `[agent] user_settings = on` now also applies to `codex` (omitting `--ignore-user-config` so custom model providers and transport settings in `config.toml` work while `-s read-only` stays enforced; `standin init --runtime codex` enables this automatically when detected), verified end to end with `doctor --deep` on `codex-cli`; added root `AGENTS.md` so users can hand the repository URL directly to Codex to guide setup and dry-run verification.
- **Watched groups**: list the groups to watch in `[reply] watch_groups` (up to 10; `./standin chats --groups` lists groups with their `chat_id`). New messages are only forwarded to you: the latest three per group per check individually, the rest as a count. standin never replies in the group, and the messages are not stored in the message table.
- **Early login-expiry warnings**: by default you are warned once, 3 days ahead, and the login status is checked once a day; set `login_warn_days = 0` under `[owner]` to turn this off.
- **Reconciliation backoff and a per-round limit**: when a send with an unclear outcome cannot be read back completely, or the read fails, standin tries again after 1, 2, 4 and 8 minutes and then every 15 minutes. It reads at most five such records per round and takes the rest in later rounds. A stuck chat is no longer re-read every minute. The two-hour notice for incomplete reads counts from the start of the current run of incomplete reads; one complete read restarts it.

#### Upgrade notes

After upgrading, standin checks your login status once a day by default; set `login_warn_days = 0` under `[owner]` if you do not want the warning. The reconciliation backoff and the per-round limit apply automatically. Other defaults and the database schema are unchanged.

### 0.2.2 (2026-12-05)

- `./standin update --check` now only reports whether a newer release exists. Before, it also recorded the check time, which made the next automatic update wait another full interval (24 hours by default).

### 0.2.1 (2026-12-04)

- `./standin status`: with `[reply] others = ignore`, private chats outside the allowlist are collapsed into one line instead of being listed one by one.
- Native Windows: `--help` and `doctor` print a clear "not supported, use WSL2" result instead of failing on import; output is forced to UTF-8 on consoles that default to another code page.
- Tests no longer depend on the platform.

### 0.2.0 (2026-12-03)

- **No-bot option** (`[owner] bot = off`, `./standin init --no-bot`): run with only your logged-in Feishu CLI user identity, without a bot or a published app.
- **Command group** (`[owner] control_chat_id`): a group containing only yourself replaces the bot chat for commands and notices.
- **Self-update** (`[update] auto = on`): `git clone` installs follow `vX.Y.Z` tags on `origin`, fast-forward only, with a self-check after upgrading and automatic rollback on failure.
- **Generic agent example** `examples/agent_http.py`: connects `runtime = command` to any OpenAI-compatible endpoint.
- Scopes are checked only when they are needed; notices past the retention period are dropped instead of being sent late.

### 0.1.0 (2026-12-03)

First release.
