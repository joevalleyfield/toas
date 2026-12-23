Filed as: 261223-decompose-state-step-burndown
FKA:
AKA: state_step decomposition; design-metric burn-down for 0.0.12.0 release gate
Legacy index:

keywords: runtime, refactor, metrics, burndown, state-step, active

Parent: `260614-architecture-follow-through-coordination`
Related: `260627-release-process-and-weekly-release-lane`; `260926-state-step-requirements`

# Decompose state_step.py to clear the 0.0.12.0 release burn-down gate

## Intent

Split `src/toas/runtime/state_step.py` (2,723 lines, 28.10 debt — the repo's #1 design-metric debt file) into cohesive, acyclic domain modules under `src/toas/runtime/` (`<= 500` lines each, zero new Pylint design-metric violations) while collapsing duplicate wrappers and high-complexity helpers, bringing repo debt below the `333.14` release-gate ceiling (`>= 3.4%` reduction since `0.0.11.0`) without changing behavior or dropping below 100.00% coverage.

## Context & Motivation

`uv run python scripts/release_tripwire.py` reports `Release review: DUE (20 closed tasks >= 20)` since `0.0.11.0`, with `debt gate (3.4%): NEEDS REFACTOR — current 341.39 vs target <= 333.14 (reduced 1.01%, need >= 3.4% (shed 8.25 more))`. `src/toas/runtime/state_step.py` carries `28.10` debt points across four distinct concerns that already sit downstream of `state_step_artifacts`, `state_step_execution`, `state_step_inference`, and `state_step_response`:

1. State turn formatting, YAML/marker parsing, rendering, templates, and designation storage.
2. History point extraction/projection, directives, and branch-lineage reconciliation / episode close.
3. Reference resolution, inert block expansion, compound observation assembly, and batch outcome reconciliation.
4. Protocol resolution, state-step / sequence packet building, and request preview (including three duplicate `active_single_turn_ephemeral(True)` `*_impl` wrapper pairs).

## In Scope

- [x] Extract cohesive, acyclic domain modules from `src/toas/runtime/state_step.py` (each `<= 500` lines, zero new design-metric violations):
  - `state_step_format.py` (316 lines) / `state_step_templates.py` (471 lines)
  - `state_step_lineage.py` (355 lines) / `state_step_history.py` (395 lines)
  - `state_step_references.py` (351 lines) / `state_step_observations.py` (458 lines)
  - `state_step_packets.py` (380 lines)
- [x] Collapse duplicate `active_single_turn_ephemeral(True)` `*_impl` wrapper pairs (`build_state_step_packet`, `build_multi_state_sequence_packet`, `preview_state_request`) and simplify high-complexity/branching functions (`resolve_state_turn_protocol`, `_compound_observation`, `extract_state_history_points`, `project_state_history_points`, `parse_state_turn`, `render_state_turn`, `_identified_batch_observation`, `reconcile_state_lineage`, `close_state_episode`, `_resolve_reference_target`, `_log_tool_failure`).
- [x] Keep `src/toas/runtime/state_step.py` (439 lines, `<= 500` lines) as the clean entry/facade surface re-exporting established public and test-imported symbols so existing callers work cleanly without behavioral drift.
- [x] Lock in the reduced ceilings via `uv run python scripts/check_metrics.py --update-ratchet` and verify `uv run python scripts/check_metrics.py --release-gate` passes (`<= 333.14`).
- [x] Verify the full suite (`env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`) with 100.00% statement coverage and zero regressions.

## Out of Scope

- Changing state-step transcript syntax, wire protocol, or durable record schemas.
- Refactoring `cli_session_commands.py` or `step_runtime.py` (separate future slices if needed).

## Acceptance Criteria

1. `src/toas/runtime/state_step.py` and all extracted `state_step_*.py` modules are `<= 500` lines each with zero new design-metric violations (`check_metrics.py`).
2. `uv run python scripts/check_metrics.py --release-gate` exits 0 (`debt <= 333.14`).
3. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely (100.00% statement coverage, acceptance tests, Ruff, mypy, workboard invariants, and metrics ratchet).

## Release Note

none — internal burn-down refactor.
