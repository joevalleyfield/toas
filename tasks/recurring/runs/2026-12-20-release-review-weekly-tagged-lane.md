# Release Review Weekly Tagged Lane: 2026-12-20

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.10.0`
Git tag: `0.0.10.0`
Release notes: `docs/releases/0.0.10.0.md`

## Trigger and scope

Release tripwire: DUE (20 closed tasks >= 20 at cycle start). After closing
both fresh intake issues, 56 commits, including 22 `feat`/`fix` and 22 closed
tasks, since `0.0.9.0` (2026-12-19). The design-debt gate is ready
(371.78 vs target <= 384.31).

The minor component advances inside epoch 0 because the release adds compatible
operator capabilities in shell attribution, history repair, and session launch,
alongside recovery improvements and practitioner guides.

## Review

- Reviewed release process, check posture, roadmap, workboard, feature/fix
  inventory, closed-task notes, and operator-facing documentation.
- Generated the draft with `scripts/draft_release_notes.py --version 0.0.10.0`
  and curated it into the linked release notes, including fixes discovered in
  the commit inventory.
- Addressed the two fresh CLI startup reports before cutting the release. Real
  isolated commands verified concise unknown-key diagnostics without secret
  exposure, explicit dated-session selection for ordinary and bounded steps,
  path-only creation stdout, and preserved authored transcript/journal prefix.
- No known unresolved regression in the candidate state. Hosted CI run
  `50352977192` had passed across Ubuntu, macOS and Windows before the latest
  guide and startup fixes. Hosted confirmation of this exact candidate remains
  pending; local verification is the current release criterion.

## Verification

- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
  passed on macOS (Python 3.12.13): 5,458 passed, nine skipped, 100% statement
  coverage (35,935 statements, zero missed); 17/17 acceptance tests; timing
  ratchet, Ruff, mypy (226 source files), workboard invariants and design-metric
  ratchet (589 grandfathered entries, debt 371.78).
- `uv run python scripts/check_metrics.py --release-gate` passed against
  `0.0.9.0` (6.55% reduction, required >= 3.4%).

## Publication

The release tag is `0.0.10.0`. Validate the release artifacts after tagging.
The release definition is a local tagged checkpoint with notes and review record.
