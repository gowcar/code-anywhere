# Telegram private-chat interaction contract

Applies to Guardian, compatibility Runtime, and future OpenCode Server adapters.
Passing text round trips alone is not sufficient.

- Use native `sendMessageDraft` in private Threads. Until public text arrives,
  display an explicit “⏳ 正在处理…” label: empty text renders as a small blank
  bubble on some Telegram clients. Keep previews alive; enable `can_stop`.
- Show public progress and tool activity, never internal model reasoning.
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
- Preserve `/model` buttons, effort/permission selection, reactions, quote replies,
  albums, inbound downloads, and outbound file delivery.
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

## Verification

Verify Thinking, growing drafts, native Stop, final persistence without duplicates,
menus, attachments, reactions, group fallback, and cleanup across cancellation and
Worker/Gateway restarts. Synthetic deltas validate transport, not model streaming.

References: Telegram Bot API `sendMessageDraft` and python-telegram-bot
`Bot.send_message_draft`, verified 2026-12-14. SDK 22.8 exposes the draft API;
`can_stop` / `keep_on_stop` are forwarded through `api_kwargs`.
