Filed as: 261118-branch-scoped-continuation-policy
FKA:
AKA: explicit continuation policy; branch-scoped policy carry-over
Legacy index:

keywords: policy, continuation, branch-isolation, session-rotation, control, lineage
Depends on: `261107-branch-isolated-policy-state`; `261029-serialize-grants-on-session-rotation`
Related: `261112-in-turn-policy-overlays`; `260920-branch-projected-policy-program`; `260920-effective-policy-provenance-inspection`

# Branch-Scoped Explicit Policy Carry-Over on Continuation

Status: CLOSED

## Intent

Eliminate non-branch-dependent policy carry-over ("magic" global `events.jsonl`
fallbacks) across session continuations and runtime steps so that policy
carried into a continuation is strictly lineage-scoped and explicitly visible
in `## TOAS:CONTROL`.

## Gaps Identified

1. **Unscoped policy reads in `src/toas/runtime/session_rotation.py`**:
   - `_continuation_inputs` calls `active_config_overrides(events)` without
     `head_id` or `lineage_ids`.
   - `_predecessor_grant_commands` calls `active_target_selection(events)` and
     `PolicyResolver().resolve_shell_grants(config, combined_events, ...)`
     without `head_id` or `lineage_ids`, allowing sibling branches in
     `events.jsonl` to leak into the continuation.
   - Only `/model select`, `/shell add`, and `/shell remove` are serialized into
     the continuation `## TOAS:CONTROL` turn; non-shell config/policy overrides
     are silently baked into the seed/config instead of being explicit.

2. **Global `durable_events` fallback in `src/toas/runtime/step_runtime.py`**:
   - `run_step` falls back to `durable_events` on linear steps whenever
     `branch_grant_events` is empty (`policy_events = durable_events if not
     is_rewrite and not branch_grant_events else branch_grant_events`),
     re-introducing prior-session or sibling-branch grants even if the
     `TOAS:CONTROL` turn was edited or removed.
   - `run_step` calls `active_config_overrides(events)` without `head_id` or
     `lineage_ids`.

3. **Remaining unscoped policy/target callers**:
   - `active_config_overrides(events)` without `head_id`/`lineage_ids` in
     `src/toas/operator_api.py`, `src/toas/runtime/policy_edges.py`,
     `src/toas/runtime/request_ops.py`, and
     `src/toas/runtime/async_step_runtime_worker.py`.
   - `active_target_selection(compatible_events)` without `head_id`/`lineage_ids`
     in `src/toas/runtime/model_invocation_contracts.py`.
   - `policy_override` records with `related_to=None` in
     `src/toas/graph_control_state_edges.py` bypass `resolved_ids` filtering.

## Acceptance Criteria

- `continue_session` resolves predecessor target selection, shell grants, and
  config overrides strictly within the predecessor's active branch lineage
  (`head_id` / `lineage_ids`), never from sibling branches.
- Policy carried over into a continuation is represented explicitly in
  `## TOAS:CONTROL` (no silent carry-over if the operator edits/removes it).
- `run_step` and the remaining runtime/API policy callers resolve policy
  strictly for the active branch lineage rather than falling back to global
  `events.jsonl`.
- Regression tests cover sibling-branch isolation during continuation, editing
  or removing `TOAS:CONTROL` in a continuation, and full `pytest` + 100%
  coverage.
