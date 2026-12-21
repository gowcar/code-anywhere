# New sessions use their configured provider — 2026-12-21

The titlebar's New session action copied the preceding session/draft's composer model. That explicit composer value overrides the configured default, so a previous Yard selection kept propagating even while the native default was Codex subscription GPT-6.1 Sol / High.

Fix `98d1d17` removes implicit model copying from the existing-session, pending-session and draft branches. New drafts keep the directory and resolve the Location's defaults; existing session and draft choices remain intact. The reproducible patch is `patches/opencode/v2.5.1/new-session-default.patch`, applied after the existing deployment patch on upstream `d98c6c183c72d0f9aa66108721b2a27c04936df2`.

Validation: the actual Chromium regression failed on the prior build at the expected Codex-provider assertion. The fixed build and the final production build both passed the new provider/draft regression and the existing session/model/variant restoration story. Root check35/35 and changed-file lint passed.

Published WebUI release: `default-model-20261221-3e0cedd74eefa911`; asset treeSHA256 `3e0cedd74eefa911863023fd039eb9736fa8966a60fcde3ea4f09f38e5712cbf`, entry `/_assets/index-vkrdM6Eh.js`. The two active HTTPS entrances returned matching new HTML/assets; anonymous native API remained401, authenticated API succeeded, historical embedded assets remained available. Native PID389288 and backend version2.5.1-ca.1 stayed unchanged. The inherited codeanywhere.buddy.shopee.io virtual host has no current DNS record and is not claimed as a working entrance.

Release uses existing OpenResty static routing and graceful reload; no app/server restart. APIs/auth/SSE/WebSocket and exact Node routes keep their original upstream. Missing old hashed assets fall back to the native embedded build. Backend port8000 still serves its older embedded UI; use the maintained HTTPS entrances for this correction.

User verification: choose Reload when the WebUI says Update ready, then click New session again; expect Codex subscription / GPT-6.1 Sol / High. Existing drafts intentionally keep their previous choices. Server-side tasks and session history are preserved.

Rollback: restore the saved prechange OpenResty server configuration and reload ingress; no database or model configuration rollback. Private manifest/config/HTTP evidence is in Guardian's state/new-session-provider-20261221 directory.
