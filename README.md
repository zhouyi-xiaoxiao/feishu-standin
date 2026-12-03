# feishu-standin

[English](README.en.md)

你不在的时候，它以你本人的飞书身份读白名单里的一对一私聊，交给一个 AI 代理（Claude Code、Codex 或任意命令）起草回复，回复过了一道写在代码里的发送闸门才会发出。

版本 0.1.0。Python 3.9 以上，只用标准库，免安装。支持 macOS 和 Linux。

## 它不是什么

- 不是机器人答疑框架。回复挂在你本人名下，不是机器人账号。
- 不在群里代回。群里有人 @你，它只私信告诉你。
- 不替你做决定。碰到时间、钱、会议、权限，它交给你自己定。
- 不是装上就自动回。默认是演练模式，什么都不发；要真发得你自己切换，切换前有检查。
- 不是多渠道助手。只做飞书。

## 它怎么保证不乱发

- **代理只交回 JSON，发送只有一个出口。** 代理进程拿不到发送命令；用 Claude Code 时连 shell 和写文件的工具都不给。真正发消息的只有 `standin tick`，每条都要过闸门。
- **只回白名单里的一对一私聊。** 白名单外的私聊和群里 @你，只私信告诉你「谁找你、说了什么」，不起代理；它们默认每 5 分钟才读一次（`[reply] others_interval_s = 300`，0 表示每轮都读），白名单会话和机器人私聊每轮都读。
- **你本人说过话就让路。** 派代理前看一次，发送前再现读一次会话；你在对方消息之后说过任何话，这条就不回了。先后按每条消息的顺序号（`message_position`）比，同一分钟里的也分得清。
- **Claude Code 工人不读你的全局说明。** 默认带 `--setting-sources ""`，工人看不到你的用户级设置和 CLAUDE.md（`[agent] user_settings = off`；改成 `on` 时 `doctor` 给 ⚠）。
- **一条消息最多一条回复。** 先把「要发」写进本地库再发；结果不明就锁住这个会话、读回核对，绝不自动重发。
- **身份声明由代码加。** 每条代回前面加「我是小周的 AI 助手，先替小周回一下：」，不靠模型自觉。

## 上手

企业租户里，发布应用和几项敏感权限通常要管理员批，个人做不完；要批的东西写在 [docs/ADMIN.zh.md](docs/ADMIN.zh.md)，可以直接转给管理员。其余步骤都在你自己的电脑上做。

### 0. 准备（你自己）

- Python 3.9 以上；Node.js 和 npm（装飞书命令行用）。
- 一个已经登录、能正常用的代理：Claude Code 或 Codex（Claude Code 在真实环境里验证过；Codex 只有自动测试，装好后先跑 `./standin doctor --deep`）。也可以用任意命令，约定见 [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md)。
- 飞书命令行 1.0.100 或更高。建议全局安装并固定版本，不要依赖 npx 的缓存：

```bash
npm i -g @larksuite/cli@1.0.100
git clone https://github.com/zhouyi-xiaoxiao/feishu-standin.git && cd feishu-standin
./standin --version
```

### 1. 建飞书应用（你自己建，发布要管理员批）

下面两条是飞书命令行自己的命令，参数对照过 1.0.100 的 `--help`：

```bash
lark-cli config init --new --name standin     # 会打开浏览器建自建应用；国际版加 --brand lark（未验证）
```

然后在开发者后台：

1. 打开「机器人」能力，可见范围包含你自己。
2. 按 [docs/ADMIN.zh.md](docs/ADMIN.zh.md) 勾权限。
3. 在安全设置里打开「刷新 user_access_token」。不开的话，用户令牌大约两小时后失效，它会停摆。
4. 建版本并发布。**这一步和第 2、3 步里的敏感权限，企业租户一般要管理员审批。**

### 2. 以你本人身份授权（你自己）

```bash
lark-cli --profile standin auth login --scope "im:message:readonly im:chat:read search:message im:message im:message.send_as_user"
```

然后在飞书里找到你的应用机器人，给它发一句「hi」。这样才有「你和机器人的私聊」，之后它用这个私聊通知你、收你的口令。

### 3. 生成配置、自检、选人、演练（你自己）

```bash
./standin init                 # 读你的 open_id、认出你应用机器人的私聊、问称呼和运行时，写 ~/.standin/standin.ini（权限 600）
./standin doctor               # 每项 ✔ ⚠ ✘ 加一行修法；退出码 0 全过、1 有 ⚠、2 有 ✘
./standin doctor --deep        # 真跑一次代理：确认提示词能送到、输出能解析，并用一个要求执行 shell 的探针确认被拒（会花少量 token）
./standin chats                # 列最近 50 个私聊和 chat_id（--all 最多 500 个）
./standin allow 阿明            # 按名字或 chat_id 加白名单；重名时报错，改用 chat_id；机器人私聊、群、列表里找不到的 id 都拒绝
./standin tick --verbose       # 演练一轮：只读、只起草，什么都不发
./standin drafts               # 看草稿：对方原话、会回什么；演练草稿标着「live 模式下会发出」
```

`init` 也能全靠参数跑完，例如 `./standin init --yes --name 小周 --runtime codex`；`./standin init --help` 看全部参数。

机器人私聊往往有十几个（审批、日历助手、会议助手这类系统机器人也算），`init` 按「私聊对象就是 `auth status` 里应用机器人的 openId」认；只有 `auth status` 给不出这个 openId、而且私聊列表读全了，才按「私聊名字等于应用名」认（同一租户里可能有别人建的同名应用），输出里写明是按哪条认出来的；认不出就列出候选，让你先给应用机器人发一句话再重跑，或用 `--bot-chat` 指定。之后 `doctor` 和每一轮都核对机器人私聊的对象是不是你的应用机器人：对不上时 `doctor` 给 ✘，`tick` 直接停机（写 STOP）并私信你，因为它读不到你发给应用机器人的「停」。

### 4. 常驻（你自己）

```bash
./standin service install          # 只打印要写的内容，什么都不动；macOS 用 launchd，Linux 有 systemd 就用用户定时器
./standin service install --apply  # 确认后才写入并加载
./standin service install --cron   # 没有 systemd 时用 cron
./standin status                   # 模式、上一轮时间、下一次读白名单外私聊和 @我 的时间、锁住的会话、待处理数、令牌状态
```

没有 launchd、systemd 的环境（tmux、容器）用前台循环：`./standin run` 每 `tick_interval_s`（默认 60 秒）跑一轮，每轮打印一行摘要；Ctrl-C、SIGTERM 或关掉终端都会退出：退出前终止在跑的代理，这一轮已经起草好的回复不再发出，存成草稿（拒绝码 `stopped`）。一轮出错不会退出，原因打在摘要行，调用栈写到 stderr，连续 3 轮出错会用本机通知提醒你。别和定时服务同时开：同时开也不会重复发，撞上的那一轮只是跳过。

生成的服务里会把当前的 PATH、HOME、USER 写全：定时服务的环境很干净，找不到飞书命令行和代理是最常见的「装了不跑」。Linux 上要在你没登录时也跑，再执行 `loginctl enable-linger $USER`。

## 从演练到真发

```bash
./standin mode notify      # 1. 不自动代回，只用机器人私信你：草稿、上报、有人找你。观察一两天
./standin approve 12       # 2. 逐条放行草稿；也可以在机器人私聊里回「发 12」
./standin mode live        # 3. 白名单私聊真的代回
```

- 第 2 步：`approve` 只记一张批准票据（绑定草稿正文、24 小时过期），下一轮 tick 才发，闸门的其余检查照做。**notify 模式下批准的草稿也是以你本人身份发给对方。** 演练模式下 `approve` 会被拒。草稿正文不能改：想改就自己在飞书里回。
- 第 3 步：切到 live 前检查三件事，缺一件就拒绝：白名单不为空；最近一次 `doctor` 在 24 小时内，而且没有 ✘；看得到可用的 refresh token。配置文件里写 `mode = live` 不算数，只认这条命令留下的记录。
- live 模式下每发出一条，本轮结束时合成一条机器人私信抄送你：谁、来信前 40 字、回了什么（`notify_each_send = off` 可关）。

## 出事了怎么停

| 做法 | 生效时间 |
|---|---|
| `./standin stop` | 立刻。写 STOP 文件，并对正在跑的代理进程组发 SIGTERM。之后每次发送前，闸门第一项就查这个文件。`./standin start` 恢复。 |
| 机器人私聊里发「停」（或 `stop`） | 不是立刻。它不常驻监听，只在每轮开头读一次口令；一轮里每次发送前，距上次读满 30 秒才再读一次。所以最坏情况下，「停」发出后约 30 秒内，正在进行的那一轮仍可能发出回复；没有轮在跑时，要等下一轮开始（定时服务默认每 60 秒一轮）。发「开」恢复。 |
| `./standin mode dry-run` | 下一次发送前生效，什么都不发，连给你的私信也不发。 |
| `./standin service uninstall --apply` | 卸掉定时服务，不再自动跑。 |

读不到机器人私聊时，它不知道你有没有发「停」，这一轮一条都不发（也不派代理）；连续 10 分钟读不到会私信你一次。停机期间新来的消息不会丢：`start` 之后照常处理（只回 24 小时内的；你在这期间自己回过的会让路）。不想让它补回，先在飞书里回掉，或者把那个会话 `deny` 掉。

机器人私聊口令只在同时满足四个条件时执行：会话是配置里的机器人私聊、发送人是你、消息晚于安装时间、整句精确匹配。全部口令：`停` `开` `状态` `发 N` `不发 N`（英文 `stop` `start` `status` `send N` `drop N`）。

发错或可能重复时：

- `./standin status` 第一行出现「‼」：同一条回复在会话里出现了不止一次。会话已锁住，你在飞书里处理完后运行 `./standin unlock <chat_id> --sent`。
- 会话因「结果不明」锁住：它会每轮自动读回核对。两次完整读（间隔至少 10 分钟、晚于发送 15 分钟）都找不到，就解锁、不重发，把原回复转成草稿，并提醒你「可能已延迟送达，先在飞书里看一眼再决定」。读不全满 2 小时会私信你一次。你也可以手动定论：`./standin unlock <chat_id> --sent` 或 `--not-sent`（选后者会在下一轮重新起草，用新的幂等键）。

## 常见卡点

- **管理员审批**：发布应用、`im:message.send_as_user`、`search:message` 一般都要管理员同意。把 [docs/ADMIN.zh.md](docs/ADMIN.zh.md) 发给管理员。
- **用了一两个小时就断了**：没开「刷新 user_access_token」，或者加了权限、发了新版本后没有重新 `auth login`。`./standin doctor` 的「授权」一项会直接说没有 refresh token。飞书身份不可用时，它停止派代理，私信你一次，恢复后再私信一次。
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
