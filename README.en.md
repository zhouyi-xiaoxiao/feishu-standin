# feishu-standin

[中文](README.md)

While you are away, it reads the one-to-one Feishu chats on your allowlist as you, asks the AI service you configure to draft replies, and sends a reply only after it passes a send gate written in code. If you already have a Feishu CLI login, it can run without a bot and without publishing an app, using only that logged-in identity of yours.

Version 0.3.4. Python 3.9+, standard library only, no install step. macOS, Windows and Linux; every push to a branch runs the full test suite on all three with Python 3.9 and 3.13, see [Actions](https://github.com/zhouyi-xiaoxiao/feishu-standin/actions/workflows/tests.yml).

## What it is not

- Not a bot Q&A framework. Replies appear under your own name, not a bot account.
- It does not reply in groups. If someone @mentions you in a group, it only tells you in a private message.
- It does not decide for you. Anything about time, money, meetings or permissions goes to you.
- Not "install and it starts replying". The default mode is a dry run that sends nothing. Real sending needs an explicit switch, with checks.
- Not a multi-channel assistant. Feishu only.

## How it avoids sending the wrong thing

- **The agent only returns JSON; there is one way out.** Only `standin tick` sends messages, and every message goes through the gate. The `claude` and `codex` presets give the agent no send command (Claude Code also gets no shell and no file-writing tools). With `runtime = command` you plug in your own program; it runs under your account, and what it can do is your responsibility (`examples/agent_http.py` only makes HTTP requests).
- **Allowlisted one-to-one chats only.** Other private chats and group @mentions only produce a note to you ("who, and what they said"); no agent is started. They are read every 5 minutes by default (`[reply] others_interval_s = 300`; 0 reads them every round); allowlisted chats and the bot chat (without a bot: the command group) are read every round.
- **Watched groups only forward notices.** Configured groups are read every 5 minutes by default; new messages are forwarded to you, not stored in the message table, and never answered in the group.
- **It steps aside once you have spoken.** It checks before starting the agent and re-reads the chat right before sending; if you said anything after the incoming message, it does not reply. Order is decided by each message's position number (`message_position`), so messages within the same minute are told apart.
- **User-level settings are isolated by default, opt-in when needed.** Claude Code runs with `--setting-sources ""` and Codex with `--ignore-user-config` by default (`[agent] user_settings = off`). If you configure a custom model provider or transport settings via `settings.json` or `~/.codex/config.toml`, set `[agent] user_settings = on` (`init --runtime codex` enables this automatically when detected; Codex's `-s read-only` sandbox remains enforced, and `doctor` shows a ⚠ reminder).
- **At most one reply per incoming message.** It records the intent locally before sending. If the outcome is unclear, it locks the chat and reads back to reconcile. It never resends automatically.
- **The AI disclosure is added by code.** Each reply starts with a disclosure such as "This is Xiaozhou's AI assistant, replying for Xiaozhou:", independent of the model.

## Setup

**Let Codex set it up for you (macOS & Windows):** The repository root includes [AGENTS.md](AGENTS.md). You can paste `https://github.com/zhouyi-xiaoxiao/feishu-standin` straight into Codex and ask it to follow `AGENTS.md` to set up and run a dry-run round on your machine — it checks prerequisites, configures `codex` as the reply-drafting runtime (including custom providers in `config.toml`), and rehearses everything in `dry-run` mode without sending any message.

There are two ways to set it up; pick one. If you only want to try it first, take the no-bot path: no app has to be published.

| | No bot (no app to publish) | With a bot |
|---|---|---|
| What you create | No bot and no published app; it uses the identity you are already logged in with in the Feishu CLI (the CLI itself is tied to an app, see 1A) | A custom company app: bot capability, permissions, a published version |
| What may need an admin | Whether the scopes requested at login need approval is up to Feishu's login page | Publishing the app and a few sensitive permissions usually need an admin in a company tenant |
| Notices to you | Sent to your command group if you set one up; otherwise local notifications, also appended to `~/.standin/notices.txt` | Bot messages |
| Stopping it remotely | Send 「停」 in the command group; without one, only `./standin stop` on this computer | Send 「停」 in the bot chat |
| Fully automatic (live) | Needs a command group that passes the check | Yes |

### 0. Prerequisites (both paths)

- Python 3.9+; Node.js and npm (for the Feishu CLI).
- An AI service: any command-line program that reads the prompt on stdin and writes one JSON object to stdout (`runtime = command`; see the contract in [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md), Chinese). `examples/agent_http.py` connects to any OpenAI-compatible chat completions endpoint; how to configure it is at the top of that file. There are also two built-in presets, `claude` and `codex`, which only save you from writing the command line yourself: they work once the matching CLI is installed and logged in on this computer (both presets have been verified with `doctor --deep`; if Codex uses a custom provider in `~/.codex/config.toml`, `init --runtime codex` automatically turns on `user_settings = on`).
- Feishu CLI 1.0.100 or newer. Install it globally with a pinned version instead of relying on the npx cache:

```bash
npm i -g @larksuite/cli@1.0.100
git clone https://github.com/zhouyi-xiaoxiao/feishu-standin.git && cd feishu-standin
./standin --version          # On Windows (PowerShell or CMD): .\standin.cmd --version or python standin --version
```

In the commands below, `./standin` is shown for macOS / Linux / Git Bash / WSL2; on native Windows PowerShell or CMD, replace `./standin` with `.\standin.cmd` (or `python standin`) — all subcommands and flags are identical.

An install made with `git clone` keeps up with new versions by itself (see "Automatic upgrades" below); a downloaded archive does not.

### 1A. No bot: log in and configure

Every Feishu CLI profile is tied to an app. If you already have a login that works (for example an app someone else set up that you also use), run the two lines below. If you have never configured the CLI, first run `lark-cli config init --new` (it opens a browser to create a custom app; no bot capability needed), then log in. Whether a new app's user scopes work without publishing a version has not been verified; see [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

```bash
lark-cli auth login --scope "im:message:readonly im:chat:read"   # reading only needs these two; skip if already logged in
./standin init --no-bot          # writes bot = off and [reply] groups = ignore; looks for no bot chat
```

To use an existing named profile, add `--profile NAME` (to both `init` and `auth login`); without it the Feishu CLI's current default is used and `lark_profile` is left empty in the config.

To stop it remotely, get notices in Feishu, or turn on fully automatic mode, also create a **command group**: in Feishu, create a new group without choosing any members, so that you are its only member. Then:

```bash
./standin control "My commands"   # by group name or chat_id; a duplicate name is an error, use the chat_id. Or pass --control-chat to init
./standin control off             # stop using it
```

It reads commands in this group and posts notices to it as you. When you set it, in `doctor`, before switching to live, and every 10 minutes while running, it checks that you are the only member, there is no bot or agent in it, it is a private (not public) group, it is not an external group, you are the owner, its status is normal, and it is not on the allowlist; if a message from anyone else shows up in the group, it re-checks at once instead of waiting 10 minutes. If the group clearly fails (for example someone was added), it is disabled: the mode drops back to notify, a local notification says why, and nothing more is posted to that group. If the group info cannot be read, that round sends nothing. Notices contain draft text and summaries of other people's messages, so do not add people to this group later: new members may be able to see its history.

Posting notices to the command group, releasing drafts in notify mode, and fully automatic replies all need the send scopes `im:message` and `im:message.send_as_user`; a dry run does not. The 「权限」 (permissions) item in `./standin doctor` says which are missing and how to add them.

### 1B. With a bot: create the app, authorize, configure

These are the Feishu CLI's own commands; the flags were checked against the 1.0.100 `--help`:

```bash
lark-cli config init --new --name standin     # opens a browser to create a custom app; international Lark: add --brand lark (unverified)
```

Then, in the developer console:

1. Enable the bot capability, with yourself in its visibility range.
2. Add the permissions listed in [docs/ADMIN.zh.md](docs/ADMIN.zh.md).
3. In the security settings, turn on refreshing of `user_access_token`. Without it, the user token expires after about two hours and it stops working.
4. Create a version and publish it. **In a company tenant, this step and the sensitive permissions in steps 2 and 3 usually need admin approval.**

```bash
lark-cli --profile standin auth login --scope "im:message:readonly im:chat:read search:message im:message im:message.send_as_user"
```

Then find your app's bot in Feishu and send it "hi". That creates the private chat between you and the bot, which it uses to notify you and to receive your commands.

```bash
./standin init                 # reads your open_id, recognises your app bot's chat, asks your name and runtime, writes ~/.standin/standin.ini (mode 600)
```

`init` can also run entirely from flags, for example `./standin init --yes --name Xiaozhou --runtime command --command "python3 /absolute/path/examples/agent_http.py" --language en`; see `./standin init --help`. When it asks for the runtime, it suggests whichever preset is on your PATH, and `command` if neither is. Command output, notices to you and the default config comments are in Chinese; `language = en` switches the language of the replies (the prompts and the default disclosure text) to English.

You often have a dozen or more bot chats (system bots such as approvals, calendar or meetings count too). `init` picks the one whose peer is the app bot's openId from `auth status`; only when `auth status` gives no such openId and the chat list was read in full does it fall back to the one named like the app (someone else in the tenant may have an app with the same name). It says which rule matched; if none matches it lists the candidates and asks you to message your app's bot first and rerun, or pass `--bot-chat`. After that, `doctor` and every round check that the bot chat's peer is your app bot: on a mismatch `doctor` shows ✘ and `tick` stops (writes STOP) and messages you, because it could not read a "停" you send to your app bot.

### 2. Self-check, pick people, dry run (both paths)

```bash
./standin doctor               # each item ✔ ⚠ ✘ plus a fix; exit code 0 all good, 1 warnings, 2 failures
./standin doctor --deep        # runs the agent once: checks the prompt arrives and the output parses, and probes that a shell request is refused (costs a few tokens)
./standin chats                # the 50 most recent private chats and their chat_id (--all: up to 500)
./standin allow 阿明            # add by name or chat_id; a duplicate name is an error; the bot chat, groups and ids not in the list are refused
./standin tick --verbose       # one dry-run round: read and draft only, send nothing
./standin drafts               # see the drafts: what they wrote, what it would reply; dry-run drafts say "would be sent in live mode"
```

Without a bot, the bot items in `doctor` read 「未启用（免机器人选项）」 (not enabled, no-bot option) and the command group gets its own item; `doctor --send-test` posts a test message to the command group.

### 3. Run it on a timer (both paths)

```bash
./standin service install          # prints what it would write; changes nothing. launchd on macOS, schtasks on Windows, systemd on Linux
./standin service install --apply  # writes and loads it (runs windowless via pythonw.exe on Windows)
./standin service install --cron   # cron, on Linux when there is no systemd
./standin status                   # mode, last round, next read of other private chats and @mentions, locked chats, pending count, token state, automatic upgrades
```

Where there is no launchd or systemd (tmux, containers), use the foreground loop: `./standin run` runs one round every `tick_interval_s` (60 s by default) and prints one summary line per round; Ctrl-C, SIGTERM or closing the terminal stops it: any running agent is terminated first, and replies already drafted in that round are not sent but kept as drafts (refusal code `stopped`). An error in one round does not stop the loop: the reason goes on the summary line, the stack trace to stderr, and after 3 failed rounds in a row you get a local desktop notification. Do not run it next to the timer service: nothing gets sent twice, but rounds that collide are simply skipped.

The generated service carries your current PATH, HOME and USER: timer environments are minimal, and "installed but never runs" is usually a missing CLI or agent on PATH. On Linux, to keep running while you are logged out, also run `loginctl enable-linger $USER`.

Without a bot and without a command group, notices to you are local: a system notification on macOS, `notify-send` on Linux, and otherwise a file `~/.standin/ALERT`; each one is also appended to `~/.standin/notices.txt` (cleaned up after `retention_days`). `./standin status` says how many you have not seen and lists them.

### Optional: watch a few groups

1. List recent active groups with `./standin chats --groups`; add `--all` for more.
2. Add the `chat_id` values to `watch_groups` under `[reply]`, separated by commas (up to 10).
3. They are read every 5 minutes by default (the interval is `others_interval_s`); the latest three messages per group are forwarded individually and the rest as a count.
4. Watching only forwards notices to you: it does not store the messages in the message table, start an agent, or reply in the group.

## Automatic upgrades

If you installed with `git clone`, every 24 hours (`[update] interval_h`), at the very start of a round, it checks `origin` for a higher release tag (of the form `v1.2.3`). If there is one it fast-forwards to it and the next round runs the new code; `./standin run` restarts itself after that round. `./standin status` shows "upgraded to x.y.z" or why this check was skipped; a successful upgrade sends no notice.

Safeguards:

- Only the tags `origin` has now count. Fast-forward only: it never downgrades and never changes the remote. It skips if tracked files have local changes or if you are not on a branch. If the highest tag is not a descendant of the current commit, it falls back to the next one that is, and `status` names the tag it skipped.
- It never overwrites files you have not committed to git: if the new version adds a file at a path where you have a local file (even a config file ignored by `.gitignore`), the upgrade is skipped and the file is named.
- It does not upgrade while a send is in flight, an approval is unused, or an agent is running; it waits for a later round.
- After upgrading it runs `./standin selfcheck` with the new code (imports every module, reads the config, opens the database read-only and checks its version; no network). If that fails it goes back to the previous commit, marks that version as bad so it is not tried again, and tells you once. A failed fast-forward also goes back to the previous commit.
- If an upgrade is interrupted halfway (power loss, killed process), the next start cleans up first: if it had already moved to the new version, it replaces the remaining files and then runs the self-check. If a file matches neither version (you edited it, or it is half-written), it leaves the file alone, stops, tells you once, and starts no agent and sends nothing until that is sorted out. If the self-check had failed and it was going back, it goes on going back; if it had not moved yet, it goes back to the previous commit. Going back overwrites changes made to the program's files after the interruption. If it cannot go back, it tells you what to do; while the program's files are not a complete old version, it starts no agent and sends nothing.
- git is called without a shell, with timeouts, and without running the repository's hooks; it runs detached from the terminal, so an ssh passphrase or host-key prompt fails instead of asking you in the terminal.

By hand: `./standin update` checks and upgrades now; `./standin update --check` only says whether a new version exists; a running `./standin run` switches to the new code before its next round. To turn the automatic check off, set `[update] auto = off` in the config (the manual commands still work). An install from a downloaded archive is not a git checkout and does not upgrade itself.

The risk to know about: automatic upgrades mean running the code behind a new tag on `origin`, on your computer, with your Feishu identity. It is exactly as trustworthy as the remote you cloned from; there is no signature check. If that worries you, set `auto = off`, read the changes yourself, then run `./standin update`. See `CHANGELOG.md` for what changed in each version.

## What it reads and keeps in the background

- **What it reads.** Every round (every minute by default) it reads the allowlisted chats and the bot chat (without a bot: the command group). The 20 most active non-allowlisted private chats, watched groups and group @mentions of you are read every `others_interval_s` (5 minutes by default) only to tell you "who, first 40 characters"; they are not stored in the message table and not given to the AI service. Without a bot, group @mentions are not searched by default.
- **What it keeps.** The other person's messages from allowlisted chats, the drafts, and the notices to you (which contain other people's first 40 characters and draft text) are kept in a local SQLite file (`~/.standin/`, mode 600); without a bot the notices are also appended to `~/.standin/notices.txt`. After `retention_days` (14 by default) the text is cleared and only hashes remain; notices not yet sent by then are never sent. Logs hold hashes, lengths and refusal codes only.
- **What it sends to the AI service.** Only allowlisted chats: the batch, the chat's last 20 messages (both sides), your own style notes and your note on that person.
- **Background is yours to build.** Freshly installed, it only knows the chat context, so ordinary drafts are expected. Run it in dry-run mode for a few days, see where the drafts go wrong, and add what is missing to `profile_file` (your tone and rules), `~/.standin/notes/<chat_id>.md` (a note per person) and `knowledge_dir` (reference material, only for runtimes that can read files) before moving up a mode. It never writes to these files itself.

Details: section 13 of [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md) (Chinese).

## From dry run to real sending

```bash
./standin mode notify      # 1. no automatic replies; only notifies you: drafts, escalations, who is looking for you. Watch for a day or two
./standin approve 12       # 2. release drafts one by one; or reply "send 12" (or 「发 12」) in the bot chat or the command group
./standin mode live        # 3. allowlisted chats get real replies
```

In Windows PowerShell or CMD the same three commands work with `./standin` replaced by `.\standin.cmd`, for example `.\standin.cmd mode live`. The default dry-run mode sends nothing; real sending starts only after you run `mode live` (or approve drafts one by one in notify mode).

- Step 2: `approve` only records an approval ticket (bound to the draft text, expires in 24 hours). The next tick sends it, and every other gate check still applies. **In notify mode an approved draft is still sent to the other person as you.** `approve` is refused in dry-run mode. Drafts cannot be edited; if you want different words, reply yourself in Feishu.
- Step 3: switching to live checks each of the following and refuses if any fails: the allowlist is not empty; the most recent `doctor` run is less than 24 hours old and has no ✘; a usable refresh token is visible; the send scopes are granted (it also refuses if the `auth check` output cannot be understood). Without a bot it also needs a command group that passes the check, and otherwise refuses and tells you how to create one. Writing `mode = live` in the config file does not count; only this command's record does.
- Where notices go: with a bot, bot messages; without a bot, the command group, or local notifications if there is none (see "Run it on a timer" above).
- Without a bot, if a round finds live mode in the database but no usable command group: that round sends nothing, the mode drops back to notify, and you get one local notification.
- In live mode, every reply sent in a round is copied to you in one notice at the end of that round: who, the first 40 characters of their message, and what was sent (`notify_each_send = off` turns this off).

## How to stop it

| Action | When it takes effect |
|---|---|
| `./standin stop` | Immediately. Writes a STOP file and sends SIGTERM to running agent process groups. The gate checks this file first before every send. `./standin start` resumes. |
| Send 「停」 or `stop` in the bot chat or the command group | Not immediately. It does not listen continuously: it reads commands at the start of each round, and before each send in a round it re-reads only if 30 seconds have passed since the last read. So in the worst case a round already in progress may still send replies for about 30 seconds after your message; if no round is running, it waits for the next one (the timer runs every 60 seconds by default). 「开」 or `start` resumes. |
| `./standin mode dry-run` | Before the next send. Sends nothing, not even messages to you (without a bot, notices go only to this computer). |
| No bot and no command group | There is no remote stop; only `./standin stop` on this computer (immediate). In this setup fully automatic mode is not available either: the only things that can be sent are drafts you release one by one with `approve` in notify mode. |
| `./standin service uninstall --apply` | Removes the timer. |

If the bot chat cannot be read (without a bot: the command group cannot be read or fails the check), it cannot know whether you sent "stop", so that round sends nothing (and starts no agent); after 10 minutes of failed reads it tells you once. If the command group clearly fails the check (someone else, a bot, or an external tenant in it), the group is disabled and the mode drops back to notify. Messages that arrive while stopped are not lost: after `start` they are handled as usual (only the last 24 hours; chats where you replied yourself are skipped). If you do not want that, reply in Feishu first or `deny` the chat.

Commands run only if all four hold: the chat is the configured bot chat or command group, the sender is you, the message is newer than the install time, and the whole message matches exactly. Commands: `stop` `start` `status` `send N` `drop N` (Chinese: 停 开 状态 发 N 不发 N). Notices it posts to the command group itself are recognised by message id and skipped, so even a notice whose whole text equals a command is never executed.

If something may have been sent twice:

- `./standin status` starts with "‼": the same reply appears more than once in a chat. The chat is locked; after you deal with it in Feishu, run `./standin unlock <chat_id> --sent`.
- A chat locked because of an unclear outcome: it reads back every round. If two complete reads (at least 10 minutes apart, and later than 15 minutes after the send) find nothing, it unlocks without resending, turns the reply into a draft, and tells you it may still arrive late, so check Feishu first. If reads stay incomplete for 2 hours, it tells you once. You can also decide yourself: `./standin unlock <chat_id> --sent` or `--not-sent` (the latter redrafts in the next round with a new idempotency key).

## Common sticking points

- **Admin approval**: publishing the app, `im:message.send_as_user` and `search:message` usually need an admin. If you cannot wait, start with the no-bot option (`./standin init --no-bot`): no app to publish, and a dry run needs only the two read scopes. What to ask an admin for is in [docs/ADMIN.zh.md](docs/ADMIN.zh.md).
- **Missing send scopes**: the gate refuses to send, the draft is marked `missing_scope`, and the notice says which scope is missing and how to add it; `approve` says so directly too. A read-only dry run is not affected.
- **It stops after an hour or two**: refreshing of `user_access_token` is off, or you added permissions or published a new version without running `auth login` again. `./standin doctor` says so under 「授权」 (authorization). When the Feishu identity is unusable it stops starting agents and tells you once; it tells you again when it recovers.
- **You are warned before your login expires.** By default once, 3 days ahead; set `login_warn_days = 0` under `[owner]` if you do not want the warning.
- **init cannot recognise the bot chat**: send your app's bot a message in Feishu first, then rerun `./standin init`; otherwise pick one of the listed candidates with `--bot-chat`.
- **init or doctor says the Feishu CLI "did not return within N seconds"**: that is a timeout, not a missing CLI. Starting it through npx can take over 30 seconds on a busy machine; a global install (`npm i -g @larksuite/cli`, with `lark_cmd` set to `lark-cli` or an absolute path) is much faster. `init` always waits 30 seconds; for `doctor` and normal runs you can raise `lark_timeout_s`.
- **The timer is installed but nothing happens**: check 「心跳」 (heartbeat) in `./standin doctor`. If the background environment cannot find the commands, use absolute paths for `lark_cmd` and the agent command, then `service install --apply` again. Logs are in `~/.standin/logs/`; `./standin log --chat <chat_id>` shows them (logs hold hashes, lengths and refusal codes, never message text).
- **The agent is logged out or out of quota**: only explicit messages count (not logged in, 401, 403, 429, quota used up). Then no agent is started for 30 minutes, the attempt is not counted, and you are told once. Timeouts, crashes and malformed output are ordinary failures for that batch: retry after 10 minutes. 502, 503 and 504 responses, cut streams, connection resets and failures to connect are counted separately: retry after 10, 20 and 40 minutes, and give up after 4 in a row. When attempts run out you are told which messages it could not handle.
- **Config errors**: an unknown section or key is an error with a line number. Comments must be on their own line (starting with `;` or `#`); text after a value is part of the value. `extra_args` may not repeat flags that change tools, permissions, sandbox, MCP or writable directories, or which settings are read (for example `--tools`, `--allowedTools`, `--permission-mode`, `-s`, `-c`, `--add-dir`, `--setting-sources`); such a config is refused. With the claude or codex runtime, `extra_args` must begin with a flag (a leading bare word would be taken as a value of the preceding default flag).
- **Why no agent ran this round**: `./standin tick --verbose` says why, for example "waiting for you to reply first, 80 s left" (`wait_for_owner_s`, default 120 s), or "you spoke after these messages, yielding"; it also says whether this round read other private chats and @mentions, and when it will next.
- **Why didn't it reply?** `./standin drafts` shows drafts and refusal codes (for example `owner_replied`: you already replied; `outside_hours`; `needs_owner`: looks like a commitment on your behalf; `text_secret`: looks like a secret; `repeat_reply`: it just said the same thing; `claim_done`: says something is done but you never said so; `owner_status`: says what you are doing but you never said so; `wrong_name`: opens with the wrong name). If the other person changed their mind or recalled the message there is no draft; `./standin tick --verbose` shows `peer_more` or `recalled`. Messages from another person's AI assistant are not answered either; what they carry is forwarded to you, unless it only says something like "busy, will reply later". Small talk of at most 8 characters such as 「收到」 「好的」 「谢谢」 or "ok" is skipped without starting the agent.

## Common questions

- **Does it send messages automatically?** Not by default. A new install runs in dry-run mode and sends nothing. In notify mode it sends only the drafts you approve; in live mode it replies by itself in allowlisted one-to-one chats. Every reply goes through the same gate in `standin tick`.
- **Which chats does it answer?** Only the one-to-one chats on your allowlist. Other private chats, group @mentions and watched groups produce a notice to you at most.
- **What leaves this computer?** Messages are read and sent through the Feishu CLI, and text from allowlisted chats goes as prompts to the AI service you configure. Message text is also kept in a local SQLite file, 14 days by default. See [docs/LIMITATIONS.md](docs/LIMITATIONS.md), item 28.
- **Is it a bot, or an official Feishu product?** Neither. Replies are sent under your own Feishu login, and the project is not affiliated with Feishu.

## Known limitations

See [docs/LIMITATIONS.md](docs/LIMITATIONS.md) (Chinese and English). Which test backs each capability: [CLAIMS.md](CLAIMS.md). Reporting security issues: [SECURITY.md](SECURITY.md). Design rationale: [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md) (Chinese).

## License

MIT, see [LICENSE](LICENSE).

## Related projects

- [wechat-local-gateway](https://github.com/zhouyi-xiaoxiao/wechat-local-gateway)
- [whatsapp-local-gateway](https://github.com/zhouyi-xiaoxiao/whatsapp-local-gateway)
- [openclaw-foundry-socialos](https://github.com/zhouyi-xiaoxiao/openclaw-foundry-socialos)

Author: [Zhouyi Xiaoxiao](https://zhouyixiaoxiao.com/)
