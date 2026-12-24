# Shared design-system delivery — 2026-12-24

> Ownership correction, 2026-12-24: the system belongs to EI. Digital Buddy is a
> consumer. The original product-named registration and user wording below were
> incorrect and are superseded by the current resource guide. Shared knowledge
> lives in the existing private EI KB, not in a Buddy or Code Anywhere copy. The
> 266 indexed source resources are application references, not 266 generic EI components.
> See the [verified correction](CORRECTION.md) for the active ownership and authority.

Code Anywhere V2 now advertises registered design systems through the shared
OpenCode instruction configuration and provides the read-only `ca_design` MCP.
Web, TUI and Telegram use this same native configuration. Implementation
`ea17213` is on main; no native binary replacement or service restart was needed.

The owner deployment registers DigitalBuddy by reference to its existing design
handoffs: 27 Web resources, 56 iOS resources and 183 original VI Kit members,
266 in total. Original source packages stay authoritative and unchanged. No
private assets or artifact URLs were copied to the public repository. The full
Claude component documentation is not exported locally; the catalog explicitly
reports that gap rather than claiming a complete component-library import.

Validation:

- 32 targeted tests and 5 subtests passed, covering read boundaries, pagination,
  ZIP traversal, asset byte preservation, cache symlinks, existing native
  configuration preservation, idempotence and read-only tools.
- The actual source catalog, CLI fallback and original avatar export were
  verified. Exported avatar bytes matched their source SHA256. Unrelated native
  provider/MCP/permission settings were unchanged; the native process identity
  and start time were preserved.
- An isolated Session created and used before activation acquired the new
  tools on its next turn, read original tokens and reported DigitalBuddy,
  `#4d94eb` and the documentation gap. A fresh Session also discovered and read
  the resources successfully.
- A third fresh Session in another project, with every tool denied, answered
  `DigitalBuddy` from its already loaded global instruction. This verifies
  initial awareness independently of resource lookup and prior conversation.
- Only these isolated acceptance Sessions were archived. User conversations
  were not messaged, interrupted or recreated. Source design repositories
  remained clean. No browser interaction or Buddy service deployment occurred.

Usage: “Please use the DigitalBuddy design system for this page; read its
registered guide and tokens and reuse the original brand assets before
implementation.” See [resource access and installation](../../docs/DESIGN-SYSTEMS.md).
Other deployments need their own registered source package. Existing standalone
CLI clients can use `ca design` immediately or reconnect MCP for the new tools.
