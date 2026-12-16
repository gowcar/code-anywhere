# Long-lived OpenCode conversations

One Telegram Topic corresponds to one durable Code Anywhere Thread. A project
can contain several Threads. Each Thread has a stable public session identity;
native root sessions are disposable generations behind it. WebUI keeps the same
route and one default list entry per Thread; native TUI stays attached in the
same terminal process; Telegram keeps the same Topic. UI assets and upstream
OpenCode binaries are unchanged.

After three new completed native compactions, the coordinator waits for the
current execution, inbox and background jobs to finish. It generates a concise
external-brain checkpoint, writes and rereads it, prepares a fresh native session
with tools denied, and probes the selected model. Only a verified idle successor
can become active. The pointer and generation states switch in one transaction.
User inputs accepted during preparation stay in SQLite and go to the successor.
Preparation failure preserves the old active session. Stop cancels pending
inputs; retries preserve message IDs and assigned destinations. Temporary
handoff failures retry automatically with exponential backoff capped at fifteen
minutes; a reconnected computer does not require manually re-enabling rotation.

The predecessor then gets an archive notice and a link to the current Thread,
plus instructions to direct subsequent visitors there. Tools are denied and the
native session is archived. Explicit archive views remain separate from the
live route. Slow archive housekeeping cannot block new user messages. Combined
history, export, volatile SSE and durable log sequence numbers span generations;
internal probes/checkpoints do not appear as conversation messages. Fresh model
context comes from the external brain, rather than the entire historical chat.
SSE comment heartbeats keep idle connections alive even when internal events
are filtered; they do not fabricate model output.

A checkpoint with unfinished authorized work schedules continuation after
cutover only if no newer user input or Stop supersedes it. This also applies
when the newer input was already delivered during archive cleanup. A waiting
conversation remains waiting. Checkpoints preserve completed
answers, outstanding questions, user decisions, limits and the next action.
Node projects keep their authoritative checkpoint on the granted computer via
`node_config`; an offline computer causes handoff to stop safely without retiring
the current session. Neither handoff nor restart grants additional permissions.

## Guardian project creation

In the Guardian Topic, send `/new`, choose the server or a registered Node,
enter a project name, and press **创建项目**. Register Nodes with `/nodes`.
`/new project-name` also opens the confirmation. The default server root is
`Path.home() / 'workspace'`; remote projects use the Node's confirmed workspace; directory names may contain Unicode letters, numbers,
spaces, dots, underscores and hyphens, but no path separators. Existing directories
are never overwritten or adopted by this command.

The background wizard creates the directory atomically on the selected host,
initializes AGENTS and recon there, verifies a native session/model, registers
the Thread, creates its Telegram
Topic and binds it to the Runtime. It returns an **打开 WebUI** button. Guardian
continues processing other messages during this work. Durable step receipts let
retries and worker restarts reuse the same directory/session/Thread/Topic.
`/cancel` cancels before creation begins. Once creation starts, data is preserved.

The owner-only `~/.config/code-anywhere/projects.json` contains `workspace_root`,
`url` (Thread gateway), `public_url`, `password_file` and `bridge_state`. It contains
paths to credentials, not copied model keys. Guardian starts and remains usable
without this file or an available OpenCode server; only the wizard needs them.

## Native creation and Topic synchronization

The gateway adopts newly created root sessions under configured `project_roots`
and initializes recon without overwriting existing files. Existing Threads in
the same directory supply the correct local or Node-backed external-brain path.
Child sessions, directories outside those roots and wizard-owned sessions are
excluded. Explicitly register existing sessions with `POST /ca/threads`; registration
baselines their historical compactions so activation does not immediately rotate
an old imported conversation.

Runtime discovers managed Threads every ten seconds and creates missing Topics,
including the project name in their labels. It saves receipts for existing
messages before binding, so imported history is retained in WebUI without being
replayed into Telegram. Wizard-owned sessions are excluded to prevent two
components racing to create the same Topic.

Telegram does not accept an idempotency key for Topic creation. Definite API
rejections can retry. A lost response or process interruption during creation
leaves the outcome unknown: both flows retain that state and refuse blind
creation of a second Topic. Guardian logs/state identify the operation for
recovery. This is an explicit limit, not a claim of exactly-once Telegram delivery.

## Deployment and compatibility

Run `python -m src.opencode.thread_server --config /absolute/private/threads.json`
under a dedicated user systemd service. The owner-only config contains:

```json
{
  "upstream": "http://127.0.0.1:19458",
  "password_file": "/absolute/private/password",
  "state": "/absolute/private/threads.sqlite3",
  "host": "127.0.0.1",
  "port": 8000,
  "public_url": "https://your-existing-opencode-host",
  "project_roots": ["/absolute/workspace"],
  "threads": [
    {"session_id": "ses_EXISTING", "brain": {"path": "/absolute/project/recon/PROGRESS.md"}, "rotate_after": 3}
  ]
}
```

Keep the existing public/private entrance ports, reverse proxies and ALB targets;
move the native listener to a different local port and put this gateway on the
original port. Runtime and project wizard point to the gateway. Take consistent
SQLite backups and verify no executions/jobs are active before moving listeners.
Start native upstream first, then gateway, and verify authenticated HTTP/SSE
through every entrance. Guardian has no service dependency on either component.

This adapter is contract-tested against native OpenCode 2.5.1 and checks that
version on startup. Upgrading native OpenCode requires validating the API/SSE
contract and updating that check. No native binary or frontend patch needs to be
reapplied. TUI must attach to the gateway, rather than bypassing it to the native
listener, for Thread continuity to apply.

Rollback: stop the gateway, restore the native listener port and restart native
OpenCode, then restore Runtime's original endpoint if it changed. Keep the Thread
SQLite database, native generations and recon; do not delete session data.

## Validation

Unit/integration tests cover atomic cutover, restart recovery, failed readiness,
queued input, Stop, settings changes, streaming identity/history, background
cleanup, Topic discovery and wizard retry boundaries. Isolated real-model
acceptance has also verified a random external-brain fact survives rotation,
the native successor starts with fresh model context, and native TUI replies
before and after multiple generations in the same pane and process. Production
acceptance and the deployed revision are recorded in Guardian recon.
