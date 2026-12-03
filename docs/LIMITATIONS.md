# 已知限制 / Known limitations

[中文](#中文) · [English](#english)

## 中文

### 部署和平台

1. **企业租户需要管理员审批。** 发布应用、`im:message.send_as_user`、`search:message` 通常要管理员同意，个人做不完，要等多久看你们公司的流程。
2. **平台条款没有核实。** 用户令牌以本人身份自动发消息，飞书的条款我们没有核实；无头运行代理的计费以各家官方为准。请用你自己的官方登录或 API key。
3. **法律和告知由你判断。** 默认会声明 AI 身份，但各地对「AI 以本人账号代发」的透明要求不同。关掉声明（`disclose = off`）的后果由你承担。
4. **国际版 Lark 未验证。** 配置里有 `brand = lark`，但没有演练过。
5. **原生 Windows 不支持**（`doctor` 直接给 ✘）。WSL2 按 Linux 方式理论上可行，没有验证过。
6. **依赖飞书命令行的输出格式。** 最低版本 1.0.100；`auth status`、`auth check`、`whoami`、`doctor` 的输出字段没有官方文档可核对，按 1.0.100 的实际输出取（`whoami` 的 `onBehalfOf.openId`，`auth status` 的 `identities.user.tokenStatus`、`refreshExpiresAt`，这几条不带 `ok` 字段），取不到再宽松查找，读不懂时 `doctor` 给 ⚠ 并原样打印。命令行升级后格式变了可能会坏。
7. **个人维护，尽力而为。**

### 行为

8. **让路判断是规则，不是理解。** 你在来源消息之后说任何话都会让路，哪怕只是「好的」；不区分「我看看」这类交办话和叫停。会少回，不会多回。
9. **结果不明会锁住会话。** 对账定不了时会一直锁着，读不全满 2 小时提醒你一次，最坏要你手动 `unlock`。这是有意的取舍。
10. **读回比对用规范化后的正文。** 飞书改写了正文（例如自动转链接）时，会判成 `sent_unverified`，锁住会话等对账。
11. **消息时间只精确到分钟，先后靠顺序号。** 每条消息带一个按会话递增的 `message_position`，判断「谁在谁之后」（派代理前和发送前的让路、上下文排序）时两条都有它就按它比，同一分钟里的也分得清。没有这个字段时（例如别的版本的命令行）退回列表顺序，再不然同一分钟里你的发言一律按「在之后」算，宁可多让路。对账只按时间窗口找正文一致的消息，不比先后。
12. **承诺兜底是粗筛。** 基于词表，会漏，也会误拦。
13. **只看这个会话最近 20 条消息和你给的只读目录。** 上下文有双方的话（对方、你本人、助手之前代发的），派代理前现读一次会话拿到；这次读失败、读到的一页顺序不对或最新 50 条里没有这批消息时，只带本地库里存过的对方消息。不跨会话搜索，不查飞书文档；图片、文件等非文本消息只是一个占位。
14. **附件、图片、语音不理解。** 工人只看到「非文本消息，内容没有读取」的占位。文本和富文本（post）消息按文本读：富文本里的图片、链接格式等只剩命令行给出的纯文本。
15. **话题（thread）里的回复、群里代回、多账号、第二个聊天渠道、后端自动接力、Web 界面、承诺跟进、定时的每日摘要**：第一版都不做。
16. **白名单外的私聊和群里 @你 默认每 5 分钟才看一次**（`others_interval_s = 300`），转告最多晚 5 分钟；每次只看最活跃的 20 个私聊，更多的不提醒。白名单会话和机器人私聊每轮都读。
17. **「停」口令不是立刻生效。** 见 README「出事了怎么停」：最坏约 30 秒内正在进行的一轮仍可能发出回复。要立刻停用 `./standin stop`。
18. **草稿不能改。** 想换说法就自己在飞书里回。
19. **停机期间的消息恢复后照常处理。** `start` 之后，停机期间新来的消息（24 小时内的）照常起草和代回；你自己回过的会让路。
20. **本机时钟比飞书服务端快 2 分钟以上时可能漏读。** 扫描游标按本机时间推进，留了 2 分钟重叠；机器人私聊的口令游标按服务端时间推进，不受影响。请开着系统的自动对时。
21. **给你的通知和命令行输出只有中文。** `language = en` 只改替你回复时用的语言。

### 安全

22. **工人和 standin 跑在同一个系统用户下。** 运行时本身有漏洞，或者你自己放宽了权限，工人就能读到本机的飞书命令行凭据。更严的做法是用一个单独的低权限系统用户跑工人，本版没有做。
23. **Codex 的 read-only 沙箱仍能执行只读 shell 命令**，能读到同一系统用户可读的文件；联网搜索能不能关，`codex exec --help` 里没有开关，standin 没有设。介意的话用 Claude Code 运行时。`runtime = command` 时沙箱完全由你负责。另外，Codex 运行时只有自动测试，没有在真实登录下跑通过：standin 给它传 `--ignore-user-config`，靠 `config.toml` 里自定义服务商登录的装法会被跳过，表现为 `doctor --deep` 的冒烟超时；用 ChatGPT 登录或 `OPENAI_API_KEY` 的标准装法请先跑一次 `./standin doctor --deep` 确认。
24. **Claude Code 工人默认不读你的用户级设置和 CLAUDE.md，但要靠一个参数。** 实测（Claude Code 2.1.334）：默认参数下工人的上下文里带着用户级的全局说明文件（多出约 1.6 万 token）；加 `--setting-sources ""` 后不带，订阅登录照常可用。standin 默认加这个参数（`doctor` 打印的命令行里看得到）。靠 settings.json 里的环境变量或 apiKeyHelper 登录的人可以设 `[agent] user_settings = on`，代价是你的全局说明会进工人的上下文，`doctor` 给 ⚠；`extra_args` 里不许出现这个参数。以后的 Claude Code 版本改了这个参数的行为，隔离就可能失效。
25. **消息原文存在本机明文 SQLite 里**，靠文件权限 600 保护，默认保留 14 天。白名单会话的内容会作为提示词发给你配置的 AI 服务。

### 自检和监控

26. **令牌快到期只在 `doctor` 和 `status` 里提示**，不会主动私信你。
27. **`doctor` 只检查定时服务的文件在不在**，不在服务的环境里验证能否找到飞书命令行和代理；装了不跑要看「心跳」一项。

### 没有的命令

没有 `log -f`：跟着看日志用 `tail -f ~/.standin/logs/<日期>.jsonl`。常驻用 `./standin service install`；没有定时服务的环境用前台循环 `./standin run`。

## English

### Deployment and platform

1. **Company tenants need admin approval** for publishing the app, `im:message.send_as_user` and `search:message`. How long that takes depends on your company.
2. **Platform terms are not verified.** We have not verified Feishu's terms for automatically sending messages as a user with a user token; agent billing in headless mode follows each vendor's terms. Use your own official login or API key.
3. **Legal and disclosure are your call.** The AI disclosure is on by default, but transparency rules for "AI sending from a person's account" vary. Turning it off (`disclose = off`) is your responsibility.
4. **International Lark is unverified.** `brand = lark` exists but has not been exercised.
5. **Native Windows is not supported** (`doctor` reports ✘). WSL2 should work like Linux but is unverified.
6. **Depends on the Feishu CLI's output format.** Minimum version 1.0.100. The output fields of `auth status`, `auth check`, `whoami` and `doctor` have no official documentation; standin reads the fields version 1.0.100 actually prints (`onBehalfOf.openId` from `whoami`, `identities.user.tokenStatus` and `refreshExpiresAt` from `auth status`; these commands print no `ok` field), falls back to a loose search, and when unreadable `doctor` warns and prints them as is. A CLI upgrade may break things.
7. **Maintained by one person, best effort.**

### Behaviour

8. **Stepping aside is a rule, not understanding.** Anything you say after the incoming message makes it step aside, even "ok"; it does not tell a hand-off from a stop. It replies less, never more.
9. **Unclear outcomes lock the chat.** When reconciliation cannot decide, the chat stays locked; after 2 hours of incomplete reads you are told once. In the worst case you run `unlock` yourself. This is deliberate.
10. **Read-back compares normalized text.** If Feishu rewrites the text (for example auto-linking), it becomes `sent_unverified` and the chat is locked until reconciled.
11. **Message times are minute-precision; order comes from a position number.** Every message carries a per-chat increasing `message_position`. Wherever standin decides "which came after which" (stepping aside before the agent runs and before sending, ordering the context), it compares that number when both messages have it, so messages within one minute are told apart. Without it (for example another CLI version) it falls back to list order, and failing that your messages in the same minute count as "after", so it steps aside more often. Reconciliation only looks for matching text within a time window and does not compare order.
12. **The commitment guard is a coarse word-list filter.** It misses some and over-blocks some.
13. **Only the chat's last 20 messages plus your read-only folder.** The context holds both sides (the other person, you, and replies the assistant sent earlier), read fresh from the chat right before the agent runs; if that read fails, comes back out of order, or the latest 50 messages do not include the batch, only the other person's messages kept in the local database are included. No cross-chat search, no Feishu docs; images, files and other non-text messages are only a placeholder.
14. **Attachments, images and voice are not understood.** The agent sees a placeholder. Text and rich-text (post) messages are read as text; images and formatting inside rich text are reduced to the plain text the CLI prints.
15. **Not in version 1:** thread replies, replying in groups, multiple accounts, a second chat channel, automatic fallback between runtimes, a web UI, commitment follow-ups, scheduled daily digests.
16. **Non-allowlisted private chats and group @-mentions are checked only every 5 minutes by default** (`others_interval_s = 300`), so those notices can be up to 5 minutes late; each time only the 20 most active private chats are checked and others are not reported. Allowlisted chats and the bot chat are read every round.
17. **The bot-chat 「停」/`stop` command is not instant.** See "How to stop it" in the README: in the worst case a round in progress may still send for about 30 seconds. Use `./standin stop` to stop immediately.
18. **Drafts cannot be edited.** Reply yourself in Feishu if you want different words.
19. **Messages that arrive while stopped are handled after `start`** (the last 24 hours), except where you replied yourself.
20. **If the local clock runs more than 2 minutes ahead of Feishu's servers, messages can be missed.** Scan cursors advance by local time with a 2-minute overlap; the bot-chat command cursor follows server time and is not affected. Keep automatic time sync on.
21. **Notices to you and command output are Chinese only.** `language = en` only changes the language of replies.

### Security

22. **The agent runs as the same OS user as standin.** If the runtime has a hole, or you loosen its permissions, the agent can read the local Feishu CLI credentials. Running the agent as a separate low-privilege user would be stricter; this version does not do that.
23. **Codex's read-only sandbox still runs read-only shell commands** and can read files your user can read; `codex exec --help` shows no switch for web search, so standin sets none. Prefer the Claude Code runtime if that matters. With `runtime = command`, sandboxing is entirely yours. Also, the Codex runtime is covered by automated tests only and has not been run end to end on a real login: standin passes `--ignore-user-config`, which skips a custom provider defined in `config.toml`, and the smoke run in `doctor --deep` then times out. With a standard ChatGPT login or `OPENAI_API_KEY`, run `./standin doctor --deep` once to confirm.
24. **The Claude Code worker does not read your user-level settings and CLAUDE.md by default, but that rests on one flag.** Measured with Claude Code 2.1.334: with default flags the worker's context includes your user-level global instructions (about 16k extra tokens); with `--setting-sources ""` it does not, and subscription login still works. standin passes that flag by default (visible in the command line `doctor` prints). If you log in through environment variables or `apiKeyHelper` in settings.json, set `[agent] user_settings = on`; your global instructions then enter the worker's context and `doctor` warns. The flag is not allowed in `extra_args`. A future Claude Code version that changes what the flag does could break this isolation.
25. **Message text is stored in a local plaintext SQLite file**, protected by mode 600, kept 14 days by default. Allowlisted chat content is sent as prompts to the AI service you configure.

### Self-check and monitoring

26. **An expiring token is only reported by `doctor` and `status`**, not pushed to you.
27. **`doctor` only checks that the timer files exist**; it does not verify the CLI and agent are reachable in the service environment. Watch the heartbeat item.

### Commands that do not exist

There is no `log -f`: use `tail -f ~/.standin/logs/<date>.jsonl` to follow the log. To keep it running use `./standin service install`, or the foreground loop `./standin run` where there is no timer service.
