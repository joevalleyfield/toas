Filed as: 261225-toas-lsp-rollover-continue
FKA:
AKA: toas lsp rollover; toas.continue; post-compaction rollover in helix
Legacy index:
Related: `261224-toas-lsp-transport-adapter`; `261224-toas-lsp-code-actions-step-here-and-flip-view`

keywords: feature, lsp, helix, rollover, compaction, continue, code-action

# Add post-compaction rollover (`toas.continue`) and `window/showDocument` to `toas lsp`

## Intent

Give Helix (and other LSP editors) a one-keystroke post-compaction session
rollover affordance matching Vim's `:ToasContinue` (`<leader>r`), both as a
direct `toas.continue` workspace command and as a context-aware `<space>a`
(`textDocument/codeAction`) action when an active compaction projection exists
at the frontier, switching the editor into the new successor transcript via
`window/showDocument`.

## Scope

1. Add `session_continue(session_path, accepted_name=None)` to `HostBridge` /
   `SubprocessHostBridge` (`src/toas/lsp/host_bridge.py`).
2. Register `toas.continue` in `LspServer` (`src/toas/lsp/server.py`):
   - Refuse with an error message if a run is currently active.
   - Run two-step `session_continue` (suggest → commit with `suggested_name`).
   - Open the created `successor_path` in the editor via `window/showDocument`
     (`takeFocus: true`).
3. Surface **`TOAS: Rollover to new session`** at the top of
   `textDocument/codeAction` (`src/toas/lsp/code_actions.py`) when at the
   transcript tail (`ge`) and `active_compaction_projection(events)` is present
   with no `continuation_blocker(events)`.
4. Document `<space>r` (`toas.continue`) and post-compaction `<space>a` in
   `docs/helix-lsp.md`.

## Acceptance Criteria

- [x] `toas.continue` runs `session_continue` (suggest + commit) and sends
      `window/showDocument` for the new `successor_path`.
- [x] `textDocument/codeAction` surfaces `TOAS: Rollover to new session` at the
      tail when an active compaction projection is present and unblocked.
- [x] Verified in real `hx 25.07.1` (switching buffer via `window/showDocument`)
      and full `./scripts/check.sh` passes at 100.00% coverage with zero new
      design-metric violations.
