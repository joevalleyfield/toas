Filed as: 261205-help-and-meta-subchannel-projection-profiles
FKA:
AKA: help and meta subchannel projection profiles
Legacy index:

keywords: active, feature, subchannel, help, meta, projection

Parent: `261205-inline-transcript-subchannels`
Blocked by: `261205-subchannel-frontier-targeting-for-step-and-llm-input`

# Help and meta subchannel projection profiles

## Intent

Implement the down (help) and up (meta) subchannel projection profiles on top of subchannel frontier targeting.

## Context & Motivation

Implements **R2**, **D3** (`help` — down), and **D4** (`meta` — up) from `261205-inline-transcript-subchannels`.

Before implementing, audit `src/toas/projection_selection.py`, `src/toas/prompts.py` / `src/toas/prompts/`, and the subchannel projection seam established by `261205-subchannel-frontier-targeting-for-step-and-llm-input`.

Exact projection preset names, prompt template placement, and header override (`model=` / `skill:`) wiring depend on how `261205-subchannel-frontier-targeting-for-step-and-llm-input` shapes the channel projection hook; refine those details once that prerequisite lands.

## In Scope

- [ ] **`help` profile (down)**: blank main-thread context by default + progressive-disclosure help reference prompt + channel turns.
- [ ] **`meta` profile (up)**: selectable projection over the parent lineage up to the branch point, encapsulated as a `<transcript>` data/subject block + meta-observer prompt + channel turns.
- [ ] Design profile registration as an open-set lookup/table so additional channel kinds (`sidebar`, `skill:...`, etc.) can plug in cleanly later.

## Out of Scope

- Channel-native tool calling or preemptive RAG for `help` (separate follow-on; initial `help` validates the blank-context + reference-index projection).

## Acceptance Criteria

1. `## TOAS:CHANNEL help` projects zero main-thread turns and includes the progressive-disclosure help reference.
2. `## TOAS:CHANNEL meta` projects an encapsulated parent-lineage projection as subject rather than role-played chat turns.
3. End-to-end `toas llm-input` output for both profiles is inspected and verified with targeted tests.
4. The ordered projected turns used for LCP are the turns supplied to
   inference. When `meta` packages main history as a subject block, compare
   the turn containing that block. Any referenced main turns remain
   available in their original lineage.
