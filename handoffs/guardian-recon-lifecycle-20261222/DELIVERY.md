# External brain lifecycle — delivery, 2026-12-22

The external brain now has a maintenance cycle: keep active state in PROGRESS,
merge verified knowledge into existing topic documents, index dated decision
volumes, and retain raw originals in private local backups. Knowledge pages
must also be deduplicated and reviewed for stale or superseded conclusions.

Implementation `9b3c5d4` is on main. Global rule templates, project instructions,
new-project skeletons, SessionStart recall, and a read-only audit command agree
on the policy documented in [the lifecycle guide](../../docs/EXTERNAL-BRAIN-LIFECYCLE.md).

- Review PROGRESS at milestones and handoffs, or when it reaches 120 lines or
  8 KiB. At 250 lines or 16 KiB, prioritize consolidation.
- Review a knowledge page or history volume at 400 lines or 24 KiB.
- Preserve unfinished work, authorization, stop requests, blockers and next
  actions. Date health observations; do not treat old measurements as current.
- SessionStart prioritizes maintenance warnings and limits UTF-8 output to
  2,048 bytes. A curated knowledge index takes precedence over arbitrary titles.
- Auditing does not rewrite files, traverse private backups or follow knowledge
  symlinks. Semantic consolidation remains the agent's responsibility.
- Reuse the existing knowledge base for cross-project knowledge; do not build a
  parallel collection in project wiki pages. Keep only project-specific knowledge
  and necessary references locally. Existing access and publishing scopes apply.

Validation: `python3 -m unittest tests.test_recon tests.test_provision
tests.test_project_memory` passed all 35 tests. Coverage includes byte and line
thresholds, bounded recall with memory, read-only auditing, external symlink
isolation, error exits and preservation of existing files.

The Guardian pilot reduced PROGRESS from 204 lines / 39,256 bytes to 64 lines /
6,602 bytes, and converted the old 333-line / 56,201-byte archive into a short
index with a curated monthly decision volume. All 16 original/rule backup
hashes and new index links were verified; all 50 inspected brain documents
were below their respective size thresholds. These are delivery-time figures,
not permanent limits on subsequent edits.

Local Codex and Claude managed rules match the template, with surrounding
custom rules preserved. No service restart was needed. Existing unfinished
work and paused scopes remain in Guardian's private project context; this
maintenance task does not resume them. Private context and raw backups were
not copied into this repository.

No implementation work remains for this lifecycle change. Later maintenance
should follow the guide and run `python3 -m src.recon check <project> --json`;
an audit pass alone does not establish semantic accuracy or live service health.
