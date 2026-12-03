# 安全 / Security

## 报告问题

发现安全问题，请通过本仓库托管平台的私密漏洞报告功能（GitHub 上是 Security → Report a vulnerability）提交，不要开公开 issue。请写清楚：版本、运行时（claude / codex / command）、复现步骤、你认为的影响。报告里不要贴真实的令牌、open_id、chat_id 或聊天内容，用虚构的代替。

这是个人维护的项目，尽力回复，不承诺时限。

Please report security issues privately through the hosting platform's vulnerability reporting (on GitHub: Security → Report a vulnerability), not in a public issue. Include the version, runtime, steps to reproduce and the impact you expect. Do not include real tokens, IDs or chat content. This is a personal project; replies are best effort.

## 我们最关心的几类问题

1. **以机主身份发出了不该发的消息**：发给白名单外的人、发到群里、同一条消息回了两次、在 dry-run 或 notify 模式下未经批准发出、停机后仍发出。
2. **工人拿到了副作用能力**：在默认配置下，代理进程能执行 shell、写文件、联网发消息，或者能影响发送目标。
3. **闸门被绕过**：正文里的密钥、令牌、内网地址、本机路径没被拦下，或者批准票据被复用、篡改后仍能发送。
4. **本地数据泄露**：日志里出现正文或密钥；库文件、日志的权限不是 600。

## 设计上已知、不算漏洞的

这些写在 [docs/LIMITATIONS.md](docs/LIMITATIONS.md) 里：

- 工人和 standin 跑在同一个系统用户下；运行时本身有漏洞或你放宽了权限，工人就能读到本机的飞书命令行凭据。
- Codex 的 read-only 沙箱仍能执行只读 shell 命令；`runtime = command` 时沙箱由你负责。
- 消息原文存在本机明文 SQLite 里，靠文件权限保护；白名单会话的内容会发给你配置的 AI 服务。
- 承诺兜底和正文规则是基于规则和词表的粗筛，会漏。

## 加固建议

- 用 Claude Code 运行时，不配 `knowledge_dir`（工人一个工具都没有）；要配就指向只放资料的子目录。
- 不要往 `extra_args` 里加放开权限的参数（这类参数会被拒绝启动，但别想办法绕过）。
- `lark_cmd` 和代理命令写绝对路径。
- 定期跑 `./standin doctor`；它会扫描日志和库里有没有令牌形态的字符串。
- 状态目录（默认 `~/.standin`）不要放进会同步到云端的目录。
