# Pinned native WebUI fixes

Code Anywhere carries two frontend source patches for OpenCode v2.5.1, commit
`d98c6c183c72d0f9aa66108721b2a27c04936df2`. The combined release build identifies
itself as `2.5.1-ca.2`. The patches change frontend discovery, presentation and
new session defaults. HTTP/SSE contracts,
session identity and the native engine's execution code are unchanged.

## Resulting behavior

- Favorites and recent models remain shortcuts and also remain under their
  provider. Rows have section-specific keys, while selection still compares the
  actual provider/model identity. Selecting a model does not make it disappear.
- Codex subscription defaults to showing all available base models across
  generations. Explicit hide preferences still apply, and speed variants keep
  the upstream speed selector. The observed catalog has nine base models and
  22 entries including speed variants; availability comes from the actual server.
- A client's Projects list includes projects with active Code Anywhere-managed
  root Sessions. The client reads the native paginated Session API and merges
  live metadata; it requires no additional server endpoint or Thread proxy.
  User-closed projects remain closed, and unrelated test Sessions, child jobs
  and archived-only projects do not become auto-opened projects.
- Project creation omits an explicit Session title so the native first-user-message
  naming behavior remains active. Project/Topic names remain the user-chosen name.

Patch files are under `patches/opencode/v2.5.1/` in this repository.

## Reproduce the build

Use a separate checkout of the pinned upstream commit with Bun 1.4.4. Do not
build in a user's existing modified OpenCode checkout. The complete source,
including `.github/TEAM_MEMBERS`, must be available to the upstream build script.

```sh
git clone --branch v2.5.1 --depth 1 https://github.com/anomalyco/opencode.git opencode-webui
cd opencode-webui
git rev-parse HEAD
git apply /absolute/path/to/code-anywhere/patches/opencode/v2.5.1/project-model-discovery.patch
git apply /absolute/path/to/code-anywhere/patches/opencode/v2.5.1/new-session-default.patch
bun install --frozen-lockfile
OPENCODE_VERSION=2.5.1-ca.2 OPENCODE_CHANNEL=latest bun run packages/cli/script/build.ts --single --skip-install
```

For this Linux x64 build the executable is
`packages/cli/dist/cli-linux-x64/bin/opencode`. The Code Anywhere GitHub
Release packages this build with the upstream license and build provenance.
Verify the downloaded archive against that release's `SHA256SUMS`.

Run focused frontend tests from `packages/app` with its prescribed browser
conditions/preloads: `picker-sections.test.ts`, `models.test.ts`,
`managed-projects.test.ts`, and isolated `test-browser/model-picker-visibility.test.ts`.
They cover provider retention, row identity/selection, explicit hiding, new-client
discovery, rotation, closed projects and discovery beyond the first page.

## Release and rollback

For a portable installation, unpack the archive outside the checkout and pass
the resulting `opencode` executable to `scripts/setup-opencode.py --binary`
with the settings in [V2 installation](V2-INSTALL-UPGRADE.md). An existing
installation can retain its official executable and point its native service
at the separate build during a maintenance window. Check native activity and
back up the native database before restarting the native runtime.

After release verify authenticated native API/model inventory, both HTTPS
entrances, frontend assets, actual model inference, naming and Thread routing.
An existing tab/PWA needs to load the new frontend assets; a successful backend
restart alone does not prove the user's mobile client loaded the patched code.

Rollback removes only this ExecStart override and restarts the native runtime
under the same idle checks. Preserve the current databases, user input and
project progress. No schema/data restoration is required for the frontend patch.


## New-session model default fix (2026-12-21)

The titlebar's New session action previously copied the current session/draft's composer model into every new draft. Composer choices override agent/global configuration, so an old Yard choice propagated through new sessions even though the server default remained Codex subscription GPT-6.1 Sol / High. API-created-session acceptance on December18 did not cover this browser action.

Apply `patches/opencode/v2.5.1/new-session-default.patch` after the existing project/model discovery patch. A new titlebar draft retains its directory and resolves the Location's configured model/variant; it does not copy the preceding composer's selection. Existing sessions and drafts keep their explicit choices, and users can select another provider within the new draft. The owning browser regression is `new sessions use the configured provider instead of inheriting Yard from a session or draft` in `e2e/regression/new-session.spec.ts`; it replaces the old story's assertion requiring implicit inheritance. Session tab/model/variant restoration remains covered by `restores each existing session's model and variant when switching tabs`.

An existing deployment with a separate static ingress can update only WebUI assets. Build the same pinned app with `VITE_OPENCODE_SERVER_MODE=origin` and the existing version, publish to an immutable static release directory, then gracefully reload the HTTPS ingress. Keep native API/auth, SSE/WebSocket and Node routes on their original upstream and proxy missing old hashed assets to the embedded build for existing tabs. HTML and service workers revalidate; hashed assets remain immutable. Preserve the CSP including the generated inline theme-script hash.

Roll back only the static routing include/release pointer and reload ingress; preserve application databases, existing model choices and backend configuration. The backend port continues serving the prior embedded UI, so use the maintained HTTPS WebUI entrances to receive this fix. A tab/PWA must load the updated frontend before the changed New session behavior applies.

## WorkMate navigation for authenticated sites

After applying both ca.2 patches, apply `workmate-navigation.patch` in the same checkout.
Build in packages/app with `OPENCODE_CHANNEL=prod VITE_OPENCODE_SERVER_MODE=origin VITE_WORKMATE_NAVIGATION=1 VITE_OPENCODE_VERSION=2.5.1-ca.2-lab.1 bun run build`.
This exposes the native Navigation section and search results, and defaults to Sessions grouped by project.
Explicit preferences still win. Empty Telegram placeholders marked with boolean metadata
`workmate_empty_topic` gain activity on first reply. Document navigations go to the authenticated origin
so login and the landing session work with an installed service worker. Keep the server on ca.2.

For the single-owner form-login deployment, apply `workmate-history.patch` after the navigation patch.
An archived session carrying `workmate_thread` or `code_anywhere_thread` displays a link to the current
generation in place of the composer. The route reads the current Thread on every request.

### Single-owner Web entry

Use the Caddyfile in `provision/opencode/web-login` on a private loopback upstream. Serve HTTPS through a
trusted ingress which overwrites X-Workmate-IP with the client IP and forwards Host, Origin and Cookie.
Strip Authorization from outbound responses. Keep native OpenCode on loopback port 4100 with its password.
Do not proxy the login socket directly. Its private /check endpoint gives credentials to Caddy.
The two local services run as the workspace owner. Use a private socket directory and umask 077.
Run login.py with the project virtualenv and Caddy with the provided Caddyfile. Both read these environment variables.

| Variable | Purpose |
|---|---|
| ORIGIN | Public HTTPS origin without trailing slash |
| WEB_ROOT | Absolute static app dist path, excluding source maps |
| WEB_CSP | Native CSP with the built index inline theme script hash |
| LOGIN_SOCKET | Absolute path to the private Unix socket |
| PASSWORD_FILE | Owner-only file with the native OpenCode password |
| LANDING_THREAD | Logical Thread ID for the default entry |
| THREAD_DB | Absolute logical Thread SQLite path |
| SESSION_DB | Absolute OpenCode ca.2 SQLite path, opened read-only |

Login is at /auth/workmate/login and logout uses a confirmation form at /auth/workmate/logout.
Sessions expire after seven days or a login process restart. CLI requests can authenticate explicitly
under /api/. Keep native traffic private. Run python -m unittest inside the login directory before rollout.
Verify anonymous API rejection, form and origin protection, event streaming, archive write rejection,
current Thread redirects, and logout through the public host. Restore the original password gate before
switching back to direct native proxying.

### Optional Guardian home

Apply `workmate-guardian.patch` last and add `VITE_WORKMATE_GUARDIAN=1` to the navigation build.
Run the login service with WEB_GUARDIAN=1, PYTHONPATH pointing at the deployed repository and
CODE_ANYWHERE_NO_BOT_TOKEN=1. The owner must have a private Guardian topic, a single authorized
user matching the chat ID, and a running Telegram Gateway. Keep projects.json owner-only.

Set `single_project_thread` to true in threads.json, and set `project_names` to a map from absolute
directory to display label in projects.json. The authenticated root opens Guardian. The navigation
action opens the same project list, creation form and archive search. Existing explicit display
settings still take precedence. The wizard uses the local workspace root, never a remote node.
Check topic status in Guardian with /new before retrying a request that timed out.
