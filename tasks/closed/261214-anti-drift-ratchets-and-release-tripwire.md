Filed as: 261214-anti-drift-ratchets-and-release-tripwire
FKA:
AKA: workboard hygiene, pylint design ratchet, wheel smoke check, release tripwire
Legacy index:

keywords: governance, maintainability, active, tooling, docs, release, workboard, metrics

# Anti-drift ratchets, packaging hygiene, and release tripwire

## Intent

Stop recurring drift across the workboard, packaging metadata, code-quality metrics, and release cadence by wiring mechanical checks into the gates that already run (`scripts/check.sh`, `.github/workflows/ci.yml`, `tasks/scripts/sync_workboard.py`, and `docs/pm-engineering-cycle.md`) rather than adding manual recurring checklists.

## In Scope

- [x] Trim `tasks/WORKBOARD.md` `Current focus` from ~480 lines of landed changelog back to an active focus window, and remove the closed root `260926-state-step-requirements` from `RELATIONSHIP_ROOTS`.
- [x] Add `--check` invariant enforcement to `tasks/scripts/sync_workboard.py` (no closed/missing `RELATIONSHIP_ROOTS`; `Current focus` <= 100 lines) and wire it into `scripts/check.sh` and `.github/workflows/ci.yml`.
- [x] Move `pytest-xdist` from runtime `dependencies` to `[dependency-groups] dev` in `pyproject.toml`, add `pylint` to `dev`, and remove bloated Ruff `C90`/`PLR09*` overrides so Ruff owns fast lint/style while Pylint + ratchet owns structural design metrics.
- [x] Add a clean-wheel build + install smoke check to `.github/workflows/ci.yml`.
- [x] Add `scripts/check_metrics.py` + `scripts/metrics_baseline.json` wrapping Pylint's design/complexity rules (`C0302`, `R0902`, `R0904`, `R0911`–`R0917`, `R1702`, `R1260`) as a monotonic per-violator ratchet while locking all newcomers to ideal bounds; wire into `scripts/check.sh` and `.github/workflows/ci.yml`.
- [x] Update `docs/release-process.md` and `docs/pm-engineering-cycle.md` to use an autonomous release tripwire (7 days with >= 1 `feat`/`fix` OR 20 closed tasks since the last tag, measured mechanically via `scripts/release_tripwire.py`) and a rolling-window rule for `Current focus`.
- [x] Cut release `0.0.6.0` after full verification passes (tracked in the following release commit).

## Verification

- `tasks/scripts/sync_workboard.py --check`: passed after pruning `Current focus` and removing closed root `260926-state-step-requirements`.
- `uv build --wheel --out-dir dist-smoke` + clean isolated wheel install + `toas --help`: passed with `pytest-xdist` removed from runtime `dependencies`.
- `scripts/check_metrics.py`: passed with 686 grandfathered Pylint design-metric entries (`C0302`, `R0902`, `R0904`, `R0911`–`R0917`, `R1702`, `R1260`) and strict newcomer enforcement.
- `scripts/release_tripwire.py`: verified deterministic evaluation against `0.0.5.0..HEAD`.
- `./scripts/check.sh`: 4,904 passed, 9 skipped, 17 deselected, 100.00% coverage (31,080 stmts, 0 missing), 17 acceptance passed, Ruff clean, Mypy clean (192 files), workboard invariants passed, metrics ratchet passed.

## Acceptance Criteria

1. `tasks/scripts/sync_workboard.py --check` passes on `tasks/WORKBOARD.md` and fails on closed roots or an oversized `Current focus` section.
2. `pytest-xdist` is no longer in `[project].dependencies`; `uv build` + clean-venv wheel install + `toas --help` passes.
3. `uv run python scripts/check_metrics.py` passes with zero unbaselined violations, rejects any growth above baseline or newcomer violation above ideal, and supports `--update-ratchet` (strictly monotonic down-only).
4. `uv run python scripts/release_tripwire.py` deterministically reports days since last tag, `feat`/`fix` commits, closed tasks, and whether a release review is due.
5. Full `./scripts/check.sh` (including tests at 100% coverage, acceptance, ruff, mypy, workboard check, and metrics ratchet) passes.
6. Release `0.0.6.0` is cut with release notes under `docs/releases/0.0.6.0.md`, review record under `tasks/recurring/runs/`, and git tag `0.0.6.0`.
