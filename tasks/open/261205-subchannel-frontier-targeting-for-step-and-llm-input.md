Filed as: 261205-subchannel-frontier-targeting-for-step-and-llm-input
FKA:
AKA: subchannel frontier targeting for step and llm-input
Legacy index:

keywords: active, feature, subchannel, runtime, step, llm-input

Parent: `261205-inline-transcript-subchannels`
Blocked by: `261205-transcript-channel-block-parsing-and-rendering`; `261205-graph-native-channel-side-branch-storage-and-lineage`

# Subchannel frontier targeting for step and llm-input

## Intent

Route open ## TOAS:CHANNEL frontiers in step and llm-input through existing runtime turn-cadence and projection seams.

## Context & Motivation

Implements **R3** and **D4** (`toas llm-input` inspection parity) from `261205-inline-transcript-subchannels`.

Before implementing, audit `src/toas/runtime/step_runtime.py`, `src/toas/runtime/step_context_runtime.py`, `src/toas/runtime/step_generation_runtime.py`, and the `llm-input` CLI view path so open-channel frontiers route through the existing `step` and `llm-input` pipelines rather than introducing a separate step loop.

Exact adapter signatures and channel-lineage calls depend on `261205-transcript-channel-block-parsing-and-rendering` and `261205-graph-native-channel-side-branch-storage-and-lineage`; refine those details once the prerequisites land.

## In Scope

- [ ] Detect an open `## TOAS:CHANNEL` at the transcript frontier and route `step` through the existing turn cadence using scoped `### TOAS:*` markers:
  - `### TOAS:USER` (or unadorned preamble) → run inference and append `### TOAS:ASSISTANT`.
  - Non-tool-calling `### TOAS:ASSISTANT` → append blank `### TOAS:USER`.
- [ ] Ensure `step` on a main-thread frontier ignores closed `## TOAS:CHANNEL ...` blocks (closed stays sealed).
- [ ] Route `toas llm-input` to project the active open channel when the frontier is inside one (human-friendly counterpart to `--preview-request`).

## Out of Scope

- Channel-native tool calling inside `### TOAS:ASSISTANT` (deferred to a follow-on once basic inference cadence works).
- Rich `help` progressive-disclosure references and `meta` projection presets (`261205-help-and-meta-subchannel-projection-profiles`).

## Acceptance Criteria

1. `toas step` and `toas llm-input` transparently target an open `## TOAS:CHANNEL` frontier and ignore closed channels when on the main thread.
2. Targeted runtime/CLI tests achieve 100% coverage on modified/added code.
