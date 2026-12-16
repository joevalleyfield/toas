Filed as: 261215-open-channel-user-intent-frontier-parity
FKA:
AKA: open-channel user-intent frontier parity
Legacy index:

keywords: active, feature, subchannel, shell-shorthand, runtime, step

Parent: `261205-inline-transcript-subchannels`

# Open-channel user-intent frontier parity

## Intent

Route open ## TOAS:CHANNEL user frontiers through the shared step_runtime user-intent and stitch_frontier_records seams so slash commands, $ shell shorthand, and user tool plans execute identically in source order

## Context & Motivation

Observed in `.toas/session-261215-0824-try-channels.md` line 232: typing `$ cat git/info/exclude` inside an open `## TOAS:CHANNEL help` user turn fell straight through to model inference because `channel_step.py` only extracted operator slash commands (`extract_operator_commands`) instead of routing through the shared main-thread user-intent pipeline.

Per the general scoped-transcript symmetry direction in `261205-inline-transcript-subchannels` (R3 & R5), open-channel user frontiers should reuse `step_runtime`'s `_collect_frontier_intents`, `_select_user_intent_candidates`, `_handle_user_or_control_frontier`, and `stitch_frontier_records` directly—deleting the channel-specific slash-command loop rather than accumulating parallel per-intent branches.

## In Scope

- [x] Replace the channel-only slash-command execution and persistence helpers in `src/toas/runtime/channel_step.py` with the shared `step_runtime` user-intent pipeline (`_collect_frontier_intents`, `_select_user_intent_candidates`, `_handle_user_or_control_frontier`) and `request.deps.stitch_frontier_records`.
- [x] Normalize all emitted channel nodes (`result`, `user`, `assistant`, including `mixed_turn_retry`) to inner `### TOAS:*` markers so every consequence round-trips cleanly inside an open channel.
- [x] Preserve `--preview` parity (`no_inference` without creating/mutating `events.jsonl`) for all user-intent candidates (`/...`, `$ ...`, user plans/executable fences).
- [x] Add regressions covering `$ ...` user shell shorthand (including failure/stderr and follow-up inference adoption) and mixed `/...` + `$ ...` turns in source order inside open channels.

## Out of Scope

- Assistant-turn tool-calling loops inside `### TOAS:ASSISTANT`, inner `CONTROL`/`STATE` turns, or nested channels (separate follow-ons).

## Acceptance Criteria

1. `$ ...` user shell shorthand inside an open `## TOAS:CHANNEL` executes via the shared user-shell path, persists `tool_request`/`tool_result` records against the channel user turn without polluting main `list_heads`, emits scoped `### TOAS:USER` / `### RESULT` blocks, and makes zero model calls.
2. Mixed user turns (e.g., `/cd` + `$ pwd` or `/...` + `$ ...` + executable fence) execute in transcript source order via the shared `step_runtime` seam and stitch ordered intent records cleanly.
3. `--preview` on an open channel with `$ ...` or mixed user intents reports `no_inference` without creating or mutating `events.jsonl`.
4. Full `./scripts/check.sh` passes with 100.00% coverage and zero new design-metric violations.

## Verification — 2026-12-15

- Replaced channel-only slash-command batch execution and record writing in `src/toas/runtime/channel_step.py` with `_try_channel_user_intents` and `_persist_channel_user_consequences`, delegating directly to `step_runtime._collect_frontier_intents`, `_select_user_intent_candidates`, `_resolve_execution_dependencies`, `_handle_user_or_control_frontier`, and `request.deps.stitch_frontier_records`.
- Generalized `_normalize_inner_node` to normalize `result`, `user` (including `mixed_turn_retry`), and `assistant` nodes to inner `### TOAS:*` markers.
- Added regressions in `tests/test_channel_step.py` covering `$ ...` shell shorthand (`--preview`, `tool_request`/`tool_result` persistence on channel user turn, follow-up inference adoption) and mixed `/cd` + `$ pwd` execution in source order.
- End-to-end CLI smoke (`TOAS_RPC_MODE=off toas step` on `$ cat git/info/exclude` inside `## TOAS:CHANNEL help`) produced scoped `### TOAS:USER` / `### RESULT` output with `[ERROR] exec: exit=1` and zero model calls.
- Full `./scripts/check.sh` passed: 5,017 passed, 9 skipped, 100.00% coverage across 31,515 statements (194 files), 17 acceptance scenarios, Ruff, Mypy, workboard invariants, and design-metric ratchet.

## Release Note

Unified open `## TOAS:CHANNEL` user frontiers onto the shared `step_runtime` user-intent and `stitch_frontier_records` seams so slash commands, `$ ...` shell shorthand, and user tool plans execute in transcript source order with scoped `### TOAS:USER` / `### RESULT` rendering and channel-isolated history.
