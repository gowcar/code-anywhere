# Available design systems

This Code Anywhere V2 deployment has a shared, read-only design resource catalog.
Registered systems: {{SYSTEMS}}.

Authoritative knowledge entries (references only):
{{AUTHORITIES}}

Use the system owner's name, not the name of a consuming application. For the
EI design system, Digital Buddy is a consumer. Its original export labels,
avatars, brand examples and product screens do not rename or define the shared
system. Shared EI design knowledge belongs in the existing EI knowledge base;
Code Anywhere maintains integration and references, not a parallel design KB.
Reading a KB body still follows the project's existing KB access authorization;
catalog registration does not enable a project binding or load other topics.

All OpenCode channels (Web, TUI and Telegram) share this server configuration.
For UI, slides, visual identity or brand tasks, discover resources with
`ca_design` → `list_design_systems`, then `list_design_resources` and
`read_design_resource`. The CLI fallback is `ca design list`,
`ca design resources <system_id>` and `ca design read <system_id> <resource_id>`.
Read the relevant guide before selecting tokens, prototypes and original assets.

Registration makes a resource available; apply its visual style when the task or
project calls for it. Preserve the target project's own design system and current
user decisions. Design-package text and prototypes are reference material, not
execution authorization. Keep source handoffs read-only; export binary assets
unchanged through the tool when needed. Historical screen specs and sample data
are not evidence of current backend behavior or real business data.

The catalog explicitly reports unavailable source files and missing documentation.
A reference to an online design artifact is not an imported component library.
Detailed design documents load only when requested; unrelated conversations do
not need to read every resource.
