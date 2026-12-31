# 更新记录 / Changelog

## 0.3.4（2026-12-31）

- **没有依据就说「已经办完了、上线了、发给你了」的回复，不再直接发**：存成草稿（拒绝码 `claim_done`），通知里写明对方说了什么，你批准就发。你在最近的聊天、`profile_file` 或这个会话的备注里说过同类的事，就照常发；对方说的、助手自己说的不算依据。
- **不再替你编近况**：「在睡觉」「在路上」「在开会」这类话，你没说过就存成草稿（拒绝码 `owner_status`），同样等你批准。「暂时不在」「在忙」「下午三点回来」照常发。
- **开头叫错人**：在阿明的会话里开头喊「阿红，……」，退回去重写，还不对就存草稿（拒绝码 `wrong_name`）。只认白名单里的联系人，而且聊天里没人提过这个名字时才算。
- **你自己回过以后，更早的草稿自动作废**：以前草稿一直挂着等你批。现在只作废排在你那句话之前的，之后新来的消息和别的会话的草稿不动；分不清先后的留着。演练模式不作废。
- **转给你的事都带建议或原话**：以前助手没给建议时，通知里「建议：」后面是空的。现在写明「助手没有给建议」，附上对方的原话，不为这个多跑一次代理。
- **修复（发布前评审发现）**：回复里连着许多「刚」「也」「现在」这类词（例如「他刚刚刚刚……」）时，检查「有没有依据地说机主近况」的匹配会越算越久，一条这样的回复就能让整轮卡住，所有会话都不处理。现在这类输入很快就能算完，除了连着八九个以上这类词的超长句子，判断结果不变。

前两条靠词表和句式，会漏也会误拦。拿 216 句由没看过规则的一方写的例句测：不该拦的 120 句里误拦 2 句，该拦的 96 句里漏掉 25 句（约四分之一）。例句在 `tests/fact_cases`，都是编的，不是真实聊天。

### 升级时注意

用 `git clone` 装的会自动升到这一版，不用做任何事；数据库结构不变，还在演练模式的升级后仍是演练模式。用 live 模式的，升级后草稿会比以前多。助手从 `knowledge_dir` 里查到「某事已完成」再照着说，也会存成草稿，因为程序看不到它查了什么。不想要前两条，在 `[reply]` 下设 `fact_guard = off`。0.3.2 和 0.3.3 没有单独公开发布，是和 0.3.4 一起发布的。要退回 0.3.1 的，先把配置里 `[reply]` 的 `fact_guard` 和 `[owner_aware]` 的 `remind_after_h` 这两行删掉（用 0.3.4 新装的，配置里默认就有），0.3.1 不认识这两个键，会报错不跑。

五条都只有自动测试，没有在真实账号上验证过。

## 0.3.3（2026-12-31，未单独发布，随 0.3.4 一起发布）

- **修复：代理的输出里带半个表情符号时，整轮崩掉**：下一轮又重来，每轮白起一次模型，别的会话也跟着不回。现在算这批消息的一次格式错误，10 分钟后重试，别的会话照常。
- **修复：每轮都崩在代理途中时，永远不会告诉你**：以前次数是代理跑完才记的，进程被杀、断电就等于没记，消息一轮轮重来。现在起代理之前先记，用完 `max_attempts` 就告诉你「助手没能处理」。没登录、额度用完、你叫停、你自己回了、对方改口这些不算失败的，照旧还回去。
- **断线不再用掉失败次数**：502、503、504、断流、连接重置、连不上（`ECONNRESET`、「网络断开」这类说法都认）以前和「写得不对」算在一起，断两次就放弃，恢复了也不再试。现在单独数：依次等 10、20、40 分钟再试，连着 4 次都断才放弃并告诉你；中间跑成过一次就重新数。「对方改口就重写」最多等 3 次，现在只数跑完了的（写坏的也算），断线、没登录、中途崩掉的不算，断线恢复后不会把对方已经说「不用了」的旧回复照发出去。

用 `git clone` 装的会自动升到这一版，不用做任何事；数据库结构不变，发送、闸门和默认配置都没有变，还在演练模式的升级后仍是演练模式。

## 0.3.2（2026-12-31，未单独发布，随 0.3.4 一起发布）

- **同样的话不翻来覆去地说**：对方连着问，以前会把「暂时不在，回来后会看」隔几分钟就发一遍。现在这类没有内容的回复，同一个会话 6 小时里只发一遍，换个说法也算；别的话一字不差的最多发两遍，不到 10 个字的短答不算。拦下来的存成草稿（拒绝码 `repeat_reply`），通知里写明对方又说了什么，你批准就发。你在会话里说过话就重新算。
- **对方也用 AI 助手时不接话**：开头写明「我是某某的 AI 助手」或带「[自动回复]」的消息，不起代理、不回，免得两个助手互相回个没完。带来的内容转告你，同一句话一天只转告一次，只是「在忙、稍后回」就不转告；对方本人随后来问，照常回。
- **对方改口或撤回，旧回复不再发**：代理起草的那一会儿里，对方又说了「不用了」或者补了一句，旧回复作废，下一轮连新消息一起重写；从那条消息进来算起，代理在这个会话里跑过 3 次就不再等，照发。消息撤回了就不回，你批准过的草稿也一样。
- **还等着你的事提醒一次**：助手替你说了「回来会看」、把事情转给了你、草稿还没处理，或者没处理成，过 4 小时你还没在那个会话里说过话，就再提醒你一次。只提醒你，不给对方发；只在 8 点到 22 点之间提醒。
- **修复（自动升级）**：升级停住、等你处理文件时，运行 `./standin update --check` 会把 `./standin status` 里写的处理办法盖成「已是最新」。现在它直接说明上次升级还没做完，处理办法留着。
- **修复（自动升级）**：新版本要放的文件和本地的同名（包括上次升级只写了一半留下的），以前每次都悄悄跳过，只有看 `status` 才知道。现在每个新版本通知你一次，写明是哪个文件。
- **修复（`./standin run`）**：启动时程序文件正好新旧混着，停住以后别处把文件收拾好了，它还会接着用混着的代码代回。现在每一轮先核对磁盘上的程序文件（代码、自带的词表和提示词）和自己启动时的是不是同一份，不是就不派工人、不发送，重新启动自己；程序文件读不出来时也不派工人、不发送，通知你一次，读得出了接着跑。你自己改了程序文件，它也会在下一轮重新启动；文件连着 5 轮都在变，会通知你一次。

### 升级时注意

用 `git clone` 装的会自动升到这一版，不用做任何事；数据库结构不变，还在演练模式的升级后仍是演练模式，一条都不发。

默认会多几种通知：对方的 AI 助手带来的内容、还等着你的事的提醒、文件同名升不了、程序文件读不出来。不想要提醒，在 `[owner_aware]` 下设 `remind_after_h = 0`；想改时间就写别的小时数，最多 24。用 notify 或 live 模式的，升级后的第一轮可能收到几条提醒，说的是最近 48 小时里还在等你的会话，每个会话一条。最上面三条（重复的话、对方的 AI 助手、改口和撤回）升级后自动生效，没有开关。

前四条只有自动测试，没有在真实账号上验证过；自动升级的三条另用本地仓库演练过。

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

### 0.3.4 (2026-12-31)

- **Replies that say something is done, released or sent without a basis no longer go straight out**: they become drafts (refusal code `claim_done`), the notice says what the other person wrote, and you can approve them. If you said something of the same kind in the recent chat, in `profile_file` or in the notes for that chat, the reply is sent as usual. What the other person or the assistant said is no basis.
- **No more made-up whereabouts**: "he's asleep", "he's on his way" or "he's in a meeting" becomes a draft (refusal code `owner_status`) unless you said so. "He's away for now", "he's busy" and "he'll be back at three" are sent as usual.
- **Wrong name at the start**: a reply in Aming's chat that opens with "Ahong, ..." is sent back to be rewritten, and becomes a draft if it is still wrong (refusal code `wrong_name`). Only contacts on the allowlist are recognized, and only when nobody in the chat has mentioned the name.
- **Earlier drafts are dropped once you have answered yourself**: they used to stay open. Only drafts for messages that came before what you said are dropped; newer messages and other chats are not touched, and a draft is kept when the order cannot be told. Nothing is dropped in dry-run mode.
- **Everything handed to you comes with a suggestion or the original words**: when the assistant gave no suggestion, the notice used to end in an empty "suggestion:". It now says so and quotes the other person, without running the agent again.
- **Fixed (found in the pre-release review)**: when a reply repeated words like 刚, 也 or 现在 many times (for example 他刚刚刚刚……), the check for unfounded statements about what the owner is doing could take longer and longer, and one such reply could stall the whole round so that no chat was handled. Such input is now checked quickly, and the results are unchanged, except for very long chains of eight or more such words in a row.

The first two go by word lists and sentence patterns; they miss things and hold back some good replies. On 216 sentences written by someone who had not seen the rules, 2 of the 120 good ones were held back and 25 of the 96 bad ones (about a quarter) got through. The sentences are in `tests/fact_cases`; they are invented, not taken from real chats.

#### Upgrade notes

Installs made with `git clone` upgrade by themselves; nothing to do. The database schema is unchanged, and an install in dry-run mode stays in dry-run mode. In live mode, expect more drafts than before. A reply saying something is done because the assistant found it in `knowledge_dir` also becomes a draft, since the program cannot see what it looked up. To turn the first two off, set `fact_guard = off` under `[reply]`. 0.3.2 and 0.3.3 were not released separately; they are released together with 0.3.4. Before going back to 0.3.1, delete two lines from your configuration: `fact_guard` under `[reply]` and `remind_after_h` under `[owner_aware]` (a new 0.3.4 install has them by default). 0.3.1 does not know these keys and refuses to run.

All five are covered by automated tests only; they have not been verified on a real account.

### 0.3.3 (2026-12-31, not released separately; released together with 0.3.4)

- **Fixed: half an emoji in the agent's output crashed the whole round**, and the next round started over, so every round paid for a model run and no other chat was answered. It now counts as one malformed answer for that batch: retry after 10 minutes, and the other chats go on.
- **Fixed: a crash in the middle of an agent run was never reported to you**: the attempt used to be counted after the agent had finished, so a killed process or a power cut left no trace and the message came back round after round. It is now counted before the agent starts, and when `max_attempts` is used up you are told. What is not a failure (not logged in, out of quota, you stopped it, you replied yourself, the other person changed their mind) is still given back.
- **Lost connections no longer use up the attempts**: 502, 503, 504, cut streams, connection resets and failures to connect (wordings such as `ECONNRESET` included) used to count like a malformed answer, so two of them ended it even if the service came back. They are now counted separately: retry after 10, 20 and 40 minutes, and only after 4 in a row is the message given up and you are told. One good run starts the count again. Only finished runs (malformed answers too) now count towards the 3 after which it stops waiting for the other person, not runs that were cut off, not logged in or crashed, so a reply they have already called off is not sent once the connection is back.

Installs made with `git clone` upgrade by themselves; nothing to do. The database schema, sending, the gate and the default settings are unchanged, and an install in dry-run mode stays in dry-run mode.

### 0.3.2 (2026-12-31, not released separately; released together with 0.3.4)

- **No more saying the same thing over and over**: when someone kept asking, standin used to send "he's away, he'll look when he's back" again every few minutes. A reply with no content like this now goes out once per chat in 6 hours, however it is worded. Any other sentence goes out at most twice if repeated word for word; answers shorter than 10 words (or 10 Chinese characters) do not count. What is held back becomes a draft (refusal code `repeat_reply`), and the notice says what the other person wrote, so you can still approve it. Saying anything in the chat yourself starts the count again.
- **No reply to the other person's AI assistant**: a message that opens with "This is X's AI assistant", "Auto-reply:" or the Chinese equivalents starts no agent and gets no reply, so two assistants cannot keep answering each other. What it carries is forwarded to you, the same line at most once a day; a bare "he's busy, he'll get back to you" is not. When the person writes in their own words, they are answered as usual.
- **Outdated replies are not sent**: if the other person says "never mind" or adds something while a reply is being drafted, that reply is dropped and rewritten together with the new message in the next round; once the agent has run 3 times in that chat since the message came in, it no longer waits. A message that was recalled is not answered, not even from a draft you approved.
- **One reminder about what is still waiting for you**: if the assistant said you would look later, handed a question to you, left a draft or failed on a message, and you have not said anything in that chat 4 hours later, you are reminded once. Only you are told, nothing is sent to the other person, and only between 8:00 and 22:00.
- **Fix (automatic upgrade)**: while an upgrade was stuck waiting for you to sort out some files, running `./standin update --check` replaced the instructions in `./standin status` with "already up to date". It now says that the last upgrade is not finished and leaves the instructions in place.
- **Fix (automatic upgrade)**: when the new version contained a file with the same name as a local one (including a half-written file left by an interrupted upgrade), every upgrade was skipped silently and only `status` said so. You are now told once per new version, with the file names.
- **Fix (`./standin run`)**: if it started while the program folder held a mix of old and new files, and the files were then put right elsewhere, it went on replying with the mixed code. Each round now first compares the program files on disk (code, built-in word lists and prompts) with the ones it started with; if they differ, it starts no agent, sends nothing and starts itself again. If the files cannot be read, it starts no agent and sends nothing either, tells you once, and carries on when they can be read. It also restarts in the next round after you edit the program files yourself; if they keep changing for 5 rounds in a row, you are told once.

#### Upgrade notes

Installs made with `git clone` upgrade by themselves; nothing to do. The database schema is unchanged, and an install in dry-run mode stays in dry-run mode and still sends nothing.

There are a few more kinds of notice by default: what another person's AI assistant wrote, the reminder about what is waiting for you, upgrades skipped because of a matching file name, and program files that cannot be read. To turn the reminder off, set `remind_after_h = 0` under `[owner_aware]`, or set another number of hours, up to 24. In notify or live mode, the first round after upgrading may bring a few reminders, one per chat, about messages from the last 48 hours that are still waiting for you. The first three items above (repeats, other people's AI assistants, changed minds and recalled messages) take effect automatically and have no switch.

The first four items are covered by automated tests only; they have not been verified on a real account. The three upgrade fixes were also rehearsed with a local repository.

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
