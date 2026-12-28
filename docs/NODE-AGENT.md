# Node Agent

## Outbound HTTPS connection and new sessions

Node Agent is an independent remote command/file execution service. Its connection
does not require SSH. Guardian `/nodes` → device → **修复连接 · Node Agent 直连**
provides an installer for an already-paired Mac, run by its paired login user with
Python 3.10+. This is an upgrade, not enrollment of an unpaired device.

The executor and outbound connection run in one process, supervised by one
`im.sxf.code-anywhere.node-agent` launchd service and a named **Code Anywhere Node
Agent.app**. The installer preserves identity, signing grants, permissions,
business files, job history and existing account environment. It removes the old
separate `node-link` service only after the integrated Agent establishes a verified
connection. Background-item display remains subject to macOS refreshing its list;
the installer never resets the user's system-wide background-item database.

Repeating an identical healthy installation returns `unchanged`, without rewriting
or restarting the service. Upgrades refuse running jobs. Configuration and launchd
files are backed up with owner-only access; failed startup or missing end-to-end
connectivity restores the prior configuration and loaded services.

`outbound_urls` in the node's owner-only configuration is an ordered list of HTTPS
poll endpoints. Configure the direct internal endpoint first and the public
endpoint second. A failed endpoint falls through to the next one; a successful
fallback periodically retries the preferred endpoint. Network failures use bounded
exponential backoff and jitter. The server holds each poll for at most 20 seconds.
No incoming port is needed on the Mac, and a dispatched operation is never replayed.
Agent state, endpoint, last success and categorized errors are available through
`node.info` and the owner-only `state/connection.json`; logs omit payloads and keys.
The server's `projects.json` `node_urls` configures endpoints in generated install
commands. Providing the same `--url` flag more than once also sets endpoint order.

The HTTP relay authenticates the paired node and every operation with the existing
signing grants, expiry and durable nonce rejection. The executor independently
checks the same signed operation. Only the poll and public installer routes are
exposed through the HTTPS ingress; the signed RPC route is loopback-only. Relay
failure does not prevent the independent Guardian from starting or chatting.

The installer adds the read-only `ca_nodes` MCP to Codex and Claude user
configuration and to new managed OpenCode configurations. It provides
`list_nodes` and `node_status` from the same registry and health check as
Guardian `/nodes`. Already running CLI sessions can use `ca nodes` to list
devices or `ca nodes <name-or-id>` for an on-demand connection check. MCP
registrations are available when the client starts or reloads its configuration.

Deployments with an existing account-level `ca_nodes` configuration retain it.
Its file/command access requires an explicitly owner-enabled **Trusted Full**
device, an enabled existing grant, and matching current local/remote execution
revisions. Project-isolated devices require their own project binding.
Discovery tools expose device names, IDs, configured execution modes and
connection status. File and command authorization stays with the execution tools.

Runtime projects with an explicit diagnostic grant can use `ca node-logs`
or `ca_nodes.node_logs`. This reader returns file metadata with no arguments
and filtered diagnostic events for an ISO timestamp range of up to two hours.
It checks the caller's live Codex process, current native session and bound
Telegram topic on every call. The grant follows that project and topic through
normal Codex session rotation.

Store authorized entries in the owner-only
`~/.config/code-anywhere/node-diagnostics.json` with `version` set to 1 and a
`grants` array. Each entry specifies an absolute canonical `workspace`,
`topic_id`, `node_id`, `profile` (`seatalk-desktop`) and an absolute remote
`directory` for SeaTalk Buddy's diagnostic logs. The reader uses the device's
existing Trusted Full authorization and verifies its revision. It presents only
the fixed renderer and connection diagnostics, with chat content and identifiers
excluded. Removing an entry revokes that project's reader without restarting
Codex or the Node Agent.

An existing Trusted Full shell authorization can also be attached to a single
Runtime project and Telegram topic. Add an explicit entry to the owner-only
`~/.config/code-anywhere/node-execution.json` with `version` set to 1 and a
`grants` array. Each entry contains the canonical absolute `workspace`,
`topic_id`, `node_id`, and the existing Node Agent grant's `project_id`. The
device must still be in Trusted Full mode and the named grant must remain enabled
with shell access. Diagnostic grants are configured separately.

From the currently bound Codex process, run `ca node-shell --cwd /tmp 'pwd'`
and pass the returned ID to `ca node-job JOB_ID`. For additional output, use
`--cursor` with the response's `next_cursor`. Both commands use the live topic
binding and work after a normal session rotation, including polling jobs started
before the rotation. Existing Codex processes can use the installed CLI as soon
as it is updated. Remove the execution entry to revoke the CLI's access.

`/nodes` reports **连接不可达 · 设备状态未知** when its current transport fails;
that is not evidence the computer is powered off. Installing MCP tools, pairing a
device and having a live connection are distinct states, checked independently.

The original SSH bootstrap/transport below remains supported for legacy devices
and management operations that require it. Enabling the outbound connector moves
file, command, status and job-poll traffic off SSH without restarting the executor.

## Execution permissions in Telegram

Guardian `/nodes` → select a device → **执行权限** offers **项目隔离** and
**可信设备 Full**. Selection opens a separate confirmation showing the device,
scope and effects. The default remains project isolation; no existing node is
silently changed. The setting covers this device's existing and future projects.

Project isolation restricts file operations and macOS commands to their project
directories. Trusted Full runs commands without the project filesystem sandbox
and permits file tools to use the device login account's filesystem permissions.
Commands retain the Agent's account environment, including an inherited SSH
agent socket, and use that account's SSH configuration and identities. It does
not grant administrator privileges. Disabled projects and individual capabilities
remain disabled; memory tools keep their original project identity and directory.

These execution permissions are separate from OpenCode **自动接受权限**, which
controls whether tool requests need confirmation. Node details show both concepts.
The model cannot select its own execution mode through tool arguments.

The node detail buttons display the configured name, connection, default workspace
and execution mode directly, with the connection check's current status. Selecting
a setting opens its edit flow; viewing a current value does not require starting
a wizard. Paths under the device home use `~/` on buttons, while the detail text
retains the full directory. Unset workspaces are explicitly marked as not set.

Changes are identity-verified and versioned. Repeating an interrupted operation
uses the same saved operation ID; an obsolete confirmation cannot overwrite a
newer mode. Current Agents apply changes without restarting. An old Agent is
updated only after this confirmation and refuses an upgrade while a job is active.
The upgrade preserves project directories and grants, without requiring a default
workspace for an existing project-connected device.

Switching back to isolation stops running Full jobs and their subprocess groups;
completed filesystem or remote changes are not undone. Managed native contexts
reload this node's MCP configuration, retaining the native session, provider,
model, unrelated MCP servers and permission rules. Each native model turn gets
the recently confirmed execution mode, so old migration instructions are not
mistaken for the current permission state.

The scoped behavior described below applies to **项目隔离**. Trusted Full is an
explicit trust choice for the device account, not an additional host isolation
boundary. It is not enabled by changing client auto-approval preferences.

The node performs project file operations on a user's computer without running
an LLM there. Scoped commands additionally require the macOS sandbox; Linux
project isolation provides file operations, while explicitly enabled Trusted Full
can run commands with an existing shell capability. The OpenCode session and model provider stay on myserver. Its MCP
connection uses the existing SSH reverse tunnel; it needs no new public port.

## Guardian registration and project creation

Use the **Guardian Topic** for both flows:

- `/nodes` always opens the device list and refreshes online/offline status in
  the background. Select a device for its detail panel: check connectivity,
  rename it, change its default workspace or connection, create a project on
  that device, or remove it. The top-level list contains devices and registration.
- **注册新节点** first asks for a display name, then offers guided setup or an
  existing server SSH alias. Guided setup explains enabling SSH and Python 3.10+,
  gives a device-specific public-key installation command, asks for user/host/port,
  and shows the actual SSH fingerprint. The user compares it on the device and
  explicitly confirms before the connection is trusted. No existing SSH alias
  or server terminal editing is required for this path.
- Choose a remote workspace (default `~/workspace`). A read-only check shows
  the actual identity, hostname, operating system and resolved workspace. Only
  **安装并完成接入** installs the Agent. New device IDs are independent of names;
  changing a display name preserves the device identity and all project grants.
- `/new`: choose the server or a registered Node, enter the project name, review
  its actual destination and scope, then press **创建项目**. `/new project-name`
  skips typing the name but still asks for the destination and confirmation.

The server must be able to reach the device's SSH address. Guided enrollment
sets up key-based access and a separately verified host key; existing aliases
can reuse their authorized reverse tunnel. Automatic NAT traversal or creating
a new public relay is not part of enrollment. macOS setup requires a logged-in
desktop user; Linux requires Python 3.10+ and working user systemd. User services
start at login; enable user linger when Linux must run without a login.
Unknown or changed SSH host keys are refused. Do not send passwords or private keys through Telegram. An offline
Node cannot be enrolled or create directories; a failed step can be retried when
its connection returns. Other Guardian conversations remain usable while checks
and installation run in the background.

The wizard keeps one resumable panel with explicit steps, back/change buttons
and retained input. Failed checks retry the saved step. `/nodes` still opens the
list and offers continuation of unfinished settings. Pending project creation
and Node settings do not capture each other's text. `/new` also has explicit
location/name/confirmation steps and can change location while retaining the name.

Device registration is independent of Project Grants. Owner-only
`~/.config/code-anywhere/node-registry.json` stores fixed IDs, names, verified
identity, SSH connection, workspace and service release metadata. Each project
has a separate signing secret and exact directory grant under `nodes/`. A model
cannot use the registration workspace as a filesystem grant or select a different
project. Configuring an existing device preserves all its previous project grants
and refuses replacement by another machine. Workspace/connection maintenance
does not restart the Agent or move existing projects. A verified connection
change updates each project's SSH transport while retaining secrets, scopes,
capabilities and its bridge command. Registration does not restart an
Agent with running jobs.

Registered devices also offer **更新 Agent**. This is a separate, explicit installation confirmation: it preserves files and grants, checks for running jobs, and restarts the Agent only after that confirmation. Ordinary connection/workspace maintenance still does not restart it. Grant-only devices first enable the management service through their default-workspace setup.

Existing grant-only devices show their confirmed display name, or a friendly
label based on the associated project. Their status uses an actual signed
`node.info` check. Missing default-workspace metadata does not mean offline or a
new computer. Their current projects keep working; confirm the future project
workspace through the detail panel before creating new remote projects. Their
parent directories are never silently authorized.

**修改连接** checks the new connection before showing **保存连接**, then checks
again on save. For a grant-only device it proves access using an existing
enabled project's signed `node.info`; for a registered device it checks its
recorded identity and Agent, including devices with no projects yet. It only
changes the connection, preserves the default workspace (including an unset
workspace), and does not install or restart the Agent. An offline or different
device cannot replace the saved connection. First-time workspace setup for an
existing grant-only device has its own **启用并验证** confirmation because it can
install the management service while preserving existing projects.

**移除节点** confirms its exact effect: hide it from management/new-project choices,
retain remote files, Agent and existing project grants. It does not revoke those
grants. Removed entries can be restored and do not reappear merely because a
legacy grant is rediscovered. Account/access revocation is a separate operation.

Remote creation atomically initializes the project directory, AGENTS and recon
on the Node, then verifies its signed project access. The server stores only
connection instructions and the scoped MCP configuration, with native server
file/command tools denied. The authoritative external brain remains on the Node.
The wizard then verifies the model, creates the durable Thread and Topic, and
returns the project's Telegram Topic. The native Projects client discovers
managed projects, and the Session gets its theme from the first real user message.
It saves remote completion before creating the
server context, so retries do not create another directory, grant or session.
Definite name collisions allow choosing another name without overwriting data.

When a Node is offline, ordinary conversation continues using the existing
Thread. File reads and preflight checks return a named offline error; file writes
and command starts perform a read-only availability/identity check before
sending a side effect. A disconnect after dispatch reports **结果待确认** and
never automatically replays the write or command. Models are instructed to
report unavailability and never substitute server files or fabricate contents.

macOS uses the existing `im.sxf.code-anywhere.node-agent` launchd service; Linux
uses `code-anywhere-node-agent.service` under user systemd. The Guardian process
does not depend on either service or OpenCode being available to start.

## Manual per-project Mac installation

The earlier installer remains available against an already-authorized SSH alias,
explicitly naming the existing project scope:

```bash
python3 scripts/setup-node-agent.py --ssh-host work-mac --node work-mac \
  --project watch-project --root /Users/example/workspace/project
```

The installer copies only this module and its stdio transport into a checksummed
release directory, installs its own launchd job, and creates owner-only grant
files on both hosts. It preserves other projects' grants and does not install an
OpenCode server or modify a checkout on the node. Its output identifies the
proxy config and local release directory for the project-specific MCP command.

One project may use several computers. Install each with a distinct `--node`
and its existing SSH alias. Grants are stored per project and node; installing a
second node preserves the first node's signing secret and connection. Existing
single-node configuration paths remain valid.

```bash
python3 -m src.node_agent.manage list --project watch-project
python3 -m src.node_agent.manage attach --directory /server/context/project \
  --config /private/nodes/watch-project--build-mac.json
```

Each attachment has a distinct MCP name, such as `node_work_mac` and
`node_build_mac`, and its own Project Grant. The model chooses the named tool
for the intended computer. Reattaching the same grant is idempotent and keeps
an existing MCP name. An SSH alias alone does not authorize installing on a
different computer: the operator explicitly supplies the target and root.

The Mac runs `python3 -m src.node_agent daemon --config … --state … --socket …`
under launchd. A project-local MCP runs
`python3 -m src.node_agent mcp --config …` on myserver. That proxy opens one SSH
connection to `python3 -m src.node_agent bridge --socket …` on the Mac and reuses
it. The bridge has no execution privileges beyond forwarding signed requests.

Both configuration files are owner-only. Each contains the same project entry:

```json
{
  "projects": {
    "mac-misc": {
      "enabled": true,
      "secret": "generate-a-unique-secret-of-at-least-32-characters",
      "roots": ["/Users/example/workspace/project"],
      "capabilities": ["node.info", "fs.read", "fs.write", "shell.run", "usb.inspect"]
    }
  }
}
```

The daemon also needs `node_id`; the proxy needs `project_id`, `node_id` and an
`ssh_command` argv array. Do not put signing secrets in OpenCode's visible tool
arguments, source control, or command-line arguments. Use a separate secret per
project and node. Configure only the capabilities needed by that project.

The proxy validates the configured project and filesystem scope. The daemon
independently checks the grant, capability, HMAC, timestamp and unused request ID.
The model cannot choose a different project. File operations resolve symlinks
and walk from an authorized directory FD without following changed symlinks.
Reads/writes are limited to regular files up to 512 KiB; writes replace atomically.

Shell commands run inside the macOS system sandbox: home-directory reads and all
writes are denied except the granted project directories and an isolated job
temporary directory. System toolchains remain readable; network/device access
uses the user's existing OS permissions. This is a project filesystem boundary,
not a container or a network sandbox. No unrestricted fallback runs on a host
without `sandbox-exec`. Additional toolchain directories inside the user's home
must be granted deliberately. Do not grant the entire home directory merely to
make an unexpected command work.

`node_shell` starts a durable job and returns its ID. `node_job` returns ordered
stdout/stderr chunks with a continuation cursor and final exit status.
`node_cancel` kills the job's process group. Jobs continue across MCP/SSH client
disconnects. Requests are never automatically replayed after an uncertain write;
query the known job ID instead. A daemon restart marks incomplete jobs `unknown`.
Graceful daemon shutdown cancels its jobs. An abrupt node crash can leave process
outcomes unknown; do not repeat a side effect just because its result is unknown.
Output is capped at 2 MiB per job; up to four jobs run concurrently, for at most
one hour each. History is owner-only in `jobs.sqlite3` in the node's state directory.

Set a grant's `enabled` to false on both hosts to revoke it. Every request reloads
the file, and running commands check the node's current grant twice a second.
Removing a capability or shrinking a filesystem scope also stops affected jobs.
Node registration, filesystem scopes and capabilities belong to a project,
independently of its sessions. Migration does not copy the laptop's complete
OpenCode config, credentials database, working tree, or unrelated providers.

Verification: `python3 -m unittest tests.test_node_agent -v`. Before delivery,
also test the real Mac sandbox, persistent SSH reconnection, cancellation and a
read-only tool invocation from the migrated OpenCode session. Linux subprocess
tests validate lifecycle only; they do not claim to validate Apple's sandbox.
