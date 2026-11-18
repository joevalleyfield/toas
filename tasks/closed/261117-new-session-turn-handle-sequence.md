# New session turn handle sequencing

Filed as: 261117-new-session-turn-handle-sequence
FKA:
AKA: phonetic turn numbering; new session turn_id; alpha start
Legacy index:

Status: Completed

## Problem

At the start of a new session (or when branching/rewinding in a workspace with prior events in `events.jsonl`), user turn telemetry handles in `_decorate_step_telemetry` (`src/toas/runtime/step_runtime.py`) are allocated by counting `events` (the full durable `events.jsonl` log across all sessions and branches) rather than the prior turns in `working` (the current session/lineage).

Meanwhile, assistant turn handles in `GenerationRunner.build_artifacts` (`src/toas/runtime/step_generation_runtime.py`) and result provenance handles in `_decorate_step_telemetry` count `working` / `plan.history`. As a result, a new session's first user turn starts at an arbitrary phonetic handle (e.g., `papa` or `alpha-2`) while the assistant reply starts at `bravo`, and subsequent turns stay out of sync. Similarly, `compute_human_dwell_ms` and `compute_cumulative_tokens` in `_decorate_step_telemetry` pull from `events` across prior sessions instead of the current lineage.

## Acceptance Criteria

1. User turn handles in `_decorate_step_telemetry` count prior actual turns from `working` (excluding `new_from_transcript`), matching `GenerationRunner.build_artifacts` and result provenance numbering.
2. Starting a new session in a workspace with existing `events.jsonl` history begins cleanly at `alpha`, `bravo`, `charlie`, `delta`, ... (or `u1`, `a1`, ... in `role_partitioned` mode).
3. Dwell duration and cumulative token counts for a new session do not leak timestamps or token totals from prior unrelated sessions in `events.jsonl`.
4. Regression test added and full test suite passes.
