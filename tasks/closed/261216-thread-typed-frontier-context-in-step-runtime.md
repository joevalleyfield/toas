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

- [x] Replace `_collect_frontier_intents`'s 10-tuple return with a frozen
  `FrontierIntents` dataclass and update callers (`step_runtime.py`,
  `channel_step.py`, and `tests/test_runtime_step_runtime.py`).
- [x] Introduce concern-grouped typed dataclasses (`CommandWorkspaceState` and
  `FrontierRunEnv`, keeping each class `<= 10` attributes) and thread them across
  `_execute_frontier_consequences`, `_route_frontier_consequence_path`,
  `_handle_user_or_control_frontier`, `_run_user_intent_candidate`, and
  `_handle_plan_frontier`.
- [x] Delete the 1:1 `_execute_plan_frontier_results` pass-through wrapper and
  call `step_mod._execute_plan_for_frontier` directly.
- [x] Lower design-metric ceilings via `scripts/check_metrics.py --update-ratchet`.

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

## Resolution

- Replaced `_collect_frontier_intents`'s untyped 10-tuple return with the frozen `FrontierIntents` dataclass and updated `src/toas/runtime/step_runtime.py`, `src/toas/runtime/channel_step.py` (removing `signals[0..9]` indexing), and `tests/test_runtime_step_runtime.py`.
- Introduced `CommandWorkspaceState` (with `.with_updates(...)`), `FrontierRunEnv` (10 attributes), and `PlanCallContext` in `src/toas/runtime/step_runtime.py` and threaded them across `_execute_frontier_consequences`, `_route_frontier_consequence_path`, `_handle_user_or_control_frontier`, `_run_user_intent_candidate` (extracting `_append_candidate_nodes`), and `_handle_plan_frontier`, keeping all updated helpers `<= 6` arguments.
- Deleted the 1:1 `_execute_plan_frontier_results` pass-through wrapper and called `env.step_mod._execute_plan_for_frontier` directly.
- Updated `scripts/metrics_baseline.json` via `scripts/check_metrics.py --update-ratchet` (10 entries removed, 3 lowered, total debt reduced from `484.99` to `467.27`).
- Verified live `toas step` CLI replay with `/workspace add`, `/cd`, and `read_file` plan execution and durable `.toas/events.jsonl` records (`command_request`/`command_result`, `tool_request`/`tool_result`, `command_context`, `workspace_scope`), followed by full `./scripts/check.sh`.

## Release Note

Threaded typed frontier context (`FrontierIntents`, `CommandWorkspaceState`, `FrontierRunEnv`, and `PlanCallContext`) across `step_runtime.py` and `channel_step.py` and removed `_execute_plan_frontier_results`, eliminating untyped tuple/argument plumbing and reducing codebase design-metric debt while preserving all `run_step` and operator semantics.
