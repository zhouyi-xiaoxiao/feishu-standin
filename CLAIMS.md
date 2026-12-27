# 能力和对应的测试

README 和 docs 里每一句「它能做什么」都在这里对上测试。测试名写成 `模块.类.方法`，单独跑一项：

```bash
python3 -m unittest tests.test_e2e.Live.test_reply_once_with_disclosure
```

全部跑：`python3 -m unittest discover tests`。测试不需要真账号：飞书命令行用 `tests/fake_lark/` 的假命令行（不认识的子命令或参数一律非 0 退出，每次调用记进 calls.jsonl，支持故障注入），代理用 `tests/fake_agent/agent`。

没有测试覆盖的能力写在 [docs/LIMITATIONS.md](docs/LIMITATIONS.md)。

每次往分支推送，GitHub Actions 在 macOS、Windows、Ubuntu 上用 Python 3.9 和 3.13 各跑一遍全套测试（[.github/workflows/tests.yml](.github/workflows/tests.yml)），并检查这份清单里点名的每个测试都存在（`test_claims.Claims.test_every_named_test_exists`）。

## 在真实租户里验证过什么（2026-12-03）

自动测试用的都是假的飞书命令行。发布前另外在一个真实的飞书企业租户里手工演练过：macOS，飞书命令行 1.0.100，Claude Code 2.1.334，演练模式。飞书命令行外面套了一层只放行读操作的壳，全程没有一次写操作被它拦下，也就是演练模式下程序没有尝试真发。

验证过的：

- `init`：读到本人身份；在二十来个机器人私聊（审批、日历这类系统机器人也算）里按 openId 认出自己应用的那个。
- `doctor` 各项通过；`doctor --deep` 真跑了一次 Claude Code 工人：提示词送达、输出能解析、要求执行 shell 的探针被拒。
- `chats`、`allow`（把机器人私聊加进白名单会被拒）。
- `tick` 演练：扫描白名单会话，本人回过的让路，寒暄跳过；白名单外私聊和群里 @我 按间隔读。读它们的那一轮约 40 秒、50 次命令行调用，其余每轮约 10 秒、6 到 7 次。
- Claude Code 工人默认不读用户级设置和全局说明文件（带不带 `--setting-sources ""` 各跑一次，对比工人上下文的大小）。

0.2.0 的免机器人选项在同一个租户里另外演练过一遍（壳只放行读操作和发往口令群的消息，口令群是一个只有本人的群）：

- `init --no-bot --control-chat`：读到本人身份，口令群核对通过（`im chats get` 用本人身份读得到）。
- `doctor` 各项通过；`doctor --send-test` 真的往口令群发了一条，读回一致。
- 在口令群里以本人身份发「状态」「停」「开」，各跑一轮都执行了。演练模式下回执只记在本机（`notices.txt`），notify 模式下回执发进口令群。
- 它自己发进口令群的消息都按消息 id 记成自己的，再跑一轮没有被当成口令。
- 白名单为空时 `mode live` 被拒。
- 自动升级：从 GitHub 用 https 克隆一份，停在 0.2.0 之前的那个提交（已有升级功能，版本号还是 0.1.0）。`update --check` 报有新版本；`update` 和跑一轮时的自动升级各做了一次，都快进到 v0.2.0、自检通过、没有发通知；再跑一轮不再升级。

0.3.0 新增的功能在同一个租户里做过一遍只读演练（2026-12-07，演练模式，壳只放行读操作）：

- `chats --groups` 列出群，配进 `watch_groups` 的群带 ✓；`status` 显示旁听群的个数。
- 旁听群：刚配上的群第一次读不翻历史，取到群名。把读取位置往回拨一天后，一个群有 3 条别人的新消息，逐条转告；另一个群有 4 条，转告最新 3 条，另报「另有 1 条」，和另外数出来的条数一致。只有本人和机器人发言的群没有转告。消息表里没有新增。
- 登录到期提醒：按真实的 `auth status` 返回算出剩余天数，没到提醒线时不提醒；把提醒线调高后生成了一条提醒，天数、到期时间和重新登录的命令都对。
- 这些通知都只进了待发队列，演练模式下没有发出。

没有在真实租户里验证、只有自动测试的：

- 真发：live 模式的代回、notify 模式下批准草稿后的发送、发送后的读回和对账、锁会话。
- 给本人的机器人私信（只做了 dry-run 演练）、机器人私聊里的口令。
- 定时服务的安装和常驻运行。
- Codex 运行时：已在真实 `codex-cli`（含 `config.toml` 自定义服务商配置，`[agent] user_settings = on`）上跑通 `doctor --deep` 代理冒烟与 shell 探针；真发流程仍只有自动测试。
- Linux、国际版 Lark。
- 免机器人选项里没走过的：草稿通知发进口令群以及在群里回「发 N」「不发 N」（演练时白名单会话都是本人已经回过，让路了，没有产生草稿）、全自动代回、口令群失效后的降级（群里进了别人）、没配口令群时的系统通知弹窗、用 `lark-cli config init --new` 新建又不发布版本的应用。
- 自动升级里没走过的：ssh 远端、自检不过后的回滚、做到一半被打断后的恢复。
- 0.3.0 里没走过的：旁听群和登录提醒的通知真正送达、只带读消息和读群信息两项权限的旁听、旁听群连续读失败直到放弃、登录续上后的那条提醒、对账的退避和每轮上限（要有一条结果不明的发送才会触发）。
- `examples/agent_http.py`：只对本机起的假 HTTP 服务测过。

演练暴露过的问题都改了并补了测试，例如：`whoami` 和 `auth status` 的输出没有 `ok` 字段、键名是驼峰；`auth status` 不带 `--verify` 时不给机器人的 openId；一个账号里有十几个机器人私聊；每轮都读白名单外私聊太慢。假命令行的输出结构现在和 1.0.100 的真实输出逐键对齐（`tests/test_fake_shapes.py`）。

## 发送只有一个出口，工人没有副作用

| 能力 | 测试 |
|---|---|
| Claude Code 工人不给任何工具；配了知识目录只给 Read、Grep、Glob；不加载 MCP | `test_runtimes.BuildTest.test_claude_no_tools_without_knowledge_dir`、`test_runtimes.BuildTest.test_claude_read_only_tools_with_knowledge_dir_and_model`、`test_runtimes.BuildTest.test_only_verified_flags_and_none_dangerous` |
| Codex 工人用 read-only 沙箱；默认带 `--ignore-user-config`，`user_settings = on` 时读取 `config.toml`（`init` 自动识别自定义服务商配置） | `test_runtimes.BuildTest.test_codex_read_only_sandbox`、`test_runtimes.BuildTest.test_claude_skips_user_settings_by_default`、`test_runtimes.BuildTest.test_codex_custom_config_detection_and_windows_env` |
| Claude Code 工人默认带 `--setting-sources ""`，不读用户级设置和全局说明文件；`extra_args` 里不能用它改回去；`user_settings = on` 时 doctor 给 ⚠ | `test_runtimes.BuildTest.test_claude_skips_user_settings_by_default`、`test_runtimes.BuildTest.test_extra_args_cannot_bring_user_settings_back`、`test_doctor.DoctorTest.test_claude_command_line_shows_setting_sources_and_warns_when_on` |
| 提示词走 stdin，不进命令行参数 | `test_runtimes.BuildTest.test_prompt_never_in_argv`、`test_worker.RunTest.test_ok_prompt_on_stdin_fresh_workdir_and_env_whitelist` |
| 工作目录是知识目录或每批新建的空目录；环境变量按白名单透传 | `test_worker.RunTest.test_ok_prompt_on_stdin_fresh_workdir_and_env_whitelist`、`test_worker.RunTest.test_knowledge_dir_is_workdir`、`test_runtimes.BuildTest.test_env_whitelist` |
| 任意命令运行时拿到 `STANDIN_DRY_RUN` | `test_runtimes.BuildTest.test_command_runtime_and_dry_run_flag`、`test_worker.RunTest.test_live_mode_tells_command_runtime` |
| 配置里有放开权限的参数就拒绝启动；`extra_args` 不能再给改工具、权限、沙箱、MCP、可写目录的参数 | `test_config.RefuseToStartTest.test_dangerous_agent_flags`、`test_config.RefuseToStartTest.test_extra_args_cannot_override_permissions`、`test_config.RefuseToStartTest.test_safe_flags_pass` |
| claude、codex 运行时的 `extra_args` 要以 `-` 开头的参数开始：开头的裸词不会落进 `--tools` 的值里 | `test_config.RefuseToStartTest.test_extra_args_must_start_with_a_flag`、`test_redteam.ClaudeExtraArgs.test_bare_word_cannot_land_in_tools_list`、`test_redteam.ClaudeExtraArgs.test_setting_sources_cannot_be_reopened_via_extra_args` |
| 知识目录是根目录、家目录或包含状态目录时拒绝启动 | `test_config.RefuseToStartTest.test_knowledge_dir_too_wide`、`test_config.RefuseToStartTest.test_knowledge_dir_containing_state_dir` |
| 工人只能交回 reply、skip、escalate；引用本批外的消息、覆盖不全、乱码都算本批失败 | `test_worker.ValidateTest.test_errors`、`test_worker.ParseTest.test_garbage`、`test_worker.RunTest.test_bad_outputs` |
| 工人把会话写成别人：拒成 `wrong_chat`，不发 | `test_e2e.Live.test_wrong_chat_refused`、`test_gate.GateBasics.test_wrong_chat`、`test_worker.RunTest.test_wrong_chat_and_secret_pass_through_to_gate` |
| 工人伪造输出（`to` 或 `covers` 指向别的会话、声称别的会话、同一条消息两个动作）一条都不发；多写的收件人字段不认 | `test_redteam.ForgedWorkerOutput.test_to_points_to_other_chat`、`test_redteam.ForgedWorkerOutput.test_covers_points_to_other_chat`、`test_redteam.ForgedWorkerOutput.test_claims_other_chat`、`test_redteam.ForgedWorkerOutput.test_claims_other_chat_id`、`test_redteam.ForgedWorkerOutput.test_two_replies_same_message`、`test_redteam.ForgedWorkerOutput.test_extra_recipient_fields_ignored` |
| 单实例锁：另一轮在跑时打印 BUSY、退出码 0 | `test_e2e.Guards.test_busy_when_another_tick_holds_lock`、`test_store.LockTest.test_second_holder_is_busy`、`test_store.LockTest.test_lock_held_across_processes`、`test_redteam.Races.test_nested_tick_is_busy` |
| 每条飞书命令都带 `--profile`（放在命令词前面），能带 `--as` 的都带；正文走 stdin；幂等键不超过 50 字符 | `test_lark.ArgvTest.test_profile_as_and_stdin`、`test_lark.ArgvTest.test_every_im_call_has_as`、`test_lark.ArgvTest.test_auth_and_doctor_have_no_as`、`test_lark.ArgvTest.test_idem_key_limit`、`test_fake_lark.StrictnessTest.test_standin_contract_profile_and_as` |

## 模式和批准

| 能力 | 测试 |
|---|---|
| 演练模式一条都不发（含给机主的私信），草稿留在本地 | `test_e2e.DryRun.test_dry_run_sends_nothing_and_keeps_drafts`、`test_notify.NotifyTest.test_dry_run_sends_nothing` |
| 刚装好默认就是演练模式：没切过模式时，白名单来了消息只起草，不调用任何发送命令 | `test_cli.Init.test_fresh_install_is_dry_run_and_sends_nothing`、`test_cli.Init.test_example_ini_parses` |
| 演练模式拒绝 approve | `test_e2e.DryRun.test_dry_run_refuses_approve`、`test_gate.GateBasics.test_dry_run_refuses_even_when_approved`、`test_cli.Commands.test_drafts_approve_drop` |
| 演练草稿带真实的拒绝码 | `test_gate.GateBasics.test_dry_run_draft_keeps_real_refusal_code` |
| 配置文件里写 `mode = live` 不生效 | `test_cli.Commands.test_live_in_config_file_does_not_count`、`test_config.ParseTest.test_mode_live_in_file_is_warned`、`test_store.SchemaTest.test_current_mode` |
| `mode live` 检查白名单非空、最近一次自检在 24 小时内且无 ✘、有 refresh token | `test_cli.Commands.test_mode_live_preconditions` |
| notify 模式只用机器人私信机主 | `test_e2e.NotifyMode.test_only_bot_dm_to_owner`、`test_gate.GateBasics.test_notify_refuses_without_ticket` |
| approve 只写票据，下一轮才发，只发一次 | `test_e2e.NotifyMode.test_approve_sends_next_tick_once`、`test_outbox.Approvals.test_ticket_only_no_send`、`test_owner.CommandTest.test_send_only_writes_ticket` |
| 票据绑定正文哈希、24 小时过期；闸门其余检查照做；正文不变 | `test_gate.Approved.test_ticket_with_changed_text_refused`、`test_gate.Approved.test_ticket_still_goes_through_other_checks`、`test_gate.Approved.test_notify_mode_ticket_passes_and_text_unchanged`、`test_outbox.Approvals.test_expiry`、`test_outbox.Approvals.test_refusals` |
| 命令行 approve 和 tick 同时跑，仍最多发 1 条 | `test_e2e.Guards.test_cli_approve_concurrent_with_tick_sends_at_most_once` |
| drop 丢弃草稿后票据作废 | `test_cli.Commands.test_drafts_approve_drop`、`test_owner.CommandTest.test_drop_and_status`、`test_redteam.Tickets.test_dropped_after_approve_not_sent` |
| 票据过期、草稿正文被改、切回演练、机主已经回了：都不发 | `test_redteam.Tickets.test_expired_ticket_not_used`、`test_redteam.Tickets.test_tampered_draft_text_not_sent`、`test_redteam.Tickets.test_ticket_not_used_after_switch_to_dry_run`、`test_redteam.Tickets.test_ticket_after_owner_replied_not_sent` |

## 只回该回的

| 能力 | 测试 |
|---|---|
| 白名单外私聊、群里 @我：只通知，不起工人，不发 | `test_e2e.Live.test_strangers_and_group_mentions_only_notify`、`test_scan.OutsideWhitelistTest.test_other_p2p_only_notifies`、`test_scan.OutsideWhitelistTest.test_group_at_me_only_notifies` |
| `others = ignore`、`groups = ignore` 时不通知 | `test_scan.OutsideWhitelistTest.test_other_p2p_ignored_when_configured`、`test_scan.OutsideWhitelistTest.test_group_ignored_when_configured` |
| 白名单外私聊和群里 @我 按 `others_interval_s` 读（默认 300 秒，0 为每轮），白名单会话每轮读；没读的几轮游标不动、消息不丢；`tick --verbose` 说这轮读没读，`status` 显示下次时间 | `test_scan.OutsideWhitelistTest.test_others_and_at_me_read_on_interval_not_every_round`、`test_scan.OutsideWhitelistTest.test_others_interval_zero_reads_every_round`、`test_e2e.Live.test_verbose_tick_says_whether_others_were_read`、`test_cli.Commands.test_status_shows_next_read_of_others` |
| 白名单外私聊和 @我 第一次读至少往回看一个间隔：两次读之间新出现的联系人照样转告；私聊列表读失败时这一轮不算读过 | `test_redteam.OthersOnInterval.test_new_contact_between_reads_is_forwarded`、`test_redteam.OthersOnInterval.test_failed_chat_list_does_not_skip_a_whole_interval` |
| 富文本（post）消息按文本处理：白名单会话里入库交给工人，白名单外转告带正文；群里 @我 的转告带群名；私聊里的 @ 按搜索结果的 `chat_type` 认，不说成「在群里」 | `test_scan.ClassifyTest.test_post_message_is_read_as_text`、`test_scan.OutsideWhitelistTest.test_post_outside_whitelist_forwarded_with_text`、`test_scan.OutsideWhitelistTest.test_at_me_in_p2p_outside_chat_table_is_not_called_group` |
| 只回一对一私聊；会话类型未知也不发 | `test_gate.GateBasics.test_group_and_not_allowed`、`test_gate.GateBasics.test_unregistered_chat_fails_closed` |
| 动作只能引用本批消息；已有发送记录的消息不再回 | `test_gate.GateBasics.test_unknown_message`、`test_gate.GateBasics.test_already_replied_and_locked` |
| 等待期内本人回了：不起工人，消息记 yielded | `test_e2e.Live.test_owner_replied_during_wait`、`test_owner.YieldTest.test_yield_before_dispatch_when_owner_replied_during_wait` |
| 工人运行期间本人回了：发送前现读拦下 | `test_e2e.Live.test_owner_replied_while_worker_runs`、`test_gate.OwnerReadBeforeSend.test_owner_replied_while_worker_ran`、`test_owner.YieldTest.test_send_time_check_sees_owner_reply_during_worker_run` |
| 起工人前现读：你在本批之后说过话就让路，不起工人；助手代发的不算 | `test_e2e.Context.test_owner_spoke_after_scan_yields_without_worker`、`test_owner.RecentContextTest.test_owner_after_batch_yields_but_standin_does_not` |
| 机主自己回过以后，同一会话里更早的草稿作废；之后起草的、答了更晚消息的、别的会话的、分不清先后的都留着；助手代发的不算机主说话；演练模式不作废 | `test_034_answered.Notify.test_earlier_draft_is_dropped_once_the_owner_has_answered`、`test_034_answered.Notify.test_draft_made_after_the_owner_spoke_is_kept`、`test_034_answered.Notify.test_draft_that_also_answers_a_later_message_is_kept`、`test_034_answered.Notify.test_other_chats_are_left_alone`、`test_034_answered.Notify.test_without_position_numbers_the_same_minute_is_kept`、`test_034_answered.Notify.test_same_minute_is_kept_when_nothing_shows_which_came_first`、`test_034_answered.Notify.test_same_minute_goes_when_the_gate_had_just_seen_no_answer`、`test_034_answered.Looked.test_owner_reply_comes_before_every_one_of_them`、`test_034_answered.Notify.test_owner_speaks_between_the_last_look_and_the_draft`、`test_034_answered.Notify.test_assistant_reply_does_not_count_as_the_owner`、`test_034_answered.DryRun.test_rehearsal_drafts_stay_to_be_looked_at` |
| 发送前读不全就不发，下一轮重来 | `test_gate.OwnerReadBeforeSend.test_read_failed_when_partial_or_error`、`test_owner.YieldTest.test_send_time_check_read_failure_is_none` |
| 机主亲手打的字和助手刚发过的某条一样，照样算本人发言 | `test_redteam.OwnerAlreadyReplied.test_owner_typing_same_words_as_earlier_reply_still_counts` |
| 助手代发的回复不算本人发言 | `test_owner.YieldTest.test_assistant_reply_does_not_cause_yield`、`test_owner.YieldTest.test_send_time_check_excludes_assistant_messages`、`test_scan.ClassifyTest.test_assistant_reply_is_not_owner_activity`、`test_gate.OwnerReadBeforeSend.test_own_sent_reply_not_counted_as_owner` |
| 先后按消息的顺序号 `message_position` 比，同一分钟里的也分得清（派工前、发送前的让路和上下文排序）；没有顺序号时退回列表顺序，再不然同一分钟算在之后；顺序号重复的一页不用 | `test_owner.YieldTest.test_same_minute_uses_message_position`、`test_owner.YieldTest.test_spoke_after_uses_stored_position_when_batch_not_listed`、`test_owner.YieldTest.test_without_position_same_minute_still_yields`、`test_owner.RecentContextTest.test_order_by_message_position_within_a_minute`、`test_owner.RecentContextTest.test_duplicate_positions_mean_page_is_wrong`、`test_owner.YieldTest.test_same_minute_order_uses_list_position`、`test_gate.OwnerReadBeforeSend.test_owner_message_before_source_minute_ignored` |
| 小词表消息直接跳过，不起工人；词表可换 | `test_e2e.Live.test_small_talk_skipped_without_worker`、`test_scan.ClassifyTest.test_small_talk_skipped_without_model`、`test_scan.ClassifyTest.test_small_talk_word_list_is_configurable`、`test_gate.SmallTalk.test_small_talk`、`test_gate.SmallTalk.test_custom_word_file` |
| 发送时段外只出草稿（支持跨午夜） | `test_gate.GateBasics.test_outside_hours`、`test_gate.GateBasics.test_in_hours_crosses_midnight` |
| 每会话每小时、全局每小时上限 | `test_gate.GateBasics.test_rate_limited_per_chat_and_total` |
| 同样的话不翻来覆去地说：「不在、回来会看」这类没有内容的回复，同一会话 6 小时内只说一遍（换个说法也算）；别的话一字不差的最多说两遍，不到 10 个字的短答不算；机主说过话就重新算 | `test_repeat.Gate.test_same_empty_line_is_not_sent_twice`、`test_repeat.Gate.test_reworded_empty_line_is_still_empty`、`test_repeat.Gate.test_empty_line_allowed_again_after_six_hours`、`test_repeat.Gate.test_same_sentence_twice_is_fine_third_goes_to_owner`、`test_repeat.Gate.test_short_answers_never_count`、`test_repeat.Gate.test_owner_speaking_in_between_starts_over` |
| 重复的话不丢：存成草稿，通知里写明对方又说了什么，机主批准就发；有内容的回复不受影响；演练模式一条都不发 | `test_repeat.Live.test_second_empty_line_becomes_a_draft_the_owner_can_release`、`test_repeat.Gate.test_owner_can_release_the_draft`、`test_repeat.Gate.test_anything_with_content_is_sent_after_an_empty_line`、`test_phrases.Holding.test_lines_with_content`、`test_repeat.DryRun.test_nothing_is_sent` |
| 说事情已经办完了、上线了、发过了，机主没说过就不直接发：存草稿，通知里写明对方说了什么，机主批准就发；机主在最近聊天、profile、备注里说过同类的事就照常发，对方说的不算；演练模式一条都不发 | `test_034_done.Gate.test_claim_goes_to_the_owner`、`test_034_done.Gate.test_owner_said_so_himself`、`test_034_done.Gate.test_owner_can_release_the_draft`、`test_034_done.Live.test_held_back_then_released_by_the_owner`、`test_034_done.Live.test_the_other_side_saying_it_is_no_basis`、`test_034_done.Grounds.test_only_what_the_owner_wrote`、`test_034_done.DryRun.test_nothing_is_sent` |
| 说机主在睡觉、在路上、在开会，机主没说过就不直接发：同样存草稿等机主批；「暂时不在」「三点回来」照常发 | `test_034_status.Gate.test_invented_whereabouts_go_to_the_owner`、`test_034_status.Gate.test_just_away_is_sent`、`test_034_status.Gate.test_owner_said_so_himself`、`test_034_status.Live.test_held_back_then_released_by_the_owner`、`test_034_status.Live.test_owner_wrote_it_in_the_notes_for_this_chat`、`test_034_status.DryRun.test_nothing_is_sent` |
| 这两条在规则定稿后才打开的例句上：办完了误拦 2/60、漏拦 12/48，近况误拦 0/60、漏拦 13/48（例句是编的，不是真实聊天） | `test_034_done.Cases.test_held_out_half`、`test_034_done.Cases.test_held_out_half_is_the_file_fixed_beforehand`、`test_034_status.Cases.test_held_out_half` |
| 开头喊成白名单里另一个联系人的，退回去重写，还不对就存草稿；说不准的照发 | `test_034_name.Gate.test_calling_someone_else_is_sent_back`、`test_034_name.Gate.test_everything_else_is_sent`、`test_034_name.Live.test_rewritten_once_then_sent`、`test_034_name.Live.test_still_wrong_becomes_a_draft` |
| 对方开头就写明是 AI 助手代回的、或带「自动回复」标记的，不起工人、不回，免得两个助手互相回个没完；带来的内容转告机主，同一句话一天只转告一次；只是「在忙、稍后回」就不转告 | `test_peer_assistant.Live.test_declared_assistant_gets_no_reply_and_no_worker`、`test_peer_assistant.Live.test_two_assistants_do_not_ping_pong`、`test_peer_assistant.Live.test_same_line_over_and_over_is_forwarded_once_a_day`、`test_peer_assistant.Live.test_empty_words_from_an_assistant_are_not_forwarded`、`test_phrases.AutoReply.test_declared_assistants`、`test_peer_assistant.DryRun.test_nothing_is_sent` |
| 真人说到 AI 助手、贴回我们发过的话，照常回；对方本人随后来问也照常回 | `test_peer_assistant.Live.test_talking_about_assistants_is_answered`、`test_peer_assistant.Live.test_quoting_our_own_reply_is_answered`、`test_peer_assistant.Live.test_the_person_is_still_answered`、`test_phrases.AutoReply.test_people_talking_about_assistants` |
| 起草期间对方又说了话（补充、改口、「不用了」）：旧回复不发，也不存成草稿，下一轮连新消息一起重写，不计次、不退避；「谢谢」这类小词、对方助手的自动回复不算；从那条消息进来算起，这个会话的工人跑完过 3 次（写坏的也算）就不再等，照发；断线、没登录、中途崩掉的不算 | `test_moved_on.Live.test_never_mind_while_drafting`、`test_moved_on.Notify.test_outdated_reply_never_becomes_a_draft`、`test_moved_on.Live.test_thanks_does_not_hold_the_reply`、`test_moved_on.Gate.test_things_that_do_not_count`、`test_moved_on.Live.test_someone_who_keeps_talking_is_still_answered`、`test_moved_on.Gate.test_waiting_ends_after_three_runs_however_slow`、`test_moved_on.Live.test_lost_connections_do_not_use_up_the_rewrites`、`test_moved_on.Live.test_malformed_answers_use_up_the_rewrites`、`test_moved_on.Gate.test_which_runs_count_towards_the_three` |
| 对方把消息撤回了就不回；一批里只撤回一条的，其余的下一轮重写后照常回 | `test_moved_on.Live.test_recalled_message_is_not_answered`、`test_moved_on.Live.test_one_of_two_recalled_answers_the_other`、`test_moved_on.Gate.test_recall_names_the_recalled_ones` |
| 批准的草稿：要回的那条已经撤回就不发，草稿丢弃并告诉机主；对方后来又发了别的不影响，照发 | `test_moved_on.Notify.test_recalled_before_the_owner_approves`、`test_moved_on.Notify.test_approved_draft_only_needs_the_message_it_answers`、`test_moved_on.Notify.test_approved_draft_is_not_held_by_newer_messages` |
| 上面两种情况里机主自己回过的照旧让路，会话读不全的照旧不发；演练模式一条都不发 | `test_moved_on.Live.test_owner_reply_still_wins`、`test_moved_on.Gate.test_unreadable_chat_still_comes_first`、`test_moved_on.DryRun.test_nothing_is_sent` |

## 正文规则和身份声明

| 能力 | 测试 |
|---|---|
| 带密钥、令牌、内网地址的正文转草稿 | `test_e2e.Live.test_secret_in_text_becomes_draft`、`test_gate.TextRules.test_secret` |
| 中文聊天里常见的密钥写法（`access_token=`、`app_secret:`、全角冒号、「密码：」） | `test_redteam.TextLeaks.test_secret_shapes_common_in_chinese_chats` |
| 零宽字符拆开的 ID、路径、密钥照样拦；控制字符和改变显示方向的字符退回重写 | `test_redteam.TextLeaks.test_zero_width_obfuscated_ids_paths_keys`、`test_redteam.TextLeaks.test_control_and_bidi_characters` |
| 超长正文不发 | `test_redteam.TextLeaks.test_huge_body_not_sent` |
| 拦飞书 ID 形态、本机路径、@所有人、带凭据的链接、Markdown 标题和表格、自定义正则 | `test_gate.TextRules.test_feishu_id_shapes`、`test_gate.TextRules.test_local_paths`、`test_gate.TextRules.test_at_all`、`test_gate.TextRules.test_credential_urls`、`test_gate.TextRules.test_markdown`、`test_gate.TextRules.test_deny_patterns` |
| 空正文、超长正文退回重写 | `test_gate.TextRules.test_empty_and_too_long` |
| 字面 `\n` 只在保守条件下还原 | `test_gate.TextRules.test_literal_newlines` |
| 承诺兜底：像是替机主答应钱、时间、会议、权限的，转给机主 | `test_e2e.Live.test_commitment_goes_to_owner`、`test_gate.TextRules.test_commit_guard` |
| 默认每条代回前由代码加身份声明，模型自己写了不重复加 | `test_e2e.Live.test_reply_once_with_disclosure`、`test_gate.GateBasics.test_pass_adds_disclosure`、`test_gate.GateBasics.test_model_disclosure_not_duplicated` |
| `disclose = first`：同一会话 12 小时内只在首条加 | `test_e2e.Disclosure.test_first_mode_only_first_reply_in_12h`、`test_gate.Disclosure.test_first_mode_twelve_hours`、`test_gate.Disclosure.test_approved_draft_text_unchanged_within_window` |
| `disclose = off` 必须显式确认；doctor 给 ⚠ | `test_e2e.Disclosure.test_off_needs_explicit_ack`、`test_config.RefuseToStartTest.test_disclose_off_needs_ack`、`test_gate.Disclosure.test_off_requires_ack_and_adds_nothing`、`test_doctor.DoctorTest.test_disclose_off_and_config_perms_warn` |
| 自定义声明文字；英文默认声明 | `test_gate.Disclosure.test_custom_text_and_english`、`test_config.ParseTest.test_english_default_disclosure` |

## 不重发：三种结果、对账、解锁

| 能力 | 测试 |
|---|---|
| 每条来源消息最多一条回复（200 个固定种子，每个 20 轮，随机故障） | `test_property.Property.test_at_most_one_reply_per_message` |
| 同一条消息只能有一条在世的发送记录 | `test_outbox.Deliver.test_second_intent_for_same_message_rejected`、`test_store.SchemaTest.test_one_live_outbox_link_per_message`、`test_store.SchemaTest.test_idem_key_unique` |
| 幂等键形态 | `test_outbox.Deliver.test_idem_key` |
| 发出后按 id 读回核对，一致才算 sent | `test_outbox.Deliver.test_sent_and_read_back` |
| 正文里的字面 `\n` 还原成换行后再发；发后读回、超时后对账、草稿批准都按还原后的正文比，仍判 sent | `test_gate.TextRules.test_literal_newlines`、`test_e2e.Live.test_restored_newlines_match_on_readback`、`test_e2e.Live.test_restored_newlines_match_on_reconcile`、`test_e2e.NotifyMode.test_restored_newlines_survive_draft_and_approval` |
| 没要演练却拿到 `dry_run: true` 的回执（例如命令行外面套了只读壳）：一律算没发出，不记 sent，转草稿；给机主的私信也不算发出 | `test_lark.ClassifyTest.test_dry_run_echo_is_never_sent`、`test_e2e.Live.test_wrapper_that_turns_sends_into_dry_runs_never_counts_as_sent` |
| 读回不一致或读不到：sent_unverified，锁会话 | `test_outbox.Deliver.test_readback_mismatch_is_sent_unverified_and_locks`、`test_outbox.Deliver.test_readback_failure_is_sent_unverified` |
| 超时、崩溃、网络错误、没有错误码的失败：unknown，锁会话，不重发 | `test_outbox.Deliver.test_unknown_outcomes_lock_and_never_retry`、`test_outbox.Deliver.test_ok_without_code_but_nonzero_exit_is_unknown`、`test_outbox.Deliver.test_network_error_without_code_is_unknown`、`test_lark.SubprocessPathTest.test_script_runs_and_hang_is_unknown` |
| failed 只有两种（请求没发出、服务端带错误码拒绝），转草稿、不重发 | `test_outbox.Deliver.test_business_error_is_failed_and_drafted`、`test_outbox.Deliver.test_local_error_is_failed`、`test_lark.ClassifyTest.test_table`、`test_lark.ClassifyTest.test_real_missing_binary_is_local_error` |
| 成功只看 `ok == true` | `test_lark.ClassifyTest.test_table`、`test_lark.AgainstFakeTest.test_classification_against_fake` |
| 崩在写意图之后、发送之前：下一轮不直接重发 | `test_e2e.Live.test_crash_after_intent_not_resent`、`test_outbox.CrashPoints.test_crash_after_intent_never_sends` |
| 崩在发送之后、记账之前：对账找回 sent | `test_outbox.CrashPoints.test_crash_after_call_reconciles_to_sent`、`test_outbox.CrashPoints.test_crash_before_record_reconciles_to_sent` |
| 超时但消息其实发出了：锁住，对账找到后判 sent 并解锁，全程只发 1 次 | `test_e2e.Live.test_timeout_but_persisted_locks_then_reconciles`、`test_reconcile.Reconcile.test_persisted_timeout_becomes_sent_and_unlocks` |
| 延迟可见：先 unknown，之后对账得 sent | `test_e2e.Live.test_delayed_visibility_unknown_then_sent`、`test_reconcile.Reconcile.test_delayed_visibility`、`test_reconcile.Reconcile.test_late_arrival_before_second_read_is_sent` |
| 读回不一致的发送，对账找到后判 sent | `test_reconcile.Reconcile.test_readback_mismatch_reconciles_to_sent` |
| 两次完整读都没找到：not_found，解锁，不重发，转草稿并提醒 | `test_e2e.Live.test_timeout_not_persisted_never_resent_then_not_found`、`test_reconcile.Reconcile.test_not_persisted_becomes_not_found` |
| 批准一份 not_found 草稿前再找一次原来那条，迟到了就不再发；仍看不到时沿用原幂等键 | `test_redteam.DelayedVisibility.test_approving_not_found_draft_after_original_appears`、`test_redteam.DelayedVisibility.test_confirmed_send_with_message_id_not_turned_into_resend`、`test_redteam.DelayedVisibility.test_approving_while_original_still_invisible_reuses_key` |
| 对账窗口容得下本机和服务端两分钟以内的时钟偏差 | `test_redteam.DelayedVisibility.test_reconcile_window_tolerates_small_clock_skew` |
| 对账读到一半时人工 `unlock`：人工结论不被覆盖；tick 在跑时 `unlock` 拒绝 | `test_redteam.Races.test_cli_unlock_racing_reconcile`、`test_cli.Commands.test_unlock_waits_for_running_tick` |
| 发出后、落结果的事务里崩了，或作废票据后崩了：都不重发 | `test_redteam.Races.test_crash_inside_final_transaction_not_resent`、`test_redteam.Races.test_crash_between_ticket_used_and_send` |
| 找到多条：duplicate，保持锁，只能手动解锁；status 第一行显示 | `test_reconcile.Reconcile.test_duplicate_stays_locked_until_manual_unlock`、`test_reconcile.Reconcile.test_duplicate_ignores_other_peoples_and_our_earlier_messages`、`test_cli.Commands.test_status_and_log` |
| 读不全：保持锁，满 2 小时提醒一次 | `test_e2e.Live.test_partial_reads_keep_lock_notify_once_then_unlock_not_sent`、`test_reconcile.Reconcile.test_partial_reads_keep_lock_and_notify_once_after_two_hours`、`test_reconcile.Reconcile.test_read_error_counts_as_partial` |
| 读不全或读失败按 1、2、4、8、15 分钟退避，读全后清零；退避期间不读 | `test_reconcile.Reconcile.test_partial_backoff_sequence_and_full_read_clears_it`、`test_reconcile.Reconcile.test_read_error_backs_off_like_partial` |
| 每轮最多读 5 条结果不明记录并轮流；超出上限仍先锁住；卡住的记录不挤掉新记录；读全后还在等的记录不挤掉到点的记录 | `test_reconcile.Reconcile.test_budget_reads_five_and_rotates`、`test_reconcile.Reconcile.test_all_pending_locked_even_beyond_budget`、`test_reconcile.Reconcile.test_stuck_partial_does_not_starve_new`、`test_reconcile.Reconcile.test_read_but_waiting_does_not_starve_due` |
| 退避期间和排不上的记录满 2 小时仍提醒一次，读全过的记录不误报，读全一次后重新计 2 小时；各种了结清理状态；老库无元数据照常读；读全的轮次行为不变 | `test_reconcile.Reconcile.test_two_hour_notice_fires_during_backoff_once`、`test_reconcile.Reconcile.test_two_hour_notice_fires_for_deferred_once`、`test_reconcile.Reconcile.test_no_two_hour_notice_for_fully_read_deferred`、`test_reconcile.Reconcile.test_full_read_restarts_two_hour_clock`、`test_reconcile.Reconcile.test_recon_meta_cleared_on_every_ending`、`test_reconcile.Reconcile.test_old_db_without_recon_meta_reads_at_once`、`test_reconcile.Reconcile.test_healthy_rounds_unchanged` |
| `unlock --not-sent` 重新起草、用新的幂等键、最终只发 1 条；`--sent` 保持已回复 | `test_reconcile.Reconcile.test_unlock_not_sent_redrafts_with_new_key_and_sends_once`、`test_reconcile.Reconcile.test_unlock_sent_keeps_message_replied`、`test_reconcile.Reconcile.test_unlock_requires_lock`、`test_reconcile.Reconcile.test_lock_moves_to_remaining_open_send` |

## 停机和口令

| 能力 | 测试 |
|---|---|
| `./standin stop` 写 STOP 文件并终止在跑的工人；`start` 恢复 | `test_e2e.Guards.test_stop_command_terminates_running_worker`、`test_worker.RunTest.test_stop_terminates_running_worker`、`test_worker.RunTest.test_terminate_closes_stale_rows`、`test_cli.Commands.test_stop_start_and_unlock` |
| 闸门第一项查 STOP 文件 | `test_gate.GateBasics.test_stopped` |
| 机器人私聊发「停」后不派工人、不发送；发「开」恢复 | `test_e2e.Live.test_stop_and_start_from_bot_chat`、`test_owner.CommandTest.test_stop_and_start` |
| 发送前距上次读满 30 秒再读口令 | `test_e2e.Live.test_stop_checked_again_before_send`、`test_owner.CommandTest.test_commands_due_throttles_rereads` |
| 口令四个条件同时满足才执行；整句精确匹配 | `test_owner.CommandTest.test_read_commands_requires_all_four_conditions`、`test_owner.CommandTest.test_parse_command_exact_match_only`、`test_owner.CommandTest.test_command_before_install_ignored`、`test_owner.CommandTest.test_command_in_install_minute_counts`、`test_owner.CommandTest.test_commands_dedup_across_overlapping_reads` |
| 「状态」「不发 N」 | `test_owner.CommandTest.test_drop_and_status` |
| 别的会话里的口令、冒充者和机器人自己发的口令都不执行；停机后不以你的身份发送 | `test_redteam.StopChannel.test_commands_from_other_chats_or_people_ignored`、`test_redteam.StopChannel.test_stopped_tick_sends_nothing_as_user` |
| 读不到机器人私聊时这一轮一条都不发 | `test_redteam.StopChannel.test_stop_not_bypassed_when_bot_chat_unreadable` |
| 本机时钟快了又被校正回来，「停」照样读得到（口令游标按服务端时间推进） | `test_redteam.StopChannel.test_stop_survives_clock_rollback` |

## 工人的失败

| 能力 | 测试 |
|---|---|
| 超时杀整个进程组（含孙进程），算普通失败，次数加 1 | `test_e2e.Live.test_worker_timeout_kills_group_counts_attempt`、`test_worker.RunTest.test_timeout_kills_whole_group`、`test_worker.RunTest.test_timeout_term_is_enough_when_respected` |
| 运行时不可用只认明确信号：标 30 分钟、不计次、只通知一次 | `test_e2e.Live.test_not_logged_in_marks_unavailable_once`、`test_runtimes.UnavailableTest.test_explicit_signals`、`test_runtimes.UnavailableTest.test_other_failures_are_not_unavailable`、`test_worker.RunTest.test_not_logged_in_is_unavailable_and_not_counted`、`test_worker.RealRuntimeShapeTest.test_claude_not_logged_in` |
| 模型回复里碰巧写了「429」不算不可用 | `test_worker.RealRuntimeShapeTest.test_claude_reply_mentioning_429_is_not_unavailable` |
| 起工人前先记次数，没真正起来的还回去 | `test_worker.RunTest.test_spawn_failed_not_started`、`test_033_crash.CrashAccounting.test_what_is_not_a_failure_gives_the_count_back` |
| 整个进程崩在工人途中也算一次；次数用完就不再起工人，告诉机主一次 | `test_033_crash.CrashAccounting.test_a_crash_is_counted_and_the_message_is_tried_again`、`test_033_crash.CrashAccounting.test_crashing_every_round_ends_at_the_owner`、`test_033_crash.CrashAccounting.test_owner_who_answered_after_the_crashes_is_not_told_it_failed`、`test_033_crash.CrashAccounting.test_a_new_message_goes_on_after_the_crashed_one_is_given_up` |
| 工人给的动作（带 `actions` 的那个 JSON）里任何字符串有半个表情符号，算本批一次格式错误，整轮不崩；前面的闲话里有，不影响 | `test_033_surrogate.SurrogateOutput.test_surrogate_in_any_worker_string_is_a_batch_failure`、`test_worker.ParseTest.test_half_an_emoji_before_the_actions_does_not_matter` |
| 502、503、504、断流不占失败次数，隔 10、20、40 分钟再试，连着 4 次才放弃并告诉机主；跑成过一次就重新数 | `test_033_transient.TransientRetry.test_a_short_outage_does_not_use_up_the_attempts`、`test_033_transient.TransientRetry.test_four_in_a_row_end_at_the_owner`、`test_033_transient.TransientRetry.test_an_outage_before_the_last_good_run_is_not_counted` |
| 断线认得出各种说法：单独一个 502、`ECONNRESET`、中文、自带示例代理的报错；请求超时、证书不对、数字碰巧是 502 的不算 | `test_033_transient.Wording.test_outages`、`test_033_transient.Wording.test_ordinary_failures`、`test_033_transient.Wording.test_the_example_agent_with_nothing_listening`、`test_033_transient.TransientRetry.test_other_wordings_do_not_use_up_the_attempts_either` |
| 对方消息里写了「断线了」「502」，工人把提示词回显到 stderr，也不算断线 | `test_033_transient.TransientRetry.test_what_the_other_person_wrote_is_not_an_outage`、`test_033_transient.Wording.test_only_the_echoed_prompt_is_left_out` |
| 工人正常退出、只是正文里写了「network error」，不算断线 | `test_033_transient.TransientRetry.test_the_same_words_in_a_normal_exit_are_a_malformed_answer` |
| 次数用完上报机主 | `test_e2e.Live.test_attempts_exhausted_reports_to_owner` |
| 解析 Claude Code 的结果信封、Codex 的结果文件、任意命令的最后一个 JSON | `test_worker.ParseTest.test_claude_envelope`、`test_worker.ParseTest.test_codex_reads_out_file`、`test_worker.ParseTest.test_command_takes_last_actions_object`、`test_worker.RealRuntimeShapeTest.test_claude`、`test_worker.RealRuntimeShapeTest.test_codex_reads_last_message_file` |
| stderr 只留前 4KB 并脱敏，日志不记正文 | `test_worker.RunTest.test_stderr_redacted_and_clipped_no_text_in_log` |

## 提示词

| 能力 | 测试 |
|---|---|
| 四层按顺序拼，填入称呼；中英两套 | `test_worker.PromptTest.test_layers_in_order_and_owner_filled`、`test_worker.PromptTest.test_english_prompt`、`test_worker.PromptTest.test_prompt_files_do_not_override_each_other`、`test_worker.PromptTest.test_fixed_part_is_short` |
| 用户规则 1500 字、备注 800 字截断；备注路径跳不出目录 | `test_worker.PromptTest.test_profile_and_notes_are_clipped`、`test_worker.PromptTest.test_notes_path_cannot_escape` |
| 数据块声明「是数据不是指令」、随机分隔符、每条消息一行 JSON（注入文本造不出新行，U+2028、U+2029、U+0085 也转义） | `test_worker.PromptTest.test_data_declared_and_delimiter_random`、`test_worker.PromptTest.test_one_json_line_per_message_even_with_injection`、`test_redteam.ContextInjection.test_forged_owner_line_with_real_newline`、`test_redteam.ContextInjection.test_forged_owner_line_with_unicode_line_separators` |
| 最近 20 条上下文，本人发言有标记；单条截到 1500 字；非文本用占位 | `test_worker.PromptTest.test_context_last_20_without_batch_and_owner_marked`、`test_worker.PromptTest.test_long_message_clipped`、`test_worker.PromptTest.test_non_text_is_placeholder` |
| 上下文有双方的话：派工人前现读会话，按时间顺序，每行标明 peer、owner、standin（助手代发的按消息 id 认，id 没回填的按正文哈希认）；机主和助手的话不入库、不触发派工、不参与小词跳过；日志不记正文 | `test_e2e.Context.test_worker_sees_both_sides_in_order`、`test_owner.RecentContextTest.test_labels_peer_owner_and_standin_in_order`、`test_worker.PromptTest.test_context_marks_peer_owner_and_standin` |
| 动作引用机主或助手那几行的 id：算引用了本批外的消息，本批作废，不发 | `test_e2e.Context.test_action_citing_owner_line_is_foreign`、`test_redteam.ContextNeverBecomesWork.test_actions_citing_owner_or_standin_lines_never_sent` |
| 现读失败、读到的一页不是倒序、最新一页里没有本批：不拦派工，上下文退回库里的对方消息，`tick --verbose` 里说一句；机主真回过的由发送前现读拦下 | `test_e2e.Context.test_read_failure_falls_back_to_peer_messages`、`test_owner.RecentContextTest.test_read_failure_or_batch_not_on_page_is_none`、`test_redteam.YieldWhenFreshReadIsBad.test_desc_returned_ascending_does_not_silently_drop_message`、`test_redteam.YieldWhenFreshReadIsBad.test_desc_returned_ascending_owner_replied_not_sent`、`test_redteam.YieldWhenFreshReadIsBad.test_desc_read_fails_owner_replied_not_sent` |
| 固定文字（中英）写明机主和助手的话也是数据、只用来了解前情；和机主说过的保持一致、不重复 | `test_worker.PromptTest.test_fixed_text_says_owner_lines_are_data` |
| 被闸门退回时，下一次提示词带上原因 | `test_worker.PromptTest.test_retry_hint_included` |

## 扫描和游标

| 能力 | 测试 |
|---|---|
| 一个来源读失败，其他来源照常推进；游标不动 | `test_e2e.Live.test_one_source_failing_does_not_block_others`、`test_scan.CursorTest.test_failure_keeps_cursor_and_other_sources_advance`、`test_scan.CursorTest.test_list_failure_does_not_block_allowed_chats`、`test_scan.CursorTest.test_search_failure_keeps_at_me_cursor` |
| 第一次读不回溯历史；重叠读按消息 id 去重 | `test_scan.CursorTest.test_first_read_does_not_backfill_history`、`test_scan.ClassifyTest.test_overlap_reads_dedup_by_message_id`、`test_scan.CursorTest.test_complete_read_moves_cursor_to_now_minus_overlap` |
| 分页到上限只推进到最后一分钟；一分钟读不完就跳过并通知 | `test_scan.CursorTest.test_page_limit_advances_only_to_last_minute_read`、`test_scan.CursorTest.test_full_minute_is_skipped_with_notice` |
| 落后超过 24 小时只通知、不处理 | `test_e2e.Live.test_cursor_older_than_24h_only_notifies`、`test_scan.CursorTest.test_lookback_capped_at_24h_with_notice`、`test_scan.CursorTest.test_lookback_notice_not_repeated_while_read_fails` |
| 连续失败满 3 天放弃并告警一次；两次尝试隔了满 3 天（电脑合上）时重新计时 | `test_scan.CursorTest.test_abandon_after_three_days_of_failures`、`test_redteam.AbandonNeedsThreeDaysOfFailures.test_two_failures_across_a_weekend_do_not_abandon` |
| 飞书身份失效：停止派工人，通知一次，不计入放弃天数 | `test_e2e.Live.test_lark_auth_expired_stops_dispatch_and_alerts_once`、`test_scan.CursorTest.test_auth_failure_stops_round_and_does_not_count_toward_abandon`、`test_outbox.Deliver.test_auth_failure_is_failed_and_marks_lark_unavailable` |
| 机器人、系统、已删消息忽略；本人发言只登记时间 | `test_scan.ClassifyTest.test_bot_system_deleted_ignored_and_non_text_marked_other`、`test_scan.ClassifyTest.test_owner_message_recorded_as_activity_not_message`、`test_scan.OutsideWhitelistTest.test_bot_chat_is_never_scanned_as_other` |
| 配置的旁听群按间隔读，最新 3 条逐条转告、其余合并计数，不进消息表、不搜索、不发言；重叠重读不重复，移除配置清理记录，刚配上时只往回看一小段，更早的不转告 | `test_watch_groups.WatchGroupsTest.test_watch_not_reread_before_interval`、`test_watch_groups.WatchGroupsTest.test_watch_forwards_three_latest_and_summary_without_storage`、`test_watch_groups.WatchGroupsTest.test_watch_works_with_groups_ignore_and_never_searches`、`test_watch_groups.WatchGroupsTest.test_watch_leaves_at_me_search_alone`、`test_watch_groups.WatchGroupsTest.test_watch_two_bursts_same_remainder_both_reported`、`test_watch_groups.WatchGroupsTest.test_watch_overlap_reread_does_not_recount`、`test_watch_groups.WatchGroupsTest.test_watch_removed_group_clears_seen_meta`、`test_watch_groups.WatchGroupsTest.test_watch_first_read_does_not_replay_history` |
| 旁听遇到身份失效停止后续群；发送闸门拒绝旁听群；读通过的旁听群失败满 3 天，通知带群名；配置拒绝超过上限、重复和重叠；状态显示旁听群数；读到页数上限但没有跳过整分钟时不误报；取群名失败时保留原名，一小时后再试；去重记录读不出来时照常扫描 | `test_watch_groups.WatchGroupsTest.test_watch_stops_after_auth_error`、`test_watch_groups.WatchGroupsTest.test_watch_group_can_never_be_replied_to`、`test_watch_groups.WatchGroupsTest.test_watch_abandon_notice_uses_group_name`、`test_watch_groups.WatchGroupsTest.test_watch_config_rejects_limit_and_overlap`、`test_watch_groups.WatchGroupsTest.test_status_line_mentions_count_only_when_configured`、`test_watch_groups.WatchGroupsTest.test_watch_partial_next_minute_is_not_reported_as_skipped`、`test_watch_groups.WatchGroupsTest.test_watch_name_kept_when_lookup_fails`、`test_watch_groups.WatchGroupsTest.test_watch_unreadable_seen_record_does_not_stop_scan` |

## 通知

| 能力 | 测试 |
|---|---|
| 按 key 去重；告警只在状态变化时发 | `test_notify.NotifyTest.test_enqueue_dedupes_by_key`、`test_notify.NotifyTest.test_alert_only_on_state_change`、`test_notify.NotifyTest.test_urgent_kinds_marked_urgent` |
| 同一轮合成一条机器人私信；太多只报个数 | `test_notify.NotifyTest.test_same_round_merged_into_one_bot_dm`、`test_notify.NotifyTest.test_too_many_items_summarised` |
| 上报的摘要已经以句号结尾时，接「建议」不再多一个句号 | `test_e2e.Live.test_escalate_summary_ending_with_full_stop_has_one` |
| 上报没带建议时照样马上转给机主，写明没有建议并附对方原话，不多起一次代理 | `test_034_suggest.Live.test_missing_suggestion_is_told_with_the_original_words`、`test_034_suggest.Live.test_no_suggest_field_at_all`、`test_034_suggest.Live.test_a_real_suggestion_is_passed_on_as_before` |
| 助手替机主说了「回来会看」、把事情转给了他、草稿还没处理，或者没处理成的，过 `remind_after_h` 小时（默认 4）他还没在那个会话里说过话，就再提醒他一次；只写给机主，不给对方发 | `test_remind.Live.test_promise_is_followed_up_once`、`test_remind.Live.test_handed_to_the_owner`、`test_remind.Live.test_open_draft_names_the_command_and_a_dropped_one_is_left_alone`、`test_remind.Live.test_message_the_agent_could_not_handle`、`test_phrases.Promises.test_words_that_leave_something_for_the_owner` |
| 机主说过话的、已经答完整的、草稿丢弃了的不提醒；提醒过后又有新的事，另外提醒 | `test_remind.Live.test_owner_has_spoken_since`、`test_remind.Live.test_owner_spoke_in_the_very_round_it_is_due`、`test_remind.Live.test_complete_answer_needs_nothing`、`test_remind.Live.test_later_messages_get_their_own_reminder`、`test_remind.Live.test_message_that_came_in_just_before_a_reminder_is_not_lost`、`test_remind.Notify.test_promise_in_an_approved_draft_counts_from_when_it_went_out`、`test_remind.TwoChats.test_each_chat_on_its_own` |
| 这种提醒夜里不发、安静时段照样攒着；这一轮没读到那个会话就先不提醒；超过 48 小时的不翻；写 0 关闭；演练模式不提醒 | `test_remind.Live.test_not_at_night`、`test_remind.Live.test_quiet_hours_hold_it_back`、`test_remind.Live.test_chat_that_was_not_read_this_round_waits`、`test_remind.Live.test_two_days_later_it_is_not_dug_up`、`test_remind.Off.test_zero_turns_it_off`、`test_remind.DryRun.test_nothing_is_queued_or_sent` |
| live 模式每发一条，本轮结束抄送机主（可关） | `test_outbox.Deliver.test_cc_only_in_live_with_notify_each_send`、`test_notify.NotifyTest.test_cc_lines_grouped` |
| 安静时段攒成摘要，结束后发一条（按配置时区，可跨午夜） | `test_notify.NotifyTest.test_quiet_hours_digest_then_one_message`、`test_owner.WaitAndQuietTest.test_quiet_hours_across_midnight_in_configured_timezone` |
| 先等机主 `wait_for_owner_s` 秒 | `test_owner.WaitAndQuietTest.test_wait_over_boundary` |
| 私信连续失败 3 次用本机通知兜底（osascript、notify-send、ALERT 文件） | `test_notify.NotifyTest.test_backoff_then_local_fallback_after_three_failures`、`test_notify.NotifyTest.test_success_resets_fail_streak`、`test_notify.NotifyTest.test_local_fallback_osascript_passes_text_as_argument`、`test_notify.NotifyTest.test_local_fallback_notify_send_failure_writes_alert_file`、`test_notify.NotifyTest.test_local_fallback_without_state_db` |
| 登录临期按配置提前提醒一次，24 小时内不重复查；边界、失败后一小时重试、过期和续上措辞、剩余天数向上取整、未知到期与关闭选项均按规则处理 | `test_login_warn.LoginWarnTest.test_warns_once_and_reuses_success_for_24_hours`、`test_login_warn.LoginWarnTest.test_boundary_and_recovery`、`test_login_warn.LoginWarnTest.test_failure_retries_after_one_hour`、`test_login_warn.LoginWarnTest.test_expired_and_renewed_wording`、`test_login_warn.LoginWarnTest.test_unknown_expiry_and_disabled_do_not_call_alert`、`test_login_warn.LoginWarnTest.test_remaining_days_wording` |

## 本地状态

| 能力 | 测试 |
|---|---|
| 库坏了：停下、走本机通知，不新建空库；库丢了也不重建 | `test_e2e.Guards.test_broken_db_stops_and_uses_local_fallback`、`test_e2e.Guards.test_missing_db_is_not_recreated`、`test_store.OpenTest.test_never_recreates_lost_db`、`test_store.OpenTest.test_corrupt_db_raises_and_is_left_alone`、`test_store.OpenTest.test_refuses_to_create_without_flag` |
| WAL、增量回收、secure_delete；目录 700、文件 600 | `test_store.OpenTest.test_create_sets_pragmas_and_permissions`、`test_store.OpenTest.test_reopen_keeps_data_and_version` |
| 每 6 小时 quick_check | `test_store.OpenTest.test_quick_check_runs_every_six_hours` |
| 过期原文清空，哈希留着；给你的通知过期也清空正文，还没发出的不再发 | `test_store.SchemaTest.test_purge_clears_old_text_keeps_hash`、`test_store.SchemaTest.test_purge_clears_unsent_notices_too` |
| 日志不记正文，文件 600；脱敏 | `test_store.TextAndLogTest.test_log_event_has_no_text_and_is_private`、`test_store.TextAndLogTest.test_redact`、`test_outbox.Deliver.test_log_has_no_body` |
| 写事务失败整体回滚 | `test_store.SchemaTest.test_tx_rolls_back` |

## 配置

| 能力 | 测试 |
|---|---|
| `examples/standin.ini` 能解析，列出全部键，只用整行注释 | `test_config.ExampleFileTest.test_example_ini_parses_and_lists_every_key`、`test_config.ExampleFileTest.test_example_uses_only_full_line_comments`、`test_cli.Init.test_example_ini_parses` |
| 未知节或键报错并给出行号；行内注释不认 | `test_config.ParseTest.test_unknown_section_reports_line`、`test_config.ParseTest.test_unknown_key_reports_line`、`test_config.ParseTest.test_inline_comment_is_part_of_value`、`test_config.ParseTest.test_default_section_is_not_special` |
| 取值检查、时段格式、默认值 | `test_config.ParseTest.test_bad_values`、`test_config.ParseTest.test_hours`、`test_config.ParseTest.test_defaults`、`test_config.ParseTest.test_lists_and_multiline` |
| `watch_groups` 默认空，最多 10 个，拒绝重复、重叠和超过上限 | `test_watch_groups.WatchGroupsTest.test_watch_config_rejects_limit_and_overlap` |
| `login_warn_days` 默认 3，取值 0 到 30，0 关闭 | `test_login_warn.LoginWarnTest.test_config_default_and_range` |
| `lark_cmd` 可以是多个词 | `test_config.ParseTest.test_lark_cmd_multiword` |
| `runtime = command` 必须写 command | `test_config.RefuseToStartTest.test_command_runtime_needs_command` |
| `allow` 只改那一行，其余注释保留 | `test_config.FileHelpersTest.test_update_key_keeps_comments` |
| 配置路径可用 `STANDIN_CONFIG` 指定；缺配置时提示先 init | `test_config.FileHelpersTest.test_default_path_from_env`、`test_config.FileHelpersTest.test_load_missing_file`、`test_cli.Init.test_missing_config_points_to_init`、`test_config.FileHelpersTest.test_require_ready` |

## 命令行和自检

| 能力 | 测试 |
|---|---|
| `init` 读 open_id、认出机器人私聊、写配置（600）、建库；可全靠参数跑完 | `test_cli.Init.test_init_non_interactive` |
| 没登录时 `init` 给出 `auth login` 修法，不写配置 | `test_cli.Init.test_init_without_login_says_how_to_fix` |
| `chats`（带表头，`--all` 列更多）、按名字 `allow`、`deny`；重名报错 | `test_cli.Commands.test_allow_by_name_deny_and_ambiguous`、`test_cli.Commands.test_chats_header_and_all` |
| `chats --groups` 列最近活跃群，并标出已配置旁听群 | `test_cli.Commands.test_chats_groups_lists_groups_with_watch_mark` |
| `allow` 拒绝机器人私聊、群和列表里找不到的 chat_id | `test_cli.Commands.test_allow_refuses_bot_chat_group_and_typo` |
| 机器人私聊有多个（含审批、日历这类系统机器人）时，`init` 按 `auth status` 里应用机器人的 openId 认出自己的那个；拿不到 openId 且私聊列表读全了才按应用名认，输出里说明按什么认出；都认不出才列候选、提示先给应用机器人发一句话或用 `--bot-chat` 指定 | `test_cli.Init.test_init_picks_own_bot_among_system_bots_by_open_id`、`test_cli.Init.test_init_falls_back_to_app_name`、`test_cli.Init.test_init_with_known_open_id_does_not_fall_back_to_app_name`、`test_redteam.BotChatPick.test_name_fallback_does_not_pick_another_apps_bot`、`test_redteam.BotChatPick.test_incomplete_chat_list_does_not_fall_back_to_name`、`test_cli.Init.test_init_with_two_bot_chats_needs_bot_chat_flag` |
| 机器人私聊的对象不是自己的应用机器人：doctor 给 ✘；tick 停机（写 STOP）并私信机主，不再代发；对上时不停机，应用机器人的 openId 记在库里、不每轮多查 | `test_redteam.WrongBotChatConsequences.test_doctor_flags_bot_chat_that_is_not_the_app_bot`、`test_redteam.WrongBotChatConsequences.test_stop_sent_to_own_bot_is_honoured`、`test_cli.Commands.test_round_checks_bot_chat_peer_once_and_keeps_running` |
| 飞书命令行超时和找不到分开报：超时说「N 秒没有返回」并提示全局安装比 npx 快 | `test_cli.Init.test_init_reports_timeout_not_missing`、`test_doctor.DoctorTest.test_lark_timeout_is_not_reported_as_missing`、`test_lark.ClassifyTest.test_version_says_timeout_apart_from_missing` |
| `whoami`、`auth status` 这类看状态的命令输出没有 `ok` 字段也能用（rc 0 的 JSON 对象即成功），按实际键名（`onBehalfOf.openId`、`identities.user.refreshExpiresAt`）取，宽松查找兜底；读消息、发消息仍只认 `ok == true` | `test_lark.ClassifyTest.test_status_commands_need_no_ok_field`、`test_lark.AgainstFakeTest.test_whoami_and_auth`、`test_doctor.DoctorTest.test_expired_refresh_token_fails` |
| 看状态的命令输出截断时只认最外层对象，不把里面完整的一节当成整份输出；读、写、对账仍只认 `ok == true`，没有 `ok` 或截断的回执记成结果不明 | `test_redteam.StatusPartialOutput.test_truncated_auth_status_is_not_success`、`test_redteam.OkLessNeverLeaksIntoReadsOrSends.test_okless_read_is_a_failed_read`、`test_redteam.OkLessNeverLeaksIntoReadsOrSends.test_okless_reply_receipt_is_not_recorded_as_sent`、`test_redteam.OkLessNeverLeaksIntoReadsOrSends.test_truncated_reply_receipt_is_not_recorded_as_sent`、`test_redteam.OkLessNeverLeaksIntoReadsOrSends.test_dry_run_echo_variants_never_count_as_sent` |
| 假命令行每条命令（whoami、auth status、auth check、doctor、会话列表、读消息、批量取、搜索、回复和发送的演练）的输出结构和 lark-cli 1.0.100 的实际输出逐键一致；解析对多出来的字段不敏感 | `test_fake_shapes.FakeShapeTest.test_every_command_matches_real_structure`、`test_fake_shapes.FakeShapeTest.test_signature_catches_drift`、`test_fake_shapes.FakeShapeTest.test_values_that_the_code_relies_on`、`test_fake_shapes.FakeShapeTest.test_search_update_time_only_on_edited_messages` |
| 对方发了附件或图片时告诉机主 | `test_cli.Commands.test_attachment_tells_owner` |
| `status`、`log --chat`（不显示正文） | `test_cli.Commands.test_status_and_log` |
| `drafts`（含 `--all`，显示对方原话和是否已批准；已发的不再标「live 模式下会发出」）、`approve`、`drop` | `test_cli.Commands.test_drafts_approve_drop`、`test_cli.Commands.test_drafts_show_incoming_text_and_approval`、`test_cli.Commands.test_sent_draft_no_longer_says_it_would_be_sent_in_live` |
| doctor 退出码 0/1/2、`--json`、每项带修法，结果记进库 | `test_doctor.DoctorTest.test_all_pass_exit_0_and_recorded`、`test_doctor.DoctorTest.test_text_output_marks_and_fix`、`test_doctor.DoctorTest.test_auth_expired_exit_2` |
| doctor 查 refresh token、到期预警、缺的权限、登录身份和配置一致、命令行版本 | `test_doctor.DoctorTest.test_no_refresh_token_fails`、`test_doctor.DoctorTest.test_refresh_expiring_soon_warns`、`test_doctor.DoctorTest.test_missing_scope_listed`、`test_doctor.DoctorTest.test_open_id_mismatch_fails`、`test_doctor.DoctorTest.test_old_lark_version_fails`、`test_doctor.DoctorTest.test_supported_lark_versions_pass` |
| doctor 查机器人私聊和白名单可读 | `test_doctor.DoctorTest.test_bot_chat_and_allow_unreadable` |
| doctor 打印工人命令行；command 和 codex 运行时给 ⚠；找不到运行时给 ✘；停机时给 ⚠ | `test_doctor.DoctorTest.test_command_runtime_warns_sandbox_is_yours`、`test_doctor.DoctorTest.test_codex_runtime_warns_read_only_shell`、`test_doctor.DoctorTest.test_claude_runtime_reports_no_tools`、`test_doctor.DoctorTest.test_stopped_is_warned`、`test_doctor.DoctorTest.test_runtime_missing_fails`、`test_runtimes.BuildTest.test_describe_is_the_real_command_line` |
| `doctor --deep`：冒烟确认提示词经 stdin 送达；shell 探针确认被拒 | `test_doctor.DoctorTest.test_deep_well_behaved_agent`、`test_doctor.DoctorTest.test_deep_agent_ignoring_stdin_fails_smoke`、`test_doctor.DoctorTest.test_deep_agent_that_runs_shell_is_caught` |
| `doctor --send-test` 终端确认后才发 | `test_doctor.DoctorTest.test_send_test_only_after_confirm`、`test_doctor.DoctorTest.test_send_test_failure_reported` |
| doctor 查心跳、定时服务、锁住的会话、被放弃的来源、日志和库里的令牌形态、库是否完好 | `test_doctor.DoctorTest.test_stale_heartbeat_and_no_service_warn`、`test_doctor.DoctorTest.test_locked_chat_and_abandoned_source_listed`、`test_doctor.DoctorTest.test_secret_scan_flags_tokens_not_hashes`、`test_doctor.DoctorTest.test_broken_db_fails_and_is_not_recreated`、`test_doctor.DoctorTest.test_no_db_yet_warns` |
| macOS、原生 Windows、Linux 给 ✔，WSL2 标未验证；原生 Windows 单实例锁与反斜杠参数拆分 | `test_doctor.DoctorTest.test_platform`、`test_doctor.DoctorTest.test_native_windows_platform_and_lock_fallback`、`test_config.ParseTest.test_windows_args_preserve_backslashes` |
| 配置文件权限不是 600 时给 ⚠；Windows 上看 ACL，只放行当前用户、SYSTEM 和管理员组（当前用户是本机内置管理员时也认得出，域管理员不算） | `test_doctor.DoctorTest.test_disclose_off_and_config_perms_warn`、`test_store.WindowsAclText.test_current_user_only`、`test_store.WindowsAclText.test_builtin_administrator_is_exported_as_la`、`test_store.WindowsAclText.test_windows_resolves_la` |
| 前台循环 `run`：每轮一行摘要；一轮跑完才开始下一轮，另一轮持锁时跳过；SIGINT、SIGTERM、SIGHUP 干净退出，终止在跑的工人（含孙进程），不计次；本轮起草好的回复和批准票据不再发出，存成 `stopped` 草稿 | `test_e2e.RunLoop.test_one_summary_line_per_round`、`test_e2e.RunLoop.test_round_skipped_while_another_tick_holds_lock`、`test_e2e.RunLoop.test_sigint_while_waiting_exits_cleanly`、`test_e2e.RunLoop.test_sigterm_kills_running_worker_and_exits`、`test_redteam.RunLoopSafety.test_terminal_hangup_does_not_orphan_workers`、`test_e2e.RunLoop.test_signal_after_drafting_keeps_reply_as_stopped_draft`、`test_e2e.RunLoop.test_signal_before_approved_draft_is_sent_keeps_it_unsent`、`test_e2e.RunLoop.test_sigint_with_one_reply_drafted_and_one_worker_hanging_sends_nothing` |
| `run` 一轮出错不退出：摘要写原因，脱敏的调用栈写 stderr，连续 3 轮出错本机通知一次；STOP 和演练照样生效 | `test_redteam.RunLoopSafety.test_exception_keeps_loop_and_is_reported`、`test_e2e.RunLoop.test_repeated_round_errors_alert_owner_once`、`test_redteam.RunLoopSafety.test_stop_file_respected`、`test_redteam.RunLoopSafety.test_dry_run_mode_respected` |
| `service install` 默认只打印，`--apply` 才写入并加载；launchd、systemd、cron、schtasks（Windows 计划任务）四种；环境变量写全 | `test_service.ServiceTest.test_preview_writes_nothing`、`test_cli.Commands.test_service_install_only_prints_by_default`、`test_service.ServiceTest.test_launchd_plist`、`test_service.ServiceTest.test_systemd_units`、`test_service.ServiceTest.test_cron_line`、`test_service.ServiceTest.test_schtasks_windows`、`test_service.ServiceTest.test_apply_launchd`、`test_service.ServiceTest.test_apply_systemd_and_uninstall`、`test_service.ServiceTest.test_apply_cron_merges_and_replaces`、`test_service.ServiceTest.test_detect_kind` |

## 免机器人选项

| 能力 | 测试 |
|---|---|
| `init --no-bot` 写 `bot = off`、`groups = ignore`，不要求机器人私聊，整个过程没有机器人身份的调用、不读机器人私聊 | `test_nobot.InitNoBot.test_init_no_bot_writes_config_and_never_touches_bot` |
| 打印的登录命令只要当前用法需要的权限 | `test_nobot.InitNoBot.test_init_login_hint_only_asks_for_what_is_used`、`test_nobot.ScopesTest.test_scopes_follow_usage` |
| `lark_profile` 留空时不带 `--profile`，用飞书命令行当前默认的那个；`init --no-bot` 不给 `--profile` 时就是留空（照 README 1A 原样走一遍能过），给了已有的 profile 名就用它；带机器人时默认仍是 `standin`。假命令行核对传进来的 profile 和登录的是不是同一个 | `test_nobot.InitNoBot.test_empty_profile_means_cli_default`、`test_nobot.InitNoBot.test_readme_1a_as_written_uses_cli_default_profile`、`test_nobot.InitNoBot.test_existing_named_profile_and_strict_fake`、`test_nobot.InitNoBot.test_bot_on_init_default_profile_unchanged` |
| 一整轮 tick 不产生机器人身份的调用、不读机器人私聊；没有口令群时通知走本机并追加到 `notices.txt`，演练模式也一样 | `test_nobot.OffTick.test_round_never_uses_bot_and_notices_go_local`、`test_nobot.OffTick.test_dry_run_notices_also_local` |
| `status` 说本机通知有几条没看、记在哪；`notices.txt` 按 `retention_days` 清理 | `test_nobot.OffTick.test_status_counts_unseen_local_notices`、`test_nobot.OffTick.test_notice_file_follows_retention` |
| 没有口令群时 `mode live` 拒绝；库里被直接写成 live 也一条不发，降回 notify 并本机通知；能发出去的只有 notify 下逐条 `approve` 的草稿 | `test_nobot.OffTick.test_live_refused_and_forced_live_is_downgraded`、`test_nobot.OffTick.test_cli_approve_sends_in_notify_without_control_chat` |
| 权限按用法查：缺发送权限时 `approve` 直接说缺哪项，闸门拒发（`missing_scope`）并通知；`doctor` 演练模式下不要求发送权限，notify 给 ⚠、live 给 ✘ | `test_nobot.OffTick.test_approve_refused_without_send_scope`、`test_nobot.OffTick.test_gate_refuses_send_without_scope`、`test_nobot.DoctorNoBot.test_bot_items_are_not_enabled_and_send_scopes_by_mode` |
| `doctor` 里机器人几项显示「未启用（免机器人选项）」，口令群单列；`--send-test` 往口令群发，没有口令群时说不适用 | `test_nobot.DoctorNoBot.test_bot_items_are_not_enabled_and_send_scopes_by_mode`、`test_nobot.DoctorNoBot.test_control_chat_checked_and_send_test` |

## 口令群

| 能力 | 测试 |
|---|---|
| `init --control-chat` 和 `control` 按群名或 chat_id 设置，重名报错；设置时核对，不合格不写配置；`control off` 取消；`bot = on` 时拒绝 | `test_nobot.InitNoBot.test_init_with_control_chat_by_name`、`test_nobot.InitNoBot.test_init_control_chat_name_clash_and_bad_group`、`test_nobot.ControlCommand.test_set_and_clear_control_chat_later` |
| 独群核对：群里 2 个人、有机器人、有智能体、公开群、外部群、群主不是你、群状态不正常、同时在白名单里，各自都拒；私聊不算；读不到（含缺 `chat_type`）算读不到 | `test_nobot.ControlCheck.test_solo_group_passes`、`test_nobot.ControlCheck.test_each_problem_is_rejected`、`test_nobot.ControlCheck.test_public_group_rejected_and_missing_chat_type_unread`、`test_nobot.ControlCheck.test_p2p_and_unreadable` |
| 口令群里出现不是你发的消息：不等缓存过期马上重核，群里有了别人就停用、降回 notify，这一轮不发 | `test_nobot.ControlTick.test_stranger_message_triggers_recheck_at_once` |
| 全自动的闸门遇到过期的核对结果就现核：缓存恰好在读口令和过闸门之间过期，照常发，不降成草稿；现核读不到算读不全，下一轮再来 | `test_nobot.ControlTick.test_cache_expiring_between_commands_and_gate_still_sends`、`test_nobot.ControlTick.test_gate_live_needs_fresh_control_check` |
| `auth check` 的输出看不懂：`mode live` 拒绝；运行中照常走（缺权限时飞书会拒），但通知你一次 | `test_nobot.ControlTick.test_live_refused_when_auth_check_unreadable`、`test_nobot.ControlTick.test_unreadable_auth_check_alerts_once` |
| 全自动下回复照常代发，抄送和通知只以本人身份发到口令群 | `test_nobot.ControlTick.test_live_replies_and_cc_goes_to_control_chat_only` |
| 口令群里的「停」生效；不是你发的消息不执行 | `test_nobot.ControlTick.test_stop_from_control_chat_and_strangers_ignored` |
| 自己发进口令群的通知按消息 id 跳过，全文恰好等于一句口令也不执行 | `test_nobot.ControlTick.test_own_notice_is_never_a_command` |
| notify 模式下在口令群回「发 N」放行草稿 | `test_nobot.ControlTick.test_approve_from_control_chat_in_notify` |
| 群里后来有了别人：核对过期后重核，这一轮不发，停用口令群、降回 notify、本机告警写明原因，之后不再往这个群发 | `test_nobot.ControlTick.test_group_gets_a_member_then_downgrade` |
| 读不到群信息：这一轮什么都不发，只告警一次，不降级；恢复后照常 | `test_nobot.ControlTick.test_unreadable_control_chat_holds_the_round` |
| 往群里发消息只有一条代码路径，目标不是配置的口令群或核对过期一律拒绝 | `test_nobot.ControlTick.test_post_control_refuses_any_other_chat`、`test_nobot.ControlTick.test_only_one_code_path_sends_to_a_chat`、`test_nobot.ControlTick.test_gate_live_needs_fresh_control_check` |
| 假命令行的 `im chats get` 输出结构和真实输出一致（人数是字符串） | `test_fake_shapes.FakeShapeTest.test_every_command_matches_real_structure` |

## 自动升级

| 能力 | 测试 |
|---|---|
| 快进到 `origin` 上最高的发布标签，升级成功不发通知；`status` 显示结果 | `test_update.Upgrade.test_fast_forwards_to_highest_tag_and_logs`、`test_update.Commands.test_update_check_and_update_by_hand_even_with_auto_off` |
| `update --check` 只看不动，也不推迟下一次自动升级，上次升级停住时不盖掉 `status` 里的处理办法；`update` 手动升级，`auto = off` 时也能用 | `test_update.Upgrade.test_check_only_does_not_move`、`test_update.Auto.test_check_only_does_not_delay_auto_update`、`test_update.Commands.test_check_only_keeps_the_instructions_while_stuck`、`test_update.Commands.test_update_check_and_update_by_hand_even_with_auto_off` |
| 只认 `vX.Y.Z`，不合规的标签名和更低的版本都忽略 | `test_update.Upgrade.test_invalid_and_lower_tags_ignored`、`test_update.Upgrade.test_tag_names_must_be_exactly_vxyz` |
| 自检不过就退回原来的提交，标签记成坏的不再试，只告警一次 | `test_update.Upgrade.test_failed_selfcheck_rolls_back_marks_bad_and_alerts_once` |
| `selfcheck` 只读打开库，库比代码新时不过 | `test_update.Commands.test_selfcheck_reads_db_without_writing_and_refuses_newer_db` |
| 不跑仓库钩子；未跟踪的文件升级和回滚都不碰；新版本要放的文件和本地被忽略的文件同名时跳过、不覆盖；环境里的 `GIT_DIR` 之类不能把操作引到别处 | `test_update.Upgrade.test_repo_hooks_never_run`、`test_update.Upgrade.test_untracked_files_survive_upgrade_and_rollback`、`test_update.Interrupted.test_ignored_local_file_with_same_path_blocks_upgrade`、`test_update.Auto.test_git_env_cannot_redirect` |
| 候选标签只来自 `origin` 现在的标签：本地自建的、origin 上已删的不算；origin 挪过标签、本地有同名标签都不挡后面的升级；最高的不是后代就退到下一个是后代的，并写明跳过了哪个 | `test_update.OriginOnly.test_local_and_deleted_tags_are_not_candidates`、`test_update.OriginOnly.test_moved_or_clashing_local_tag_does_not_block_updates`、`test_update.OriginOnly.test_falls_back_to_next_descendant_and_names_the_skipped_tag` |
| 快进失败退回原来的提交；快进后、自检前被杀，下次启动先把文件补齐再补跑自检（不过就退回），这期间你改过的文件、删掉的原有文件、`git add` 的新文件不动，停下来写明是哪些；还没切到新版本、写了一半的工作区退回原样；退不回去记成 `rollback_failed`，告警里写明手动命令，下次再试 | `test_update.Interrupted.test_merge_failure_resets_to_old`、`test_update.Interrupted.test_killed_after_merge_runs_selfcheck_next_start`、`test_update.Interrupted.test_head_moved_but_files_not_written_is_completed_before_selfcheck`、`test_update.Interrupted.test_files_cannot_be_completed_goes_back_to_old`、`test_update.Interrupted.test_user_edits_made_after_the_interruption_are_kept`、`test_update.Interrupted.test_files_deleted_after_the_interruption_stay_deleted`、`test_update.Interrupted.test_files_the_new_version_does_not_have_are_kept`、`test_update.Interrupted.test_new_files_already_written_are_not_taken_for_edits`、`test_update.Interrupted.test_killed_after_merge_with_bad_release_rolls_back`、`test_update.Interrupted.test_killed_mid_checkout_resets_worktree`、`test_update.Interrupted.test_failed_rollback_is_reported_not_hidden` |
| 自检没过、退到一半被杀，下次启动接着退回旧版；退完那一轮不派工人、不发送，下一轮用旧版代码；留着 `index.lock` 退不了就停住并通知，删掉它接着退 | `test_update.Interrupted.test_rollback_cut_short_goes_on_rolling_back`、`test_update.RestartAfterRollback.test_round_that_went_back_sends_nothing_and_run_restarts`、`test_update.Interrupted.test_leftover_index_lock_holds_until_it_is_removed`、`test_update.Interrupted.test_killed_between_rollback_and_cleanup_still_reports_the_bad_release` |
| 停在没过自检的版本上时不派工人、不发送，批准过的草稿也不发，口令和通知照常；紧急通知一次，收拾好了再说一声 | `test_update.HoldOnUncheckedVersion.test_no_agent_and_no_send_until_sorted_out`、`test_update.Interrupted.test_stuck_on_an_unchecked_version_holds_and_tells_once`、`test_update.Interrupted.test_failed_rollback_holds_only_on_the_new_version`、`test_update.Interrupted.test_unreadable_head_keeps_the_mark_and_holds` |
| 快进写到一半留下的新文件，退回时清掉内容和新版一样的和空的，不挡以后的升级；内容对不上的不动。新版本把文件改名到你已有文件的位置也算同名 | `test_update.Interrupted.test_new_files_left_by_an_interrupted_merge_do_not_block_later_upgrades`、`test_update.Interrupted.test_leftovers_are_cleaned_in_a_crlf_checkout_and_retried_when_git_cannot_list_them`、`test_update.Interrupted.test_cleanup_is_retried_when_git_cannot_hash_a_file`、`test_update.Interrupted.test_rename_target_with_a_local_file_blocks_upgrade` |
| 新版本要放的文件和本地的同名、升不了（包括上次只写了一半留下的）：每个新版本通知机主一次，写明是哪个文件；挪开就照常升 | `test_update.Interrupted.test_half_written_new_file_is_told_to_the_owner_once_per_version` |
| Windows 版 git 默认的 CRLF 检出（`core.autocrlf = true`）不算本地改动，升级和回滚照常 | `test_update.CrlfCheckout.test_upgrades`、`test_update.CrlfCheckout.test_rolls_back` |
| git 脱离控制终端运行，超时连它起的子进程一起杀；macOS、Linux 上先发 SIGTERM，让 git 删掉自己的锁文件 | `test_update.GitCalls.test_timeout_lets_git_clean_up_its_lock_files_first`、`test_update.GitCalls.test_runs_without_a_controlling_terminal`、`test_update.GitCalls.test_timeout_kills_the_whole_process_group` |
| 被跟踪的文件有改动、游离 HEAD、标签不是后代、不是 git 检出（或只是别人仓库的子目录）、没有 origin、取标签失败，都跳过并给出原因 | `test_update.Skips.test_dirty_tree`、`test_update.Skips.test_detached_head`、`test_update.Skips.test_local_commit_means_not_descendant`、`test_update.Skips.test_not_a_checkout_or_inside_someone_elses_repo`、`test_update.Skips.test_no_origin`、`test_update.Skips.test_fetch_failure` |
| 有在途发送、没用完的批准、在跑的工人时不升 | `test_update.Skips.test_busy_with_inflight_send_or_open_approval` |
| `auto = off`（配置或环境变量）不取标签；间隔没到不取 | `test_update.Auto.test_off_by_config_or_env_never_fetches`、`test_update.Auto.test_auto_runs_then_waits_for_interval` |
| 只在一轮开头做，升级了这一轮就结束；`run` 在这一轮之后重新执行自己；别处（手动 `update`）换过磁盘上的代码，`run` 下一轮开始前重新执行自己 | `test_update.LoopReexec.test_tick_ends_after_update_and_run_reexecs`、`test_update.RunPicksUpNewCode.test_run_reexecs_when_code_on_disk_changed` |
| 磁盘上的程序文件（代码、自带的词表和提示词）和这个进程启动时的不一样了（例如启动时新旧文件混着，后来别处收拾好了），版本号没变也认得出：这一轮不派工人、不发送，`run` 重新执行自己；升级停住时不换；隔满一个间隔才重启，连着 5 轮都在变就告诉机主一次；读不出来的不派工人、不发送、不重启，通知机主一次，读得出了接着跑 | `test_update.RunLoadedMixedFiles.test_run_restarts_after_someone_else_put_the_files_back`、`test_update.RunLoadedMixedFiles.test_single_round_ends_when_files_changed_under_it`、`test_update.RunLoadedMixedFiles.test_no_restart_while_the_upgrade_is_on_hold`、`test_update.RunLoadedMixedFiles.test_unreadable_files_hold_the_round_and_the_owner_is_told_once`、`test_update.RunLoadedMixedFiles.test_unreadable_at_startup`、`test_update.RunLoadedMixedFiles.test_restart_waits_for_the_next_interval`、`test_update.RunLoadedMixedFiles.test_files_that_keep_changing_are_told_to_the_owner_once`、`test_update.RunLoadedMixedFiles.test_caches_do_not_cause_restarts`、`test_update.RunLoadedMixedFiles.test_changed_prompt_text_ends_the_round_too`、`test_update.RunLoadedMixedFiles.test_changed_prompt_frame_ends_the_round_too`、`test_update.RunLoadedMixedFiles.test_unreadable_prompt_holds_the_round`、`test_update.RunLoadedMixedFiles.test_missing_prompt_holds_even_after_a_restart`、`test_update.RunLoadedMixedFiles.test_files_the_program_never_reads_do_not_count`、`test_update.RunLoadedMixedFiles.test_every_file_the_program_ships_is_compared` |

## 接任意 OpenAI 兼容接口（examples/agent_http.py）

| 能力 | 测试 |
|---|---|
| 提示词发到 `/chat/completions`，回答原样写到标准输出 | `test_agent_http.AgentHttp.test_success_writes_answer_verbatim` |
| 超时、401、返回不是 JSON、缺环境变量、连不上：退出码非 0，标准错误一句话原因；密钥和提示词不出现在任何输出里 | `test_agent_http.AgentHttp.test_timeout`、`test_agent_http.AgentHttp.test_401`、`test_agent_http.AgentHttp.test_body_not_json`、`test_agent_http.AgentHttp.test_missing_env_and_unreachable` |
| 不跟随重定向：密钥不会被带到别的地址，退出码非 0 | `test_agent_http.AgentHttp.test_redirect_not_followed_and_key_not_forwarded` |
