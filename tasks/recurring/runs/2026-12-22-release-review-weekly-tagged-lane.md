# Release Review Weekly Tagged Lane: 2026-12-22

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.11.0`
Git tag: `0.0.11.0`
Release notes: `docs/releases/0.0.11.0.md`

## Trigger and scope

Release tripwire: DUE (21 closed tasks >= 20; 51 commits including 20 `feat`/`fix`
since `0.0.10.0` on 2026-12-20). The design-debt gate is ready (`344.86` vs
target `<= 359.14`, 7.24% reduction >= 3.4%).

The minor component advances inside epoch 0 because the release adds compatible
operator capabilities in opt-in Python-shaped native tool-call views and Vim
highlighting/frontier parity alongside mixed-proposal recovery, offline pause
reconstruction, native-lane defaults, and shell/fence fixes.

## Review

- Reviewed release process, check posture, vision, roadmap, capabilities
  reference, workboard, closed-task notes, and `feat`/`fix` commit inventory.
- Generated the raw draft with
  `uv run python scripts/draft_release_notes.py --version 0.0.11.0` and
  distilled it into `docs/releases/0.0.11.0.md`, covering both `## Release Note`
  closures and the four closed tasks without `## Release Note` entries plus
  shipped `feat`/`fix` highlights (`2420f8c2`, `5803d57e`, `b76d2144`).
- Verified `docs/capabilities.md` already reflects `extraction.native_call_view`
  and `llm.reasoning_roundtrip` updates; `tasks/WORKBOARD.md` `### Current focus`
  rotates immediately post-tag to mark `0.0.11.0` cut and reset the debt target.
- No known unresolved regression in the candidate state. Local full check spine
  is the current release criterion.

## Verification

- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
  passed on macOS (Python 3.12.13): 5,615 passed, nine skipped, 100.00%
  statement coverage (36,346 statements, zero missed across 226 files);
  17/17 acceptance tests; timing ratchet, Ruff, mypy (230 source files),
  workboard invariants, and design-metric ratchet (563 grandfathered entries,
  debt 344.86).
- `uv run python scripts/check_metrics.py --release-gate` passed against
  `0.0.10.0` (debt `344.86`; 7.24% reduction, required >= 3.4%).
- `uv run python scripts/validate_release.py --version 0.0.11.0 --require-tag --require-review-record --require-package-version-match`
  passed (`Release 0.0.11.0: OK`).

## Publication

The release tag is `0.0.11.0`. Validate the release artifacts after tagging.
The release definition is a local tagged checkpoint with notes and review record.
