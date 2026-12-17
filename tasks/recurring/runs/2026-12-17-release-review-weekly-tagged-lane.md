# Release Review Weekly Tagged Lane: 2026-12-17

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.8.0`
Git tag: `0.0.8.0`
Release notes: `docs/releases/0.0.8.0.md`

## Trigger and Scope

Mechanical release tripwire (`scripts/release_tripwire.py`): DUE (22 closed tasks >= 20).
Since `0.0.7.0` (2026-12-15, 2d ago): 71 commits (22 `feat`/`fix`, 22 closed tasks).
Release debt gate (3.4%): READY (current 453.39 vs target <= 474.78; reduced 7.75% (target >= 3.4%)).

Advances the minor component inside epoch 0 (`0.0.7.0` -> `0.0.8.0`) for
backward-compatible feature additions across asset-backed config and provider
profiles, configurable `User-Agent` headers, KV-cache continuation affinity,
Gemini REST native correlation, same-route reasoning roundtrip, branch-pinned
settled claims, offline Layer-3 block-and-resume, isolated `delegate_skill`
workers, unified shell spawning with streamed `stderr` separation, Vim live
time-limit controls and subregion syntax ownership, model-lane help routing,
and release helper scripts. No breaking user-facing changes or epoch transition
are included.

## Review

- [x] Reviewed `docs/release-process.md`, `docs/checks.md`, and `tasks/WORKBOARD.md`.
- [x] Confirmed slice eligibility (`22` `feat`/`fix` commits, `22` closed tasks) and minor version classification inside epoch 0.
- [x] Generated and edited release notes at `docs/releases/0.0.8.0.md` (started from `scripts/draft_release_notes.py`).
- [x] Validated release artifact consistency (`uv run python scripts/validate_release.py --version 0.0.8.0` and `--all`).
- [x] Confirmed routine local check set (`./scripts/check.sh`) and release debt gate (`scripts/check_metrics.py --release-gate`).
- [x] Confirmed no known unresolved regression is being stamped as stable.

## Verification

- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` on macOS (Python 3.12.13):
  - `5,173 passed, 9 skipped, 17 deselected`
  - `100.00%` statement coverage (`33,033` statements, `0` missed across `206` files)
  - `17/17` acceptance tests passed
  - `ruff check src tests`: all checks passed
  - `mypy`: `0` issues across `210` source files
  - Workboard invariants: passed
  - Design-metric ratchet: passed (`643` grandfathered entries, debt `453.39`)
- `uv run python scripts/check_metrics.py --release-gate`: passed vs `0.0.7.0` (debt `453.39`, reduced `7.75%`, target `>= 3.4%`).
- `uv run python scripts/validate_release.py --all`: passed across all tagged releases including `0.0.8.0`.

## Publication

Tag the release commit as `0.0.8.0` (exact match, no `v` prefix). No package publication or hosted release asset is part of the current release definition.
