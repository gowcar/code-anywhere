# OpenCode Server deployment

Code Anywhere integrates the upstream OpenCode engine; it is an independent
project and is not affiliated with the OpenCode team.

This first deployment serves one work user, with an opt-in Telegram Topic.
Existing Claude/Codex Topics and the independent Guardian remain available.
OpenCode owns sessions, tools, provider credentials, model selection, and WebUI.
Code Anywhere owns the durable Topic binding, input outbox, Telegram delivery
receipts, and the Gateway channel adapter.

## Current entrances

| Entrance | Address | State |
| --- | --- | --- |
| External Web/CLI | `https://work-ca.sxf.im` | Live; valid TLS; authenticated; browser and CLI tested |
| Internal Web/CLI | `https://codeanywhere.buddy.shopee.io` | Live; private A directly to myserver; existing CertMS wildcard installed in OpenResty |
| Telegram | `Work Code Anywhere · OpenCode` | Topic 28286, live |
| Native HTTP Web/API | `http://10.71.1.34:8000` | OpenCode itself; authenticated API; local checks pass; Buddy SG7/SG10 container connection tests time out |

The active pilot session is `ses_work_ca_20261214`. Web, CLI, and Telegram use
this same session. Open Web Home and select **Work Code Anywhere**; the browser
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

## Topology and failure boundaries

```text
internal HTTPS -> myserver 10.71.1.34:443 OpenResty -> 10.71.1.34:8000
external DNS A -> HK Caddy 149.104.29.42 -> WireGuard 10.88.0.4:19452 -> 8000
Telegram Gateway -> compatibility Runtime + opt-in OpenCode adapter -> 8000
                 -> independent Guardian (native CLI, separate process/state)
```

External DNS is DNS-only at Cloudflare; TLS terminates on the existing HK proxy.
It forwards WebUI, API, SSE, and WebSocket traffic to the same engine on myserver.
There is no second OpenCode/session database on HK. Provider credentials and
OpenCode session content remain in the per-user runtime directory.

The private domain keeps its A record directly to myserver. On 2026-12-15 the
user confirmed that this ingress must use local TLS rather than ALB. The
existing `wildcard.live.buddy-shopee-io.api.ISRG` certificate was downloaded
through the authorized CertMS portal and installed into OpenResty. Its SAN
covers `*.buddy.shopee.io`; the current certificate expires on 2027-01-11.
The certificate/key match, trusted HTTPS, WebUI and shared-session API have
passed verification. Unauthenticated API access returns 401.

Root-owned deployment files are `/etc/code-anywhere/tls/internal/ssl.chain.crt`
and `server.key`; the directory is 0700 and the key 0600. No key belongs in Git,
logs or Telegram attachments. The downloaded package and protected source copy
remain under `~/.local/share/code-anywhere/tls/internal/` (0700/0600).

The user is handling ALB setup. The native OpenCode process now binds directly
to `10.71.1.34:8000`; the old 4096 and temporary OpenResty 19453 listeners are
closed. Buddy's SG7 and SG10 containers both timed out connecting to this IP and
port on 2026-12-15. That is not a successful ALB-origin connectivity check.
No network/ACL changes were made by this task. Internal-domain DNS lookup also
had no result during this check; the user's DNS/ALB work remains untouched.

The previous public ACME challenge delegation request SWP-13011341 is CANCELLED.
`code-anywhere-opencode-dns.timer` and `code-anywhere-opencode-internal.service`
have been stopped and disabled. Their Caddy/ACME templates remain historical
assets and must not be enabled for this corrected plan. The independent
`scripts/opencode-check-internal.py` verifies normal CA trust, hostname,
WebUI and the shared session on the current OpenResty ingress.

CertMS auto-renew is enabled for the managed certificate. That renews the
platform copy; it does not update these local files. Local automatic certificate
delivery is not installed yet. The official Scertms procedure requires an SGW
S3 access configuration and downloads all certificates, so it must not be
installed with guessed credentials or presented as configured. Coordinate a
supported scoped delivery method before relying on unattended renewal.
For a manual update, download this same certificate via CertMS, verify its SAN,
validity and key match, stage the new pair, run `nginx -t`, and reload OpenResty.

`code-anywhere-opencode-certificate.timer` checks the certificate actually
served over trusted TLS every six hours. It alerts the Guardian Thread at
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
loopback defaults `127.0.0.1:4096`.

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
Environment=CODE_ANYWHERE_OPENCODE_PUBLIC_URL=https://your-external-domain
Environment=CODE_ANYWHERE_OPENCODE_INTERNAL_URL=https://your-private-domain
```

Restart only Runtime after adding the drop-in. Guardian does not load this adapter.
Bindings are explicit rows in the control database (`src/opencode/store.py`);
only bound Topics are intercepted. Create a native session at the intended
directory and bind its ID to a newly created Topic. Do not bind an existing
Guardian/CLI Topic or silently migrate its history. `Store.bind` refuses an
existing binding or duplicate session ID.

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
systemctl status code-anywhere-opencode-internal
journalctl --user -u code-anywhere-opencode-work -n 40 --no-pager
tail -40 logs/runtime-worker.log
```

Native logs are inside the private runtime directory at `data/opencode/log/`.
Do not dump the secret environment or full configuration/model API responses.

At idle, snapshot both SQLite databases and all configured workspaces:

```sh
.venv/bin/python scripts/backup-opencode.py --workspace /path/to/work-project
```

Backups include secrets and stay in a protected directory. SQLite online backup
and `integrity_check` protect the database snapshot; idle is required for the
workspace file copy. Restore with the engine/adapter stopped: `native-data/` to
`data/opencode/`, native DB to `data/opencode/opencode.db`, control DB to its configured path, config/env/password
to the runtime root, and workspaces to their original paths. Preserve 0600/0700.
Never overwrite a running SQLite DB or copy only its live `.db` without WAL.

To disable the pilot, remove its Runtime drop-in and restart only Runtime, then
stop OpenCode and the private HTTPS unit if desired. Existing native sessions,
workspace, and control DB remain on disk. HK's dedicated Caddy import/site can be
removed and validated/reloaded independently. Guardian/Gateway stay operational.
Restore or deletion of user data requires its own authorization.

Acceptance evidence and outstanding platform approval are recorded in the local
Project Context, `recon/wiki/opencode-delivery-20261214.md`.
