Filed as: 261215-decompose-state-step-cli-with-option-dataclasses
FKA:
AKA: state-step CLI decomposition, step_options dataclasses, burn-down reference pattern
Legacy index:

keywords: runtime, decomposition, maintainability, refactor, metrics, state-step

# Decompose state-step CLI adapter with grouped option dataclasses

## Intent

Establish the reference pattern for paying down the 3.4% per-release Pylint
design-metric burn-down gate: group flat 20+ argument bags into small frozen
dataclasses organized by concern and change frequency, split monoliths along
real domain phases rather than mechanical pass-through helpers, preserve public
seams and 100% coverage, and lock in improvements with `--update-ratchet`.

## Changes

- Added `src/toas/runtime/step_options.py` with reusable frozen dataclasses
  grouped by concern/change frequency (`StreamCallbacks`, `StreamOptions`,
  `PreviewOptions`, `StateSessionFiles`, `StateTurnHints`, `StateStepRequest`),
  all well under the 10-attribute ideal limit.
- Extracted the 508-line `_run_state_step_impl` from
  `src/toas/cli_session_commands.py` into phase-decomposed functions in
  `src/toas/cli_state_step.py` (499 lines) and pure projection/emission helpers
  in `src/toas/cli_state_projection.py` (187 lines), deduplicating three
  identical projection-emission blocks.
- Preserved `cli_session_commands._run_state_step` and monkeypatch seams so
  existing callers and tests continue unchanged without parallel test suites.
- Ratcheted `scripts/metrics_baseline.json` from `686` entries / `522.36` debt
  to `679` entries / `496.97` debt (`-4.86%`, clearing the `3.4%` burn-down
  gate for `0.0.7.0` with zero newcomer violations).

## Verification

- `uv run pytest -n 12 -q`: 4,907 passed, 9 skipped, 100.00% coverage (31,212 statements, 0 missing across 191 files).
- `uv run pytest tests/acceptance -m acceptance --no-cov -q`: 17 passed.
- `uv run ruff check src tests`: all checks passed.
- `uv run mypy`: no issues in 195 source files.
- `tasks/scripts/sync_workboard.py --check`: passed.
- `scripts/check_metrics.py --release-gate`: passed vs `0.0.6.0` (`496.97 <= 504.60`, `-4.86%`).

## Release Note

none
