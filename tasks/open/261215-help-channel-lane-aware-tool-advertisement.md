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

- [ ] Extend `capability_help` (`src/toas/tools_cluster/capability_help_ops.py`) to support `config` and `config.<topic>` / `config <topic>` topics backed by the existing config-help renderer, and include an explicit `operator_ref` / `user command: /help ...` pointer in the output so the assistant knows how users refer to the same help.
- [ ] Allow `resolve_model_invocation` (`src/toas/runtime/model_invocation_contracts.py`) to accept an explicit channel-scoped tool list (`channel_native_tools`) so `help` honors `capability_advertisement.lane == "native"` on eligible targets while staying isolated from main-thread tool lists.
- [ ] In `build_channel_projection` (`src/toas/runtime/channel_step.py`), advertise `capability_help` in the `help` channel according to the effective lane: native `tools` when `capability_advertisement.lane == "native"` (and eligible), or compact YAML tool-call guidance in the `help` system seed otherwise (including when no base prompt or default lane is active).
- [ ] Update `src/toas/assets/prompts/channel/help-reference_v1.txt` to note that when showing retrieved help, the assistant should also mention the corresponding user-facing `/help ...` command.

## Out of Scope

- Advertising arbitrary repo-editing or shell tools in the `help` channel by default.
- Adding a separate channel-only help database (reuse the existing `operator_command_config_help` / `help_catalog` surfaces).

## Acceptance Criteria

1. `capability_help` with `topic: config` and `topic: config.streaming` (or `config streaming`) returns the config-help content plus the exact user-facing command pointer (`/help config` / `/help config streaming`).
2. In `## TOAS:CHANNEL help`, when `capability_advertisement.lane` is unset or `text-callable`, the system seed advertises `capability_help` in YAML form; when `capability_advertisement.lane == "native"` on an eligible OpenAI/Gemini target, the outbound request includes `capability_help` in native `tools` (`request_fields`) without leaking main-thread tools.
3. End-to-end `toas step` / `toas llm-input` / `toas prompt channel/help-reference_v1` inspection and full `./scripts/check.sh` pass with 100.00% coverage.
