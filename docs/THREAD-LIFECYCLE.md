# Long-lived OpenCode conversations

One Telegram Topic corresponds to one durable Code Anywhere Thread. A project
can contain several Threads. Each Thread has a stable logical identifier and
several native root Sessions over time. Telegram stays in the same Topic and
routes subsequent input to the verified current Session.

WebUI and native TUI connect directly to the official OpenCode server. There is
no Thread HTTP/SSE proxy in their path, no rewritten Session ID, and no patched
upstream UI or binary. After rotation, open the new `(live)` Session to continue;
old Sessions are named `(archived)` and have a notice linking to the current
native Session. Native archive visibility follows the upstream client's own
behavior; Code Anywhere does not promise a single list entry or automatic page
navigation. TUI users can select the new Session in their existing terminal.

## Rotation and archive behavior

The Runtime Worker runs the coordinator internally. After three new completed
native compactions, it waits for execution, inbox and background jobs to finish,
generates a concise external-brain checkpoint, writes and rereads it, prepares a
fresh native Session with tools denied, and probes its selected model. Only a
verified idle successor becomes active. The pointer and generation states
switch in one SQLite transaction. Telegram inputs accepted during preparation
remain durable and go to the successor. Failure preserves the old active
Session; retries preserve message IDs and assigned destinations. Stop cancels
pending work. Temporary handoff failures back off up to fifteen minutes.

The predecessor receives a persistent instruction to reply only with a pointer
to the latest Session, plus a visible archive notice. Its tools are denied and
it is archived through the native API. Later rotations update earlier archive
instructions and notices to the newest real Session. Telegram sends one short
“已切换新会话” notification in the original Topic, without a WebUI button.

The archive reminder is a model instruction, not a server-enforced read-only
input lock. A visitor can submit another message to an archived Session; the
expected model response directs them to the current Session. Tool denial adds a
separate execution restriction. This does not claim deterministic control over
every possible model response or override the user's native permission edits.

A checkpoint with unfinished authorized work schedules continuation only if no
newer user input or Stop supersedes it. A waiting conversation remains waiting.
Node projects keep their authoritative checkpoint on the granted computer;
when that Node is offline, handoff stops safely and the current Session remains
available for ordinary conversation. No server-side external-brain copy is
created. Neither handoff nor restart grants additional permissions.

## Project creation and Topic synchronization

In the Guardian Topic, send `/new`, choose the server or a registered Node,
enter a name, and confirm **创建项目**. Register Nodes with `/nodes`.
The default server root is `Path.home() / 'workspace'`; remote projects use the
Node's confirmed workspace. Existing directories are never overwritten.

The background wizard initializes the directory, AGENTS and recon, verifies the
first Session/model, registers the Thread directly in the shared Thread store,
and creates and binds its Topic. It reports the Topic name in Telegram without
a WebUI jump button. Durable receipts let retries and restarts reuse completed
steps. Guardian remains independent of OpenCode and Runtime availability.

Runtime discovers new root Sessions under `project_roots` and binds missing
Topics about every ten seconds. Existing Threads in the same directory supply
the correct local or Node-backed external-brain path. Child Sessions, archived
Sessions, directories outside those roots and wizard-owned Sessions are skipped.
Registration baselines historical compactions. Imported history is marked as
already delivered before binding so it does not flood the new Topic.

Discovered Topics lead with the native conversation title and put the project
name at the end. A Topic created while the native title is pending gets one
in-place update when the title becomes available. Renaming it in Telegram
cancels that pending update.

Telegram Topic creation has no idempotency key. A definite API rejection can
retry; an unknown result after a lost response or crash requires recovery from
the saved operation instead of blindly creating a duplicate Topic. Retired test
Threads remain in the history database but no longer participate in automation.

## Deployment and compatibility

The native service listens on the existing application entrance, currently
`10.71.1.34:8000`. Keep the existing ALB and external reverse proxies unchanged.
Stop and disable `code-anywhere-opencode-threads.service`; it is the retired
protocol proxy, not the background coordinator. Legacy proxy source/tests remain
available for rollback, but the Runtime does not import that server.

Runtime's unit drop-in includes:

```ini
[Service]
Environment=CODE_ANYWHERE_OPENCODE_URL=http://10.71.1.34:8000
Environment=CODE_ANYWHERE_OPENCODE_PASSWORD_FILE=/absolute/private/password
Environment=CODE_ANYWHERE_OPENCODE_STATE=/absolute/private/opencode-work.sqlite3
Environment=CODE_ANYWHERE_OPENCODE_THREADS_CONFIG=/absolute/private/threads.json
```

The owner-only `threads.json` supplies `state` (Thread SQLite path), `public_url`,
`project_roots` and optional `threads` seeds with `session_id`/`brain`. There is no
Thread HTTP listener. The owner-only `projects.json` supplies `workspace_root`,
`url` (native server), `public_url`, `password_file`, `bridge_state`, and
`threads_config` (the same Thread config path). Neither config is required to
start Guardian; they are used only by project management operations.

Before migration, snapshot SQLite databases with online backup, preserve config
and service files, and verify native executions/jobs are idle. Stop Runtime and
the legacy proxy before moving the native listener to avoid two coordinators.
Restart native OpenCode, then Runtime and Guardian, and verify native API/SSE and
both external entrances. Never restore an old Thread database over new live
inputs just to roll back a listener change.

The native engine is currently pinned to OpenCode 2.5.1. Its HTTP/SSE contract is
covered by client/bridge tests. Upgrading requires checking that contract; no UI
or binary patch needs reapplying. Backups must include native data, Thread store,
Telegram receipts/outbox, project wizard state, Node registry/config and recon.
