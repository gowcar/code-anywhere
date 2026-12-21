# Pinned native WebUI fixes

Code Anywhere carries a small source patch for OpenCode v2.5.1, commit
`d98c6c183c72d0f9aa66108721b2a27c04936df2`. The resulting local build identifies
itself as `2.5.1-ca.1`; it is a Code Anywhere build of that upstream version.
The patch changes frontend discovery and presentation. HTTP/SSE contracts,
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

Patch: `patches/opencode/v2.5.1/project-model-discovery.patch`.
Only the Python project-wizard/client changes live directly in this repository.

## Reproduce the build

Use a separate checkout of the pinned upstream commit with Bun 1.4.4. Do not
build in a user's existing modified OpenCode checkout. The complete source,
including `.github/TEAM_MEMBERS`, must be available to the upstream build script.

```sh
git clone --branch v2.5.1 --depth 1 https://github.com/anomalyco/opencode.git opencode-webui
cd opencode-webui
git rev-parse HEAD
git apply /absolute/path/to/code-anywhere/patches/opencode/v2.5.1/project-model-discovery.patch
bun install --frozen-lockfile
bun run check
bun run lint:changed d98c6c183c72d0f9aa66108721b2a27c04936df2
OPENCODE_VERSION=2.5.1-ca.1 OPENCODE_CHANNEL=latest bun run packages/cli/script/build.ts --single --skip-install
```

For this Linux x64 build the executable is
`packages/cli/dist/cli-linux-x64/bin/opencode`. The verified artifact SHA-256 is
`ef10c54671010eddf12eb636ad90d40de0a58d0d557513eefab99e201521bd51`.
Do not substitute this hash for the official release download checksum.

Run focused frontend tests from `packages/app` with its prescribed browser
conditions/preloads: `picker-sections.test.ts`, `models.test.ts`,
`managed-projects.test.ts`, and isolated `test-browser/model-picker-visibility.test.ts`.
They cover provider retention, row identity/selection, explicit hiding, new-client
discovery, rotation, closed projects and discovery beyond the first page.

## Release and rollback

Keep the official 2.5.1 executable. Install the built artifact in its own version
directory and use a dedicated systemd ExecStart drop-in; do not overwrite the
official file or change ingress. Before the one native-runtime restart, check
there are no active native executions/jobs and take online database backups.
Guardian, Gateway, all CLI Agents and remote Node services remain independent.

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

This correction updates only WebUI assets. Build the same pinned app with `VITE_OPENCODE_SERVER_MODE=origin` and the existing version, publish to an immutable static release directory, then gracefully reload the existing HTTPS ingress to serve it. Keep native API/auth, SSE/WebSocket and Node routes on their original upstream; proxy missing old hashed assets to the embedded build for existing tabs. HTML and service workers revalidate; hashed assets remain immutable. Preserve the CSP including the generated inline theme-script hash. The native app/server process must remain running, per the app's own instructions.

Roll back only the static routing include/release pointer and reload ingress; preserve application databases, existing model choices and backend configuration. The backend port continues serving the prior embedded UI, so use the maintained HTTPS WebUI entrances to receive this fix. A tab/PWA must load the updated frontend before the changed New session behavior applies.
