# OpenCode Server deployment

Code Anywhere integrates the upstream OpenCode engine; it is an independent
project and is not affiliated with the OpenCode team.

For another node, use the portable [V2 installation and upgrade guide](V2-INSTALL-UPGRADE.md).
The addresses and certificate procedures below describe a specific deployment.

This deployment serves one work user, with durable Thread-to-Telegram bindings.
Existing Claude/Codex Topics and the independent Guardian remain available.
OpenCode owns sessions, tools, provider credentials, model selection, and WebUI.
Code Anywhere owns the durable Topic binding, input outbox, Telegram delivery
receipts, stable Thread identity and background session rotation. See
[Thread lifecycle and project wizard](THREAD-LIFECYCLE.md).

## Current entrances

| Entrance | Address | State |
| --- | --- | --- |
| External Web/CLI | `https://work-ca.sxf.im` | Live; valid TLS; authenticated; browser and CLI tested |
| Internal Web/CLI | `https://code.buddy.test.shopee.io` | Private DNS; user-managed test/sg90 ALB; trusted HTTPS and authenticated API verified |
| Telegram | `Work Code Anywhere · OpenCode` | Topic 28286, live |
| Telegram misc | `misc · SuuntoLive 1.0.25 广播发现失败 · OpenCode` | Automatically synchronized Thread Topic |
| Native Web/API | `http://10.71.1.34:8000` | Official engine serves WebUI/API directly |
| Thread coordinator | Runtime Worker | Internal background rotation and Telegram routing; no HTTP proxy |

The active pilot session is `ses_work_ca_20261214`. Web, CLI, and Telegram use
its initial Session ID; Telegram follows the Thread when it rotates. Web/TUI
users open the newest `(live)` Session after rotation. The initial browser
session route is `/server/aHR0cHM6Ly93b3JrLWNhLnN4Zi5pbQ/session/ses_work_ca_20261214`.

Web login: choose **Use password**, enter the server address and the protected
server password. No model-provider token belongs in this form. Native CLI:

```sh
opencode --server https://work-ca.sxf.im --session ses_work_ca_20261214
```

The native CLI accepts `OPENCODE_SERVER_PASSWORD` for authentication. The password
file is `~/.local/share/code-anywhere/opencode/work/password` (0600). Do not paste
provider keys, config API responses, or model API responses into logs: upstream
configuration/model objects can include resolved provider credentials.

Telegram commands in this Topic: `/model`, `/permissions`, `/status`, `/abort`.
Model/effort changes update the native session, so Web/CLI see the same setting.
Other CLI-specific commands remain available in the native clients.

This work profile defaults new Sessions to Full access through the native
global `permissions` setting (`action: "*"`, `resource: "*"`, `effect: "allow"`).
Project and Session restrictions still apply. Node projects allow their granted
Node tools while denying server file/command fallback; their wizard does not
add a blanket `ask` rule that overrides the operator's global preference.

## Topology and failure boundaries

```text
internal private A -> myserver 10.71.1.34:443 OpenResty (TLS) -> 8000 HTTP
external DNS A -> HK Caddy 149.104.29.42 -> WireGuard 10.88.0.4:19452 -> 8000
Telegram Gateway -> compatibility Runtime + opt-in OpenCode adapter -> 8000
                 -> independent Guardian (native CLI, separate process/state)
8000 native engine (official HTTP/SSE and WebUI)
Runtime internally coordinates Thread rotation and routes Telegram input
```

External DNS is DNS-only at Cloudflare; TLS terminates on the existing HK proxy.
It forwards WebUI, API, SSE, and WebSocket traffic to the same engine on myserver.
There is no second OpenCode/session database on HK. Provider credentials and
OpenCode session content remain in the per-user runtime directory.

The current private domain is `code.buddy.test.shopee.io`. On 2026-12-18 the owner
requested removal of the ALB hop. Private A record 11608934 now points directly
to `10.71.1.34`, TTL 30, through completed SWP-13080516. OpenResty terminates TLS
with `wildcard.nonlive.buddy-shopee-io.api.ISRG` and proxies to the same native
engine at `10.71.1.34:8000`. Its exact `/ca/node-agent/poll` and
`/ca/node-agent/install.py` routes reach Runtime; Node RPC remains loopback-only.
The old ALB listener 493159 is retained unchanged and is no longer the DNS path.
This migration does not prove that previously captured requests can never replay.

The former `codeanywhere.buddy.shopee.io` ingress is retired. Its local
OpenResty vhost and live-domain certificate are legacy assets, separate from the
current test-domain certificate. The old native 4096 and
temporary OpenResty 19453 listeners are closed.

The previous public ACME challenge delegation request SWP-13011341 is CANCELLED.
`code-anywhere-opencode-dns.timer` and `code-anywhere-opencode-internal.service`
have been stopped and disabled. Their Caddy/ACME templates remain historical
assets and must not be enabled for this corrected plan. The independent
`scripts/opencode-check-internal.py` verifies normal CA trust, hostname,
WebUI and the shared session on the explicitly supplied HTTPS ingress.

CertMS renews the existing platform certificate. Local delivery is handled by
`scripts/opencode-sync-certificate.py` and the six-hour
`code-anywhere-opencode-certificate-sync.timer`. The service uses the owner's
SMC identity to download only this exact certificate through the official export
API. It validates trust, hostname, remaining validity and certificate/key match,
then switches a versioned pair under `/etc/code-anywhere/tls/code-buddy-test/current`,
tests/reloads OpenResty, and verifies the certificate served by the local address.
Failures roll the pointer back; an unchanged certificate does not reload nginx.
Download/authentication failures retain the serving certificate and report a failed
sync; they do not imply renewal. Renew the owner's SMC login if authentication expires.
The owner-only report is `~/.local/state/code-anywhere/opencode-certificate-sync.json`.

`code-anywhere-opencode-certificate.timer` checks the certificate actually
served by `code.buddy.test.shopee.io` over trusted TLS every six hours.
The service passes `--hostname` and `--certificate-manager local` explicitly.
DNS failures are reported separately from certificate verification failures;
changing the target resets notification history to avoid false recovery alerts.
It alerts the Guardian Thread at
14/7/3-day thresholds, on a failed TLS probe, and on recovery. Repeated warnings
at the same level are limited to once a day; failed notifications retry on the
next check. The protected state file is
`~/.local/state/code-anywhere/opencode-certificate-watch.json`.
This timer monitors expiry; it does not renew or install certificates.

## Install/reconfigure the runtime

Pinned OpenCode: **2.5.1**, official Linux x86_64 archive SHA-256:
`44fb9fb3de611c98ea42a1f5b5fc016952044f69afafd392b86f867b64291def`.
This is the v2 package/API (`@opencode/cli`, `/api/*`), not the retired v1 API.

```sh
.venv/bin/python scripts/setup-opencode.py \
  --workspace /path/to/work-project \
  --hostname 10.71.1.34 --port 8000 \
  --base-url https://your-provider.example/v1 \
  --model gpt-6.1-sol --api-key-env YOUR_PROVIDER_KEY --start
```

Initial setup reads the named environment variable; existing credentials and
provider configuration are preserved on reruns. The unit candidate is validated
before replacement. `--start` enables/restarts only the independent OpenCode unit.
The unit retains the install shell's tool PATH so Node/npm/uv/SMC remain usable.
Deployment paths currently cannot contain whitespace, quotes, or percent signs.
The bind address must be a literal IP; omitted bind flags keep the generic
loopback defaults `127.0.0.1:4096`. The retired `50-threads.conf` proxy port override must be removed when
using native direct access; the native service itself owns port 8000.

Runtime state: `~/.local/share/code-anywhere/opencode/work/`, mode 0700, with
separate config/data/state/cache directories. The SQLite native database is
`data/opencode/opencode.db`. The service is `code-anywhere-opencode-work.service`.
Its cgroup owns its tools; restarting Gateway/Runtime/Guardian does not stop it.
This single-user profile is not an adversarial multi-user OS sandbox.

To enable the adapter, install a Runtime user-unit drop-in with:

```ini
[Service]
Environment=CODE_ANYWHERE_OPENCODE_URL=http://10.71.1.34:8000
Environment=CODE_ANYWHERE_OPENCODE_PASSWORD_FILE=/absolute/path/to/password
Environment=CODE_ANYWHERE_OPENCODE_STATE=/absolute/path/to/opencode-work.sqlite3
Environment=CODE_ANYWHERE_OPENCODE_THREADS_CONFIG=/absolute/path/to/threads.json
Environment=CODE_ANYWHERE_OPENCODE_PUBLIC_URL=https://your-external-domain
Environment=CODE_ANYWHERE_OPENCODE_INTERNAL_URL=https://your-private-domain
```

Restart only Runtime after adding the drop-in. Guardian does not load this adapter.
Only bound Topics are intercepted. Guardian `/new` creates a directory under
`~/workspace`, recon, a verified first session, a logical Thread and a new Topic
through buttons. Native root sessions created under configured project roots
are discovered by Runtime, which registers Threads and binds missing Topics.
Imported history is marked as already delivered before binding. Do not bind an
existing Guardian/CLI Topic or silently migrate its history. `Store.bind` refuses
an existing binding or duplicate session ID. The owner-only Thread config is
`~/.config/code-anywhere/threads.json`; the wizard uses `projects.json` beside it.
Neither is a Guardian startup dependency. See [deployment details](THREAD-LIFECYCLE.md#deployment-and-compatibility).

Ingress profile files are in `provision/opencode/`. `myserver.conf` is included
inside OpenResty's `http` block, with `opencode-proxy.inc`. `work-ca.caddy` is
imported by HK Caddy. `internal.caddy` and the internal Caddy/DNS systemd templates
belong to the disabled ACME approach described above. They used Caddy **2.11.9**
plus `dns.providers.cloudflare`.
The custom binary SHA-256 is
`a0f60a78aee2630708dafb10f724505a0b49f4c1a1125713643303263784a9fa`.
Secret environment and state stay outside Git. Validate proxy configuration
before reload; internal port 80 redirects to the active HTTPS ingress.

## Delivery/recovery behavior

- Subscribe to real `session.text.delta`; never fabricate streaming by splitting
  a completed answer. Reasoning/tool input is excluded from Telegram drafts.
- Reuse the shared Thinking/draft lifecycle, pause before final sends, and keep
  completed text/files persistent. Native Stop cancels queued and running input.
- Telegram inputs have deterministic upstream message IDs. Outbox and album file
  IDs are persisted before ACK; response loss/restarts retry the same IDs.
- The upstream SSE feed is volatile and does not replay `Last-Event-ID`.
  Reconnect subscribes first, then reconciles paginated completed HTTP history.
  Native text ordinals count text fragments independently of reasoning/tool parts.
- Durable receipts suppress ordinary restart/reconnect replays. Telegram has no
  client idempotency key for `sendMessage`: a crash after remote acceptance but
  before receipt commit can still duplicate that one outbound message.
- Permissions and questions remain native pending requests. Reconnect restores
  their buttons; stale choices cannot answer a later question.
- Engine failure leaves Guardian and compatibility Topics available. Saved
  OpenCode inputs resume when the engine returns; cancellation uncertainty is
  reported explicitly during an outage.

## Operations, backup, rollback

```sh
systemctl --user status code-anywhere-opencode-work code-anywhere-runtime
journalctl --user -u code-anywhere-opencode-work -n 40 --no-pager
tail -40 logs/runtime-worker.log
```

Native logs are inside the private runtime directory at `data/opencode/log/`.
Do not dump the secret environment or full configuration/model API responses.

At idle, snapshot native/control SQLite databases and configured workspaces:

```sh
.venv/bin/python scripts/backup-opencode.py --workspace /path/to/work-project
```

Backups include secrets and stay in a protected directory. SQLite online backup
and `integrity_check` protect the database snapshot; idle is required for the
workspace file copy. Restore with the engine/adapter stopped: `native-data/` to
`data/opencode/`, native DB to `data/opencode/opencode.db`, control DB to its configured path, config/env/password
to the runtime root, and workspaces to their original paths. Preserve 0600/0700.
Never overwrite a running SQLite DB or copy only its live `.db` without WAL.
For Thread deployments, additionally snapshot
`~/.local/state/code-anywhere/opencode-threads.sqlite3` and
`project-wizards.sqlite3` with SQLite online backup, and retain owner-only
`threads.json`/`projects.json`. The historical helper above predates these two
databases and does not include them. Restore their active pointers, input queues
and creation receipts together with the corresponding native sessions.

To disable the pilot, remove its Runtime drop-in and restart only Runtime, then
stop OpenCode and the private HTTPS unit if desired. Existing native sessions,
workspace, and control DB remain on disk. HK's dedicated Caddy import/site can be
removed and validated/reloaded independently. Guardian/Gateway stay operational.
Restore or deletion of user data requires its own authorization.

Current acceptance and rollback are recorded in Guardian local Project Context,
`recon/wiki/opencode-long-lived-threads-20261216.md`. The original engine rollout
is documented in `recon/wiki/opencode-delivery-20261214.md`.
