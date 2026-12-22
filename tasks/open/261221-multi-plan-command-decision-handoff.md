Filed as: 261221-multi-plan-command-decision-handoff
FKA:
AKA: multi-plan grant denial command decision; offline blocked multi-plan handoff
Legacy index:

keywords: runtime, authorization, offline, grant-denial, command-decision, active, correctness

Related: `260907-extraction-execution-boundary`; `261221-mixed-proposal-recovery-and-extract-parity`

# Multi-plan assistant grant-denial command-decision handoff

## Intent

Record `command_decision` metadata and `command_decision_id` when a multi-plan
assistant turn (`{"plans": [{"requests": ...}, ...]}`) hits an executable grant
denial under `pause_on_grant_denial=True`, so `toas offline run` /
`toas offline resume` can publish and apply allow/deny decisions rather than
downgrading to `free_text` with `command_decision_id = None`.

## Context & Verified Gap

Probed at baseline `5ab828e4` using a two-plan assistant turn (`echo` followed by
`shell: [echo, deny]`) with `.toas/policy.py` denying `deny`:

- `step_runtime.py:1060-1062` attaches `grant_denial["plan_index"] = 1` and
  stops the turn cleanly.
- `session_step_edges.py:54-70` persists `persisted_plan` as
  `{"plans": [{"requests": plan0}, {"requests": plan1}]}`.
- `session_step_edges.py:292-304` checks
  `denial["plan_index"] == 0 and isinstance(persisted_plan, list)`, which fails
  for **every** multi-plan assistant turn (even when `plan_index == 0`).
- Consequently, `stitch_frontier_records` omits `occurrence["command_decision"]`
  and leaves `node["_command_decision_id"] = None`, causing
  `step_bounded(..., offline=True, pause_on_grant_denial=True)` to return
  `stop_reason="blocked"` with `grant_denial` populated but
  `command_decision_id=None`, and `offline_runner.py:165` to downgrade the pause
  from `"allow_deny"` to `"free_text"`.

## Acceptance Criteria

1. `stitch_frontier_records` in `src/toas/runtime/session_step_edges.py`
   resolves the denied operation across both single-plan (`list[dict]`) and
   multi-plan (`{"plans": [{"requests": list[dict]}, ...]}`) `persisted_plan`
   shapes using `denial["plan_index"]` and `denial["operation_index"]`,
   recording `occurrence["command_decision"]` and `node["_command_decision_id"]`.
2. Verify what happens on `/decision allow <id>` / `toas offline resume` when a
   multi-plan turn pauses on plan 0 vs plan 1, ensuring the pause marker is
   emitted and resuming works cleanly without re-running completed plans.
3. Focused tests in `tests/test_runtime_session_step_edges.py` and
   `tests/test_runtime_offline_runner.py` (or `tests/test_cli_session_commands.py`),
   plus full `./scripts/check.sh`.
