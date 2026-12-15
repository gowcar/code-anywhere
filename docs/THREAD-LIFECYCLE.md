# Long-lived OpenCode conversations

Code Anywhere owns a durable Thread. Its public session identity stays stable
while native OpenCode root sessions are replaced behind the API boundary. Native
WebUI and TUI assets remain upstream binaries; the adapter must project session
IDs consistently in HTTP and SSE, not ask users to locate another conversation.

The implementation is being built on `feature/opencode-long-lived-threads`.
Nothing in this document claims the new lifecycle is deployed yet.

The control database records generations, the active pointer, rotation progress,
compaction receipts and pending user inputs. Inputs retain the same native message
ID and assigned destination across retries. Preparation cannot retire the old
session. Cutover updates the active pointer and generation states atomically.

The remaining implementation must verify external-brain handoff, prepare and
probe a successor, queue inputs during that boundary, resume after process failure,
and archive the predecessor only after the successor is usable. Public history
must remain available across generations while model context starts fresh.

Directory creation and the Guardian `/new` project wizard are separate follow-up
work. The current task is continuous use of existing Threads.
