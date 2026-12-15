# Model picker review prototype

The catalog is generated from the managed OpenCode server, normalized by model
family/version, and grouped into the user's SOTA, workhorse and everyday tiers.
Provider selection happens after choosing a model. A provider's different model
version is never advertised as an available route for the currently chosen
version. DeepSeek's placeholder credential is shown as pending and cannot be
selected as an authenticated route.

`src/opencode/model_preview.py` serves this UI behind an unguessable preview URL.
It listens only on loopback; the existing external origin proxies its preview
path. The preview capability permits catalog reads and preference edits only.
It does not allow prompt execution, node commands or credential retrieval.
Native model objects are reduced to model/provider identifiers before being sent
to the client because their original settings can include resolved credentials.

Common models and default model/provider combinations are validated and stored
in one owner-only server JSON file. Every browser fetches that profile; no
preferences are written to localStorage. Unedited views refresh every 15 seconds,
and the discovered catalog is cached for 60 seconds. Changing the work profile
is therefore visible from another browser or device, without copying browser
favorites. The access URL itself is private and should be shared only with the
intended reviewer.

This is a separate review surface. It has not replaced the native OpenCode model
picker and does not yet switch an actual chat session's model. The UI explicitly
marks that boundary. After feedback, use the reviewed profile and interaction
contract when integrating the formal WebUI/Telegram selectors.

Validation: `pytest tests/test_model_preview.py -q`; also check the live preview,
wrong-token rejection, two independent clients reading the same saved profile,
and existing internal/external OpenCode ingress after proxy reload.
