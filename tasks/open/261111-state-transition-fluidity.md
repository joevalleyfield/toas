Filed as: 261111-state-transition-fluidity
FKA:
AKA: fluid state in/out; conversation<->state transition
Legacy index:

keywords: state-step, transition, transcript, fluidity, conversation, operator-ergonomics, design
Depends on:
Related: `260926-state-step-requirements` (state runtime family); `261111-toas-new-edit-sessions` (out-of-scope note pointed here)

# Fluid in/out of the STATE flow

Status: OPEN; design/intent capture, deferred implementation

## Objective

Capture the operator's want to move between the conversation flow and the
STATE flow fluidly -- entering a state transcript and returning to
conversation without hand-editing `## TOAS:STATE/1` markers or manually
re-deriving state. This is a design/intent capture; implementation is
deferred until the underlying state runtime is in a shape the operator is
comfortable with.

## Context / Why deferred

- State mode is a SEPARATE runtime reached by transcript content (a
  `## TOAS:STATE/1` / `## TOAS:STATE-DIFF/1` turn routes to
  `_run_state_step` in `src/toas/cli_session_commands.py`), not by config.
  An empty session file cannot reach it without a hand-typed marker.
- The operator dislikes that state is a separate runtime and is "not in a
  position to fix it just yet." So the fluid-transition work is parked:
  building a transition surface on top of a runtime that is itself
  unsatisfactory would be premature.
- The "how do I start a state transcript" question is now documented
  knowledge (hand-type the first `## TOAS:STATE/1` turn); it is not the
  open problem. The open problem is the *fluidity* of moving in and out.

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

## Next step (when unblocked)

- Spike the state runtime's current enter/exit contract (what a state turn
  requires, what it emits on terminal) to define the minimal transition
  surface, THEN specify. Keep this task as the design owner; open narrow
  implementation follow-ons once the state runtime is stable enough to
  build on.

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
