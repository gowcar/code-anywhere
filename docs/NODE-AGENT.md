# Project-scoped Node Agent

The node runs commands and file operations on a user's Mac without running an
LLM there. The OpenCode session and model provider stay on myserver. Its MCP
connection uses the existing SSH reverse tunnel; it needs no new public port.

Install against an already-authorized SSH alias, explicitly naming the project
scope:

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
