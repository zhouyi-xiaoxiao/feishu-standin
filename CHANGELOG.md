# 更新记录 / Changelog

## 0.3.1（2026-12-25）

- **修复（Windows）**：用本机内置管理员账号（Administrator）运行时，`doctor` 不再把已经收紧的配置文件误报成「其他本机账户可能可读」。
- **修复（自动升级）**：机器很慢、升级里的 git 命令超时被停掉时，以前会留下 `.git/*.lock`，之后的升级都失败；还可能文件没换完就记成已升级。现在写文件的命令和升级后的自检都多给时间，macOS 和 Linux 上先让 git 自己清理锁文件再停（Windows 上仍是直接停掉，锁文件可能留下，要手动删）。已经切到新版本、文件还没换全的，下次启动先补齐再自检；和新旧两版都不一样的文件（你改过、删掉的，或只写了一半的）不动，停下来通知你一次，在 `./standin status` 里写明是哪些，处理好之前不派工人、不发送。自检没过、退到一半被打断的，下次启动接着退，退完那一轮不派工人、不发送；留着 `.git/index.lock` 退不了、程序文件又不是完整旧版的，停住并通知你，删掉它就接着退；还没切过去的和以前一样退回原来的版本。这两种退回都会盖掉中断以后对程序文件做的改动。
- **修复（自动升级）**：升级写到一半被停，已经写出来的新文件以前会留在原地，之后每次升级都报「同名」跳过。现在退回时会清掉内容和新版一样的、还有空的；只写了一半的不敢认，不动，仍会报同名，要手动删。
- **自动检查**：每次往分支推送都在 macOS、Windows、Ubuntu 上用 Python 3.9 和 3.13 各跑一遍全套测试，并检查 `CLAIMS.md` 里点名的每个测试都存在。
- **飞书命令行 1.0.101**：对比过 1.0.100 和 1.0.101 的公开源码，standin 用到的命令、参数和输出没有变化，两版都能用；没有在真实账号上跑过 1.0.101。
- 新增测试：正文里的字面 `\n` 还原成换行后，读回、对账和批准仍然对得上；刚装好时默认演练、一条都不发；CRLF 检出下的自动升级和回滚。
- 文档：README 结尾重复的英文常见问题并进 README.en.md；`llms.txt` 和 `CITATION.cff` 去掉和本仓库无关的内容（这里没有 REST 或 MCP 接口）。

### 升级时注意

用 `git clone` 装的会自动升到这一版，不用做任何事。除了上面说的几种不发送的情况（停在没过自检的版本上、新旧文件混着、刚退回旧版的那一轮），发送、闸门、对账的行为和默认配置都没有变，数据库结构不变；还在演练模式的升级后仍是演练模式。

升到这一版的过程由你现在装的旧版执行，上面两条自动升级的修复从下一次升级起才生效。一般不用管；`./standin status` 里要是出现下面几种情况，照着做：

- **说升级失败、没能退回，或者说已升级而 `./standin --version` 还是旧的**：先确认没有别的 git 在这个目录里跑，删掉 `.git/HEAD.lock`、`.git/index.lock`（有的话），运行 `git status`。没换完的文件会列成改动；里面如果有你自己改过的，先另存一份，因为下一步会覆盖它们。然后运行 `git reset --hard HEAD`。
- **说新版本要放的文件和本地文件同名，而列出的文件不是你建的**：那是上次没升完留下的，删掉它们，下次检查时会再升。0.3.1 以后还可能遇到，主要是文件只写了一半的情况。
- **说自检没过、已退回 0.3.0，而当时机器很忙**：多半是自检超时（0.3.0 只给 60 秒）。在程序目录里运行 `git pull --ff-only` 就能升上来。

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

### 0.3.1 (2026-12-25)

- **Fix (Windows)**: when run as the built-in Administrator account, `doctor` no longer warns that other local accounts may read a config file that is already restricted.
- **Fix (automatic upgrade)**: on a very slow machine, a git command that timed out during an upgrade was killed outright. That could leave a `.git/*.lock` file that made every later upgrade fail, or record the upgrade as done before all files were replaced. Commands that write files, and the self-check after an upgrade, now get more time, and on macOS and Linux git gets a chance to remove its lock files before it is killed (on Windows it is still killed outright, so a lock file can remain and has to be deleted by hand). If the install had already moved to the new version but some files were not replaced, the next start replaces them before the self-check. Files that match neither version (you edited or deleted them, or they are half-written) are left alone: it stops, tells you once, names them in `./standin status`, and starts no agent and sends nothing until that is sorted out. If the self-check had failed and going back was interrupted, the next start goes on going back, and that round starts no agent and sends nothing. If a leftover `.git/index.lock` prevents going back while the program's files are not a complete old version, it stops and tells you; delete the file and it carries on. If it had not moved yet, it goes back to the previous version as before. Going back overwrites changes made to the program's files after the interruption.
- **Fix (automatic upgrade)**: when an upgrade was stopped while writing files, the new files already written stayed behind, and every later upgrade was skipped because of the matching names. Going back now removes the ones whose content matches the new version and the empty ones. A half-written file cannot be told apart from yours, so it is left alone, is still reported, and has to be deleted by hand.
- **Automated checks**: every push to a branch runs the full test suite on macOS, Windows and Ubuntu with Python 3.9 and 3.13, and checks that every test named in `CLAIMS.md` exists.
- **Feishu CLI 1.0.101**: the public source of 1.0.100 and 1.0.101 was compared; the commands, flags and output standin uses did not change, so both versions work. 1.0.101 has not been run against a real account.
- New tests: a literal `\n` restored to a line break still matches on read-back, reconciliation and approval; a fresh install is in dry-run mode and sends nothing; automatic upgrade and rollback in a CRLF checkout.
- Docs: the English questions repeated at the end of README.md moved to README.en.md; `llms.txt` and `CITATION.cff` no longer mention things this repository does not have (there is no REST or MCP interface).

#### Upgrade notes

Installs made with `git clone` upgrade by themselves; nothing to do. Apart from the cases above where it sends nothing (stopped on a version that has not passed its self-check, files from two versions mixed, the round that just went back), sending, the gate, reconciliation, the default configuration and the database schema are unchanged, and an install in dry-run mode stays in dry-run mode.

The upgrade to this version is carried out by the version you have now, so the two automatic-upgrade fixes take effect from the next upgrade on. Normally there is nothing to do. If `./standin status` shows one of these:

- **It says the upgrade failed and could not be undone, or says it is done while `./standin --version` still shows the old version**: make sure no other git process is using the directory, delete `.git/HEAD.lock` and `.git/index.lock` if they exist, and run `git status`. Files that were not replaced yet show up as modified; if any of them contain your own edits, save a copy first, because the next step overwrites them. Then run `git reset --hard HEAD`.
- **It says the new version contains files with the same names as local files, and you did not create the listed files**: they are left over from an unfinished upgrade. Delete them and the next check will upgrade again. After 0.3.1 this can still happen, mainly for half-written files.
- **It says the self-check failed and it went back to 0.3.0, and the machine was very busy at the time**: the self-check most likely timed out (0.3.0 allows 60 seconds). Run `git pull --ff-only` in the program directory to upgrade.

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
