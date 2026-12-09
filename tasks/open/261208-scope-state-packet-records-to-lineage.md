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
