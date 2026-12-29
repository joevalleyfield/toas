Filed as: 261228-retire-interactive-replay-and-queue
FKA:
AKA: delete replay; remove /replay; remove /queue; retire replay command
Legacy index:

keywords: runtime, migration, active, maintainability, transcript, surface

Parent: `260627-history-affordances-semantic-restaging`
Depends on: `261228-named-turn-run-stage-and-view-cycling`
Blocked by: `261228-named-turn-run-stage-and-view-cycling`

# Retire Interactive `/replay` And `/queue`

## Intent

Remove the interactive `/replay` and `/queue` slash commands and their
replay-queue machinery once named-turn `/run` and `/stage`
(`261228-named-turn-run-stage-and-view-cycling`) replace them. The operator
explicitly decided `/replay` is not legacy or compatibility surface and should
be deleted cleanly.

## Scope

- Remove `/replay` and `/queue` command descriptors, parsers, handlers,
  `already_executed_indices` threading, `replay_execution` / `replay_queue`
  record plumbing, and `src/toas/assets/presentation/replay.yaml` (plus dead
  helpers in `replay_queue_edges.py` and `operator_command_replay.py`).
- Preserve:
  - `toas replay-script` (deterministic test/harness fixture playback)
  - `/extract` and `/heal` (decouple `/heal` from `_collect_replay_candidates`
    if still needed)
  - Read-only compatibility with historical `execution_queue` / `tool_request`
    records already sitting in existing `events.jsonl` files (append-only
    journals must remain readable without crashing).
- Remove `/replay` and `/queue` from `/help`, `README.md`,
  `docs/capabilities.md`, `docs/vision.md`, and dynamic capability prompts.
- Remove obsolete `/replay` and `/queue` tests and update metrics ratchet if
  debt ceilings drop.

## Acceptance Criteria

- `/replay` and `/queue` are no longer registered operator commands or
  advertised in `/help`, prompts, or operator docs.
- Historical `events.jsonl` logs containing prior `execution_queue` records
  still load cleanly on `toas history`, `toas transcript`, and `toas step`.
- `toas replay-script`, `/extract`, `/heal`, and named-turn `/run` & `/stage`
  continue to pass.
- Full `./scripts/check.sh` passes at `100.00%` coverage.
