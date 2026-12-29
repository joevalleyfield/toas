Filed as: 260627-history-affordances-semantic-restaging
FKA:
AKA: history affordances white paper; semantic restaging; refresh prior exploration; replay naming critique
Legacy index:

keywords: docs, exploration, inception, research, transcript, projection, history, naming

Parent: `260614-architecture-follow-through-coordination`
Related: `260626-transcript-parallelism-design-pressures`; `260524-exploratory-work-representation-model`; `261228-replay-executed-status-and-dry-run-preview`; `261228-named-turn-run-stage-and-view-cycling`; `261228-retire-interactive-replay-and-queue`

# History Affordances And Semantic Restaging

## Current Reality

TOAS already has durable graph history, projection, branching through
transcript divergence, historical `/replay`, and frontier `/extract`, `/stage`,
and `/run`. What it lacks is an adopted product model distinguishing
**restaging historical intent into an editable turn** from **re-running a prior
call immediately**.

### Verified Surface Comparison (2026-12-28)

Probes in disposable workspaces after a file changed (`note.txt` from
`version 1` to `version 2`) with an intervening user/assistant turn established:

1. **Scope and lane coverage:**
   - `/extract` (and `/stage` / `/run`) inspect only the **latest** prior
     assistant message (`_latest_assistant_target`). Once any follow-up
     assistant reply occurs, `/extract` fails (`latest assistant message has no
     extractable callable intent`), even though it supports all modern lanes
     (`yaml`, `json exec`, `bash exec`, `python exec`, `write`/`replace`).
   - `/replay` walks all prior messages across intervening turns, but
     `_collect_replay_candidates` only detects YAML tool plans and
     `assistant_loose_command` (`json exec`, `bash exec`, `python exec`, and
     `write`/`replace` fences report `no replayable callable messages found`).
2. **Inspection & editability before execution:**
   - `/extract <index>` emits an editable `## TOAS:USER` fence (in both `USER`
     and `CONTROL` lanes) that the operator can inspect and edit before stepping.
   - `/replay --dry-run` and `/replay --index #rN --dry-run` (fixed in
     [261228-replay-executed-status-and-dry-run-preview](../closed/261228-replay-executed-status-and-dry-run-preview.md))
     preview concrete YAML operations, execution status, and `--force` need
     read-only, but `/replay` has no mode to emit an editable turn instead of
     executing immediately.
3. **Result distinction & model-input visibility (`USER` vs `CONTROL`, text vs native):**
   - Rerunning via `/replay --index #r1 --force` executes in current cwd/workspace
     and appends a fresh `tool_request` + `tool_result` against the original
     target message ID (`related_to`), keeping `version 1` and `version 2`
     distinct in `events.jsonl` and `session.md` (`block_id=ib_17dbbb3073b788de`
     vs `ib_d3bc7fb5491c35c1`).
   - In `## TOAS:USER`, the emitted `### RESULT` turn is visible to the model in
     `toas llm-input --envelope` once materialized by a subsequent step (before
     that step, only `/replay --index #r1 --force` is in `events.jsonl`).
   - In `## TOAS:CONTROL`, `project_llm_input_from_messages` skips all `control`
     turns, so even after appending the `### RESULT` block and stepping a
     follow-up user turn, the refreshed observation never enters `llm-input --envelope`.
   - Under `native` capability advertisement (`project_native_tool_results`),
     only the first round-trip correlates under the original `tool_call` IDs;
     later replayed results remain in transcript order for ordinary projection.

## Desired Reality

TOAS should distinguish substrate mechanics from operator-facing history jobs:

- **Restage intent** (copy/adapt a prior call into a new editable frontier turn
  before stepping) vs **re-run now** (immediate execution with current cwd/policy).
- **Prior observation vs refreshed observation** with explicit control over
  whether a refreshed control-lane observation is promoted into model context.

## Operator Decision (2026-12-28)

The operator rejected `/replay` as an interactive verb ("not legacy or compat;
send it to the landfill") and selected **transcript `gosub` over named turns**
using the existing `/run`, `/stage`, and view-cycling surfaces:

1. **Named-turn `/run` and `/stage` + view-cycling**
   ([261228-named-turn-run-stage-and-view-cycling](../closed/261228-named-turn-run-stage-and-view-cycling.md)):
   extend `/run` and `/stage` selectors with an optional turn handle prefix
   (e.g. `/run bravo.p1`, `/run bravo.p1.o2 --bounded`, `/stage bravo.p1`, or
   bare `/run bravo`), matching the `bravo.p1.o1` addresses already stamped on
   `### RESULT` headers. Extend `<space>a` (LSP) and `:ToasFlipView` (Vim) to
   cycle views on a `## TOAS:USER` `/run` turn (mirroring the existing
   `resolve_disallow_context` precedent) so an operator can flip between `/run`,
   `--bounded`, and materialized editable views (`mixed`, `yaml`, `json`,
   `python`, `diff`) before stepping.
2. **Retire interactive `/replay` and `/queue`**
   ([261228-retire-interactive-replay-and-queue](../closed/261228-retire-interactive-replay-and-queue.md)):
   delete interactive `/replay` and replay `/queue` once named-turn `/run` and
   `/stage` land, keeping `toas replay-script` (harness playback) and `/heal`
   intact.

## Exit Evidence

- Verified cross-lane comparison and operator decision recorded above.
- Implementation follow-ons landed and closed:
  - [261228-named-turn-run-stage-and-view-cycling](../closed/261228-named-turn-run-stage-and-view-cycling.md) (`qpwmmzpm`)
  - [261228-retire-interactive-replay-and-queue](../closed/261228-retire-interactive-replay-and-queue.md) (`rkonzyol`)
- Operator confirmed the named-turn `/run`, `/stage`, and view-cycling workflow
  on 2026-12-28 (retiring the informal `gosub` nickname).

## Release Note

none
