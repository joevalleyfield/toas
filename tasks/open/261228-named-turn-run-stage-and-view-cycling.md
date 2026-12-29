Filed as: 261228-named-turn-run-stage-and-view-cycling
FKA:
AKA: transcript gosub; named turn run; named turn stage; flip view on staged user run
Legacy index:

keywords: runtime, implementation, active, usability, transcript, projection, surface

Parent: `260627-history-affordances-semantic-restaging`
Blocks: `261228-retire-interactive-replay-and-queue`

# Named-Turn `/run`, `/stage`, And View Cycling

## Intent

Let an operator run, stage, or flip views on callable plans from any named
prior turn in the transcript (transcript `gosub`), not just the latest
assistant turn—reusing the existing turn handles (`bravo.p1.o1`) and `/run` /
`/stage` / view-cycling surfaces without adding a new command verb.

## Scope

1. **Turn-addressed `/run` and `/stage` selectors**
   ([source_reference_operations.py](../../src/toas/runtime/source_reference_operations.py)):
   - Extend selector parsing to accept an optional turn-handle prefix before
     plan/op selectors, matching `### RESULT [bravo.p1.o1 ...]` addressing:
     - `/run <turn>` (all plans in that turn)
     - `/run <turn>.pN`, `/run <turn>.pN..`, `/run <turn>.pN.oM`,
       `/run <turn>.pN.oM..`, `/run <turn>.oM`, `/run <turn>.oM..`
     - `--bounded` preserved identically for named-turn `/run` (including
       editable retry and promoted remainders)
     - `/stage <turn>[.<selector>]` emitting a `## TOAS:USER` `/run <turn>[.<selector>]`
       reference
   - Preserve existing unqualified `/run pN` and `/stage pN` behavior (targeting
     the latest prior assistant turn).
   - Resolve named turns across the working transcript (using the same
     deterministic turn-handle allocation as `step_telemetry.py`, plus clear
     error diagnostics when a turn handle is unknown or has no callable plans).
   - Work across every callable lane `/run` already supports (`yaml`,
     `json exec`, `bash exec`, `python exec`, `write`/`replace`) and preserve
     `TOAS:CONTROL /run` → `## TOAS:USER` result projection so refreshed
     observations stay visible to `toas llm-input`.
2. **View-cycling on `## TOAS:USER` `/run` turns**
   ([staged_call_views.py](../../src/toas/runtime/staged_call_views.py),
   [code_actions.py](../../src/toas/lsp/code_actions.py), and Vim `:ToasFlipView`):
   - Mirror the existing `resolve_disallow_context` precedent on `## TOAS:USER`
     turns so `<space>a` (LSP) and `:ToasFlipView` (Vim) recognize a
     `## TOAS:USER` turn in any flippable form: `/run [turn][.<sel>]`
     (including bare `/run`), `/run [turn][.<sel>] --bounded`, or any
     materialized `STAGED_CALL_VIEWS` form (`json`, `python`, `mixed`, `yaml`,
     `diff`).
   - Pick up the cycle from whichever recognized form is currently written in
     the turn, even after the operator edits it:
     - Editing a materialized view (e.g. tweaking arguments in `yaml` or `mixed`)
       continues cycling across the materialized forms (`json`, `python`,
       `mixed`, `yaml`, `diff`) using the edited plan; snap-back to `/run ...` /
       `--bounded` is offered only while the plan still matches the referenced
       turn (or when the turn is written as `/run ...`).
     - Replacing an edited turn with bare `/run` (or `/run <turn>[.<sel>]`)
       reverts to the clean referenced plan and re-enters the full view cycle
       without needing separate revert state.
3. **Docs & help:**
   - Update `docs/capabilities.md`, `README.md` (if needed), and `/help` usage
     strings for `/run` and `/stage`.

## Acceptance Criteria

- In a disposable workspace where `bravo` ran `read_file` (or `bash exec` /
  `json exec`) and later turns intervened before the file changed:
  - Stepping `## TOAS:CONTROL /run bravo.p1` executes `bravo.p1` against the
    updated file and projects `### RESULT` under `## TOAS:USER` with a distinct
    `block_id` visible in `toas llm-input --envelope`.
  - Stepping `## TOAS:CONTROL /stage bravo.p1` emits `## TOAS:USER` with
    `/run bravo.p1`.
  - Running `toas flip-view` / LSP `textDocument/codeAction` / Vim
    `:ToasFlipView` on that `## TOAS:USER` `/run bravo.p1` turn cycles through
    `--bounded` and materialized editable views, snaps back when unchanged, and
    if edited into any recognized flippable form picks up the cycle from the
    edited form/plan.
- Public CLI, LSP, and runtime unit tests pass with `100.00%` coverage under
  `./scripts/check.sh`.
