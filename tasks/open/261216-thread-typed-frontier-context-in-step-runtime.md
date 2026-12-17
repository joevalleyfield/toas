Filed as: 261216-thread-typed-frontier-context-in-step-runtime
FKA:
AKA: thread typed frontier context in step_runtime
Legacy index:

keywords: active, refactor, runtime, maintainability

# Thread typed frontier context in step_runtime

## Intent

Replace the untyped 10-tuple and 15-to-26-argument frontier execution chain in step_runtime.py and channel_step.py with concern-grouped typed dataclasses, removing the _execute_plan_frontier_results pass-through while preserving public run_step and operator semantics.

## Context & Motivation

Queued triage checked live callers of pending-batch (`pending_tool_calls`) and
user-consolidation (`user_turn_digest` / `execute_user_call`) failure handling
in `src/toas/runtime/state_step.py`. Only `pending_tool_calls` has a live
caller (`src/toas/cli_state_step.py:run_state_step`); `user_turn_digest` /
`consolidate_user` has zero callers in `src/` (only unit tests in
`tests/test_state_step.py`). Because the overlap is limited to an inactive path,
this cycle targets a bounded refactor on the live `toas step` / `run_step` path
in `src/toas/runtime/step_runtime.py` (#2 debt file at 40.89 points).

Today `_collect_frontier_intents` returns an untyped 10-tuple indexed
positionally (`signals[0..9]`) by `src/toas/runtime/channel_step.py`, and
`run_step` -> `_execute_frontier_consequences` ->
`_route_frontier_consequence_path` -> `_handle_user_or_control_frontier` ->
`_run_user_intent_candidate` / `_handle_plan_frontier` ->
`_execute_plan_frontier_results` pass 15–26 keyword arguments down the same
call chain, ending in a 1:1 pass-through wrapper around
`step_mod._execute_plan_for_frontier`.

## In Scope

- [ ] Replace `_collect_frontier_intents`'s 10-tuple return with a frozen
  `FrontierIntents` dataclass and update callers (`step_runtime.py`,
  `channel_step.py`, and `tests/test_runtime_step_runtime.py`).
- [ ] Introduce concern-grouped typed dataclasses (`CommandWorkspaceState` and
  `FrontierRunEnv`, keeping each class `<= 10` attributes) and thread them across
  `_execute_frontier_consequences`, `_route_frontier_consequence_path`,
  `_handle_user_or_control_frontier`, `_run_user_intent_candidate`, and
  `_handle_plan_frontier`.
- [ ] Delete the 1:1 `_execute_plan_frontier_results` pass-through wrapper and
  call `step_mod._execute_plan_for_frontier` directly.
- [ ] Lower design-metric ceilings via `scripts/check_metrics.py --update-ratchet`.

## Out of Scope

- Changing `run_step(...)`'s public signature, transcript alignment, or operator
  execution/authorization/projection semantics.
- Refactoring `state_step.py`'s inactive `consolidate_user` path.

## Acceptance Criteria

1. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
   passes (100.00% statement coverage, acceptance tests, `ruff`, `mypy`,
   workboard check, and updated Pylint metric ratchet with reduced total debt).
2. Real `toas step` CLI replay verifies `/cd` / `/workspace` context updates,
   callable plan execution, and durable `events.jsonl` records on the live path.
