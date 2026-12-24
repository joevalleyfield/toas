Filed as: 261224-toas-lsp-code-actions-step-here-and-flip-view
FKA:
AKA: toas lsp codeAction; toas stepHere; helix flip-view code action
Legacy index:
Related: `261224-toas-lsp-transport-adapter`; `261224-toas-lsp-frontier-stage-and-surface-progress`

keywords: feature, lsp, helix, code-action, flip-view, step-here

# Add `textDocument/codeAction` (`toas.stepHere` and in-place `flip-view`) to `toas lsp`

## Intent

Expose context-aware LSP `textDocument/codeAction` (`<space>a` in Helix) from
`toas lsp` so operators can:
1. Flip staged `USER` disallow frontiers (`/run`, `/shell add ...` →
   `grant-session`, `grant-workspace`, `edit`, `run`, `bounded`) and staged
   `ASSISTANT` tool-call turns (`python`, `mixed`, `diff`, `json`, `yaml`,
   `original`) in-place on the live unsaved buffer without `:w`, selection, or
   `:pipe`.
2. Branch/step from the cursor line (`toas.stepHere`, Helix equivalent of
   Vim's `\S` / `ToasStepHere`) by sending `lines[:cursor_line + 1]` as
   `session_text` to `step_async` and inserting `## TOAS:RUN` right after the
   cursor line above the untouched tail.

## Ordering

- **Mid-transcript (lines exist below cursor):** `TOAS: Step here` first,
  followed by any applicable `TOAS: Flip view -> ...` actions for the cursor's
  turn.
- **At tail (`ge`):** `TOAS: Flip view -> next (...)` and specific view
  choices first when on a flippable turn (falling back to `TOAS: Step here`
  otherwise).

## Acceptance Criteria

- [x] `initialize` advertises `codeActionProvider: true` and `toas.stepHere`.
- [x] `textDocument/codeAction` returns direct `WorkspaceEdit` flip-view
      actions for staged disallow `USER` turns and staged tool `ASSISTANT`
      turns, plus `toas.stepHere` command actions with `[uri, cursor_line]`.
- [x] `toas.stepHere` slices `session_text` at `cursor_line`, inserts
      `## TOAS:RUN <run_id>` immediately after `cursor_line`, and preserves
      all trailing lines below it verbatim.
- [x] Verified in real `hx 25.07.1` and full `./scripts/check.sh` passes at
      100.00% coverage with zero new design-metric violations.
