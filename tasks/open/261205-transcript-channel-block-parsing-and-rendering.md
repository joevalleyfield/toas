Filed as: 261205-transcript-channel-block-parsing-and-rendering
FKA:
AKA: transcript channel block parsing and rendering
Legacy index:

keywords: active, feature, subchannel, transcript, parser

Parent: `261205-inline-transcript-subchannels`

# Transcript channel block parsing and rendering

## Intent

Extend src/toas/transcript.py to parse and render ## TOAS:CHANNEL blocks, scoped ### TOAS:* turns, unadorned preambles, and fail-loud validation.

## Context & Motivation

Implements **D1** from `261205-inline-transcript-subchannels`.

`src/toas/transcript.py` already handles `## TOAS:<ROLE>` markers, code-fence tracking, content escaping (`escape_transcript_content` / `unescape_transcript_content`), turn telemetry (`<!-- toas:... -->` and header stamps), and paired `## TOAS:THINKING` ... `## /TOAS:THINKING` blocks.

Before implementing, audit `src/toas/transcript.py` and its existing callers so channel parsing/rendering **extends and tightens** the existing marker/fence/telemetry pipeline rather than adding a parallel parser.

## In Scope

- [ ] Parse `## TOAS:CHANNEL <kind> [key=val ...]` and `## /TOAS:CHANNEL` blocks in `src/toas/transcript.py` (`<kind>` as an open identifier; `key=val` attributes preserved for downstream overrides/continuation).
- [ ] Support scoped `### TOAS:USER` / `### TOAS:ASSISTANT` inner turns (plus `### TOAS:*` escaping inside code fences and `escape_transcript_content` if needed) and optional unadorned initial preamble before the first `### TOAS:*` turn.
- [ ] Enforce fail-loud boundaries:
  - Reject `### TOAS:*` outside an open `## TOAS:CHANNEL` block.
  - Reject `## TOAS:<ROLE>` while inside an unclosed `## TOAS:CHANNEL` block.
  - Distinguish an open channel at the bottom frontier (valid active channel) from an unclosed channel mid-transcript.
- [ ] Keep main-thread `parse_transcript()` output ignoring closed `## TOAS:CHANNEL ...` blocks while exposing parsed channel blocks/turns and active-frontier channel state through the same module.
- [ ] Support round-trip rendering for channel blocks and inner turns via `render_transcript` / shared helpers.

## Out of Scope

- Durable `events.jsonl` storage (`261205-graph-native-channel-side-branch-storage-and-lineage`).
- `step` / `llm-input` runtime routing or `help`/`meta` projection policies.

## Acceptance Criteria

1. `src/toas/transcript.py` parses and round-trips `## TOAS:CHANNEL` blocks, scoped `### TOAS:*` turns, and unadorned preambles without breaking existing `parse_transcript` callers.
2. Invalid scoping (unclosed channel before `## TOAS:<ROLE>`, `### TOAS:*` outside channel) fails loudly with `ValueError`.
3. Targeted tests achieve 100% coverage on modified/added code in `src/toas/transcript.py`.
