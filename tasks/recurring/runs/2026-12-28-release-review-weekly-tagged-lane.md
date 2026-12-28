# Release Review Weekly Tagged Lane: 2026-12-28

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.15.0`
Git tag: `0.0.15.0`
Release notes: `docs/releases/0.0.15.0.md`

## Trigger and Scope

Mechanical release tripwire (`scripts/release_tripwire.py`): DUE (21 closed tasks >= 20).
Since `0.0.14.0` (2026-12-26, 2d ago): 55 commits (20 `feat`/`fix`, 21 closed tasks).
Release debt gate (3.4%): READY (current `241.47` vs target `<= 250.93`; reduced `7.04%`, target `>= 3.4%`).

Four backward-compatible `feat` additions (cross-process board projection,
observer-scope reporting, bounded CLI step lifecycle on the board, and Vim
transcript syntax for results and executable fences) plus 16 `fix` commits
warrant a minor release (`0.0.15.0`) within epoch `0`. Vision, roadmap,
`README.md`, and `docs/capabilities.md` remain aligned with the shipped surface.
Deferred open follow-ons (`261228-host-serve-eof-and-ppid-one`,
`261228-journal-isolation-and-chdir-lock`, and remaining fallback cleanup in
`260614-legacy-and-fidelity-adapter-precedence`) are tracked in `tasks/open/`
and are not regressions introduced in this window.

## Review

- [x] Reviewed `docs/release-process.md`, `docs/checks.md`, and `tasks/WORKBOARD.md`.
- [x] Confirmed slice eligibility (`feat`/`fix` changes) and `MINOR` classification (`0.0.15.0`).
- [x] Generated and edited release notes at `docs/releases/0.0.15.0.md` (started from `scripts/draft_release_notes.py`).
- [x] Validated release artifact consistency (`uv run python scripts/validate_release.py --version 0.0.15.0 --require-review-record`).
- [x] Confirmed routine local check set (`./scripts/check.sh`) and release debt gate (`scripts/check_metrics.py --release-gate`).
- [x] Confirmed cross-platform check gate across Linux, macOS, and Windows (including MSYS Vim smoke).
- [x] Confirmed no known unresolved regression is being stamped as stable.

## Verification

- **macOS (local `./scripts/check.sh`):** Python 3.12.13, 12 workers — `6073 passed, 9 skipped`,
  `41281` statements at `100.00%` coverage; test timing ratchet (`6075 tests`,
  `177 slow`, `25.57s`); acceptance `18 passed, 1 skipped`; Ruff check & format
  (`537` files), Mypy (`280` source files), workboard invariants, and metrics
  ratchet (`444` grandfathered entries, debt `241.47`) all passed.
  `node vscode/test_extension.js` passed.
- **Release debt burn-down (`uv run python scripts/check_metrics.py --release-gate`):**
  Passed vs `0.0.14.0` (debt `241.47` vs `250.93` max, `7.04%` reduction).
- **Linux & Windows hosted CI (`.github/workflows/ci.yml` run `52314765782` on final code commit `850d5a64`):**
  - `ubuntu-latest`: `6067 passed, 15 skipped, 19 deselected`, `41281` statements
    at `100.00%` coverage; acceptance `18 passed, 1 skipped`; Ruff, Mypy,
    workboard invariants, metrics ratchet, and wheel build/clean-install smoke
    all passed. (A separate Linux host run also passed `6066 passed, 16 skipped`
    at `100.00%` coverage.)
  - `windows-latest`: `6014 passed, 68 skipped, 19 deselected`, `41281` statements
    at `100.00%` coverage; acceptance `19 passed`; MSYS Vim acceptance smoke
    passed (`local_host_async`); Ruff, Mypy, workboard invariants, metrics
    ratchet, and wheel build/clean-install smoke all passed.
- **Candidate release commit:** Verified locally with `./scripts/check.sh` and
  `scripts/validate_release.py` before cutting and pushing tag `0.0.15.0`
  (followed by `--require-tag --require-review-record --require-package-version-match`
  and `--all` checks).

## Publication

Tag the release commit as `0.0.15.0` (exact match, no `v` prefix). No package
publication or hosted release asset is part of the current release definition.
