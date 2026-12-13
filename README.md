# feishu-standin

[English](README.en.md)

你不在的时候，它以你本人的飞书身份读白名单里的一对一私聊，交给你配置的 AI 服务起草回复，回复过了一道写在代码里的发送闸门才会发出。已经有飞书命令行登录的话，可以不开机器人、不发布应用，只用这个登录好的你本人身份。

版本 0.3.0。Python 3.9 以上，只用标准库，免安装。支持 macOS、Windows 和 Linux。

## 它不是什么

- 不是机器人答疑框架。回复挂在你本人名下，不是机器人账号。
- 不在群里代回。群里有人 @你，它只私信告诉你。
- 不替你做决定。碰到时间、钱、会议、权限，它交给你自己定。
- 不是装上就自动回。默认是演练模式，什么都不发；要真发得你自己切换，切换前有检查。
- 不是多渠道助手。只做飞书。

## 它怎么保证不乱发

- **代理只交回 JSON，发送只有一个出口。** 真正发消息的只有 `standin tick`，每条都要过闸门。`claude`、`codex` 两个预设不给代理发送命令（Claude Code 连 shell 和写文件的工具都不给）；`runtime = command` 接的是你自己的程序，它在你的账号下运行，能做什么由你负责（`examples/agent_http.py` 只发 HTTP 请求）。
- **只回白名单里的一对一私聊。** 白名单外的私聊和群里 @你，只私信告诉你「谁找你、说了什么」，不起代理；它们默认每 5 分钟才读一次（`[reply] others_interval_s = 300`，0 表示每轮都读），白名单会话和机器人私聊（免机器人时是口令群）每轮都读。
- **旁听群只转告、不发言。** 配好的群默认每 5 分钟读一次，新消息只转告你，不进消息表，也不会往群里回复。
- **你本人说过话就让路。** 派代理前看一次，发送前再现读一次会话；你在对方消息之后说过任何话，这条就不回了。先后按每条消息的顺序号（`message_position`）比，同一分钟里的也分得清。
- **用户级设置默认隔离，按需打开。** Claude Code 默认带 `--setting-sources ""`，Codex 默认带 `--ignore-user-config`；若靠 `settings.json` 或 `~/.codex/config.toml` 配置自定义模型服务商或连接参数，设 `[agent] user_settings = on`（`init --runtime codex` 检测到此类配置时会自动设为 `on`，Codex 的 `-s read-only` 只读沙箱仍强制生效，`doctor` 给 ⚠ 提醒）。
- **一条消息最多一条回复。** 先把「要发」写进本地库再发；结果不明就锁住这个会话、读回核对，绝不自动重发。
- **身份声明由代码加。** 每条代回前面加「我是小周的 AI 助手，先替小周回一下：」，不靠模型自觉。

## 上手

**直接交给 Codex 帮你装（macOS / Windows 都支持）：** 仓库根目录自带 [AGENTS.md](AGENTS.md)。你可以直接把仓库地址 `https://github.com/zhouyi-xiaoxiao/feishu-standin` 发给你的 Codex，说一句「照这个仓库的 AGENTS.md 帮我在本机装好并演练一轮」——它会自动检查环境、把 Codex 自己配成代回运行时（含自定义服务商 `config.toml` 自动兼容），并在默认的演练模式（零外发）下带你跑通自检和起草。

两条路，选一条。只想先试用的，走免机器人这条，不需要发布应用。

| | 免机器人（不用发布应用） | 带机器人 |
|---|---|---|
| 要建什么 | 不开机器人、不发布应用，用飞书命令行已经登录好的你本人身份（飞书命令行本身要绑一个应用，见 1A） | 一个企业自建应用：开机器人能力、勾权限、发布版本 |
| 哪一步可能要管理员 | 登录时申请的权限要不要审批，以飞书登录页的提示为准 | 发布应用和几项敏感权限，企业租户一般要管理员批 |
| 给你的通知 | 配了口令群发到口令群；没配走本机通知，并记进 `~/.standin/notices.txt` | 机器人私信 |
| 远程喊停 | 在口令群里发「停」；没配口令群就只能在本机 `./standin stop` | 在机器人私聊里发「停」 |
| 全自动（live） | 要有核对通过的口令群 | 可以 |

### 0. 准备（两条路都要）

- Python 3.9 以上；Node.js 和 npm（装飞书命令行用）。
- 一个 AI 服务：任意能从标准输入读提示词、往标准输出写一个 JSON 的命令行程序都行（`runtime = command`，约定见 [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md)）。`examples/agent_http.py` 可以直接接任意 OpenAI 兼容的 chat completions 接口，配法写在它的开头。另有两个内置预设 `claude`、`codex`，只是省得自己拼命令行：本机装好并登录了对应的命令行就能用（两个预设都在真实命令行上跑通了 `doctor --deep`；Codex 若靠 `~/.codex/config.toml` 配自定义服务商，`init --runtime codex` 会自动开启 `user_settings = on`）。
- 飞书命令行 1.0.100 或更高。建议全局安装并固定版本，不要依赖 npx 的缓存：

```bash
npm i -g @larksuite/cli@1.0.100
git clone https://github.com/zhouyi-xiaoxiao/feishu-standin.git && cd feishu-standin
./standin --version          # Windows（PowerShell 或 CMD）用 .\standin.cmd --version 或 python standin --version
```

下文在 macOS / Linux / Git Bash / WSL2 下写 `./standin`；在原生 Windows 的 PowerShell 或 CMD 下把 `./standin` 换成 `.\standin.cmd`（或 `python standin`）即可，所有子命令和参数完全一致。

用 `git clone` 装的会自动跟上新版本（见下面「自动升级」）；下载压缩包装的不会。

### 1A. 免机器人：登录、生成配置

飞书命令行的每个 profile 都绑着一个应用。已经有能登录的配置（比如别人已经配好、你也在用的那个应用），直接跑下面两行；一次都没配过的，先跑 `lark-cli config init --new`（会打开浏览器建一个自建应用，不用开机器人能力），再登录。新建的应用不发布版本时用户权限能不能生效，没有验证过，见 [docs/LIMITATIONS.md](docs/LIMITATIONS.md)。

```bash
lark-cli auth login --scope "im:message:readonly im:chat:read"   # 读消息只要这两项；已经登录过就跳过
./standin init --no-bot          # 写 bot = off、[reply] groups = ignore，不找机器人私聊
```

用已有的命名 profile 时加 `--profile 名字`（`init` 和 `auth login` 都加）；不加就用飞书命令行当前默认的那个，配置里 `lark_profile` 留空。

想远程喊停、收通知、开全自动，再建一个**口令群**：在飞书里新建一个群，不选任何成员，群里只有你自己。然后：

```bash
./standin control 我的口令群      # 按群名或 chat_id；重名时报错，改用 chat_id。init 时也可以直接加 --control-chat
./standin control off             # 不用了
```

它用你本人的身份读这个群里的口令、往这个群里发通知。设置时、`doctor`、切到 live 前，以及运行中每 10 分钟，都核对一遍：群里只有你一个人、没有机器人和智能体、是私有群（不是公开群）、不是外部群、群主是你、群状态正常、不在白名单里；群里出现不是你发的消息时不等 10 分钟，马上重新核对。明确不合格（比如有人被拉进来了）就停用它：模式降回 notify，本机通知写明原因，之后不再往这个群发任何东西。读不到群信息时这一轮一条都不发。通知里有草稿正文和别人消息的摘要，以后别往这个群里拉人：新成员可能看得到历史消息。

往口令群发通知、notify 模式下放行草稿、全自动代回，都要发送权限 `im:message`、`im:message.send_as_user`；只演练用不上，`./standin doctor` 的「权限」一项会说缺哪项、怎么补。

### 1B. 带机器人：建应用、授权、生成配置

下面两条是飞书命令行自己的命令，参数对照过 1.0.100 的 `--help`：

```bash
lark-cli config init --new --name standin     # 会打开浏览器建自建应用；国际版加 --brand lark（未验证）
```

然后在开发者后台：

1. 打开「机器人」能力，可见范围包含你自己。
2. 按 [docs/ADMIN.zh.md](docs/ADMIN.zh.md) 勾权限。
3. 在安全设置里打开「刷新 user_access_token」。不开的话，用户令牌大约两小时后失效，它会停摆。
4. 建版本并发布。**这一步和第 2、3 步里的敏感权限，企业租户一般要管理员审批。**

```bash
lark-cli --profile standin auth login --scope "im:message:readonly im:chat:read search:message im:message im:message.send_as_user"
```

然后在飞书里找到你的应用机器人，给它发一句「hi」。这样才有「你和机器人的私聊」，之后它用这个私聊通知你、收你的口令。

```bash
./standin init                 # 读你的 open_id、认出你应用机器人的私聊、问称呼和运行时，写 ~/.standin/standin.ini（权限 600）
```

`init` 也能全靠参数跑完，例如 `./standin init --yes --name 小周 --runtime command --command "python3 /绝对路径/examples/agent_http.py"`；`./standin init --help` 看全部参数。问运行时的时候，本机 PATH 上有哪个预设就建议哪个，都没有就建议 `command`。

机器人私聊往往有十几个（审批、日历助手、会议助手这类系统机器人也算），`init` 按「私聊对象就是 `auth status` 里应用机器人的 openId」认；只有 `auth status` 给不出这个 openId、而且私聊列表读全了，才按「私聊名字等于应用名」认（同一租户里可能有别人建的同名应用），输出里写明是按哪条认出来的；认不出就列出候选，让你先给应用机器人发一句话再重跑，或用 `--bot-chat` 指定。之后 `doctor` 和每一轮都核对机器人私聊的对象是不是你的应用机器人：对不上时 `doctor` 给 ✘，`tick` 直接停机（写 STOP）并私信你，因为它读不到你发给应用机器人的「停」。

### 2. 自检、选人、演练（两条路一样）

```bash
./standin doctor               # 每项 ✔ ⚠ ✘ 加一行修法；退出码 0 全过、1 有 ⚠、2 有 ✘
./standin doctor --deep        # 真跑一次代理：确认提示词能送到、输出能解析，并用一个要求执行 shell 的探针确认被拒（会花少量 token）
./standin chats                # 列最近 50 个私聊和 chat_id（--all 最多 500 个）
./standin allow 阿明            # 按名字或 chat_id 加白名单；重名时报错，改用 chat_id；机器人私聊、群、列表里找不到的 id 都拒绝
./standin tick --verbose       # 演练一轮：只读、只起草，什么都不发
./standin drafts               # 看草稿：对方原话、会回什么；演练草稿标着「live 模式下会发出」
```

免机器人时，`doctor` 里机器人那几项显示「未启用（免机器人选项）」，口令群单列一项；`doctor --send-test` 往口令群发一条测试。

### 3. 常驻（两条路一样）

```bash
./standin service install          # 只打印要写的内容，什么都不动；macOS 用 launchd，Windows 用计划任务 schtasks，Linux 优先用 systemd
./standin service install --apply  # 确认后才写入并加载（Windows 下优先通过 pythonw.exe 无黑框后台运行）
./standin service install --cron   # Linux 没有 systemd 时用 cron
./standin status                   # 模式、上一轮时间、下一次读白名单外私聊和 @我 的时间、锁住的会话、待处理数、令牌状态、自动升级
```

没有 launchd、systemd 的环境（tmux、容器）用前台循环：`./standin run` 每 `tick_interval_s`（默认 60 秒）跑一轮，每轮打印一行摘要；Ctrl-C、SIGTERM 或关掉终端都会退出：退出前终止在跑的代理，这一轮已经起草好的回复不再发出，存成草稿（拒绝码 `stopped`）。一轮出错不会退出，原因打在摘要行，调用栈写到 stderr，连续 3 轮出错会用本机通知提醒你。别和定时服务同时开：同时开也不会重复发，撞上的那一轮只是跳过。

生成的服务里会把当前的 PATH、HOME、USER 写全：定时服务的环境很干净，找不到飞书命令行和代理是最常见的「装了不跑」。Linux 上要在你没登录时也跑，再执行 `loginctl enable-linger $USER`。

免机器人又没配口令群时，给你的通知走本机：macOS 弹系统通知，Linux 用 `notify-send`，都没有就写 `~/.standin/ALERT`；每条另外追加到 `~/.standin/notices.txt`（按 `retention_days` 清理）。`./standin status` 会说有几条没看，并列出来。

### 可选：旁听几个群

1. 先列出最近活跃的群：`./standin chats --groups`；需要更多时加 `--all`。
2. 把要旁听的 `chat_id` 写进 `[reply]` 下的 `watch_groups`，逗号分隔，最多 10 个。
3. 它默认每 5 分钟读一次这些群（间隔就是 `others_interval_s`）；每群最新 3 条逐条转告，其余只报条数。
4. 旁听只转告你，不进消息表，不起代理，也永远不在群里发言。

## 自动升级

用 `git clone` 装的，它每 24 小时（`[update] interval_h`）在一轮的最开头看一次 `origin` 上有没有更高的发布标签（形如 `v1.2.3`），有就快进过去，下一轮用新代码；`./standin run` 会在这一轮结束后重新启动自己。`./standin status` 显示「已自动升级到 x.y.z」或这次为什么跳过，升级成功不发通知。

几条保险：

- 只看 `origin` 现在有的标签，只快进，不降级，不换远端；被跟踪的文件有本地改动、不在分支上，都跳过。最高的那个标签不是当前提交的后代时，退到下一个是后代的，跳过了哪个写在 `status` 里。
- 不覆盖你没提交给 git 的文件：新版本要放的文件和你本地的文件同名（哪怕是被 `.gitignore` 忽略的配置），这次就跳过并写明是哪个文件。
- 有在途的发送、没用完的批准、在跑的代理时不升，等下一轮。
- 升级后先用新代码跑一次 `./standin selfcheck`（导入全部模块、读配置、只读打开库核对版本，不联网）。不过就退回原来的提交，这个版本记成坏的、不再试，通知你一次。快进失败也退回原来的提交。
- 升级做到一半被打断（断电、被杀），下次启动先收拾：已经换成新代码的补跑自检，没换完的退回原来的提交。退不回去时通知你，并写明手动退回的命令。
- git 不经 shell 调用，带超时，不跑仓库里的钩子；脱离终端运行，ssh 要口令或要确认主机指纹时直接失败，不会在终端里问你。

手动：`./standin update` 现在就查并升级，`./standin update --check` 只看有没有新版本；在跑的 `./standin run` 会在下一轮开始前换成新代码。不想要自动的，在配置里写 `[update] auto = off`（手动的照常能用）。下载压缩包装的不是 git 检出，不会自动升级。

要知道的风险：自动升级等于在你的电脑上、以你的飞书身份运行 `origin` 上新标签里的代码。它的可信度就是你克隆的那个远端的可信度，没有签名校验。不放心就设 `auto = off`，自己看过改动再 `./standin update`。每一版改了什么见 `CHANGELOG.md`。

## 它在后台读什么、存什么

- **读什么。** 每轮（默认每分钟）读白名单里的私聊和机器人私聊（免机器人时是口令群）；白名单外最活跃的 20 个私聊、旁听群、群里 @你 的消息每 `others_interval_s`（默认 5 分钟）读一次，只转告你「谁、前 40 字」，不存进消息表、不交给 AI 服务。免机器人时默认不搜群里 @你。
- **存什么。** 白名单会话里对方的消息原文、草稿，以及给你的通知（里面有别人消息的前 40 字和草稿正文）存在本机 SQLite（`~/.standin/`，权限 600）；免机器人时通知另外追加到 `~/.standin/notices.txt`。过了 `retention_days`（默认 14 天）清空正文，只留哈希；过期还没发出的通知不再发。日志只记哈希、长度和拒绝码。
- **发给谁。** 只有白名单会话的内容会作为提示词发给你配置的 AI 服务：本批消息加上这个会话最近 20 条（双方的话都有），再加上你写的口吻说明和这个人的备注。
- **背景要你自己攒。** 刚装上它只知道聊天上下文，草稿回得一般是正常的。先在演练模式跑几天，看草稿哪里不对，把缺的背景补进 `profile_file`（你的口吻和规矩）、`~/.standin/notes/<chat_id>.md`（对每个人的备注）和 `knowledge_dir`（可查的资料，只有能读文件的运行时用得上），再往下一档走。它不会自己往这些文件里写东西。

细节见 [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md) 第 13 节。

## 从演练到真发

```bash
./standin mode notify      # 1. 不自动代回，只通知你：草稿、上报、有人找你。观察一两天
./standin approve 12       # 2. 逐条放行草稿；也可以在机器人私聊或口令群里回「发 12」
./standin mode live        # 3. 白名单私聊真的代回
```

- 第 2 步：`approve` 只记一张批准票据（绑定草稿正文、24 小时过期），下一轮 tick 才发，闸门的其余检查照做。**notify 模式下批准的草稿也是以你本人身份发给对方。** 演练模式下 `approve` 会被拒。草稿正文不能改：想改就自己在飞书里回。
- 第 3 步：切到 live 前逐项检查，缺一项就拒绝：白名单不为空；最近一次 `doctor` 在 24 小时内，而且没有 ✘；看得到可用的 refresh token；有发送权限（`auth check` 的输出看不懂、确认不了时也拒绝）。免机器人时还要有核对通过的口令群，没有就拒绝，并告诉你怎么建。配置文件里写 `mode = live` 不算数，只认这条命令留下的记录。
- 通知发到哪：带机器人时是机器人私信；免机器人时是口令群，没配口令群走本机通知（见上面「常驻」）。
- 免机器人时，运行中发现库里是 live 而口令群没配或被停用：这一轮一条都不发，降回 notify，本机通知你一次。
- live 模式下每发出一条，本轮结束时合成一条通知抄送你：谁、来信前 40 字、回了什么（`notify_each_send = off` 可关）。

## 出事了怎么停

| 做法 | 生效时间 |
|---|---|
| `./standin stop` | 立刻。写 STOP 文件，并对正在跑的代理进程组发 SIGTERM。之后每次发送前，闸门第一项就查这个文件。`./standin start` 恢复。 |
| 机器人私聊或口令群里发「停」（或 `stop`） | 不是立刻。它不常驻监听，只在每轮开头读一次口令；一轮里每次发送前，距上次读满 30 秒才再读一次。所以最坏情况下，「停」发出后约 30 秒内，正在进行的那一轮仍可能发出回复；没有轮在跑时，要等下一轮开始（定时服务默认每 60 秒一轮）。发「开」恢复。 |
| `./standin mode dry-run` | 下一次发送前生效，什么都不发，连给你的私信也不发（免机器人时通知只走本机）。 |
| 免机器人、没配口令群 | 没有远程喊停，只能在这台电脑上 `./standin stop`（立刻生效）。这种情况下也开不了全自动：能发出去的只有你在 notify 模式下逐条 `approve` 的草稿。 |
| `./standin service uninstall --apply` | 卸掉定时服务，不再自动跑。 |

读不到机器人私聊（免机器人时：口令群读不到或核对不过）时，它不知道你有没有发「停」，这一轮一条都不发（也不派代理）；连续 10 分钟读不到会通知你一次。口令群明确不合格（群里有了别人、有了机器人、成了外部群）时停用口令群，模式降回 notify。停机期间新来的消息不会丢：`start` 之后照常处理（只回 24 小时内的；你在这期间自己回过的会让路）。不想让它补回，先在飞书里回掉，或者把那个会话 `deny` 掉。

口令只在同时满足四个条件时执行：会话是配置里的机器人私聊或口令群、发送人是你、消息晚于安装时间、整句精确匹配。全部口令：`停` `开` `状态` `发 N` `不发 N`（英文 `stop` `start` `status` `send N` `drop N`）。它自己发进口令群的通知按消息 id 认出来跳过，哪怕全文恰好是一句口令也不会被执行。

发错或可能重复时：

- `./standin status` 第一行出现「‼」：同一条回复在会话里出现了不止一次。会话已锁住，你在飞书里处理完后运行 `./standin unlock <chat_id> --sent`。
- 会话因「结果不明」锁住：它会每轮自动读回核对。两次完整读（间隔至少 10 分钟、晚于发送 15 分钟）都找不到，就解锁、不重发，把原回复转成草稿，并提醒你「可能已延迟送达，先在飞书里看一眼再决定」。读不全满 2 小时会私信你一次。你也可以手动定论：`./standin unlock <chat_id> --sent` 或 `--not-sent`（选后者会在下一轮重新起草，用新的幂等键）。

## 常见卡点

- **管理员审批**：发布应用、`im:message.send_as_user`、`search:message` 一般都要管理员同意。等不了就先用免机器人选项（`./standin init --no-bot`），不用发布应用，演练只要两项读权限；要批的东西写在 [docs/ADMIN.zh.md](docs/ADMIN.zh.md)，可以直接转给管理员。
- **缺发送权限**：闸门拒发，草稿上记 `missing_scope`，通知里写明缺哪项、怎么补；`approve` 也会直接说缺哪项。只读的演练不受影响。
- **用了一两个小时就断了**：没开「刷新 user_access_token」，或者加了权限、发了新版本后没有重新 `auth login`。`./standin doctor` 的「授权」一项会直接说没有 refresh token。飞书身份不可用时，它停止派代理，私信你一次，恢复后再私信一次。
- **登录快到期会提前提醒。** 默认提前 3 天提醒一次；不想要，就在 `[owner]` 下把 `login_warn_days` 设成 `0`。
- **init 说认不出机器人私聊**：先在飞书里给你的应用机器人发一句话，再重跑 `./standin init`；还不行就从它列出的候选里挑一个，用 `--bot-chat` 指定。
- **init 或 doctor 说飞书命令行「N 秒没有返回」**：这是超时，不是找不到。经 npx 启动在机器忙时可能要三十多秒；全局安装（`npm i -g @larksuite/cli`，`lark_cmd` 写 `lark-cli` 或绝对路径）快得多。`init` 固定等 30 秒；`doctor` 和日常运行的等待时间可以用 `lark_timeout_s` 调大。
- **定时服务装了不跑**：`./standin doctor` 看「心跳」；后台环境找不到命令时，把配置里的 `lark_cmd` 和代理命令写成绝对路径，再重新 `service install --apply`。日志在 `~/.standin/logs/`，可以用 `./standin log --chat <chat_id>` 看（日志不记正文，只记哈希、长度和拒绝码）。
- **代理没登录或额度用完**：只认明确的文案（未登录、401、403、429、额度用完），认出来就 30 分钟内不派、不计失败次数，私信你一次。超时、崩溃不算「不可用」，按这批消息的普通失败算：退避 10 分钟重试，次数用完就告诉你「助手没能处理某某的几条消息」。
- **配置写错**：不认识的节或键直接报错并给出行号。注释只能独占一行（`;` 或 `#` 开头），写在值后面会被当成值的一部分。`extra_args` 里不能再给改工具、权限、沙箱、MCP、可写目录、读哪些设置的参数（例如 `--tools`、`--allowedTools`、`--permission-mode`、`-s`、`-c`、`--add-dir`、`--setting-sources`），否则拒绝启动；用 claude、codex 运行时时 `extra_args` 要以 `-` 开头的参数开始（开头的裸词会被当成前一个默认参数的值）。
- **为什么这一轮没派代理**：`./standin tick --verbose` 会说原因，例如「先等你自己回，还剩 80 秒」（`wait_for_owner_s`，默认 120 秒），或「你在这批消息之后说过话，让路」；也会说这一轮读没读白名单外私聊和群里 @我、下次什么时候读。
- **为什么它没回**：`./standin drafts` 看草稿和拒绝码（例如 `owner_replied` 你已经回过、`outside_hours` 不在发送时段、`needs_owner` 像是在替你做承诺、`text_secret` 正文像带了密钥）。「收到」「好的」「谢谢」这类 8 个字以内的寒暄直接跳过，不起代理。

## 已知限制

见 [docs/LIMITATIONS.md](docs/LIMITATIONS.md)。每一条「它能做什么」对应哪个测试，见 [CLAIMS.md](CLAIMS.md)。安全问题怎么报告，见 [SECURITY.md](SECURITY.md)。想了解为什么这样设计，见 [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md)。

## 许可

MIT，见 [LICENSE](LICENSE)。

## FAQ / Common Questions

### Does it send messages automatically?
No. The default mode is rehearsal, and every real send goes through the single `standin tick` gate after checks.

### Which conversations are handled?
Only allowlisted one-to-one chats are delegated to an agent. Group mentions and other chats are reported to the owner without an automatic reply.

### Where does data leave the machine?
The project uses the configured local Feishu CLI profile and agent runtime. Its built-in controls do not make the external service local, so review your runtime configuration before enabling live mode.

### Is it a bot framework?
No. It is designed to act through the owner's authenticated Feishu identity and preserves the repository's unofficial, rehearsal-first boundary.

## Related Projects & Author

This repository is part of a local-first agent and messaging portfolio.

- [feishu-standin](https://github.com/zhouyi-xiaoxiao/feishu-standin)
- [wechat-local-gateway](https://github.com/zhouyi-xiaoxiao/wechat-local-gateway)
- [whatsapp-local-gateway](https://github.com/zhouyi-xiaoxiao/whatsapp-local-gateway)
- [openclaw-foundry-socialos](https://github.com/zhouyi-xiaoxiao/openclaw-foundry-socialos)
- [Zhouyi Xiaoxiao](https://zhouyixiaoxiao.com/)
