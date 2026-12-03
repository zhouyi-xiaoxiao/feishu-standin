# feishu-standin

[中文](README.md)

While you are away, it reads the one-to-one Feishu chats on your allowlist as you, asks an AI agent (Claude Code, Codex, or any command) to draft replies, and sends a reply only after it passes a send gate written in code.

Version 0.1.0. Python 3.9+, standard library only, no install step. macOS and Linux.

## What it is not

- Not a bot Q&A framework. Replies appear under your own name, not a bot account.
- It does not reply in groups. If someone @mentions you in a group, it only tells you in a private message.
- It does not decide for you. Anything about time, money, meetings or permissions goes to you.
- Not "install and it starts replying". The default mode is a dry run that sends nothing. Real sending needs an explicit switch, with checks.
- Not a multi-channel assistant. Feishu only.

## How it avoids sending the wrong thing

- **The agent only returns JSON; there is one way out.** The agent process has no send command; with Claude Code it also gets no shell and no file-writing tools. Only `standin tick` sends messages, and every message goes through the gate.
- **Allowlisted one-to-one chats only.** Other private chats and group @mentions only produce a note to you ("who, and what they said"); no agent is started. They are read every 5 minutes by default (`[reply] others_interval_s = 300`; 0 reads them every round); allowlisted chats and the bot chat are read every round.
- **It steps aside once you have spoken.** It checks before starting the agent and re-reads the chat right before sending; if you said anything after the incoming message, it does not reply. Order is decided by each message's position number (`message_position`), so messages within the same minute are told apart.
- **The Claude Code worker does not read your global instructions.** It runs with `--setting-sources ""` by default, so it sees neither your user-level settings nor your CLAUDE.md (`[agent] user_settings = off`; `doctor` warns when it is `on`).
- **At most one reply per incoming message.** It records the intent locally before sending. If the outcome is unclear, it locks the chat and reads back to reconcile. It never resends automatically.
- **The AI disclosure is added by code.** Each reply starts with a disclosure such as "This is Xiaozhou's AI assistant, replying for Xiaozhou:", independent of the model.

## Setup

In a company tenant, publishing the app and a few sensitive permissions usually need admin approval. What to ask for is in [docs/ADMIN.zh.md](docs/ADMIN.zh.md) (Chinese, one page). Everything else happens on your own computer.

### 0. Prerequisites (you)

- Python 3.9+; Node.js and npm (for the Feishu CLI).
- An agent that is already logged in and works: Claude Code or Codex (Claude Code has been verified in a real environment; Codex is covered by automated tests only, so run `./standin doctor --deep` once after setup). Any command also works; see the contract in [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md) (Chinese).
- Feishu CLI 1.0.100 or newer. Install it globally with a pinned version instead of relying on the npx cache:

```bash
npm i -g @larksuite/cli@1.0.100
git clone https://github.com/zhouyi-xiaoxiao/feishu-standin.git && cd feishu-standin
./standin --version
```

### 1. Create the Feishu app (you create it; publishing needs an admin)

These are the Feishu CLI's own commands; the flags were checked against the 1.0.100 `--help`:

```bash
lark-cli config init --new --name standin     # opens a browser to create a custom app; international Lark: add --brand lark (unverified)
```

Then, in the developer console:

1. Enable the bot capability, with yourself in its visibility range.
2. Add the permissions listed in [docs/ADMIN.zh.md](docs/ADMIN.zh.md).
3. In the security settings, turn on refreshing of `user_access_token`. Without it, the user token expires after about two hours and it stops working.
4. Create a version and publish it. **In a company tenant, this step and the sensitive permissions in steps 2 and 3 usually need admin approval.**

### 2. Authorize as yourself (you)

```bash
lark-cli --profile standin auth login --scope "im:message:readonly im:chat:read search:message im:message im:message.send_as_user"
```

Then find your app's bot in Feishu and send it "hi". That creates the private chat between you and the bot, which it uses to notify you and to receive your commands.

### 3. Configure, self-check, pick people, dry run (you)

```bash
./standin init                 # reads your open_id, recognises your app bot's chat, asks your name and runtime, writes ~/.standin/standin.ini (mode 600)
./standin doctor               # each item ✔ ⚠ ✘ plus a fix; exit code 0 all good, 1 warnings, 2 failures
./standin doctor --deep        # runs the agent once: checks the prompt arrives and the output parses, and probes that a shell request is refused (costs a few tokens)
./standin chats                # the 50 most recent private chats and their chat_id (--all: up to 500)
./standin allow 阿明            # add by name or chat_id; a duplicate name is an error; the bot chat, groups and ids not in the list are refused
./standin tick --verbose       # one dry-run round: read and draft only, send nothing
./standin drafts               # see the drafts: what they wrote, what it would reply; dry-run drafts say "would be sent in live mode"
```

`init` can also run entirely from flags, for example `./standin init --yes --name Xiaozhou --runtime codex --language en`; see `./standin init --help`. Command output, notices to you and the default config comments are in Chinese; `language = en` switches the language of the replies (the prompts and the default disclosure text) to English.

You often have a dozen or more bot chats (system bots such as approvals, calendar or meetings count too). `init` picks the one whose peer is the app bot's openId from `auth status`; only when `auth status` gives no such openId and the chat list was read in full does it fall back to the one named like the app (someone else in the tenant may have an app with the same name). It says which rule matched; if none matches it lists the candidates and asks you to message your app's bot first and rerun, or pass `--bot-chat`. After that, `doctor` and every round check that the bot chat's peer is your app bot: on a mismatch `doctor` shows ✘ and `tick` stops (writes STOP) and messages you, because it could not read a "停" you send to your app bot.

### 4. Run it on a timer (you)

```bash
./standin service install          # prints what it would write; changes nothing. launchd on macOS, a systemd user timer on Linux if available
./standin service install --apply  # writes and loads it
./standin service install --cron   # cron, when there is no systemd
./standin status                   # mode, last round, next read of other private chats and @mentions, locked chats, pending count, token state
```

Where there is no launchd or systemd (tmux, containers), use the foreground loop: `./standin run` runs one round every `tick_interval_s` (60 s by default) and prints one summary line per round; Ctrl-C, SIGTERM or closing the terminal stops it: any running agent is terminated first, and replies already drafted in that round are not sent but kept as drafts (refusal code `stopped`). An error in one round does not stop the loop: the reason goes on the summary line, the stack trace to stderr, and after 3 failed rounds in a row you get a local desktop notification. Do not run it next to the timer service: nothing gets sent twice, but rounds that collide are simply skipped.

The generated service carries your current PATH, HOME and USER: timer environments are minimal, and "installed but never runs" is usually a missing CLI or agent on PATH. On Linux, to keep running while you are logged out, also run `loginctl enable-linger $USER`.

## From dry run to real sending

```bash
./standin mode notify      # 1. no automatic replies; only DMs you via the bot: drafts, escalations, who is looking for you. Watch for a day or two
./standin approve 12       # 2. release drafts one by one; or reply "send 12" (or 「发 12」) in the bot chat
./standin mode live        # 3. allowlisted chats get real replies
```

- Step 2: `approve` only records an approval ticket (bound to the draft text, expires in 24 hours). The next tick sends it, and every other gate check still applies. **In notify mode an approved draft is still sent to the other person as you.** `approve` is refused in dry-run mode. Drafts cannot be edited; if you want different words, reply yourself in Feishu.
- Step 3: switching to live checks three things and refuses if any fails: the allowlist is not empty; the most recent `doctor` run is less than 24 hours old and has no ✘; a usable refresh token is visible. Writing `mode = live` in the config file does not count; only this command's record does.
- In live mode, every reply sent in a round is copied to you in one bot message at the end of that round: who, the first 40 characters of their message, and what was sent (`notify_each_send = off` turns this off).

## How to stop it

| Action | When it takes effect |
|---|---|
| `./standin stop` | Immediately. Writes a STOP file and sends SIGTERM to running agent process groups. The gate checks this file first before every send. `./standin start` resumes. |
| Send 「停」 or `stop` in the bot chat | Not immediately. It does not listen continuously: it reads commands at the start of each round, and before each send in a round it re-reads only if 30 seconds have passed since the last read. So in the worst case a round already in progress may still send replies for about 30 seconds after your message; if no round is running, it waits for the next one (the timer runs every 60 seconds by default). 「开」 or `start` resumes. |
| `./standin mode dry-run` | Before the next send. Sends nothing, not even messages to you. |
| `./standin service uninstall --apply` | Removes the timer. |

If the bot chat cannot be read, it cannot know whether you sent "stop", so that round sends nothing (and starts no agent); after 10 minutes of failed reads it DMs you once. Messages that arrive while stopped are not lost: after `start` they are handled as usual (only the last 24 hours; chats where you replied yourself are skipped). If you do not want that, reply in Feishu first or `deny` the chat.

Bot-chat commands run only if all four hold: the chat is the configured bot chat, the sender is you, the message is newer than the install time, and the whole message matches exactly. Commands: `stop` `start` `status` `send N` `drop N` (Chinese: 停 开 状态 发 N 不发 N).

If something may have been sent twice:

- `./standin status` starts with "‼": the same reply appears more than once in a chat. The chat is locked; after you deal with it in Feishu, run `./standin unlock <chat_id> --sent`.
- A chat locked because of an unclear outcome: it reads back every round. If two complete reads (at least 10 minutes apart, and later than 15 minutes after the send) find nothing, it unlocks without resending, turns the reply into a draft, and tells you it may still arrive late, so check Feishu first. If reads stay incomplete for 2 hours, it tells you once. You can also decide yourself: `./standin unlock <chat_id> --sent` or `--not-sent` (the latter redrafts in the next round with a new idempotency key).

## Common sticking points

- **Admin approval**: publishing the app, `im:message.send_as_user` and `search:message` usually need an admin. Send them [docs/ADMIN.zh.md](docs/ADMIN.zh.md).
- **It stops after an hour or two**: refreshing of `user_access_token` is off, or you added permissions or published a new version without running `auth login` again. `./standin doctor` says so under 「授权」 (authorization). When the Feishu identity is unusable it stops starting agents and tells you once; it tells you again when it recovers.
- **init cannot recognise the bot chat**: send your app's bot a message in Feishu first, then rerun `./standin init`; otherwise pick one of the listed candidates with `--bot-chat`.
- **init or doctor says the Feishu CLI "did not return within N seconds"**: that is a timeout, not a missing CLI. Starting it through npx can take over 30 seconds on a busy machine; a global install (`npm i -g @larksuite/cli`, with `lark_cmd` set to `lark-cli` or an absolute path) is much faster. `init` always waits 30 seconds; for `doctor` and normal runs you can raise `lark_timeout_s`.
- **The timer is installed but nothing happens**: check 「心跳」 (heartbeat) in `./standin doctor`. If the background environment cannot find the commands, use absolute paths for `lark_cmd` and the agent command, then `service install --apply` again. Logs are in `~/.standin/logs/`; `./standin log --chat <chat_id>` shows them (logs hold hashes, lengths and refusal codes, never message text).
- **The agent is logged out or out of quota**: only explicit messages count (not logged in, 401, 403, 429, quota used up). Then no agent is started for 30 minutes, the attempt is not counted, and you are told once. Timeouts and crashes are ordinary failures for that batch: retry after 10 minutes, and when attempts run out you are told which messages it could not handle.
- **Config errors**: an unknown section or key is an error with a line number. Comments must be on their own line (starting with `;` or `#`); text after a value is part of the value. `extra_args` may not repeat flags that change tools, permissions, sandbox, MCP or writable directories, or which settings are read (for example `--tools`, `--allowedTools`, `--permission-mode`, `-s`, `-c`, `--add-dir`, `--setting-sources`); such a config is refused. With the claude or codex runtime, `extra_args` must begin with a flag (a leading bare word would be taken as a value of the preceding default flag).
- **Why no agent ran this round**: `./standin tick --verbose` says why, for example "waiting for you to reply first, 80 s left" (`wait_for_owner_s`, default 120 s), or "you spoke after these messages, yielding"; it also says whether this round read other private chats and @mentions, and when it will next.
- **Why didn't it reply?** `./standin drafts` shows drafts and refusal codes (for example `owner_replied`: you already replied; `outside_hours`; `needs_owner`: looks like a commitment on your behalf; `text_secret`: looks like a secret). Small talk of at most 8 characters such as 「收到」 「好的」 「谢谢」 or "ok" is skipped without starting the agent.

## Known limitations

See [docs/LIMITATIONS.md](docs/LIMITATIONS.md) (Chinese and English). Which test backs each capability: [CLAIMS.md](CLAIMS.md). Reporting security issues: [SECURITY.md](SECURITY.md). Design rationale: [docs/HOW-IT-WORKS.zh.md](docs/HOW-IT-WORKS.zh.md) (Chinese).

## License

MIT, see [LICENSE](LICENSE).
