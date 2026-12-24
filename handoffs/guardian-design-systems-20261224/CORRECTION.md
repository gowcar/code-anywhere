# EI design-system ownership correction — 2026-12-24

The design system belongs to **EI**. Digital Buddy is a consumer application.
The earlier product-named registration and wording were incorrect and are
superseded. The shared knowledge authority is now `design-system.md` in the
owner's existing private EI KB. Code Anywhere keeps integration and references,
not a separate copy of EI design knowledge.

Implementation `7b30b0d` is on main and activated in the running OpenCode shared
configuration. The catalog advertises only `ei` / `EI 设计系统`; earlier IDs map
to that canonical owner for compatibility. The original 266 product resources
are under `applications/digital-buddy/` and explicitly marked as consumer
examples. Their original export labels remain unchanged for traceability and
do not define EI-wide product imagery, business behavior or brand defaults.

The KB authority entry is a reference. Looking it up does not load, cache or
copy the knowledge body, enable a project's KB binding, or open other topics.
Use the existing KB authorization workflow for reading shared definitions.
Unverified independent EI token/component exports remain an explicit gap.

Validation: 36 targeted tests and 5 subtests passed, including ownership,
consumer roles, legacy registration migration and no KB-body access. The
existing isolated conversation that had previously used the wrong name now
calls the corrected catalog and identifies EI as owner, Buddy as consumer, and
the private EI KB as authority. A fresh isolated conversation with all tools
denied states the same relationship from its preloaded global instruction.
Only acceptance conversations were archived; native process identity was
preserved and no user conversation was messaged or recreated.

User wording is now: “请按 EI 设计系统设计这个页面。” A specific product case may
be requested separately: “参考 Digital Buddy 的应用实例。”
