Filed as: 261228-replay-executed-status-and-dry-run-preview
FKA:
AKA: replay executed status; replay dry-run preview; already_executed_indices
Legacy index:

keywords: runtime, implementation, historical, correctness, usability, transcript

Parent: `260627-history-affordances-semantic-restaging`

# Replay Executed Status And Dry-Run Preview

## Intent

`/replay` in live `toas step` must accurately report whether historical
callable targets already have `tool_request` records, enforce `--force` before
re-executing already-executed targets, and let operators inspect concrete
operations and arguments via `--dry-run` before choosing to rerun.

## Verified Defect (baseline `6f488edf`)

1. [step_runtime.py](../../src/toas/runtime/step_runtime.py) passed
   `opts.session.already_executed_indices` (default `None`) with no runtime
   derivation from durable `tool_request` records in `events.jsonl` or sealed
   rollover segments, so `/replay` always reported `(not executed)` and
   executed already-run targets without `--force`.
2. `/replay --index #rN --dry-run` rendered only `message #N role: tool plan`
   from [replay.yaml](../../src/toas/assets/presentation/replay.yaml), hiding
   concrete operations, arguments, and execution/force status, and rejected
   already-executed targets when `--force` was omitted even during dry-run.
3. Replay execution under `bind_index > 0` (`session_rotation`) indexed into
   full `lineage` by working-relative `target_message_index`, attaching
   `tool_request`/`tool_result` to the wrong lineage entry.

## Resolution (2026-12-28)

- Added `derive_already_executed_indices` and `resolve_replay_target_id` in
  [replay_queue_edges.py](../../src/toas/runtime/replay_queue_edges.py), wired
  into [step_runtime.py](../../src/toas/runtime/step_runtime.py),
  [operator_commands.py](../../src/toas/runtime/operator_commands.py), and
  [operator_command_replay.py](../../src/toas/runtime/operator_command_replay.py).
  Aligned prefix message IDs map cleanly across `bind_index > 0`, transcript
  branching (unpersisted post-divergence nodes stay unexecuted), and sealed
  rollover segments (`segments/`). `/heal` continues to bypass execution-status
  gating.
- Updated [session_step_edges.py](../../src/toas/runtime/session_step_edges.py)
  and replay execution payloads to carry and prefer `target_message_id` when
  present so `tool_request`/`tool_result` attach to the rotated target.
- Enriched candidate summaries, [replay.yaml](../../src/toas/assets/presentation/replay.yaml),
  and `/replay --dry-run` (both indexed and list forms) to show concrete YAML
  operations, execution status, and `--force` hints, and allowed `--dry-run`
  on already-executed targets without `--force` or durable `tool_request`
  writes.

## Verification

- Live CLI probes in disposable workspaces verified `/replay`, `/replay --dry-run`,
  `/replay --index #r1 --dry-run`, `/replay --index #r1` rejection without
  `--force`, and `/replay --index #r1 --force` picking up updated file state.
- Added handler and end-to-end CLI tests in
  [test_runtime_operator_command_handlers.py](../../tests/test_runtime_operator_command_handlers.py)
  and [test_cli.py](../../tests/test_cli.py) covering dry-run rendering,
  `--force` gating, branching, `bind_index > 0` rotation, sealed rollover
  segments, and `/heal`.

## Release Note

Live `/replay` now derives executed status from durable `tool_request` records
(including rotated sessions and rollover segments) to enforce `--force`, and
`/replay --dry-run` previews concrete operations, arguments, and `--force`
status without executing or requiring `--force`.
