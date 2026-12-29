Filed as: 261228-named-turn-run-stage-and-view-cycling
FKA:
AKA: transcript gosub; named turn run; named turn stage; flip view on staged user run
Legacy index:

keywords: runtime, implementation, historical, usability, transcript, projection, surface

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

## Completion evidence

Verified in disposable workspaces with the installed CLI. `/run bravo.p1`
refreshed `note.txt` from version 1 to version 2. Both `bravo.p1.o1`
observations reached `toas llm-input --envelope` with separate block IDs
`ib_17dbbb3073b788de` and `ib_d3bc7fb5491c35c1`. The command request retained
the executing turn and the selected assistant's message ID and selectors.
Compact numeric role-partitioned telemetry selected `a1.p1` with the same result.

`/stage bravo.p1.o2` emitted the exact user reference. Fresh CLI processes,
Vim `:ToasFlipView` and LSP `textDocument/codeAction` cycled through editable
views. Changing the path to `edited.txt` read the new file. Neither the
unselected operation nor the later shell command ran. Keeping the visible
`Editing /run ... (view)` heading preserves the selection and authority.
`original` restores the exact command while the visible plan still matches.
Replacing the entire body with an independent plan cycles its materialized
forms without inferring a source.

Bounded references and edited views rejected `cwd=..`. A selected JSON plan
stopped on its failed read, then executed only the edited retry and
`/run bravo.p1.o3 --bounded`. The side-effect log contained exactly `ab`.
Loopback native calls correlated the original observation with the provider
call ID and left the later refresh in ordinary user text. The probes verified
append-only journal writes and preserved the submitted transcript.

The full project check passed with 100% coverage. The parent remains open
for operator confirmation and the separate replay retirement task.

## Release Note

Use `/stage bravo.p1` to review a prior assistant plan in the CLI, Vim or LSP,
or `/run bravo.p1` to refresh it against the current workspace. Editable
views retain the selection and `--bounded` authority across conversions.
