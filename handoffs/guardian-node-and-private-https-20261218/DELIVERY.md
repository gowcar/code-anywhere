# Node Agent and direct private HTTPS — 2026-12-18

The owner requested finishing the Node repair first, then replacing the existing
private ALB DNS path with a direct A record and locally maintained HTTPS.

## Delivered and verified

- m4 has one `im.sxf.code-anywhere.node-agent` service, launched through the named
  `Code Anywhere Node Agent.app`. Execution and HTTPS polling share the process.
  The former separate node-link service and plist were removed after connectivity
  verification. Identity `work-mac`, original grants and Full/revision1 remain.
- Repeating the actual installer on m4 returned `unchanged`; PID21842 and runs1
  remained unchanged. Configuration excluding the added endpoint list matched its
  pre-upgrade hash. Failed upgrades restore previous configuration/services, and
  running jobs prevent upgrades.
- Internal endpoint failure fell back to the public endpoint in actual m4 logs;
  after DNS cutover, the same process automatically selected the internal endpoint.
  Signing, file reads and read-only shell execution succeeded.
- `code.buddy.test.shopee.io` now has private A record11608934 →10.71.1.34, TTL30.
  SWP-13080516 completed the portal-equivalent CNAME-delete/A-create batch. The
  initial in-place type update did not apply and SWP-13080418 was cancelled.
- OpenResty on myserver443 terminates trusted HTTPS with the existing CertMS
  wildcard.nonlive.buddy-shopee-io.api.ISRG certificate. Normal DNS resolves directly
  to myserver; web, existing session API and SSE checks passed. Public API remained
  available. The native engine, Gateway and existing CLI panes were preserved.
- The scoped certificate sync timer runs every six hours. It downloads only the
  authorized certificate, validates trust/hostname/validity/key match, swaps a
  versioned pair, tests/reloads nginx and checks the actual served certificate.
  Failed activation restores the previous pointer; unchanged certificates do not
  reload nginx. First actual sync and a systemd repeat succeeded.
- The existing expiry monitor now uses certificate-manager=local and reports
  healthy. Current certificate expiry: 2027-01-11 09:05:41 SGT.

## Validation

638 Python tests passed. Coverage includes actual HTTP/Unix RPC, endpoint fallback
and return, signature/replay/outage behavior, upgrade convergence and rollback,
real OpenSSL validation, malicious archive members and certificate activation
rollback. Actual m4 and deployed private/public endpoints were checked separately.

Implementation: 5b7bcd5, 9b308ff and 458e0df. Current operating instructions are
`docs/NODE-AGENT.md` and `docs/OPENCODE-SERVER.md`.

## Limits and recovery

- macOS System Settings display awaits the owner's refreshed view. The service
  count and named launch path were verified; no system-wide background-item
  database reset was performed. Device reboot/physical network switching was not
  part of this verification.
- Old ALB listener493159 is retained unchanged. Its old address can still serve
  the application when explicitly selected; normal DNS traffic no longer uses it.
  Removing the last rule was evaluated only as a preview; the CLI blocked the
  empty normalized rule list and created no draft. No ALB delete was submitted.
  This migration is not a claim that all scans or historical authenticated replay
  have been eliminated.
- Certificate synchronization depends on the owner's valid SMC identity; auth or
  download failures retain the existing serving certificate and report failure.
- Unknown command outcomes must be reconciled by job ID, never automatically
  replayed. Server-side pending replies are not a durable cross-restart queue.
- DNS rollback uses a standard batch deleting the current A and recreating the
  prior CNAME to `tigs2lpd.nlb.sgw.shopee.io`; in-place record-type updates are
  unsupported in execution. Local nginx configuration and certificate versions
  have protected backups. Private evidence and keys remain outside Git.
