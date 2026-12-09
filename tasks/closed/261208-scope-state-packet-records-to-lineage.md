Filed as: 261208-scope-state-packet-records-to-lineage
FKA:
AKA: state packet global records leak; scope captured artifacts and observation to LCP lineage
Legacy index:

keywords: active, bugfix, state-step, lineage, transcript-supremacy

# Scope state-packet artifacts and observations to the active LCP lineage

Fix `_build_state_step_packet_impl` (`src/toas/runtime/state_step.py`) so `_apply_captured_artifacts_from_records` and `_compound_observation` only read durable records belonging to the active branch's LCP lineage, rather than scanning all records in `events.jsonl`.

## Observed Failure

In `.toas/session-261208-1851-create-a-scratch-workspace.md`, rewinding the transcript back to `/state` / `## TOAS:STATE [[alpha]]` still leaked the previous episode's `captured_artifact`s (`spike` at `/tmp/jj-scratch/toas/spike`, `jj_env_probe`) and `state_observation` / `state_transition` records into the new step because `build_state_step_packet` passed unfiltered `read_log(events_path)` to `_compound_observation` and `_apply_captured_artifacts_from_records`.

## Scope

1. Pass the active lineage (e.g. `lineage_message_ids` / `state_message_id` / `transition_id`s anchored on that lineage) into `build_state_step_packet` / `_build_state_step_packet_impl`.
2. Scope `_apply_captured_artifacts_from_records` to `state_tool_result` records belonging to the active lineage (never pruned suffixes or sibling branches).
3. Scope `_compound_observation` to `state_transition` / `state_observation` / `state_tool_result` records belonging to the active lineage (or the current `session_text` suffix).
4. Add regression tests for rewinding a transcript after `captured_artifact` and `state_observation` writes.

## Acceptance

- Rewinding `session.md` to an earlier `TOAS:STATE` turn never leaks `captured_artifact`s, `state_observation`s, or `format_rejection`s from the pruned suffix or sibling branches.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Resolution

- Added `_scope_records_to_lineage` in `src/toas/runtime/state_step.py` and wired `state_message_id` from `preview_state_request` and `_step_state_impl` through `build_state_step_packet` / `_build_state_step_packet_impl` so `_compound_observation`, `_apply_captured_artifacts_from_records`, and `extract_inert_blocks_by_id` only consume records anchored to the active LCP lineage (excluding the head state's own prior transitions unless `has_suffix_results` is present).
- Attached `state_message_id` as `message_id` on `response_validation` failures in `_record_invalid_response` so `format_rejection` diagnostics stay scoped to the active state turn and retry suffix.
- Added `test_rewound_state_does_not_leak_future_artifacts_or_observations` in `tests/test_state_episode_fluidity.py`.
