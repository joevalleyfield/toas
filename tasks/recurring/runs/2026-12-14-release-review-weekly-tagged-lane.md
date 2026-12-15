# Release Review Tagged Lane: 2026-12-14

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.6.0`
Git tag: `0.0.6.0`
Release notes: `docs/releases/0.0.6.0.md`

## Trigger and Scope

Mechanical release tripwire (`scripts/release_tripwire.py`) fired on both legs:
36 days since `0.0.5.0` (2026-11-08) with 171 `feat`/`fix` commits and 124
closed tasks (473 total commits through candidate `33768868` before release
bookkeeping). The MINOR component advances inside epoch 0 for the accumulated
operator capabilities and fixes.

## Review

- [x] Reviewed `docs/release-process.md`, `docs/checks.md`, prior release notes
  (`docs/releases/0.0.5.0.md`), the release-lane task, and `tasks/WORKBOARD.md`.
- [x] The slice contains release-worthy features and behavior-changing fixes.
- [x] Release notes reviewed against the landed commit history since `0.0.5.0`.
- [x] Routine local check set passed; no regression surfaced in the gate.
- [x] Workboard `Current focus` pruned to a rolling window, closed root
  `260926-state-step-requirements` removed, and `sync_workboard.py --check`
  passes.
- [x] Clean wheel build and isolated install smoke (`toas --help`) verified
  after removing `pytest-xdist` from runtime dependencies.
- [x] State-shaped execution retains its technology-preview scope note.

## Verification

`env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
passed on candidate `33768868`:

- Default suite: 4,904 passed, 9 skipped, 17 deselected (63.70s).
- Statement coverage: 100.00%, 31,080 statements, zero missing across 188 files.
- Replay-only acceptance: 17 passed (1.45s).
- Ruff: all checks passed.
- Mypy: no issues in 192 source files.
- Workboard invariants (`tasks/scripts/sync_workboard.py --check`): passed.
- Code-quality metrics ratchet (`scripts/check_metrics.py`): passed (686
  grandfathered entries).

The gate covers candidate code; the release commit adds only release notes,
this review record, and a progress entry in the existing release-lane task.
No new cross-platform execution is claimed by this local run.

## Publication

Tag the release commit as `0.0.6.0`. No package publication or hosted release
asset is part of the current release definition.
