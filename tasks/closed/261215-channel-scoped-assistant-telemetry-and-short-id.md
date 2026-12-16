Filed as: 261215-channel-scoped-assistant-telemetry-and-short-id
FKA:
AKA: channel scoped assistant telemetry and short id
Legacy index:

keywords: active, bug, subchannel, telemetry, message-id, runtime

Parent: `261205-inline-transcript-subchannels`

# Channel-scoped assistant telemetry and short message ID

## Intent

Compute channel assistant turn telemetry (`turn_id`, cumulative `tokens`, and predicted short message ID `m_...`) from the channel's own lineage, pending authored turns, and projected system seed rather than `main_lineage`, while keeping `main_lineage` for model/endpoint resolution.

## Context & Motivation

`run_channel_step` passes `"history": main_lineage` into `generation_runner.generate_state_packet(packet)` so `prepare_state_request` can inherit main-thread model/endpoint declarations. However, `GenerationRunner.build_artifacts` reuses `plan.history` to compute assistant telemetry decorations:

1. **Wrong cumulative token count:** `compute_cumulative_tokens` sums `main_lineage` instead of the channel's own projected messages/usage (e.g., stamping `101.2k` on a 2-message `help` channel turn).
2. **Stale/main-thread turn handle:** `count_actual_turns` counts `main_lineage` instead of the channel's own lineage, so every assistant turn in an open channel repeats the same handle (e.g., `delta-11`).
3. **Non-existent short message ID:** `message_id_for` predicts the assistant ID from `main_lineage`'s tail without `channel=projection.channel_id`, producing a short ID (`m_...`) that does not match the persisted channel event and cannot be resolved in history.

## In Scope

- [x] Accept an optional channel-scoped `telemetry_scope` (`(telemetry_history, telemetry_channel)`) in `GenerationRunner.build_artifacts` (`src/toas/runtime/step_generation_runtime.py`), threaded from `generate_state_packet(packet)` without adding fields to `ResolvedModelInvocation`.
- [x] In `run_channel_step` (`src/toas/runtime/channel_step.py`), build channel-scoped `telemetry_history` from the channel's system seed turns, persisted side lineage up to `parent_id`, and pending authored turns (with channel-hashed deterministic IDs), and pass `telemetry_scope` while keeping `history=main_lineage` for model/endpoint resolution.
- [x] Add regressions in `tests/test_channel_step.py` covering compact telemetry decorations across multi-turn channel inference (advancing `turn_id`, channel-scoped `tokens`, exact persisted short `m_...` ID match, and preserved main-lineage model resolution).

## Out of Scope

- Changing main-thread turn telemetry semantics or turn-handle formatting rules.
- Altering channel persistence or `message_id_for` hashing rules.

## Acceptance Criteria

1. With `session.telemetry_decorations = "compact"` (or `"inline"` / `"comment"`), a channel assistant turn's `turn_id` advances with the channel's own turns rather than repeating `main_lineage`'s turn count.
2. When provider `usage` is absent, channel `tokens` reflects the channel's own projected system seed and turns rather than `main_lineage` cumulative tokens; when provider `usage.total_tokens` is present, it uses that exact count.
3. The short message ID (`m_...`) stamped in the channel assistant marker resolves to and matches the actual persisted assistant message event ID in `events.jsonl`.
4. Main-thread model/endpoint selection in `main_lineage` still applies to channel steps.
5. Full `./scripts/check.sh` passes with 100.00% coverage and end-to-end `toas step` inspection confirms clean channel headers.

## Verification — 2026-12-15

- Added `_channel_telemetry_history` in `src/toas/runtime/channel_step.py` and passed `telemetry_scope=(history, projection.channel_id)` in `run_channel_step` while keeping `history=main_lineage` for model/endpoint resolution.
- Threaded `telemetry_scope` from `GenerationRunner.generate_state_packet` into `build_artifacts` (`src/toas/runtime/step_generation_runtime.py`), passing `channel=` into `message_id_for` and computing `turn_id`, `tokens`, and `parent_id` from the channel scope (lowering 2 design-metric ceilings in `scripts/metrics_baseline.json`).
- Added regression `test_open_channel_assistant_telemetry_uses_channel_lineage_and_exact_short_id` in `tests/test_channel_step.py`.
- End-to-end CLI smoke (`TOAS_RPC_MODE=off uv run toas step` in a temp workspace with a 99k-token main lineage and `telemetry_decorations = "compact"`) verified two consecutive `help` channel turns stamped `bravo` / `544 tok` and `delta` / `556 tok`, with both short `m_...` IDs resolving uniquely to their persisted channel message events.
- Full `./scripts/check.sh` passed with 100.00% coverage, acceptance tests, Ruff, Mypy, workboard invariants, and design-metric ratchet.

## Release Note

Fixed inline subchannel assistant telemetry headers (`turn_id`, cumulative `tokens`, and short message ID `m_...`) so they compute from the channel's own lineage, system seed, and pending turns rather than `main_lineage`, while preserving main-lineage model/endpoint inheritance.
