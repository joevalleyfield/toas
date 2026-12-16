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

- [x] Extract operator slash commands on open-channel user frontiers (`### TOAS:USER` or unadorned preamble) via the existing `extract_operator_commands` / `OperatorCommandRegistry` seam (honoring Markdown fences and inert regions so fenced `/...` text stays verbatim prose).
- [x] Persist unmatched channel authored turns on the channel lineage and attach `command_request` / `command_result` records to the materialized channel user turn without polluting main-thread heads or `llm-input`.
- [x] Render command outputs as scoped `### RESULT` blocks inside the open channel, and ensure any follow-up user/retry heading uses `### TOAS:USER` (never outer `## TOAS:USER`).
- [x] Preserve `--preview` parity: skip model inference (report `no_inference`) when operator slash commands handle the frontier.
- [x] Update `src/toas/assets/prompts/channel/help-reference_v1.txt` so the help channel no longer tells operators they must leave the channel to run `/help ...` or `/config show`.

## Out of Scope

- Channel-native `$ ...` user shell shorthand, YAML tool plans, assistant tool-calling loops, inner `CONTROL`/`STATE` turns, or nested channels (separate follow-ons toward full channel transcript parity).
- Separate channel-only command tables or allowlists.

## Acceptance Criteria

1. Running `toas step` on an open `## TOAS:CHANNEL` whose trailing `### TOAS:USER` (or preamble) contains one or more unfenced slash commands (e.g. `/help config` + `/help config streaming`) executes those commands, emits `### RESULT` blocks inside the channel, persists `command_request`/`command_result` records against the channel user turn, and makes zero model calls.
2. Fenced slash-command text (e.g. ```` ```text\n/model select fixture-missing\n``` ````) inside an open channel remains verbatim prose and still proceeds to inference without mutating runtime selection.
3. `toas step --preview` on an open channel with unfenced slash commands reports `no_inference` without creating or mutating the journal.
4. End-to-end CLI output and full `./scripts/check.sh` pass with 100.00% coverage.

## Verification — 2026-12-15

- Routed open-channel `### TOAS:USER` and preamble slash commands in `src/toas/runtime/channel_step.py` through `extract_operator_commands`, `execute_operator_command`, `_write_command_records`, and `apply_result_side_effects`, normalizing emitted result blocks to scoped `### TOAS:USER` / `### RESULT` headings and preserving channel-scoped lineage isolation.
- Updated `src/toas/assets/prompts/channel/help-reference_v1.txt` so help-channel guidance reflects in-channel `/help` and `/config show` execution.
- Added regressions in `tests/test_channel_step.py` covering multi-command `## TOAS:CHANNEL help` execution + follow-up inference adoption, `--preview` `no_inference` without journal creation, side-effecting commands (`/cd`, `/pwd`, `/workspace mode unbounded`, `/config set`), error results, and fenced vs. unfenced `/model` behavior.
- End-to-end CLI smoke (`TOAS_RPC_MODE=off toas step` on the exact `/help config` + `/help config streaming` help-channel repro and `toas prompt channel/help-reference_v1`) confirmed scoped `### TOAS:USER` / `### RESULT` output with zero outer markers and zero model calls.
- Full `./scripts/check.sh` passed: 5,005 passed, 9 skipped, 100.00% coverage across 31,507 statements (194 files), 17 acceptance scenarios, Ruff, Mypy, workboard invariants, and design-metric ratchet.

## Release Note

Executed unfenced operator slash commands inside open `## TOAS:CHANNEL` user turns via the shared operator-command seam, emitting scoped `### TOAS:USER` / `### RESULT` blocks, persisting `command_request`/`command_result` records on the channel lineage without polluting main heads, and updating the `channel/help-reference_v1` prompt.
