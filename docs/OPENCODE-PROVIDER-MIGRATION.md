# Provider and computer-session migration

The migration copies selected model-provider settings and one transcript. It
keeps the laptop's OpenCode service, working tree, original sessions, MCP servers
and unrelated plugins intact. Model calls and the new transcript live on
myserver; the project's Node MCP operates the authorized source directory on the
computer. See [Node Agent](NODE-AGENT.md) for installation and grant management.

`scripts/setup-opencode-providers.py` reads only Compass's discovery plugin and
the DQP/SQP environment credentials from an already-authorized SSH host. It stores
those credentials in an owner-only `providers.env`, referenced by a systemd
drop-in, and loads the plugin from OpenCode's private config directory. Each
Compass profile keeps its own identity and dynamic model inventory; Anthropic
models retain their compatible adapter. Other provider environment entries and
the existing Yard provider are preserved.

Pass `--codex-auth` explicitly to import a Codex subscription login. The script
translates the selected file into native OpenCode OAuth metadata, including JWT
expiry and account ID, and writes it through `/api/credential`, not SQLite edits.
OpenCode's native OAuth implementation owns its subsequent refresh/persistence.
Do not have independent stores refresh the same token family. The initial import
does not prove a future refresh succeeded; verify an actual renewal when due.
An unrelated existing OpenAI credential blocks import instead of being replaced.
The script backs up the config, environment and a consistent SQLite snapshot
before applying its changes, then restarts only the managed OpenCode service.

```bash
python3 scripts/setup-opencode-providers.py --ssh-host work-mac \
  --root /absolute/private/opencode-root --server http://private-server:8000 \
  --codex-auth /absolute/private/codex-auth.json
```

A DeepSeek model reached through Compass is still a Compass provider. A separate
official DeepSeek account needs its own authorized credential. Do not label a
Compass model or an unconnected provider as the user's DeepSeek subscription.
OpenCode's native DeepSeek integration can accept its official API credential
once the user identifies that credential source.

After installing a Node Grant, migrate one idle source session into an empty
server-side context directory:

```bash
python3 scripts/migrate-opencode-session.py --ssh-host work-mac \
  --session ses_SOURCE --directory /absolute/node-projects/project \
  --node-config /absolute/private/project-node.json \
  --server http://private-server:8000 --password-file /absolute/private/password
```

Native export/import preserves the original message IDs and content. The export
is backed up owner-only before import. If a request times out, reconcile the
known source session ID at the destination before retrying. The script never
deletes an existing destination directory or session to make a retry pass.
Success writes an `import-result.json` next to the protected export.

The destination project contains only Node MCP configuration and instructions
for accessing the computer. Its MCP permissions are persistent for that project;
native server shell execution is denied so the model does not mistake server
paths for laptop paths. The original source session remains intact. Avoid
simultaneously continuing the original and migrated sessions against the same
files.

Verify model inference for each connected provider, compare all original message
IDs/bodies and content-block counts, confirm MCP is connected, and ask the actual
migrated session to perform a read-only Node inspection. Listing models alone
does not validate a credential or model route. Archive disposable verification
sessions after the checks.
