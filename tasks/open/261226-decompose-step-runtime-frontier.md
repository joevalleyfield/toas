Filed as: 261226-decompose-step-runtime-frontier
FKA:
AKA: decompose step_runtime frontier; step_runtime burn-down
Legacy index:

keywords: runtime, decomp, active, maintainability, frontier, transcript, repair

Parent: `260614-architecture-follow-through-coordination`
Related: `260627-release-process-and-weekly-release-lane`; `261216-thread-typed-frontier-context-in-step-runtime`; `261224-consolidate-step-option-threading-across-operator-api-and-cli-session-commands`

# Decompose step_runtime.py and eliminate duplicate frontier decisions

## Intent

Eliminate duplicate frontier intent evaluation, collapse redundant repair/telemetry helpers, and split oversized branch-declaration and reconciliation responsibilities out of `src/toas/runtime/step_runtime.py` (2,079 lines, 20.27 debt — the repo's #1 design-metric debt file), shedding `>= 9` normalized debt points to clear the `<= 277.51` release burn-down ceiling while preserving all `run_step`, branch-config/context replay, repair (`/heal`), channel-step, and state-step semantics.

## Context & Motivation

`uv run python scripts/release_tripwire.py` reports 18/20 closed tasks since `0.0.13.0` and `debt gate (3.4%): NEEDS REFACTOR — current 286.37 vs target <= 277.51 (reduced 0.32%, need >= 3.4% (shed 8.86 more))`, with `src/toas/runtime/step_runtime.py` at the top (`20.27` debt):

1. **Duplicate frontier intent evaluation:** `run_step` calls `_frontier_has_callable_intent(...)` (which runs `_collect_frontier_intents` and `_select_assistant_plan_candidates`), then `_execute_frontier_consequences(...)` repeats `_collect_frontier_intents` and candidate selection for the same frontier. External modules (`cli_session_commands.py`, `cli_state_step.py`, `cli_state_input.py`, `channel_step.py`) also reach into private `_` helpers in `step_runtime.py`.
2. **Oversized `run_step` signature and locals:** `run_step` carries 19 parameters (`R0913=19`, `R0917=19`) and 41 locals (`R0914=41`) — `7.65` debt points alone — forwarding flat parameters from `step.py` and `operator_api.py`.
3. **Branch-declaration replay complexity:** `_branch_config_from_direct_declarations` (26 branches, 22 locals, 65 statements, McCabe 28 — `7.67` debt points) and `_branch_command_context_from_direct_declarations` (18 locals, McCabe 13) each walk `working[:-1]` against `events`, with a deep `/config` `if/elif` cascade.
4. **Module length and repair/telemetry duplication:** `step_runtime.py` is 2,079 lines (`3.16` debt points), `_build_repair_frontier` duplicates `_build_plan_repair_frontier`, `_decorate_step_telemetry` duplicates `run_step`'s telemetry calls, and `_decorate_user_telemetry` / `_decorate_result_telemetry` / `_build_new_transcript_nodes` carry avoidable local/branch debt.

## In Scope

- [ ] Compute frontier intents once per step in `run_step` and expose a clean public frontier classification/execution seam for `cli_session_commands.py`, `cli_state_step.py`, `cli_state_input.py`, and `channel_step.py` (no duplicate `_collect_frontier_intents` pass on ordinary `run_step`).
- [ ] Consolidate `run_step`'s 19 flat parameters into a typed options dataclass (`StepRuntimeOptions` or equivalent, preserving strict rejection of unknown kwargs for flat-kwarg test/legacy callers without adding 1:1 pass-through shims) and decompose `run_step` locals cleanly.
- [ ] Extract branch-local declaration replay (`_branch_config_from_direct_declarations`, `_branch_command_context_from_direct_declarations`, `_adjacent_config_load_resolution`) and transcript-node reconciliation (`_build_new_transcript_nodes`, `_stabilize_lcp_for_assistant_tail_replay`, `_map_lcp_index_to_lineage_boundary_index`) into cohesive `<= 500`-line runtime module(s) with table/helper dispatch and zero new Pylint design-metric violations.
- [ ] Collapse `_build_repair_frontier` into `_build_plan_repair_frontier` (one shared repair-frontier builder), remove duplicate `_decorate_step_telemetry` if unused outside tests (moving telemetry decoration cleanly into `turn_telemetry.py` or a cohesive helper), and keep `src/toas/runtime/step_runtime.py` and every newly extracted module `<= 500` lines (or shedding `>= 9` debt points total so `--release-gate` passes `<= 277.51`).
- [ ] Update any test sites importing removed/relocated private `_` helpers to use the owning module or public seam.
- [ ] Verify with `uv run python scripts/check_metrics.py --update-ratchet`, `uv run python scripts/check_metrics.py --release-gate`, live CLI `toas step` + `/heal` repair replay in a temp workspace, and full `./scripts/check.sh`.

## Out of Scope

- Changing transcript syntax, alignment/branching invariants, repair (`/heal`) semantics, or durable `events.jsonl` schemas.
- Refactoring `apply_patch_ops.py` or `config_overrides.py`.

## Acceptance Criteria

1. `src/toas/runtime/step_runtime.py` and any newly created runtime module(s) have zero new Pylint design-metric violations (`scripts/check_metrics.py`), and `run_step` evaluates frontier intents in a single pass.
2. `uv run python scripts/check_metrics.py --release-gate` exits 0 (`debt <= 277.51` after `--update-ratchet`).
3. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely (100.00% coverage, acceptance tests, Ruff, mypy, workboard invariants, and metrics ratchet).
4. Live `toas step` replay in a temporary workspace verifies branch-local `/config` + `/cd`, callable execution, a failing `replace_block` emitting `/heal ...` repair frontier, and matching durable `.toas/events.jsonl` records.
