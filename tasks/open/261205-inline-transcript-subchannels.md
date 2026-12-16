Filed as: 261205-inline-transcript-subchannels
FKA:
AKA: inline transcript subchannels
Legacy index:

keywords: active, feature, subchannel, meta, sidebar, help, projection

Related: `261204-skill-delegated-isolated-inference`

# Inline transcript subchannels

## Intent

Support explicit inline transcript subchannels for inference-aided help (down) and encapsulated meta-conversation (up) without polluting main-thread LLM projections.

## Context & Motivation

Operators often want to step out of the main conversation right at the point of friction—either:

- **Down (inference-aided help / sidebar)**: ask a quick side question (for example, *"how do I configure an endpoint here?"*) without polluting the main model's context window or derailing the task.
- **Up (meta-conversation)**: step back and talk *about* the conversation itself (e.g., diagnosing why a model is stuck, critiquing the prompt/state, or planning a branch), with the main thread encapsulated as the **subject** rather than continued as prior turns.

Because TOAS already separates the working transcript (`session.md`), durable history (`events.jsonl`), and LLM-facing projection (`toas llm-input`), a subchannel can live **inline in the buffer** for spatial/temporal locality while remaining **excluded from the main thread's LLM-facing projection**.

### Relationship to Skill-Delegated Isolated Inference

`261204-skill-delegated-isolated-inference` explores model/tool-triggered isolated workers returning a compact `tool_result`. Inline transcript subchannels are the **operator-triggered, in-buffer** counterpart: multi-turn inference against a scoped sub-projection. Landing subchannels first can validate the isolated-projection seam before deciding whether or how delegated skills should share that runner or bind to subchannels.

## Initial Model & Requirements

### R1. Explicit Delimitation in `session.md`
- Subchannels use a single parameterized container marker (`## TOAS:CHANNEL <kind> [key=val ...]`) and explicit close marker (`## /TOAS:CHANNEL`), analogous to `## TOAS:THINKING` ... `## /TOAS:THINKING` in `src/toas/transcript.py`.
- Inner turns use `### TOAS:USER` / `### TOAS:ASSISTANT` (matching Markdown outline nesting under `##`, consistent with `### RESULT`), and `### TOAS:*` headers are valid **only** inside an open `## TOAS:CHANNEL` scope.
- Initial unadorned content between `## TOAS:CHANNEL ...` and the first `### TOAS:*` turn is channel-owned preamble (either interpreted as the initial user turn or fed to a channel/skill-specific template).
- Because inner turns use `### TOAS:*` and main-thread turns use `## TOAS:*`, encountering a `## TOAS:<ROLE>` line while a `## TOAS:CHANNEL` is still unclosed is unambiguously rejected as a parse error.
- Closed subchannel blocks are skipped when projecting the main thread's `llm-input`; resuming the main thread after `## /TOAS:CHANNEL` uses ordinary `## TOAS:USER` turns.

### R2. Direction Profiles (Up vs. Down)
- **Down (`help` / `sidebar`)**:
  - Blank main-thread context by default (zero main-thread turns), seeded with a progressive-disclosure help reference so the channel can navigate to the docs/config it needs, plus its own subchannel turns.
  - Full progressive-disclosure `help` eventually relies on channel-native tool calling (or future preemptive RAG); an initial slice can validate the blank-context + reference-index projection first.
  - Excluded from main `llm-input` once closed.
- **Up (`meta`)**:
  - Selects a projection of the main lineage up to the branch point (defaulting to a standard projection, with room to pick richer/diagnostic projections) and **encapsulates whatever that projection produces** as data/subject rather than role-played chat turns.
  - Excluded from main `llm-input` once closed.

### R3. Frontier Resolution (`step` & `llm-input`)
- By symmetry ("allow `n` instead of 2 or 3"), `## TOAS:CHANNEL` is intended to hold any scoped transcript eventually—not a permanently stripped-down channel-only subset.
- When the transcript frontier is inside an open subchannel block, `toas step` resolves against that subchannel's projection and appends inside the block, following the same turn cadence as the main thread:
  - `### TOAS:USER` (or unadorned preamble) with operator slash commands → executes through the existing operator-command seam, persists tool facts against the channel's materialized user turn, and emits scoped `### RESULT` blocks inside the channel without falling through to model inference.
  - `### TOAS:USER` (or unadorned preamble) without operator slash commands → runs inference and appends `### TOAS:ASSISTANT`.
  - Non-tool-calling `### TOAS:ASSISTANT` frontier → appends a blank `### TOAS:USER` heading to fill in.
  - Tool-calling `### TOAS:ASSISTANT` frontier → executes through the shared assistant tool path and emits a scoped `### RESULT` (see [implementation and verification](../closed/261215-open-channel-assistant-tool-execution.md)).
- `toas llm-input` mirrors `step` targeting: when the frontier is inside an open subchannel, it projects whatever would be sent to the LLM for that channel (human-friendly counterpart to `--preview-request`).
- When the frontier is outside/after `## /TOAS:CHANNEL`, `toas step` and `toas llm-input` resolve against the main thread and ignore closed subchannels.

### R4. Durable History & Non-Pollution Invariants
- Subchannel turns must not corrupt main-thread message-event numbering or silently alter main-thread lineage.
- Promoting an insight from a subchannel back into the main thread remains an explicit operator edit (e.g., writing/copying into a main `## TOAS:USER` turn).

### R5. Reuse & Tighten Existing Seams (No Parallel Paths)
- Before drafting implementation follow-ons, audit existing transcript parsing (`src/toas/transcript.py`), projection/`llm-input` builders, `step` turn-cadence handlers (`src/toas/runtime/`), and graph lineage/filtering (`src/toas/graph.py`).
- Extend, tighten, and parameterize those existing pipelines (e.g., unifying block-marker/fence handling, projection selection, and branch resolution) rather than introducing parallel channel-only parsers, projectors, or step loops.

## Open Design Decisions (Discovery Prompts)

1. **D1. Transcript syntax (Settled)**: `## TOAS:CHANNEL <kind> [key=val ...]` ... `## /TOAS:CHANNEL` with scoped `### TOAS:USER` / `### TOAS:ASSISTANT` inner turns and optional unadorned initial preamble before the first `### TOAS:*` turn. (Note: `help` / `sidebar` / `meta` is an open set of channel kinds.)
2. **D2. Durable history and projection**: Channel turns are message events.
   Start a fresh side lineage at the virtual root when no side prefix
   matches. Use main-filtered LCP for ordinary main alignment, full
   transcript LCP for channel placement and rollover, and a sidebar-local
   LCP to align the turns on the selected side lineage. Match channel
   structure in authored order. An edit that changes a graph parent
   changes the affected descendants' identities, even when their text
   can be reused.
   A profile can include a help seed or main-thread subject in the model
   request without making either a graph parent. Add shared ancestry when
   a concrete workflow benefits from inheriting main-thread changes.
   Keep the actual model request inspectable in the append-only history.
3. **D3. Help ("down") context & skill/tool binding (Settled in principle)**: `help` starts blank (no main-thread turns) with a progressive-disclosure help reference; full progressive disclosure depends on channel-native tool calling (or future preemptive RAG). Channels should leave room in header syntax for optional `model=` / `skill:` overrides.
4. **D4. Meta ("up") encapsulation & inspection (Settled in principle)**: `meta` selects a projection of the parent lineage and encapsulates whatever that projection produces as its subject; `toas llm-input` projects the active open channel when the frontier is inside one. Specific selectable projection presets remain to be named.
5. **D5. Multi-channel & editing semantics**:
   - Closed stays sealed: main-thread `step` ignores closed `## TOAS:CHANNEL ...` blocks; editing/re-projecting an earlier channel requires explicitly unsealing it (dropping `## /TOAS:CHANNEL`) at the active frontier.
   - **Unnamed channels can step.** Each structurally distinct block is
     a separate occurrence, including two blocks with identical text.
     Match the authored occurrence before comparing its side turns. A
     matching side prefix supplies the append parent after an edit. If
     tied candidates imply different parents, use a predictable selection
     or surface the ambiguity. An event reference can be internal.
   - **Rollover preserves the full match.** Carry forward the matched
     main and side elements needed for stepping and inspection. Preserve
     their relationships through source-qualified references or remapping
     and revalidate the append parent under the journal lock. Keep the
     sealed journal intact. See the [frontier identity replay](../closed/261205-subchannel-frontier-targeting-for-step-and-llm-input.md#open-channel-identity-across-steps).
   - Explicit reuse across intervening main turns via `continue=` remains
     a separate affordance. Define its composition when a caller needs it.
   - The first `help`, `sidebar`, and `meta` affordances determine the
     projections to implement. Leave open whether a resumed channel omits
     intervening main turns, presents them together as a block, or includes
     them as ordinary turns in the same sequence. Revisit when an affordance
     needs one of those behaviors.

## In Scope (Requirements & Discovery)

- [x] Capture initial operator model (up vs. down, explicit open/close markers, main-thread exclusion).
- [x] Set channel syntax, projection authority, and main-view isolation.
- [ ] Specify any resumed-channel composition needed by the first affordances.
- [x] Split into bounded implementation follow-ons:
  1. `261205-transcript-channel-block-parsing-and-rendering`
  2. `261205-graph-native-channel-side-branch-storage-and-lineage` (landed)
  3. `261205-subchannel-frontier-targeting-for-step-and-llm-input` (verified and closed)
  4. `261205-help-and-meta-subchannel-projection-profiles` (verified and closed)
  5. `261205-vim-syntax-and-folding-for-transcript-subchannels` (verified and closed)
  6. `261215-open-channel-operator-slash-command-execution` (verified and closed)
  7. `261215-open-channel-user-intent-frontier-parity` (verified and closed)
  8. `261215-open-channel-assistant-tool-execution` (verified and closed)
  9. `261215-help-channel-lane-aware-tool-advertisement` (verified and closed)
  10. `261215-channel-scoped-assistant-telemetry-and-short-id` (verified and closed)

## Out of Scope

- Implicitly leaking subchannel turns into the main thread's `llm-input`.
- Unifying with `261204-skill-delegated-isolated-inference` upfront before the subchannel projection seam is proven.

## Acceptance Criteria

1. The projections needed by the first affordances are specified, including
   their ordered turns for LCP and inference.
2. Follow-on implementation tasks are opened with clear ownership (`src/toas/transcript.py`, `src/toas/runtime/`, `src/toas/graph.py`) and test stories.
