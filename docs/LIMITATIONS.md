# 已知限制 / Known limitations

[中文](#中文) · [English](#english)

## 中文

### 部署和平台

1. **企业租户需要管理员审批。** 发布应用、`im:message.send_as_user`、`search:message` 通常要管理员同意，个人做不完，要等多久看你们公司的流程。等不了可以先用免机器人选项：不用发布应用，演练只要两项读权限。
2. **平台条款没有核实。** 用户令牌以本人身份自动发消息，飞书的条款我们没有核实；无头运行代理的计费以各家官方为准。请用你自己的官方登录或 API key。
3. **法律和告知由你判断。** 默认会声明 AI 身份，但各地对「AI 以本人账号代发」的透明要求不同。关掉声明（`disclose = off`）的后果由你承担。
4. **国际版 Lark 未验证。** 配置里有 `brand = lark`，但没有演练过。
5. **平台支持（macOS、原生 Windows、Linux、WSL2）。** 原生 Windows 支持单实例文件锁（`msvcrt`）、`.cmd`/`.bat` 全局命令行自动解析、子进程树终止（`taskkill /T /F`）和无窗口后台计划任务（`schtasks` + `pythonw.exe`）；每次往分支推送都在 macOS、Windows 和 Ubuntu 上跑全套自动测试，结果以仓库的 Actions 页为准，WSL2 不在里面；免机器人且未配口令群时，Windows 上的本机通知走 `notices.txt` 和 `ALERT` 文件（不弹系统气泡）。WSL2 按 Linux 方式运行，真实 `lark-cli` 端到端演练尚未单独做（`doctor` 给 ⚠）。
6. **依赖飞书命令行的输出格式。** 最低版本 1.0.100；`auth status`、`auth check`、`whoami`、`doctor` 的输出字段没有官方文档可核对，按 1.0.100 的实际输出取（`whoami` 的 `onBehalfOf.openId`，`auth status` 的 `identities.user.tokenStatus`、`refreshExpiresAt`，这几条不带 `ok` 字段），取不到再宽松查找，读不懂时 `doctor` 给 ⚠ 并原样打印。命令行升级后格式变了可能会坏。1.0.101 只对比过两版的公开源码：standin 用到的命令、参数和输出代码和 1.0.100 相同，没有在真实账号上跑过。1.0.101 把新的登录存到了新位置：在 1.0.101 上登录过、再退回 1.0.100，旧版读不到这次登录，要重新 `auth login`。
7. **个人维护，尽力而为。**
8. **真发没有在真实账号上验证过，免机器人选项只验证了一部分。** 免机器人选项在一个真实租户里走通的有：`init --no-bot --control-chat`、`doctor`、往口令群发测试消息并读回、在口令群里发「状态」「停」「开」并执行、notify 模式下回执发进口令群、它自己发进群的消息不被当成口令。没有走过的：草稿通知发进口令群以及在群里回「发 N」「不发 N」、口令群失效后的降级（群里进了别人）、全自动代回。真发（live 代回、notify 下批准后的发送、发送后的读回和对账）在真实租户里只走过演练模式，见 [CLAIMS.md](../CLAIMS.md)。免机器人上手的前提是已经有一个飞书命令行的登录（每个 profile 都绑着一个应用）；用 `lark-cli config init --new` 新建的应用不发布版本时，用户权限能不能生效没有验证过。读权限、发送权限在各企业要不要审批，以登录时飞书的提示为准；「只有自己的群」在各企业能不能建，以飞书为准。
9. **自动升级的可信度等于你克隆的那个远端。** 没有签名校验：远端的发布标签被换掉，它也会跟上（只快进，而且升级后自检不过会退回）。下载压缩包装的不会自动升级。0.1.0 没有升级功能，从 0.1.0 来的要手动 `git pull` 一次。自动升级经 https 从 GitHub 实际升过一次（见 [CLAIMS.md](../CLAIMS.md)）；ssh 远端、自检不过后的回滚、被打断后的恢复只有自动测试；升级时有新文件只写了一半就被停的，以后的升级会报同名跳过（每个新版本通知你一次），要手动删掉它；断电、强行杀掉，或 Windows 上 git 超时被停，都可能留下 `.git/index.lock`，要确认没有别的 git 在跑，再手动删；新版本坏到启动不了、又恰好在退回的途中断电或被杀的，程序起不来（也就不会发送），要在程序目录里先删掉 `.git/index.lock`（有的话），再手动运行 `git reset --hard refs/standin-update/v原来的版本号`；`examples/agent_http.py` 只对本机的假 HTTP 服务测过。

### 行为

10. **让路判断是规则，不是理解。** 你在来源消息之后说任何话都会让路，哪怕只是「好的」；不区分「我看看」这类交办话和叫停。会少回，不会多回。
11. **结果不明会锁住会话。** 对账定不了时会一直锁着，读不全满 2 小时提醒你一次，最坏要你手动 `unlock`。读不全时对账会退避，原因消失后最多晚 15 分钟解锁。这是有意的取舍。
12. **读回比对用规范化后的正文。** 飞书改写了正文（例如自动转链接）时，会判成 `sent_unverified`，锁住会话等对账。
13. **消息时间只精确到分钟，先后靠顺序号。** 每条消息带一个按会话递增的 `message_position`，判断「谁在谁之后」（派代理前和发送前的让路、上下文排序）时两条都有它就按它比，同一分钟里的也分得清。没有这个字段时（例如别的版本的命令行）退回列表顺序，再不然同一分钟里你的发言一律按「在之后」算，宁可多让路。对账只按时间窗口找正文一致的消息，不比先后。
14. **承诺兜底是粗筛。** 基于词表，会漏，也会误拦。
15. **只看这个会话最近 20 条消息和你给的只读目录。** 上下文有双方的话（对方、你本人、助手之前代发的），派代理前现读一次会话拿到；这次读失败、读到的一页顺序不对或最新 50 条里没有这批消息时，只带本地库里存过的对方消息。不跨会话搜索，不查飞书文档；图片、文件等非文本消息只是一个占位。
16. **附件、图片、语音不理解。** 工人只看到「非文本消息，内容没有读取」的占位。文本和富文本（post）消息按文本读：富文本里的图片、链接格式等只剩命令行给出的纯文本。
17. **话题（thread）里的回复、群里代回、多账号、第二个聊天渠道、后端自动接力、Web 界面、定时的每日摘要**：第一版都不做（旁听群只转告，不在群里代回）。答应过的事只提醒你本人，见第 35 条。
18. **白名单外的私聊、旁听群和群里 @你 默认每 5 分钟才看一次**（`others_interval_s = 300`），转告最多晚 5 分钟；每次只看最活跃的 20 个私聊，更多的不提醒。白名单会话和机器人私聊（或口令群）每轮都读。
19. **「停」口令（机器人私聊或口令群）不是立刻生效。** 见 README「出事了怎么停」：最坏约 30 秒内正在进行的一轮仍可能发出回复。要立刻停用 `./standin stop`。
20. **草稿不能改。** 想换说法就自己在飞书里回。
21. **停机期间的消息恢复后照常处理。** `start` 之后，停机期间新来的消息（24 小时内的）照常起草和代回；你自己回过的会让路。
22. **本机时钟比飞书服务端快 2 分钟以上时可能漏读。** 扫描游标按本机时间推进，留了 2 分钟重叠；机器人私聊的口令游标按服务端时间推进，不受影响。请开着系统的自动对时。
23. **给你的通知和命令行输出只有中文。** `language = en` 只改替你回复时用的语言。
24. **旁听群每个群每次最多逐条转告 3 条，其余只给条数。** 旁听群在真实租户里只做过只读演练，通知没有真的发出；只带读消息、读群信息两项权限的身份没有单独试过。

### 安全

25. **工人和 standin 跑在同一个系统用户下。** 运行时本身有漏洞，或者你自己放宽了权限，工人就能读到本机的飞书命令行凭据。更严的做法是用一个单独的低权限系统用户跑工人，本版没有做。
26. **Codex 的 read-only 沙箱仍能执行只读 shell 命令**，能读到同一系统用户可读的文件；联网搜索能不能关，`codex exec --help` 里没有开关，standin 没有设。介意的话用 Claude Code 运行时。`runtime = command` 时沙箱完全由你负责。Codex 运行时默认传 `--ignore-user-config`；靠 `~/.codex/config.toml` 配置自定义服务商或连接参数时，设 `[agent] user_settings = on`（`./standin init --runtime codex` 检测到此类配置会自动打开，`-s read-only` 只读沙箱仍由命令行强制生效），已在真实 `codex-cli` 上跑通 `./standin doctor --deep`。
27. **Claude Code 工人默认不读你的用户级设置和 CLAUDE.md，但要靠一个参数。** 实测（Claude Code 2.1.334）：默认参数下工人的上下文里带着用户级的全局说明文件（多出约 1.6 万 token）；加 `--setting-sources ""` 后不带，订阅登录照常可用。standin 默认加这个参数（`doctor` 打印的命令行里看得到）。靠 settings.json 里的环境变量或 apiKeyHelper 登录的人可以设 `[agent] user_settings = on`，代价是你的全局说明会进工人的上下文，`doctor` 给 ⚠；`extra_args` 里不许出现这个参数。以后的 Claude Code 版本改了这个参数的行为，隔离就可能失效。
28. **消息原文存在本机明文 SQLite 里**，靠文件权限 600 保护，默认保留 14 天。白名单会话的内容会作为提示词发给你配置的 AI 服务。给你的通知（含白名单外的人消息的前 40 字和草稿正文）也存在库里，免机器人时另外记在 `notices.txt`，同样按保留期清理。
29. **口令群里攒着的通知含同事消息的摘要和草稿正文。** 以后往这个群里拉人，对方可能看得到历史消息（看群设置）。核对发现群里有了别人会停用这个群，但已经发进去的消息撤不回来。

### 自检和监控

30. **登录到期提醒默认提前 3 天提醒一次。** 每天只查一次；`auth status` 读不出到期时间时不提醒。提醒要靠通知渠道送得到。
31. **`doctor` 只检查定时服务的文件在不在**，不在服务的环境里验证能否找到飞书命令行和代理；装了不跑要看「心跳」一项。

### 少说废话、不漏事

32. **认重复靠词表和逐字比较，不是理解。** 「不在、回来会看」这类话按词表 `src/standin/data/holding.txt` 认，多带一个词表外的字就当作有内容，照发；别的话差一个字就不算同一句。被拦下的那次，对方收不到任何回复，只有你会收到通知。只和真发出去的回复比，所以演练模式下看不到这一项的效果。只有自动测试，没有在真实账号上验证过。
33. **对方也用 AI 助手时，要它自己写明才认得出。** 开头是「我是某某的 AI 助手」「此消息由某某的 AI 助手代发」「[自动回复]」、英文「This is X's AI assistant」「Auto-reply:」这几种句式的不回，带来的内容转告你（同一句话一天只转告一次）；没写明的照常回，靠第 32 条和每小时上限兜着。真人正好用这种句式开头，也不会被回，只转告你。声明里的名字是你自己的称呼时不算：那是对方在贴回助手发过的话。只有自动测试，没有在真实账号上验证过。
34. **改口和撤回只看发送前那一次现读。** 起草期间对方又说了话，旧回复不发，连新消息一起重写，所以会晚一轮左右；从那条消息进来算起，这个会话的工人跑完过 3 次（写坏的也算；断线、没登录、中途崩掉的不算）就不再等，照发。它分不清补充和改口，只要不是「谢谢」这类小词都算又说了话。撤回只认飞书标了撤回的消息，一批里最多往前看 1 小时；发送命令已经发出之后对方再撤回、再改口，拦不住。只有自动测试，没有在真实账号上验证过。
35. **提醒你跟进靠词表和时间，不看事情办没办。** 助手的回复里有「回来后、稍后、转告他」这类词（词表 `src/standin/data/holding.txt` 的 [later] 一节），或者事情转给了你、草稿还没处理、没处理成，过 `remind_after_h` 小时（默认 4）你还没在那个会话里说过话，就提醒你一次。你在别处（电话、群里、当面）办完了它不知道，对方后来说「不用了」它也不知道，照样提醒；词表里没有的说法会漏。只在 8 点到 22 点提醒，超过 48 小时的不再翻。它不替你去办，也不会因此给对方发消息。只有自动测试，没有在真实账号上验证过。
36. **断线最多试 4 次。** 502、503、504、断流、连接重置、连不上连着 4 次（前后约 70 分钟）就放弃，只告诉你，恢复了也不会自己再试。靠报错文案认，工人换了说法就按普通失败算，两次就放弃；反过来，接口地址填错、一直连不上，也要等这 4 次试完才告诉你。
37. **「没有依据的话」靠词表和句式认，不是理解。** 管两种：说事情已经办完了、上线了、发过了；说你在睡觉、在路上、在开会。规则写好以后，拿另一方写的 216 句编出来的例句测过一次：办完了那类，不该拦的 60 句误拦 2 句，该拦的 48 句漏掉 12 句；近况那类，不该拦的 60 句没有误拦，该拦的 48 句漏掉 13 句。也就是大约四句里漏一句，真实聊天里的比例没有测过。讲一件早就过去的事也可能被拦，例如「这个功能上个月就上线了」；拐着弯问的话也会，例如「是已经批了，还是还在走流程？」。依据只看你在最近 20 条聊天、`profile_file`、这个会话的备注里说过的话，只比是不是同一类事，不比是不是同一件、也不比是什么时候说的：你说过报价单发了，它说合同发了，照样发出去；你上周说在出差，这周还算。它从 `knowledge_dir` 查到的事实不算依据，会存草稿。拦下的那次对方收不到回复，只有你会收到通知。
38. **叫错人只认最明显的一种。** 只看开头，只认白名单里别的联系人的名字，要求聊天里谁都没提过这个名字、最近的话里没有问「谁」，而且后面是在跟这个人说话。白名单外的人、小名、错别字、句子中间叫错的，都认不出。
39. **草稿作废只看先后，不看你回的是不是那件事。** 你在会话里说了任何话，排在前面的草稿都作废；你回的是另一件事，也一样。反过来，飞书给的时间只到分钟，和你那句话在同一分钟里写成的草稿有时分不清先后，会留着，要等你下次说话或手动处理。作废的在 `./standin drafts --all` 里还看得到，但不能再批准。

### 没有的命令

没有 `log -f`：跟着看日志用 `tail -f ~/.standin/logs/<日期>.jsonl`。常驻用 `./standin service install`；没有定时服务的环境用前台循环 `./standin run`。

## English

### Deployment and platform

1. **Company tenants need admin approval** for publishing the app, `im:message.send_as_user` and `search:message`. How long that takes depends on your company. If you cannot wait, start with the no-bot option: no app to publish, and a dry run needs only two read scopes.
2. **Platform terms are not verified.** We have not verified Feishu's terms for automatically sending messages as a user with a user token; agent billing in headless mode follows each vendor's terms. Use your own official login or API key.
3. **Legal and disclosure are your call.** The AI disclosure is on by default, but transparency rules for "AI sending from a person's account" vary. Turning it off (`disclose = off`) is your responsibility.
4. **International Lark is unverified.** `brand = lark` exists but has not been exercised.
5. **Platform support (macOS, native Windows, Linux, WSL2).** Native Windows supports the single-instance file lock (`msvcrt`), automatic `.cmd`/`.bat` CLI resolution, process-tree cleanup (`taskkill /T /F`), and a windowless Scheduled Task (`schtasks` + `pythonw.exe`). Every push to a branch runs the full automated test suite on macOS, Windows and Ubuntu; the repository's Actions page has the results. WSL2 is not part of that. Without a bot or command group, local notices on Windows go to `notices.txt` and `ALERT` (no desktop toast). WSL2 runs like Linux; an end-to-end drill with a real `lark-cli` inside WSL2 has not been run separately (`doctor` reports ⚠).
6. **Depends on the Feishu CLI's output format.** Minimum version 1.0.100. The output fields of `auth status`, `auth check`, `whoami` and `doctor` have no official documentation; standin reads the fields version 1.0.100 actually prints (`onBehalfOf.openId` from `whoami`, `identities.user.tokenStatus` and `refreshExpiresAt` from `auth status`; these commands print no `ok` field), falls back to a loose search, and when unreadable `doctor` warns and prints them as is. A CLI upgrade may break things. For 1.0.101 only the public source of the two versions was compared: the commands, flags and output code standin uses are the same as in 1.0.100; it has not been run against a real account. Version 1.0.101 stores new logins in a new place, so if you log in with 1.0.101 and then go back to 1.0.100, the older version cannot see that login and you need to run `auth login` again.
7. **Maintained by one person, best effort.**
8. **Real sending has not been verified on a real account, and the no-bot option only in part.** What did run in a real tenant without a bot: `init --no-bot --control-chat`, `doctor`, posting a test message to the command group and reading it back, sending 「状态」, 「停」 and 「开」 in the command group and having them executed, command replies posted to the command group in notify mode, and its own posts in the group not being taken as commands. Not run: draft notices posted to the command group and answering them with 「发 N」 or 「不发 N」 there, the downgrade when the command group stops qualifying (someone else joins), and fully automatic replies. Real sending (live replies, sending an approved draft in notify mode, read-back and reconciliation) was only rehearsed in dry-run mode on a real tenant; see [CLAIMS.md](../CLAIMS.md). The no-bot path assumes you already have a Feishu CLI login (every profile is tied to an app); whether the user scopes of an app newly created with `lark-cli config init --new` work without publishing a version has not been verified. Whether the read and send scopes need approval in your company is up to what Feishu shows at login; whether you can create a group with only yourself in it is up to Feishu.
9. **Automatic upgrades are as trustworthy as the remote you cloned.** There is no signature check: if the release tags on that remote are replaced, it follows them (fast-forward only, and it rolls back if the self-check fails). An install from a downloaded archive does not upgrade itself. Version 0.1.0 has no upgrade feature, so coming from 0.1.0 you need one manual `git pull`. An automatic upgrade has run once for real over https from GitHub (see [CLAIMS.md](../CLAIMS.md)); ssh remotes, rollback after a failed self-check and recovery after an interruption are covered by automated tests only; if an upgrade is stopped while a new file is half-written, later upgrades are skipped because of the matching name (you are told once per new version) until you delete that file; a power loss, a forced kill, or on Windows a git timeout can leave `.git/index.lock`, which you have to delete by hand after making sure no other git process is running; if a new version is too broken to start and the machine loses power or the process is killed while going back, standin cannot start (so it sends nothing) until you delete `.git/index.lock` (if it exists) and run `git reset --hard refs/standin-update/v<previous version>` in the program directory; `examples/agent_http.py` was tested only against a local fake HTTP server.

### Behaviour

10. **Stepping aside is a rule, not understanding.** Anything you say after the incoming message makes it step aside, even "ok"; it does not tell a hand-off from a stop. It replies less, never more.
11. **Unclear outcomes lock the chat.** When reconciliation cannot decide, the chat stays locked; after 2 hours of incomplete reads you are told once. In the worst case you run `unlock` yourself. Incomplete reads back off, so after the cause clears unlocking can be up to 15 minutes late. This is deliberate.
12. **Read-back compares normalized text.** If Feishu rewrites the text (for example auto-linking), it becomes `sent_unverified` and the chat is locked until reconciled.
13. **Message times are minute-precision; order comes from a position number.** Every message carries a per-chat increasing `message_position`. Wherever standin decides "which came after which" (stepping aside before the agent runs and before sending, ordering the context), it compares that number when both messages have it, so messages within one minute are told apart. Without it (for example another CLI version) it falls back to list order, and failing that your messages in the same minute count as "after", so it steps aside more often. Reconciliation only looks for matching text within a time window and does not compare order.
14. **The commitment guard is a coarse word-list filter.** It misses some and over-blocks some.
15. **Only the chat's last 20 messages plus your read-only folder.** The context holds both sides (the other person, you, and replies the assistant sent earlier), read fresh from the chat right before the agent runs; if that read fails, comes back out of order, or the latest 50 messages do not include the batch, only the other person's messages kept in the local database are included. No cross-chat search, no Feishu docs; images, files and other non-text messages are only a placeholder.
16. **Attachments, images and voice are not understood.** The agent sees a placeholder. Text and rich-text (post) messages are read as text; images and formatting inside rich text are reduced to the plain text the CLI prints.
17. **Not in version 1:** thread replies, replying in groups, multiple accounts, a second chat channel, automatic fallback between runtimes, a web UI, scheduled daily digests (watched groups only forward notices; they never reply in the group). Promises are followed up only by reminding you; see item 35.
18. **Non-allowlisted private chats, watched groups and group @-mentions are checked only every 5 minutes by default** (`others_interval_s = 300`), so those notices can be up to 5 minutes late; each time only the 20 most active private chats are checked and others are not reported. Allowlisted chats and the bot chat (or command group) are read every round.
19. **The 「停」/`stop` command (bot chat or command group) is not instant.** See "How to stop it" in the README: in the worst case a round in progress may still send for about 30 seconds. Use `./standin stop` to stop immediately.
20. **Drafts cannot be edited.** Reply yourself in Feishu if you want different words.
21. **Messages that arrive while stopped are handled after `start`** (the last 24 hours), except where you replied yourself.
22. **If the local clock runs more than 2 minutes ahead of Feishu's servers, messages can be missed.** Scan cursors advance by local time with a 2-minute overlap; the bot-chat command cursor follows server time and is not affected. Keep automatic time sync on.
23. **Notices to you and command output are Chinese only.** `language = en` only changes the language of replies.
24. **For each watched group, at most three messages are forwarded individually per check; the rest are reported only as a count.** In a real tenant, watched groups have only been exercised in a read-only dry run (the notices were queued, not delivered); an identity with only the read-message and read-group-info scopes has not been tried separately.

### Security

25. **The agent runs as the same OS user as standin.** If the runtime has a hole, or you loosen its permissions, the agent can read the local Feishu CLI credentials. Running the agent as a separate low-privilege user would be stricter; this version does not do that.
26. **Codex's read-only sandbox still runs read-only shell commands** and can read files your user can read; `codex exec --help` shows no switch for web search, so standin sets none. Prefer the Claude Code runtime if that matters. With `runtime = command`, sandboxing is entirely yours. By default standin passes `--ignore-user-config` to Codex; if you configure a custom model provider or transport settings in `~/.codex/config.toml`, set `[agent] user_settings = on` (`./standin init --runtime codex` enables this automatically when detected, while `-s read-only` remains enforced on the command line). `./standin doctor --deep` has been verified end to end against `codex-cli`.
27. **The Claude Code worker does not read your user-level settings and CLAUDE.md by default, but that rests on one flag.** Measured with Claude Code 2.1.334: with default flags the worker's context includes your user-level global instructions (about 16k extra tokens); with `--setting-sources ""` it does not, and subscription login still works. standin passes that flag by default (visible in the command line `doctor` prints). If you log in through environment variables or `apiKeyHelper` in settings.json, set `[agent] user_settings = on`; your global instructions then enter the worker's context and `doctor` warns. The flag is not allowed in `extra_args`. A future Claude Code version that changes what the flag does could break this isolation.
28. **Message text is stored in a local plaintext SQLite file**, protected by mode 600, kept 14 days by default. Allowlisted chat content is sent as prompts to the AI service you configure. Notices to you (with the first 40 characters of messages from people outside the allowlist, and draft text) are stored there too, and without a bot also in `notices.txt`; both are cleaned up after the same retention period.
29. **Notices collected in the command group contain summaries of colleagues' messages and draft text.** If you add people to that group later, they may be able to see its history (depending on the group's settings). The check disables the group once someone else is in it, but messages already posted cannot be taken back.

### Self-check and monitoring

30. **By default, a login-expiry warning is sent once, 3 days ahead.** The status is checked once a day; no warning is sent when `auth status` has no expiry time. Delivery depends on the notice channel working.
31. **`doctor` only checks that the timer files exist**; it does not verify the CLI and agent are reachable in the service environment. Watch the heartbeat item.

### Less noise, fewer dropped threads

32. **Repeats are caught by a word list and exact comparison, not understanding.** "He's away, he'll look when he's back" is recognized with the word list `src/standin/data/holding.txt`; one extra word outside the list makes it count as content and it is sent. Any other sentence that differs by a single character is a different sentence. When a repeat is held back the other person gets no reply at all; only you are told. Replies are compared only with ones that were really sent, so a dry run never shows this. Automated tests only; not verified on a real account.
33. **Another person's AI assistant is recognized only when it says so.** Messages that open with 「我是某某的 AI 助手」, 「[自动回复]」, "This is X's AI assistant" or "Auto-reply:" get no reply, and what they carry is forwarded to you (the same line at most once a day). An assistant that does not say so is answered as usual, held back only by item 32 and the hourly caps. A real person who happens to open a message that way is not answered either; you are told instead. An opening that carries your own name does not count: the other person is quoting something standin sent. Automated tests only; not verified on a real account.
34. **Changes of mind and recalled messages are seen only in the one read right before sending.** If the other person says more while a reply is being drafted, that reply is not sent and is rewritten together with the new message, so it goes out about one round later; once the agent has finished 3 runs in that chat since the message came in (malformed answers count; lost connections, not being logged in and crashes do not), it no longer waits. standin cannot tell an addition from a change of mind: anything other than small talk such as "thanks" counts. Only messages Feishu marks as recalled are recognized, looking back at most 1 hour within a batch; nothing can be stopped once the send command has gone out. Automated tests only; not verified on a real account.
35. **Follow-up reminders go by a word list and the clock, not by whether the matter is settled.** If a reply contains words such as "when he's back", "later" or "I'll let him know" (the [later] section of `src/standin/data/holding.txt`), or a message was handed to you, its draft is still open, or the agent failed on it, and `remind_after_h` hours (4 by default) pass without you saying anything in that chat, you are reminded once. standin does not know that you settled it elsewhere (by phone, in a group, in person) or that the other person later said "never mind", and reminds you anyway; promises worded in other ways are missed. Reminders go out between 8:00 and 22:00 only, and nothing older than 48 hours is brought up. It does not do the task for you and does not write to the other person because of it. Automated tests only; not verified on a real account.
36. **Lost connections are retried at most 4 times.** This covers 502, 503, 504, cut streams, connection resets and failures to connect. After 4 in a row (about 70 minutes) the message is given up and only you are told; it does not try again by itself when the service comes back. They are recognized by the wording of the error; with another wording they count as ordinary failures, and two end it. The other way round, a wrong service address that never connects also takes those 4 tries before you are told.
37. **Claims without a basis are recognized by word lists and sentence patterns, not understanding.** Two kinds are covered: that something is done, released or sent, and that you are asleep, on your way or in a meeting. After the rules were finished they were tested once on 216 invented sentences written by someone else. For the first kind, 2 of 60 good sentences were held back and 12 of 48 bad ones got through; for the second, none of 60 and 13 of 48. So about one in four is missed; the rate in real chats has not been measured. Stating something long past can be held back too, for example "the feature was released last month", and so can some roundabout questions. The basis is only what you said in the last 20 messages, in `profile_file` and in the notes for that chat, and only the kind of thing is compared, not whether it is the same thing or when you said it: if you said the quote was sent and the reply says the contract was sent, it goes out; a trip you mentioned last week still counts this week. Facts found in `knowledge_dir` are no basis and lead to a draft. When a reply is held back the other person gets nothing; only you are told.
38. **Only the plainest kind of wrong name is caught.** Only the opening is checked, only names of other contacts on the allowlist, only if nobody has mentioned the name in the chat or asked "who", and only if the rest speaks to that person. People outside the allowlist, nicknames, misspellings and wrong names later in the text are missed.
39. **Dropping drafts goes by order, not by topic.** Anything you say in a chat drops the drafts for earlier messages there, even if you were answering something else. The other way round, Feishu gives times to the minute only, so a draft written in the same minute as your message is sometimes kept because the order cannot be told; it stays until you speak again or deal with it. Dropped drafts still show in `./standin drafts --all` but can no longer be approved.

### Commands that do not exist

There is no `log -f`: use `tail -f ~/.standin/logs/<date>.jsonl` to follow the log. To keep it running use `./standin service install`, or the foreground loop `./standin run` where there is no timer service.
