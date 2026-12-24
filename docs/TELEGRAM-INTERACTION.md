# Telegram private-chat interaction contract

Applies to Guardian, compatibility Runtime, and future OpenCode Server adapters.
Passing text round trips alone is not sufficient.

- Use native `sendMessageDraft` in private Threads. Until public text arrives,
  display an explicit “⏳ 正在处理…” label: empty text renders as a small blank
  bubble on some Telegram clients. Keep previews alive; enable `can_stop`.
- Show public progress and tool activity, never internal model reasoning.
  In private OpenCode Threads, reuse the pending draft label for tool activity.
  Public reply text takes precedence and tool events create no chat messages.
- Present one status at a time. A short pending draft is replaced by the liveness
  card once available; do not keep both pending indicators alive. Real response
  deltas remain separate content, not a second status indicator.
- A draft previews one message; the card describes the whole active turn. A
  completed commentary message does not mean the turn ended. Respect native
  lifecycle state, including after Worker recovery, when the TUI spinner is absent.
- A card retains presentation ownership while it is moved or its network response
  is pending. A temporarily missing message ID is not permission to start another
  waiting draft. Cancelling a local producer alone does not acknowledge that an
  already-rendered client preview has disappeared.
- The card has one main state plus elapsed time/usage. Add an activity line only
  for an actual tool/terminal action or an actionable warning; absence of tools
  must not be described as an idle conversation or another competing status.
  Private CLI cards are edited in place as replies arrive, preserving the
  original message ID and avoiding extra unread messages from card movement.
  After a Worker restart, resume editing a persisted private card when the
  terminal still has an active turn. Remove the card on confirmed idle or when
  its terminal binding is gone.
- Preserve `/model` buttons, effort/permission selection, reactions, quote replies,
  albums, inbound downloads, and outbound file delivery.
- Private project Threads use one persistent composer keyboard row. It has
  `⚙️ model·effort·used%` for `/model`, `📸 看终端`, and `⏹ 中断` from left to
  right. Telegram clients determine the button widths. For OpenCode, `看终端`
  reads the native session status. Use `—` when context usage is unavailable.
  Attach the keyboard to durable project replies. Private progress cards and
  alerts carry no keyboard so the Bot API can edit them in place. Group
  status cards retain inline controls. Menus for explicit decisions stay with
  their messages.
- Persist completed output with `sendMessage`; native previews expire after 30s.
- Stop preview producers before final output, cancellation, errors, and shutdown.
  A slow in-flight draft must finish before the final message can clear it.
- Keep ordinary messages and liveness cards as the fallback for unsupported chats.

## Shared runtime boundary

`src/telegram_ui.py` owns private preview behavior. Each Worker has independent
presentation state; Telegram Gateway owns all network I/O and orders drafts and
final messages within a Thread without blocking other Threads.

| Public runtime event | Telegram adapter action |
| --- | --- |
| Turn accepted/started | `drafts.begin(bot, chat_id, topic_id)` |
| Text delta | `drafts.append(topic_id, delta)` |
| Full text snapshot | `drafts.replace(topic_id, text)` |
| Message completed | `await drafts.pause(topic_id)`, then persist rendered text |
| More work after commentary | Begin Thinking again |
| Tool/progress event | Update liveness state/card |
| Turn completed/failed/cancelled | Stop preview producer and finish lifecycle |
| Native Stop | Route by Thread/draft ID and invoke runtime cancellation |

Only public response text goes into previews. Do not scrape terminal reasoning
or split completed text into fake token updates.

The current Codex transcript supplies completed public message blocks, not token
deltas. It shows native Thinking between blocks and sends completed blocks only
as persistent messages. Do not repeat them as temporary text drafts: users see
two copies and then one disappears. True token streaming needs a delta-producing source.
OpenCode's adapter must consume real public text deltas from SSE from the outset
and use this same presentation layer.

## CLI transcript attachment and restart recovery

Before injecting into a CLI without a bound transcript, persist the current log
byte positions in `.watcher-recovery.json` under that Worker's state directory.
Automatic Codex rotation uses the same journal before injecting its continuation.
Later inputs retain the earliest pending snapshot: an existing file starts at its
recorded byte position, and a newly created file starts at zero.

The Worker retries attachment every two seconds and after restart, resolving the
current live pane and checking the Topic and backend still match. Recovery only
attaches a watcher; it never resends a prompt. Registration and Claude SessionStart
persist the initial forwarding cursor before starting the watcher and clearing
the pending entry. A failed cursor write retains the entry for retry.

Only hashes of expected Telegram inputs are stored alongside the recovery state;
their transcript byte positions suppress duplicate user echoes after restart.
Processed forwarding cursors retain the existing six-hour / 1 MiB resume limits.
Delivery is not transactional with Telegram: a crash after Telegram accepts a
message but before the processed cursor is saved can still cause a duplicate.

For Telegram input sent to a CLI, record its Telegram message ID, input hash
and pre-submit log offsets before writing to the terminal. Record the exact
native user event when it appears. A repeated Telegram update must not submit
the prompt again. Reply to the original Telegram message with `/delivery` to
check its receipt. If a Worker stops after hitting Enter and before the native
CLI logs the message, retain the submission record and resume watching without
sending Enter again. A timer alone must not generate a failed-delivery warning.

When Codex opens a new conversation, keep its predecessor out of transcript
discovery even if the old file is still open for writing. Paste Telegram text
as a single block. Check that it reached the composer before pressing Enter.
Only create the Codex Thinking draft when the CLI records a new turn.

`/screen` and `/model` without settings are read-only. Changes that require a
CLI restart can be made once the terminal is idle. Model and permission buttons
explain how to proceed when a turn, confirmation or desktop draft is present.

## Verification

Verify Thinking, growing drafts, native Stop, final persistence without duplicates,
menus, attachments, reactions, group fallback, and cleanup across cancellation and
Worker/Gateway restarts. Synthetic deltas validate transport, not model streaming.

References: Telegram Bot API `sendMessageDraft` and python-telegram-bot
`Bot.send_message_draft`, verified 2026-12-14. SDK 22.8 exposes the draft API;
`can_stop` / `keep_on_stop` are forwarded through `api_kwargs`.
