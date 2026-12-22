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

## Resolution (2026-12-22)

The journal resolves the denied operation by its plan and operation indices
from the complete selected request. Both single and compound request payloads
preserve the command identity, arguments, and original source plan. Compound
script denials remain free-text because authorization of one subprocess cannot
authorize replay of a whole script.

Verified plan indices 0 and 1 with allow and deny, including deletion/replay of
the paused transcript for deny. The existing one-shot contract remains: allow
executes exactly the blocked operation, deny stops the plan, and unattempted
work remains visible in the original plan in journal/transcript/model input.
Completed prefix side effects do not repeat, and journal bytes before the
pause remain intact.

Fresh CLI processes verified both plan indices: offline run emitted
`allow_deny` and exited 2, status proved the pending decision, and offline
resume --reply allow --max-turns 1 exited 0 with `turn_limit (1 turn(s))`.
The approval was appended as a command request and successful command result,
only the approved directory was created, and the suffix remained unattempted.

Also verified fresh-process deny with a deterministic local model fixture,
both with the original session and after deleting it. Both choices stopped the
plan and reached quiescence without re-running the prefix. The preserved
session's actual model request contained the completed and blocked RESULT
blocks. The deleted-session path instead omitted both blocks due to the
existing message-only reconstruction path. Tracked separately in
[261222-offline-replay-paused-results](../open/261222-offline-replay-paused-results.md).

## Release Note

Offline permission pauses in multi-plan assistant turns now offer a durable
allow/deny decision for the exact blocked executable, including when the
blocked operation belongs to a later plan. Resuming applies the one-shot
approval without repeating completed operations.
