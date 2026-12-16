Filed as: 261215-open-channel-assistant-tool-execution
FKA:
AKA: open-channel assistant tool execution
Legacy index:

keywords: active, feature, subchannel, assistant-tools, runtime, step

Parent: `261205-inline-transcript-subchannels`

# Open-channel assistant tool execution

## Intent

Route open ## TOAS:CHANNEL assistant frontiers through the shared step_runtime tool-execution and stitch_frontier_records seams before falling back to blank ### TOAS:USER staging

## Context & Motivation

`run_channel_step` in `src/toas/runtime/channel_step.py` currently treats every trailing `### TOAS:ASSISTANT` turn as non-callable and unconditionally appends a blank `### TOAS:USER` heading. Per `261205-inline-transcript-subchannels` (R3 & R5), open channels should route callable `### TOAS:ASSISTANT` turns through the same `step_runtime` assistant-frontier execution and `stitch_frontier_records` seams used by the main transcript.

## In Scope

- [x] When an open channel's trailing turn is `### TOAS:ASSISTANT`, inspect it via `step_runtime._collect_frontier_intents` and `_route_frontier_consequence_path` (YAML tool plans, executable fences, loose-command recovery) before falling back to blank `### TOAS:USER` staging.
- [x] Persist unmatched channel turns and stitch `tool_request`/`tool_result` records against the materialized channel assistant turn without polluting main `list_heads`.
- [x] Emit scoped `### TOAS:USER` / `### RESULT` blocks inside the open channel (never outer `## TOAS:*` markers) and return `quiescent=False` when tool results are emitted so follow-up inference can adopt them.
- [x] Preserve `--preview` parity (`no_inference` without creating/mutating `events.jsonl`) on callable assistant frontiers.

## Out of Scope

- Outbound tool advertisement (`261215-help-channel-lane-aware-tool-advertisement`).
- Inner `CONTROL`/`STATE` turns or nested channels.

## Acceptance Criteria

1. Stepping on an open `## TOAS:CHANNEL` whose trailing `### TOAS:ASSISTANT` contains a YAML tool plan (e.g. `capability_help`) executes the tool via `step_runtime`, emits scoped `### TOAS:USER` / `### RESULT` inside the channel, persists `tool_request`/`tool_result` against the channel assistant turn without polluting main `list_heads`, and makes zero model calls.
2. Stepping on a non-callable `### TOAS:ASSISTANT` still appends a blank `### TOAS:USER` heading.
3. Adopting the emitted `### RESULT` and stepping again feeds the tool result into the channel's follow-up model request.
4. Full `./scripts/check.sh` passes with 100.00% coverage and zero new design-metric violations.

## Verification — 2026-12-15

- Generalized `_try_channel_frontier_intents` in `src/toas/runtime/channel_step.py` to route both `### TOAS:USER` and `### TOAS:ASSISTANT` frontiers through `step_runtime._route_frontier_consequence_path` and `stitch_frontier_records` before falling back to blank `### TOAS:USER` staging.
- Verified with `test_open_channel_executes_assistant_yaml_tool_plan_and_feeds_followup`, end-to-end `TOAS_RPC_MODE=off toas step` smoke, and full `./scripts/check.sh` (5,021 passed, 100.00% coverage, 17 acceptance scenarios, Ruff, Mypy, workboard invariants, and design-metric ratchet).

## Release Note

Routed callable `### TOAS:ASSISTANT` frontiers in open `## TOAS:CHANNEL` blocks through the shared `step_runtime` tool-execution and `stitch_frontier_records` seams before falling back to blank `### TOAS:USER` staging.
