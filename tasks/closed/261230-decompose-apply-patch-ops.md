Filed as: 261230-decompose-apply-patch-ops
FKA:
AKA: decompose apply_patch_ops; apply_patch burn-down
Legacy index:

keywords: tooling, decomp, historical, maintainability, patch

Related: `260627-release-process-and-weekly-release-lane`

# Decompose apply_patch_ops.py and unify atomic/non-atomic execution

## Intent

Decompose `src/toas/tools_cluster/apply_patch_ops.py` (795 lines, 14.64 normalized design-metric debt — #1 debt file in the repo) by eliminating duplicated `atomic=True` vs `atomic=False` hunk-execution logic, separating patch parsing/rendering or chunk-matching into cohesive `<= 500`-line module(s) with zero new Pylint design-metric violations, and shedding `>= 6.24` normalized debt points so `uv run python scripts/check_metrics.py --release-gate` passes (`<= 214.56` vs `0.0.16.0`), while preserving all `apply_patch` execution, newline policy, fuzzy matching, and error-reporting behavior.

## Context & Motivation

`uv run python scripts/release_tripwire.py` reports:
`debt gate (3.4%): NEEDS REFACTOR — current 220.80 vs target <= 214.56 (reduced 0.59%, need >= 3.4% (shed 6.24 more))`, with `src/toas/tools_cluster/apply_patch_ops.py` as the #1 debt file (`14.64` normalized debt):

1. **Duplicated atomic vs non-atomic hunk execution (`8.61` debt in `run_apply_patch`):** `run_apply_patch` implements `add`, `delete`, `update`, and `move_to` twice — once against an in-memory `file_state` buffer (`atomic=True`) and once directly against disk (`atomic=False`) — producing McCabe `45/12`, `40/12` branches, `150/50` statements, and `38/15` locals, plus duplicated validation and test branches.
2. **Patch parsing & chunk-finalization duplication (`3.37` debt in `parse_apply_patch_hunks`):** Update chunk normalization and validation are duplicated across `@@` boundaries and hunk end, and `add`/`delete`/`update` parsing sits inline in one `71`-statement, `25`-branch loop.
3. **Chunk matching & module length (`2.66` debt across `find_unique_stripped_match`, `find_unique_indent_shifted_chunk`, and `<module> C0302`):** `find_unique_stripped_match` carries `26/15` locals, `18/12` branches, and `17/12` complexity, and the module totals `795/500` lines.

## In Scope

- [x] Unify `atomic=True` and `atomic=False` hunk application (`add`, `delete`, `update`, `move_to`) in `run_apply_patch` behind one shared patch-application path (e.g., a staged vs direct file-store/session adapter) while preserving existing `ApplyPatchExecutionError` payloads (`applied_hunks`, `failed_hunk`, `skipped_hunks`, `files_touched`, `unapplied_patch`), error message prefixes, and `newline_style` / `auto` CRLF preservation contracts.
- [x] Decompose `parse_apply_patch_hunks` and `find_unique_stripped_match` (and split cohesive parsing/matching helpers out of `apply_patch_ops.py` if helpful, keeping every module `<= 500` lines with zero new Pylint design-metric violations).
- [x] Keep public symbols in `src/toas/tools_cluster/apply_patch_ops.py` (`PatchContextMismatch`, `ApplyPatchExecutionError`, `parse_apply_patch_hunks`, `render_apply_patch_hunks`, `run_apply_patch`, etc.) intact for `src/toas/tools.py` and existing callers; update tests cleanly to match unified error/helper boundaries without leaving redundant duplicate shims.
- [x] Run `uv run python scripts/check_metrics.py --update-ratchet` and verify `uv run python scripts/check_metrics.py --release-gate` passes (`debt <= 214.56` against `0.0.16.0`).
- [x] Verify end-to-end with `toas step` (exercising `apply_patch` in a temporary workspace) and the full `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` gate.

## Out of Scope

- Changing `apply_patch` transcript syntax, tool argument schemas, newline-policy semantics, or error-guidance wording in `error_guidance.py` / `capability_help_ops.py`.
- Refactoring `src/toas/tasks.py` or `src/toas/runtime/operator_command_config_help.py` unless needed.

## Acceptance Criteria

1. `src/toas/tools_cluster/apply_patch_ops.py` and any newly created module(s) under `src/toas/tools_cluster/` are each `<= 500` lines and introduce zero new Pylint design-metric violations (`scripts/check_metrics.py`).
2. `uv run python scripts/check_metrics.py --release-gate` exits 0 (`debt <= 214.56` after `--update-ratchet`).
3. `apply_patch` atomic rollback, non-atomic partial failure (`applied_hunks` / `unapplied_patch`), `move_to`, indent-shifted/stripped fuzzy context matching, and `newline_style` (`auto`/`lf`/`crlf`) behavior are preserved and verified via `tests/test_tools_apply_patch_ops.py` and a live `toas step` `apply_patch` run.
4. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely (100.00% coverage, acceptance tests, Ruff, mypy, workboard invariants, and metrics ratchet).

## Closure Evidence

- Split `src/toas/tools_cluster/apply_patch_ops.py` (795 lines -> 337 lines) into three cohesive modules, each `<= 500` lines with zero Pylint design-metric violations:
  - `src/toas/tools_cluster/apply_patch_syntax.py` (165 lines): `parse_apply_patch_hunks`, `render_apply_patch_hunks`, unified `_strip_shifted_marker_indent`, and shared `_finalize_update_chunk` / hunk parsers.
  - `src/toas/tools_cluster/apply_patch_matching.py` (283 lines): `PatchContextMismatch`, exact/indent-shifted/stripped chunk matching, mismatch unified-diff formatting, and `apply_update_change_chunks`.
  - `src/toas/tools_cluster/apply_patch_ops.py` (337 lines): `ApplyPatchExecutionError`, unified `_StagedPatchStore` / `_DirectPatchStore` adapters, shared `_apply_hunk` dispatch, `_execution_error` builder, and `run_apply_patch`.
- Targeted coverage (`uv run python scripts/targeted_coverage.py --cov toas.tools_cluster.apply_patch_ops --cov toas.tools_cluster.apply_patch_syntax --cov toas.tools_cluster.apply_patch_matching --fail-under 100 --max-missing-files 0 -- tests/test_tools_apply_patch_ops.py -q`): 28 passed, 100.00% coverage (453/453 stmts).
- Metrics ratchet & release burn-down gate (`scripts/metrics_baseline.json` updated via `check_metrics.py --update-ratchet`): all 14 entries for `apply_patch_ops.py` removed (408 remaining); `check_metrics.py --release-gate` passed vs `0.0.16.0` (`debt 206.16`; reduced `7.18%`, target `>= 3.4%` / `<= 214.56`).
- Live E2E check (`toas step --offline --session session.md` in a disposable `/tmp` directory): executed multi-hunk `apply_patch` (`update` preserving CRLF, `add`, and `update` + `move_to`), verified on-disk results and `.toas/events.jsonl` `tool_request`/`tool_result` records.
- Full suite & gates (`env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` on the integrated primary line):
  - Pytest: `6125 passed, 9 skipped`, `100.00%` coverage (`42940` statements, `291` files); timing ratchet `6127 tests (121 slow) in 17.89s [OK, mode=gate]`.
  - Acceptance tests: `18 passed, 1 skipped`.
  - `uv run ruff check src tests` & `uv run ruff format --check src tests`: passed (`554 files already formatted`).
  - `uv run mypy`: passed (`0` issues across `295` source files).
  - `uv run python tasks/scripts/sync_workboard.py --check`: passed.
  - `uv run python scripts/check_metrics.py`: passed (`408` grandfathered entries, debt `206.16`).

## Release Note

none
