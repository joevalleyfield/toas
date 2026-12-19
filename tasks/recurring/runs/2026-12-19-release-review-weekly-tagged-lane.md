# Release Review Weekly Tagged Lane: 2026-12-19

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.9.0`
Git tag: `0.0.9.0`
Release notes: `docs/releases/0.0.9.0.md`

## Trigger and scope

Release tripwire: DUE (20 closed tasks >= 20). Since `0.0.8.0`
(2026-12-17), 62 commits, including 25 `feat`/`fix` and 20 closed tasks.
The design-debt gate is ready (397.84 vs target <= 437.97).

The minor component advances inside epoch 0 because the release adds compatible
operator capabilities across Markdown tools, shell attribution, delegated
workers, branch claims, subchannels, model endpoints, and offline recovery.

## Review

- Reviewed the release process, routine check posture, roadmap, workboard,
  feature/fix inventory, closed-task notes, and operator-facing documentation.
- Generated the draft with `scripts/draft_release_notes.py --version 0.0.9.0`
  and curated it into the linked release notes. The inventory supplied fixes
  that were absent from task release-note sections.
- No known unresolved regression in the candidate state. Hosted CI confirmation
  remains pending; local verification is the current release criterion.

## Verification

- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
  passed on macOS (Python 3.12.13): 5,383 passed, 9 skipped; 100% statement
  coverage (34,833 statements, zero missed); 17/17 acceptance tests; timing
  ratchet, Ruff, mypy (221 source files), workboard invariants and design-metric
  ratchet (603 grandfathered entries, debt 397.84).
- `uv run python scripts/check_metrics.py --release-gate` passed against
  `0.0.8.0` (12.25% reduction, required >= 3.4%).

## Publication

The release tag is `0.0.9.0`. Validate the release artifacts after tagging.
The release definition is a local tagged checkpoint with notes and review record.
