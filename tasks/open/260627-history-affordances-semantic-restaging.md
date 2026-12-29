Filed as: 260627-history-affordances-semantic-restaging
FKA:
AKA: history affordances white paper; semantic restaging; refresh prior exploration; replay naming critique
Legacy index:

keywords: docs, exploration, inception, research, transcript, projection, history, naming

Parent: `260614-architecture-follow-through-coordination`
Related: `260626-transcript-parallelism-design-pressures`; `260524-exploratory-work-representation-model`; `261228-replay-executed-status-and-dry-run-preview`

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

## Bounded Follow-On Design Proposals (Operator Decisions Needed)

1. **Restaging historical intent across intervening turns:**
   - *Option A:* Add `/replay --index #rN --restage` (or `--stage`) to emit an
     editable `## TOAS:USER` callable block instead of executing immediately,
     preserving `/replay`'s cross-turn indexing.
   - *Option B:* Widen `/extract` with an optional message index/range selector
     while keeping `/replay` strictly for immediate execution.
2. **Modern callable-lane parity in `/replay`:**
   - Expand `_collect_replay_candidates` beyond YAML + loose commands to reuse
     candidate extraction for `json exec`, `bash exec`, `python exec`, and
     `write`/`replace` fences (deciding whether `write`/`replace` remain
     force-gated just like YAML plans).
3. **Model-context visibility for `TOAS:CONTROL` refreshed observations:**
   - Keep `TOAS:CONTROL` hidden from `llm-input` by default, and decide whether
     control-lane `/replay` (or a restage flow) needs an explicit projection
     flag (e.g., emitting a `## TOAS:USER` observation or restaged turn) when the
     operator wants the model to see refreshed state.

## Exit Evidence

- Verified cross-lane comparison recorded above; immediate `/replay`
  `already_executed_indices` and `--dry-run` inspection defects closed under
  `261228-replay-executed-status-and-dry-run-preview`.
- Remaining exit criterion: operator decision on Proposals 1–3 above to promote
  concrete implementation follow-ons.
