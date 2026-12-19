# Google Workspace direct execution

Buddy owns OAuth authorization and refresh; Code Anywhere's trusted execution code requests a short-lived access token from `POST /api/v1/connectors/google-workspace/token` with `purpose=direct_google_api`, then calls Google directly. The external Buddy Account API Token must explicitly have Google Workspace Full access. Existing read-only tokens cannot mint a broadly scoped Google bearer.

Run the local stdio MCP with `python3 -m src.google_direct` from the repository. The owner-only Buddy credential defaults to `~/.config/code-anywhere/secrets/buddy-token`. No access token is returned as a model tool, argument, receipt or log. Refresh tokens remain in Buddy. Google access credentials cache in process until 45 seconds before expiry; reads may refresh once after 401. Writes never automatically replay. Google revocation/expiry governs credentials already issued.

Tools:

- `google_request(service, method, path, query?, body?)`: fixed Google Drive, Docs, Sheets, Slides, Gmail and Calendar origins and API prefixes; JSON input/output, bounded response; redirects and caller credential query parameters rejected. Writes require authorization in the user's actual task.
- `google_upload_file(node_id, path, name?, parent_id?, mime_type?, expected_md5?)`: existing Trusted Full Node reads the unchanged source and streams multipart bytes directly to Google Drive. Files and business requests do not traverse Buddy. The existing Node Agent runs a one-shot Python helper; no new daemon or installation is needed. It does not change sharing.

The upload helper receives a short-lived bearer through a random owner-only file, unlinks that file immediately on startup, and never places the credential in argv/stdout/stderr. Node capabilities and current execution revision are checked through `AccountNodes`; there is no fallback to server-local files.

Upload calls for the same node, source path, destination name and parent use one durable operation under `~/.local/state/code-anywhere/google-direct` (0700; entries0600). A process-wide file lock protects multiple project MCP processes. Google file IDs are preallocated before dispatch, so uncertain responses reconcile the same ID. Repeating identical arguments polls the existing durable Node job and verifies Google metadata, size and MD5 against the source checkpoint. Changing the contract for that destination fails closed. A terminal failure or interrupted dispatch is not automatically re-uploaded; investigate the original job/file ID. A running upload survives MCP/transport reconnection; the caller returns after bounded polling.

Each remote one-shot execution stores a credential-free checksum checkpoint before the request and a receipt afterward. A helper crash after Google's commit can therefore be reconciled without repeating the write. Owner-only `/tmp/ca-google-*` code/checkpoint/receipt artifacts are execution evidence; credential files and helper scripts are removed at completion. If the Node never receives or starts a dispatched job, a temporary credential file may remain until host temporary-file cleanup; its Google credential expires independently. Do not claim the corresponding upload succeeded until the Google checksum receipt is verified.

For existing/new OpenCode projects, add local MCP server `ca_google` with command `python3 -m src.google_direct`, repository cwd, and tool permission `ca_google_*`. Update the global Google instruction file so private Docs and authorized writes use these direct tools. Keep existing Buddy tools for other connector capabilities and compatibility; Buddy is not the file upload proxy.

Validation: `python -m pytest -q tests/test_google_direct.py tests/test_stdio_mcp.py`. Use a new harmless Node fixture for actual upload, independently compare Google size/MD5, then remove only that fixture. Keep the original business session as the sole executor for its already-authorized upload to avoid duplicates.
