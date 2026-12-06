Filed as: 261205-help-and-meta-subchannel-projection-profiles
FKA:
AKA: help and meta subchannel projection profiles
Legacy index:

keywords: active, feature, subchannel, help, meta, projection

Parent: `261205-inline-transcript-subchannels`
Depends on: `261205-subchannel-frontier-targeting-for-step-and-llm-input`

# Help and meta subchannel projection profiles

## Intent

Implement the down (help) and up (meta) request projections. Start with
read-only draft inspection and reuse that projection in channel steps.

## Context & Motivation

Implements **R2**, **D3** (`help` — down), and **D4** (`meta` — up) from `261205-inline-transcript-subchannels`.

Audit `src/toas/projection_selection.py`, `src/toas/prompts.py` /
`src/toas/prompts/`, and the existing open-channel draft inspection in
`src/toas/operator_api.py`. The read-only path can verify one default
profile per kind before basic step routing lands. For a fresh `meta`
draft, use the authored main prefix through the channel opening as its
initial subject. Step integration still depends on frontier targeting.
Add selectable presets and header overrides when the default profiles
establish a concrete need.

## In Scope

- [ ] **`help` profile (down)**: blank main-thread context by default + progressive-disclosure help reference prompt + channel turns.
- [ ] **`meta` profile (up)**: main context through the channel opening,
  encapsulated as a `<transcript>` subject block + meta-observer prompt +
  channel turns. Verify the default projection first.
- [ ] Design profile registration as an open-set lookup/table so additional channel kinds (`sidebar`, `skill:...`, etc.) can plug in cleanly later.

## Out of Scope

- Channel-native tool calling or preemptive RAG for `help` (separate follow-on; initial `help` validates the blank-context + reference-index projection).

## Acceptance Criteria

1. `## TOAS:CHANNEL help` projects zero main-thread turns and includes the progressive-disclosure help reference.
2. `## TOAS:CHANNEL meta` projects an encapsulated parent-lineage projection as subject rather than role-played chat turns.
3. End-to-end `toas llm-input` output for both profiles is inspected and verified with targeted tests.
4. Draft inspection can produce either profile without writing the
   transcript or journal. A changed main subject changes the `meta`
   request while leaving the sidebar's authored turns intact.
5. After basic step routing lands, verify that inspection and inference
   use the same profile projection. Help seeds and main subject text
   participate in the request. The sidebar's authored turns supply its
   graph alignment.
