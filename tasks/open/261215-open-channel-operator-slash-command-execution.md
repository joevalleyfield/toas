Filed as: 261215-open-channel-operator-slash-command-execution
FKA:
AKA: open-channel operator slash-command execution
Legacy index:

keywords: active, feature, subchannel, slash-command, runtime, step

Parent: `261205-inline-transcript-subchannels`

# Open-channel operator slash-command execution

## Intent

Route operator slash commands in open ## TOAS:CHANNEL user turns through the existing operator-command seam instead of falling through to inference

## Context & Motivation

Observed in `.toas/session-261215-0824-try-channels.md`: typing `/help config` and `/help config streaming` in a `### TOAS:USER` turn inside `## TOAS:CHANNEL help` fell straight through to model inference because `run_channel_step` in `src/toas/runtime/channel_step.py` bypassed operator slash-command extraction entirely.

Per the symmetry direction recorded in `261205-inline-transcript-subchannels` (R3 & R5), a `## TOAS:CHANNEL` should eventually hold any scoped transcript rather than a second-class channel-only loop. This slice routes operator slash commands in open-channel user turns through the existing operator-command extraction and registry seam.

## In Scope

- [ ] Extract operator slash commands on open-channel user frontiers (`### TOAS:USER` or unadorned preamble) via the existing `extract_operator_commands` / `OperatorCommandRegistry` seam (honoring Markdown fences and inert regions so fenced `/...` text stays verbatim prose).
- [ ] Persist unmatched channel authored turns on the channel lineage and attach `tool_request` / `tool_result` records to the materialized channel user turn without polluting main-thread heads or `llm-input`.
- [ ] Render command outputs as scoped `### RESULT` blocks inside the open channel, and ensure any follow-up user/retry heading uses `### TOAS:USER` (never outer `## TOAS:USER`).
- [ ] Preserve `--preview` parity: skip model inference (report `no_inference`) when operator slash commands handle the frontier.
- [ ] Update `src/toas/assets/prompts/channel/help-reference_v1.txt` so the help channel no longer tells operators they must leave the channel to run `/help ...` or `/config show`.

## Out of Scope

- Channel-native `$ ...` user shell shorthand, YAML tool plans, assistant tool-calling loops, inner `CONTROL`/`STATE` turns, or nested channels (separate follow-ons toward full channel transcript parity).
- Separate channel-only command tables or allowlists.

## Acceptance Criteria

1. Running `toas step` on an open `## TOAS:CHANNEL` whose trailing `### TOAS:USER` (or preamble) contains one or more unfenced slash commands (e.g. `/help config` + `/help config streaming`) executes those commands, emits `### RESULT` blocks inside the channel, persists `tool_request`/`tool_result` records against the channel user turn, and makes zero model calls.
2. Fenced slash-command text (e.g. ```` ```text\n/model select fixture-missing\n``` ````) inside an open channel remains verbatim prose and still proceeds to inference without mutating runtime selection.
3. `toas step --preview` on an open channel with unfenced slash commands reports `no_inference` without creating or mutating the journal.
4. End-to-end CLI output and full `./scripts/check.sh` pass with 100.00% coverage.
