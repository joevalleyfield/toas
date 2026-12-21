Filed as: 261111-state-transition-fluidity
FKA:
AKA: fluid state in/out; conversation<->state transition
Legacy index:

keywords: state-step, transition, transcript, fluidity, conversation, operator-ergonomics, design
Depends on:
Related: `260926-state-step-requirements` (state runtime family); `261111-toas-new-edit-sessions` (out-of-scope note pointed here)

# Fluid in/out of the STATE flow

Status: CLOSED; repeated round trips verified through fresh CLI processes.

## Objective

Make it possible to enter structured state from conversation and return with
a useful handoff, while preserving the operator's transcript and durable
history. The [entry and exit implementation](../closed/261203-state-episode-entry-and-exit.md)
covers the first round trip: inference-assisted or blank entry, operator
observation after model completion, and an explicit exit to conversation.

## Original motivation

Before `/state` shipped, reaching the separate state runtime required
hand-authoring a state marker. This task captured the demand for a deliberate
transition in both directions. The state runtime itself continues to be
owned by the state-step requirements family.

## The want (to be designed, not yet specified)

- Enter STATE from conversation: a deliberate, low-friction way to seed a
  state transcript from the current conversation context (not a blank
  marker the operator must hand-author).
- Exit STATE back to conversation: a way to return to the conversation
  flow with the state carried forward as context, rather than the state
  runtime terminating or the operator manually reconciling.
- Round-trip stability: moving in and out should not corrupt the durable
  transcript or the turn-namespace allocation (coordinate with
  `261111-result-turn-id-namespace-advance` if turn identity is affected).

## Out of Scope (this task)

- Rebuilding or unifying the separate state runtime itself. That is the
  `260926-state-step-requirements` family's concern and is explicitly
  deferred.
- Any seed-selection surface (`/prompt` covers message seeding; no
  `## TOAS:SEED`).

## Closure verification (2026-12-21)

Verified on baseline `42f4e925` with ten fresh `toas step --session` processes,
RPC disabled, and a deterministic loopback OpenAI-compatible endpoint. Each
returned turn was adopted into the working transcript. The first episode seeded
from the initial login-refresh conversation, completed, then accepted an operator
correction about the cookie path. Its next packet contained the correction and
the current auth state. `/done` emitted the corrected report. Ordinary conversation
resumed before a second `/state Fix logs` command.

The second seed request included the original conversation, corrected auth handoff,
and intervening chat. The second state packet contained only `goal: Fix logs` and
`context: log format`, with no first-episode inputs or state. It restarted at
`[[alpha]]`, advanced to `STATE/2`, and generated its own handoff. Both the state
request preview and final ordinary preview exactly matched the messages delivered
to the endpoint. The final request contained both episode handoffs, the initial
and intervening conversation, and the new summary request. All ten durable journal
snapshots preserved their predecessor byte-for-byte as a prefix, and every message
in the final journal had distinct identity and explicit parentage through the two
episodes. No consequential workflow defect was reproduced. The existing entry/exit
implementation fulfills the requirement, so no runtime or schema change is needed.

The spike notes below preserve design history.

## Spike Findings (2026-12-03)

Probed mixed transcripts (`USER` -> `ASSISTANT` -> `STATE`, and terminal
`STATE` -> `USER`) in an isolated scratch workspace (`state-fluidity-spike`):

- **Routing latch (`src/toas/cli_session_commands.py`)**: `run_step` routes to
  `_run_state_step` whenever *any* parsed turn has role `state` or
  `state-diff` (`state_turn_indices`). Appending `## TOAS:USER` after a
  terminal `STATE` turn (`outcome: complete`) still routes into
  `_run_state_step`, treating the `USER` turn as an observation and emitting
  another `STATE` turn (`outcome: complete`) rather than returning to normal
  conversation.
- **Mixed-turn graph/lineage already works**: `parse_transcript`,
  `reconcile_state_lineage`, and `materialize_state_turns`
  (`src/toas/runtime/state_step.py`) already accept `[user, assistant, state]`
  in one transcript and parent the `state` turn onto the existing
  conversation head.
- **Cold entry context**: Unless `--infer-from` is used,
  `_run_state_step_impl` builds the state-step packet (`instructions`,
  `observation`, `schema`, `state`, `tools`) without preceding `USER`/
  `ASSISTANT` turns, so entering state starts cold from whatever is authored
  in `state:`.
- **`STATE/1` / `STATE/2` holdover**: Even when starting with
  `## TOAS:STATE [[alpha]]`, `_run_state_step_impl` increments
  `state_number = prior_state_number + 1` and emits `## TOAS:STATE/2` (with
  `protocol: {ref: alpha}`) rather than advancing an ordinal/bracket handle.
  `render_transcript_marker` (`src/toas/transcript.py`) also still defaults
  `state` / `state-diff` to `## TOAS:STATE/1` / `## TOAS:STATE-DIFF/1`.

## Storyboard Sketch (2026-12-03)

Target shape is "transition tri-focals" over one append-only history:
1. **Normal prose**: standard append-only `USER` / `ASSISTANT` (cache-hot).
2. **Boundary-fluid**: enter `STATE` from conversation, work with structured
   state and trajectory control, then exit back to normal conversation.
3. **Pure state-step**: start in `STATE` (or `--pure`) for bounded
   state-only packets.

Sketch of the boundary-fluid seams:
- **Entry (`/state`)**: Operator command accepted from `## TOAS:USER` or
  `## TOAS:CONTROL` (modeled on `/compact`). Uses `prompts/state/...`
  templates with optional inference-assist seeding into `## TOAS:STATE [[alpha]]`
  (or `--blank` for manual authoring). Advance ordinal handles
  (`[[alpha]]` -> `[[bravo]]`) rather than `STATE/1` -> `STATE/2`.
- **Sticky state + LLM-facing projection axis**: `outcome: complete` is a
  model proposal, not an auto-exit; the operator stays in state mode until
  explicit exit so follow-up `USER` corrections keep iterating. LLM-facing
  context is a projection axis (`pure` state-only vs. `anchored` append-only
  for prefix caching, leaving the seam open for a future `windowed`/bounded
  middle ground).
- **Explicit exit (`/done` or `/chat`)**: Closes the active state episode and
  returns routing to normal conversation. Whether exit collapses the state
  episode inline or sets a `/compact`-style compaction anchor can be a flag
  or distinct verb, and remains reversible because `events.jsonl` retains
  the full pre-state and state lineage.

## Spike Round-Trip Findings & Decisions (2026-12-03, `/state` + `/done`)

Prototyped `/state` entry + `/done` exit in `state-fluidity-spike`:
- **`/state` + `/done` round-trip works structurally**: `/state <goal>` seeds
  `## TOAS:STATE [[alpha]]`, `/done` closes the episode with an `ASSISTANT`
  handoff turn, and subsequent `## TOAS:USER` turns route back to normal
  conversation.
- **`outcome: complete` short-circuits follow-up `USER` turns**: `step_state`
  currently checks `outcome == "complete"` before checking trailing user
  observations, returning `[COMPLETED] state goal completed` instead of
  continuing iteration when the operator disagrees with `complete`.
- **Non-standard roles leak into normal `chat_messages`**: Normal `run_step`
  currently forwards `state` and `control` roles directly in `chat_messages`,
  which risks endpoint rejection.
- **Decisions**:
  - `chat_messages` must map `role not in {"assistant", "user"}` into
    provider-safe `user`/`assistant` roles (e.g. `state` snapshots/context
    into `user` messages, `state-diff` transitions into `assistant` messages).
  - **Default `/done` episode collapse**: Because `working` is reconciled from
    parsed transcript turns (without `events.jsonl` `metadata`),
    `project_llm_input_from_messages` can collapse a closed episode
    structurally (`[/state ... state/state-diff ... /done]` -> `assistant`
    handoff turn), keeping post-exit `llm_input` free of repeated full-state
    YAML snapshots. An uncollapsed/inline view (if added later) should respect
    `STATE` (`user`) vs. `STATE-DIFF` (`assistant`) without duplicating
    superseded snapshots.
  - `/state` should support inference-assist seeding (similar to `/compact` /
    task-file drafting) to populate `## TOAS:STATE [[alpha]]` from preceding
    conversation context.
  - Verified end-to-end in `state-fluidity-spike` before teardown: `/state`
    inference-assist seed -> `STATE` steps (sticky across `outcome: complete`
    when `USER` follows without `/done`) -> `/done` handoff -> normal
    conversation with `projected llm_input`:
    `[pre-state user, pre-state assistant, handoff assistant, post-exit user]`.
  - **Response recovery & prose retention** (from 2026-12-04 dogfood):
    - Surface exact JSON parse/shape context (parsed keys + trailing
      unconsumed snippet or `JSONDecodeError` context) instead of generic
      validation errors so retries/operators can diagnose malformed JSON.
    - Retain leading assistant prose from state-step responses in the
      transcript while keeping pure state-mode packets free of it.

## Release Note

Repeated conversation-to-state round trips now have end-to-end verification, including operator corrections, separate episode state, and both handoffs in the next ordinary model request.
