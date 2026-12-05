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
- When the transcript frontier is inside an open subchannel block, `toas step` resolves against that subchannel's projection and appends inside the block, following the same turn cadence as the main thread:
  - `### TOAS:USER` (or unadorned preamble) frontier → runs inference and appends `### TOAS:ASSISTANT`.
  - Non-tool-calling `### TOAS:ASSISTANT` frontier → appends a blank `### TOAS:USER` heading to fill in.
  - Tool-calling `### TOAS:ASSISTANT` frontier → executes channel-native tools (once supported).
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
2. **D2. Durable history representation and projected prefix**: Channel turns
   are message events. Their parent comes from LCP against the channel's
   projected working transcript. A fresh-start channel begins with its
   custom system message and starts under the virtual root when no prefix
   matches. For a continuation through main history, the candidate
   projection includes the main prefix through the continuation point as
   ordered turns. LCP and inference use the same projected turn sequence.
   A matched prefix supplies the branch point. Channel
   metadata supplies scope and provenance. Default main views and alignment
   remain scoped to main turns.
3. **D3. Help ("down") context & skill/tool binding (Settled in principle)**: `help` starts blank (no main-thread turns) with a progressive-disclosure help reference; full progressive disclosure depends on channel-native tool calling (or future preemptive RAG). Channels should leave room in header syntax for optional `model=` / `skill:` overrides.
4. **D4. Meta ("up") encapsulation & inspection (Settled in principle)**: `meta` selects a projection of the parent lineage and encapsulates whatever that projection produces as its subject; `toas llm-input` projects the active open channel when the frontier is inside one. Specific selectable projection presets remain to be named.
5. **D5. Multi-channel & editing semantics**:
   - Closed stays sealed: main-thread `step` ignores closed `## TOAS:CHANNEL ...` blocks; editing/re-projecting an earlier channel requires explicitly unsealing it (dropping `## /TOAS:CHANNEL`) at the active frontier.
   - Multiple channels in one `session.md`: each `## TOAS:CHANNEL <kind>` block starts a new channel instance by default; continuing an earlier channel across intervening main turns uses an explicit `key=val` identifier on the header (e.g., `id=<channel_id>` / `continue=<channel_id>`).
   - **Decision before stepping:** choose how an open block declares its
     journal channel identity. The bounded first release could require an
     operator-authored `id=` for execution and keep anonymous blocks
     inspectable. Keeping anonymous blocks executable would require an
     explicit mechanism for the operator to adopt a stable generated ID
     in the transcript. An identical prefix, buffer position, or channel
     kind cannot by itself distinguish a new instance from a repeat step.
     Define the journal namespace, what reusing an ID in another buffer
     means, and how duplicate declarations are diagnosed. Include IDs whose
     heads moved to a sealed segment. The current hot-only writer can
     allocate a second root under the same ID after rollover. A head
     reference used across segments must identify its source.
   - **Decision after edits:** the authored turns must determine alignment
     within the chosen instance. A candidate is the unique longest
     matching prefix across that channel's heads. Confirm when a tied
     match can use a common append parent and when an ambiguous parent
     needs explicit selection before dispatch. The current writer's refusal of
     every multi-head channel prevents a normal follow-up after an edit.
     See the [frontier identity replay](261205-subchannel-frontier-targeting-for-step-and-llm-input.md#open-channel-identity-across-steps).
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
  3. `261205-subchannel-frontier-targeting-for-step-and-llm-input` (draft inspection landed; step awaits D5)
  4. `261205-help-and-meta-subchannel-projection-profiles` (blocked by 3)
  5. `261205-vim-syntax-and-folding-for-transcript-subchannels` (parser dependency landed)

## Out of Scope

- Implicitly leaking subchannel turns into the main thread's `llm-input`.
- Unifying with `261204-skill-delegated-isolated-inference` upfront before the subchannel projection seam is proven.

## Acceptance Criteria

1. The projections needed by the first affordances are specified, including
   their ordered turns for LCP and inference.
2. Follow-on implementation tasks are opened with clear ownership (`src/toas/transcript.py`, `src/toas/runtime/`, `src/toas/graph.py`) and test stories.
