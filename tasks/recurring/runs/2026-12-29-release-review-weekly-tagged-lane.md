# Release Review Weekly Tagged Lane: 2026-12-29

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.16.0`
Git tag: `0.0.16.0`
Release notes: `docs/releases/0.0.16.0.md`

## Trigger and Scope

Mechanical release tripwire (`scripts/release_tripwire.py`): DUE (20 closed tasks >= 20; 21 closed tasks with the release-gate race fix).
Since `0.0.15.0` (2026-12-28, 1d ago): 63 commits (23 `feat`/`fix`, 21 closed tasks).
Release debt gate (3.4%): READY (current `222.11` vs target `<= 233.26`; reduced `8.02%`, target `>= 3.4%`).

Two backward-compatible `feat` additions (waiting-run control-plane board
visibility and named-turn `/run` + `/stage` execution/view cycling) plus
interactive transcript parallelism hardening, warm Vim RPC routing (`flip_view`,
`outline`, `recovery`), transport-equivalence certification, and `21` `fix`
commits warrant a minor release (`0.0.16.0`) within epoch `0`. Vision, roadmap,
`README.md`, and `docs/capabilities.md` remain aligned with the shipped surface.
Open coordination/exploratory items in `tasks/open/` (led by
`260614-architecture-follow-through-coordination`) are tracked on the workboard
and are not regressions introduced in this window.

## Review

- [x] Reviewed `docs/release-process.md`, `docs/checks.md`, and `tasks/WORKBOARD.md`.
- [x] Confirmed slice eligibility (`feat`/`fix` changes) and `MINOR` classification (`0.0.16.0`).
- [x] Generated and edited release notes at `docs/releases/0.0.16.0.md` (started from `scripts/draft_release_notes.py`).
- [x] Validated release artifact consistency (`uv run python scripts/validate_release.py --version 0.0.16.0 --require-review-record`).
- [x] Confirmed routine local check set (`./scripts/check.sh`) and release debt gate (`scripts/check_metrics.py --release-gate`).
- [x] Confirmed cross-platform check gate across Linux, macOS, and Windows (including MSYS Vim smoke).
- [x] Confirmed no known unresolved regression is being stamped as stable.

## Verification

- **macOS (local `./scripts/check.sh`):** Python 3.12.13, 12 workers — `6054 passed, 9 skipped`,
  `41353` statements at `100.00%` coverage; test timing ratchet (`6056 tests`,
  `107 slow` in `13.87s`); acceptance `18 passed, 1 skipped`; Ruff check & format
  (`540` files), Mypy (`283` source files), workboard invariants, and metrics
  ratchet (`424` grandfathered entries, debt `222.11`) all passed.
  `node vscode/test_extension.js` passed.
- **Release debt burn-down (`uv run python scripts/check_metrics.py --release-gate`):**
  Passed vs `0.0.15.0` (debt `222.11` vs `233.26` max, `8.02%` reduction).
- **Linux (a Linux host on final code commit `cc383f14`):**
  Python 3.12.13, 8 workers — `6047 passed, 16 skipped` (`23.15s`), `41353`
  statements at `100.00%` coverage; acceptance `18 passed, 1 skipped`
  (`2.64s`); Ruff check & format (`540` files), Mypy (`283` source files),
  workboard invariants, metrics ratchet (`222.11`), and wheel build/clean-install
  smoke all passed.
- **Windows (a Windows host on final code commit `cc383f14`):**
  Python 3.12.13, 2 workers (native Windows Vim 9.2) — `6036 passed, 27 skipped`
  (`369.46s`), `41353` statements at `100.00%` coverage; acceptance `19 passed`
  (`40.24s`); MSYS Vim acceptance smoke (`local_host_async`) passed; Ruff check
  & format (`540` files), Mypy (`283` source files), workboard invariants,
  metrics ratchet (`222.11`), and wheel build/clean-install smoke all passed.
- **Candidate release commit:** Verified locally with `./scripts/check.sh` and
  `scripts/validate_release.py` before cutting and pushing tag `0.0.16.0`
  (followed by `--require-tag --require-review-record --require-package-version-match`
  and `--all` checks).

## Publication

Tag the release commit as `0.0.16.0` (exact match, no `v` prefix). No package
publication or hosted release asset is part of the current release definition.
