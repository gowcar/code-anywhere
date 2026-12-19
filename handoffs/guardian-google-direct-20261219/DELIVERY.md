# Google connector direct execution — delivered 2026-12-19

The complete original workflow is verified, including the actual business upload.

Buddy manages Google OAuth/refresh and issues an expiring access token to trusted execution code. Code Anywhere calls Google APIs directly. The existing m4 Node Agent streams file bytes directly to Google, using a single one-shot worker. No additional Mac background service or SSH dependency was introduced, and Buddy does not proxy file contents.

## Released assets

- Buddy application: `19fe34c767b1711d7e2ff56662f4569308fbeb35`; release documentation `46adc27` on pushed `kong/feature/google-token-broker-20261219`.
- Buddy target: LIVE/GLOBAL/SG7,SG10, formal SDP callback `2ce6d1df5cb2bb00a82bb75dfcee4cfacf44d07b`, SUCCESS; complete version-matched deployment readback, each1/1 healthy.
- Code Anywhere implementation: `1a53dc2`, main and origin synchronized.
- Contract and operations: [GOOGLE-DIRECT.md](../../docs/GOOGLE-DIRECT.md); implementation `src/google_direct.py`, `src/google_node_upload.py`.
- Global OpenCode configuration and Google instructions hot loaded; regular_work's ca_google/ca_nodes/Buddy MCP connections verified. Existing sessions and services were retained.

## Actual acceptance

- 36 Buddy authentication/token/binding/error tests and 10 caller/worker/stdio tests passed.
- Trusted code minted a Google bearer through the new endpoint and called Drive directly; token material never appeared in model results or logs.
- m4 uploaded an isolated 58-byte fixture; Google size/MD5 matched source, source_unchanged=true. Identical retry returned the same Google ID and same Node job. Own Google fixture deleted afterward and GET404 verified.
- The original regular_work session alone uploaded the previously processed Excel. Guardian independently fetched the exact Google file and checked 536727 bytes and MD5 against the source receipt, source_unchanged=true, one untrashed exact-name match, and owner-only permissions. Business filenames/content/IDs and credentials are intentionally excluded from Git; the original user session holds the file link and private verification receipt.

## Behavior and limits

Google Full Account API Token grants may mint an access credential; read grants remain rejected. Tokens stay within execution code and a temporary 0600 Node credential file, unlinked on worker startup. Google refresh credentials remain in Buddy. The caller caches access tokens until 45 seconds before expiry and can refresh reads once on 401; it does not automatically replay writes. Revoking Buddy access prevents future minting; already-issued Google credentials follow Google's expiry/revocation.

Uploads persist a fixed preallocated Google ID, source checksum checkpoint and Node job. Repeat identical arguments to reconcile, including after a lost reply or MCP restart. A process lock prevents two project MCP processes from dispatching the same upload concurrently. Uncertain/failed operations require original-ID/job reconciliation; do not change names or source paths to force another upload. This initial upload operation intentionally does not overwrite an existing destination.

## Recovery

- Buddy rollback: use the formal SDP release flow for previous application commit `9b93854dd2f98c156c69cc392df9394c31a190ca`; no migration involved.
- Caller rollback: restore the owner-private prechange global MCP configuration and Google instruction backup; remove the ca_google entry. Existing Node grants and daemon are unchanged.
- Never roll back or remove the already-delivered business file as part of infrastructure rollback.
