# AGENTS.md — 使用 Codex / AI 编码助手部署与操作指南

本文件供 Codex（或 Claude Code 等本机编码助手）在帮用户安装、配置和演练 `feishu-standin` 时遵循。支持 **macOS、原生 Windows（PowerShell / CMD）与 Linux（含 WSL2）**。

## 1. 安全铁律（助手必须遵守）

1. **绝不打印、回显、上传或向聊天窗口发送任何密钥、令牌、Cookie 或真实私聊内容。**
2. **默认保持 `dry-run`（演练模式）。** 未经用户本人明确同意，禁止执行 `standin mode notify`、`standin approve` 或 `standin mode live`。
3. **跨平台入口命令：**
   - **macOS / Linux / WSL2 / Git Bash**：`./standin <子命令>`（或 `python3 standin <子命令>`）
   - **原生 Windows（PowerShell / CMD）**：`.\standin.cmd <子命令>`（或 `python standin <子命令>`）

下文统一以 `python standin` 书写（在 macOS/Linux 若命令名为 `python3`，请换用 `python3 standin` 或 `./standin`）。

## 2. 标准安装与配置流程（按顺序执行）

### 第 1 步：检查环境（Python 3.9+、Node.js、飞书命令行、Codex）

1. 核对 Python（需 3.9 及以上）与 Node.js / npm：
   ```bash
   python --version
   node --version
   npm --version
   ```
2. 检查飞书官方命令行 `@larksuite/cli`（需 `1.0.100` 或更高）：
   ```bash
   lark-cli --version
   ```
   若未安装或版本低于 `1.0.100`，全局安装固定版本：
   ```bash
   npm i -g @larksuite/cli@1.0.100
   ```
3. 检查飞书用户登录状态：
   ```bash
   lark-cli auth status --json --verify
   ```
   - 如果已有可用的用户登录（`identities.user.available` 为 `true`），直接进入第 2 步（免机器人模式最省事，无需发布应用）。
   - 如果尚未初始化或未登录：
     - 先问用户是否已有现成 `lark-cli` profile；若完全没有，提示用户运行 `lark-cli config init --new` 创建应用，然后运行：
       ```bash
       lark-cli auth login --scope "im:message:readonly im:chat:read"
       ```
       （浏览器扫码授权由用户本人完成；若后续需要真发消息或使用口令群，再补 `im:message im:message.send_as_user`。）

### 第 2 步：初始化配置（默认演练模式 + Codex 运行时）

询问用户希望在身份声明里使用的**称呼**（例如 `小周`），然后非交互初始化（免机器人路线）：

```bash
python standin init --yes --no-bot --name "<用户称呼>" --runtime codex
```

- 若用户使用指定的飞书命令行 profile，加上 `--profile <profile名>`。
- **Codex 自定义服务商自动兼容**：如果用户的 `~/.codex/config.toml`（Windows 下为 `%USERPROFILE%\.codex\config.toml`）配置了自定义 `model_provider`、`base_url` 或连接参数，`init` 会自动在 `standin.ini` 写入 `[agent] user_settings = on`，避免 `--ignore-user-config` 跳过服务商配置；`-s read-only` 只读沙箱仍然强制生效。如需手动指定，可传 `--user-settings on`。

### 第 3 步：运行自检与 Codex 深度冒烟

```bash
python standin doctor
python standin doctor --deep
```

- 确认「平台」「飞书命令行」「授权」「单实例锁」「代理冒烟」「shell 探针」均无 `✘`（`⚠` 为预期提示，例如白名单暂空或 `codex` 只读沙箱说明）。
- 若 `doctor --deep` 中「代理冒烟」超时或报未登录，检查本机 `codex` 是否正常登录，以及 `~/.standin/standin.ini`（Windows 为 `%USERPROFILE%\.standin\standin.ini`）中 `[agent]` 的 `user_settings` 是否需要设为 `on`。

### 第 4 步：添加白名单并演练一轮（零外发）

1. 让用户在自己的终端运行（或由助手运行但不在对话里粘贴他人聊天原文）列出最近私聊，挑选要先试用的 1–2 位联系人：
   ```bash
   python standin chats
   ```
2. 加入白名单并演练一轮（`dry-run` 下只读、只起草，绝不发任何飞书消息）：
   ```bash
   python standin allow "<联系人名字或chat_id>"
   python standin tick --verbose
   ```
3. 提示用户在本机终端运行 `python standin drafts` 查看起草结果（不要把第三方私聊原文贴进外部对话）；如用户想调整回复口吻或补充背景，引导编辑 `profile_file` 或状态目录下 `notes/<chat_id>.md`。

### 第 5 步：后台定时运行（按操作系统自动适配）

先预览将要生成的配置，再向用户确认后加 `--apply` 安装：

```bash
python standin service install
python standin service install --apply
python standin status
```

- **macOS**：写入并加载 `~/Library/LaunchAgents/io.github.standin.plist`（`launchd`）。
- **Windows**：写入状态目录下的无窗口启动脚本 `service_tick.py`（优先通过 `pythonw.exe` + `CREATE_NO_WINDOW` 静默运行，不弹黑框），并注册当前用户的 `schtasks` 每分钟计划任务 `feishu-standin`。
- **Linux / WSL2**：优先使用 `systemd --user` 定时器，无 `systemd` 时回退 `crontab`（也可在终端前台跑 `python standin run`）。

卸载定时任务：`python standin service uninstall --apply`。紧急停机：`python standin stop`。

---

## English Quick Guide for Coding Agents (Codex / Claude Code)

1. **Safety first**: Never print or transmit tokens/keys. Keep `dry-run` mode unless the user explicitly asks to switch to `notify` or `live`.
2. **Cross-platform entrypoint**: Use `./standin <cmd>` on macOS/Linux/WSL2, or `.\standin.cmd <cmd>` / `python standin <cmd>` on native Windows.
3. **Bootstrap with Codex worker**:
   - Ensure Python 3.9+ and `@larksuite/cli@1.0.100` (`npm i -g @larksuite/cli@1.0.100`) are installed and logged in (`lark-cli auth status --json --verify`).
   - Run `python standin init --yes --no-bot --name "<OwnerName>" --runtime codex` (`init` automatically sets `[agent] user_settings = on` if `~/.codex/config.toml` configures a custom `model_provider` or `base_url`).
   - Verify with `python standin doctor` and `python standin doctor --deep`.
   - Allowlist a contact (`python standin chats` -> `python standin allow <name_or_chat_id>`), rehearse one round (`python standin tick --verbose`, then let the user inspect `python standin drafts` locally without pasting private chat bodies into the assistant transcript), and optionally install the OS timer (`python standin service install --apply`: `launchd` on macOS, silent `schtasks` via `pythonw.exe` on Windows, `systemd`/`cron` on Linux).
