Filed as: 261215-help-channel-lane-aware-tool-advertisement
FKA:
AKA: help channel lane-aware tool advertisement
Legacy index:

keywords: active, feature, subchannel, help, capability-advertisement, runtime

Parent: `261205-inline-transcript-subchannels`
Depends on: `261215-open-channel-assistant-tool-execution`

# Help channel lane-aware tool advertisement

## Intent

Advertise assistant-facing capability_help in the help channel respecting the active capability lane (native vs YAML), extend capability_help with config-topic lookup, and surface the user-facing /help command pointer alongside retrieved help

## Context & Motivation

Even with inbound `### TOAS:ASSISTANT` tool execution wired, the `help` channel currently advertises no tools to the assistant:
- `resolve_model_invocation` skips native tool advertisement whenever explicit `request_messages` is supplied (which channels always pass).
- `channel/help-reference_v1` does not include a YAML/text-callable advertisement for `capability_help`.
- `capability_help` itself covers callable tools and operator command names/usages, but does not expose `/help config` topics—nor does it tell the assistant the exact user-facing `/help ...` command pointer so the assistant can teach the operator how to reach the same help directly.

## In Scope

- [x] Extend `capability_help` (`src/toas/tools_cluster/capability_help_ops.py`) to support `config` and `config.<topic>` / `config <topic>` topics backed by the existing config-help renderer, and include an explicit `operator_command` / `user command: /help ...` pointer in the output so the assistant knows how users refer to the same help.
- [x] Allow `resolve_model_invocation` / `prepare_state_request` (`src/toas/runtime/model_invocation_contracts.py`, `src/toas/runtime/step_generation_runtime.py`) to build channel-scoped native tool advertisements via shared `build_native_tool_advertisement` so `help` honors `capability_advertisement.lane == "native"` on eligible targets while staying isolated from main-thread tool lists.
- [x] In `build_channel_projection` (`src/toas/runtime/channel_step.py`), advertise `capability_help` in the `help` channel according to the effective lane: native `tools` when `capability_advertisement.lane == "native"`, compact YAML tool-call guidance in the `help` system seed otherwise (`None` or `"text-callable"`), and suppressed when `lane == "none"`.
- [x] Update `src/toas/assets/prompts/channel/help-reference_v1.txt` to note that when showing retrieved help, the assistant should also mention the corresponding user-facing `/help ...` command.

## Out of Scope

- Advertising arbitrary repo-editing or shell tools in the `help` channel by default.
- Adding a separate channel-only help database (reuse the existing `operator_command_config_help` / `help_catalog` surfaces).

## Acceptance Criteria

1. `capability_help` with `topic: config` and `topic: config.streaming` (or `config streaming`) returns the config-help content plus the exact user-facing command pointer (`/help config` / `/help config streaming`).
2. In `## TOAS:CHANNEL help`, when `capability_advertisement.lane` is unset or `text-callable`, the system seed advertises `capability_help` in YAML form; when `capability_advertisement.lane == "native"` on an eligible OpenAI/Gemini target, the outbound request includes `capability_help` in native `tools` (`extra_body`) without leaking main-thread tools.
3. End-to-end `toas step` / `toas llm-input` / `toas prompt channel/help-reference_v1` inspection and full `./scripts/check.sh` pass with 100.00% coverage.

## Verification — 2026-12-15

- Extended `run_capability_help` in `src/toas/tools_cluster/capability_help_ops.py` with `_run_config_capability_help` (`config`, `config.<topic>`, `config <topic>`) and `user command: /help ...` pointers across config, operator-commands, and tool topics.
- Extracted `build_native_tool_advertisement` in `src/toas/runtime/model_invocation_contracts.py` (lowering 5 design-metric ceilings) and wired channel-scoped native tool advertisement through `prepare_state_request` and `build_channel_projection`.
- Updated `src/toas/assets/prompts/channel/help-reference_v1.txt` and added regressions in `tests/test_channel_step.py` and `tests/test_tools_capability_help_ops.py`.
- End-to-end CLI smoke (`toas prompt channel/help-reference_v1` and `TOAS_RPC_MODE=off toas step` on `capability_help(topic="config.streaming")` inside `## TOAS:CHANNEL help`) confirmed scoped `### TOAS:USER` / `### RESULT` output with `user command: /help config streaming`.
- Full `./scripts/check.sh` passed: 5,021 passed, 9 skipped, 100.00% coverage across 31,548 statements (194 files), 17 acceptance scenarios, Ruff, Mypy, workboard invariants, and design-metric ratchet (debt 491.91).

## Release Note

Added lane-aware `capability_help` advertisement to the `help` channel (native `tools` when `capability_advertisement.lane == "native"`, compact YAML advertisement by default, suppressed under `lane == "none"`), extended `capability_help` with `config` / `config.<topic>` lookup, and surfaced exact user-facing `/help ...` command pointers alongside retrieved help.
