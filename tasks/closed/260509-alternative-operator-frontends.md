Filed as: 490-alternative-operator-frontends-vscode-zed-antigravity-web
FKA: 490-alternative-operator-frontends-vscode-zed-antigravity-web
AKA: alternative frontends; vscode; zed; antigravity; web frontend
Legacy index: 490

keywords: surface, exploration, historical, frontend, usability

Related: `closed/260502-operator-api-seam-and-cli-thin-wrapper-migration-for-acceptance-e2e.md`; `closed/260509-daemon-self-shell-elimination-via-operator-api.md`; `closed/260509-command-stdout-streaming-to-vim-plugin.md`; `closed/261224-toas-lsp-transport-adapter.md`; `closed/261225-vscode-antigravity-ide-lsp-extension.md`; `closed/261225-vim-parallel-surfaces-and-control-plane-board.md`; `closed/261225-lsp-multi-uri-runs-and-editor-sidebar.md`; `open/260626-transcript-parallelism-design-pressures.md`

# Alternative Operator Frontends

Evaluate and stage a medium-horizon path for operator frontends beyond Vim, including VS Code, Antigravity, Helix, and/or Web surfaces.

## Why
Vim remains functional, but frontend diversity improves operator fit, reduces single-client coupling risk, and can surface protocol/runtime assumptions earlier.

## Horizon
Medium-term (resolved 2026-12-26 after shipping parallel Vim + LSP + VS Code/Antigravity frontends and live multi-transcript verification).

## Scope
In scope:
- define candidate frontend targets and baseline capability expectations
- identify integration seams (daemon/RPC/watch/session controls) that should remain client-agnostic
- run one bounded proof-of-concept or adapter spike for at least one non-Vim frontend
- document compare/contrast criteria against Vim baseline

Out of scope:
- replacing Vim immediately
- full feature parity across all frontends in one pass
- UI/branding redesign

## Frontend Evaluation & Disposition (2026-12-26)

| Candidate Target | Status / Disposition | Transport & Integration Seam | Parallelism & Board Support |
| --- | --- | --- | --- |
| **Vim** (`vim/plugin/toas.vim`, `vim/autoload/toas/board.vim`) | **Adopted (Client #1)** | Persistent stdio JSON channel to `toas host serve --stdio-json` (`step_async`, `stream_subscribe`, `cancel`, `session_continue`, `control_plane_snapshot`) | Per-buffer active runs, hidden-buffer finalization without mid-run churn, read-only `:ToasBoard` vsplit (`<CR>` jump, `s`, `c`, `d`, `r`, `q`) |
| **Helix / LSP editors** (`src/toas/lsp/*`, `docs/helix-lsp.md`) | **Adopted (LSP 3.17)** | Thin stdio LSP server wrapping per-`workdir` `SubprocessHostBridge` -> `toas host serve --stdio-json` | Multi-URI `_active_runs`, `$/progress`, `PrefixIndex` `inlayHint`/`hover`, `documentSymbol`, `codeAction`, `toas.board` plain-text summary |
| **VS Code / Antigravity IDE** (`vscode/*`) | **Adopted (Thin Extension)** | `vscode-languageclient` over `toas lsp` (`toas/controlPlaneSnapshot`, `toas/controlPlaneChanged`) | **TOAS Control Plane** sidebar TreeView (open, step, cancel, local seen/dismiss) + explicit `[uri]` command targeting |
| **Web frontend** | **Deferred** | Would reuse the same `toas host` RPC + `control_plane_snapshot` contract when needed | Explicitly deferred until a concrete browser-only operator workflow exists |

### Client-Agnostic Seam Requirements

All editor frontends share one runtime/host boundary without duplicating transcript semantics or sidecar files:
- `toas host serve --stdio-json` per workspace: owns `step_async` (accepting explicit `session_path` and optional in-memory `session_text`), 1-active-run-per-surface concurrency guard, `stream_subscribe`, two-stage `cancel`, `session_continue`, and read-only `control_plane_snapshot` over hot `events.jsonl`.
- Durable state remains append-only in `.toas/events.jsonl`; editor-local UI state (seen/dismissed terminal `run_id`s, open document shadows, active-buffer cursors) stays strictly client-local.

## Live Multi-Transcript Comparison (2026-12-26)

Verified end-to-end with concurrent runs on two transcripts (`A` and `B`) against real `toas host serve --stdio-json` (headless Vim + `toas.vim` and `LspServer` + `SubprocessHostBridge`), switching to `B`, editing mid-run, hiding/unloading/closing `A`, and returning to `A`:

| Dimension | Vim (`toas.vim` + `:ToasBoard`) | `toas lsp` / Helix / VS Code |
| --- | --- | --- |
| **Submitted text preservation (before start)** | Disk-first: `ToasStep` / `ToasStepAsync` runs `:write` when `&modified`, flushing unsaved edits to `.toas/*.md` before calling `step_async` with `session` path; inserting `## TOAS:RUN` dirties the buffer (`&modified == 1`). | Memory-first: `start_step` reads unsaved `DocumentState.text` and passes `session_text` in memory; `.toas/*.md` on disk stays untouched until the operator explicitly saves. |
| **Switching to B, editing B, returning to A** | With `set hidden`, A stays loaded in memory; mid-run streaming (`keep_markers == 1`) skips hidden windows (`bufwinid == -1`) and finalization updates A in memory on completion (`&modified == 1`, disk unchanged); `:ToasBoard` `<CR>` focuses A without clobbering (`if !&modified \| checktime`). | Inactive open tab A stays in `LspServer._docs`; `workspace/applyEdit` streams and finalizes into A's in-memory buffer while B is edited (leaving tab A dirty until saved). |
| **Mid-run edits above `## TOAS:RUN`** | Preserved in buffer above `## TOAS:RUN` during and after completion; if `telemetry` is `compact`/`comment`, final `## TOAS:ASSISTANT [...]` / `<!-- toas: ... -->` stamps remain embedded in the rendered block regardless of mid-run user edits. | Preserved in `doc.text` above `## TOAS:RUN` via versioned `workspace/applyEdit`. However, `PrefixIndex` loses prefix alignment at the edited user turn, dropping pending decorations mid-run and `inlayHint`/`hover` provenance on the completed `## TOAS:ASSISTANT` turn. |
| **Closing/unloading A before completion** | Under `set nohidden`, `:edit B` fails with `E37` because `## TOAS:RUN` dirtied A (`:ToasBoard` `<CR>` opens a `:split` instead). Explicit `:bunload! A` stops the Vim watcher (`!bufloaded`); `toas host` finishes to `events.jsonl` and `:ToasBoard` shows `ready`, while `.toas/a.md` on disk remains at pre-run saved text. | `textDocument/didClose` pops `LspServer._docs[uri]`; `stream_run` completes to `events.jsonl` and `control_plane_snapshot` shows `ready`, while `apply_versioned_edit` returns `"missing_anchor"`. Disk `.toas/a.md` lacks both unsaved submitted text and the assistant reply until rebuilt (`toas rebuild`). |
| **Result identification & Helix targeting** | Finalized turn headers / `<!-- toas: ... -->` stamps live directly in buffer text (when telemetry is enabled) and `:ToasBoard` marks terminal runs `(seen)` locally on `<CR>` jump or `d`. | `format_final_block` writes `## TOAS:ASSISTANT` (or `buf.projected` when non-empty) and `PrefixIndex` supplies `inlayHint` short IDs + `hover` provenance/reasoning when prefix matches. VS Code passes explicit `[uri]`; Helix relies on `_last_uri` (fixed in this cycle to also track `_DOCUMENT_METHODS` so buffer return without edits targets the viewed transcript). |

### Defects Found & Fixed During Live Verification

1. **Vim concurrent watcher frame-stealing (`vim/plugin/toas.vim`):** `s:toas_watch_pump_collect_ingress` drained the shared `s:toas_host_rx_buffer` into one run's `ingress_lines` and `s:toas_watch_pump_decode_phase` discarded unmatched frames (`PUMP_DROP_STALE`), starving a concurrent second run's `push_event`/`push_complete` frames so its buffer remained stuck at `## TOAS:RUN`. Fixed by routing unmatched frames to their owning active pump in `s:toas_watch_pump` and preserving non-push RPC frames back onto `s:toas_host_rx_buffer` (also preserved in `s:toas_local_host_subscribe_frames`).
2. **Vim hidden-buffer undo safety (`vim/plugin/toas.vim`):** Added `s:toas_break_undo(bufnr)` and guarded `s:toas_safe_undojoin(bufnr)` fallback `:buffer` switching on `mode() ==# 'n'` and `!(&modified && !&hidden)` so hidden finalization does not break `&undolevels` on the active buffer or switch buffers out of Insert mode.
3. **LSP Helix buffer-switch targeting (`src/toas/lsp/server.py`):** Updated `LspServer._last_uri` on `_DOCUMENT_METHODS` (`inlayHint`, `hover`, `documentSymbol`, `codeAction`) when `uri in self._docs`, so switching back to an open transcript without editing updates argument-less `toas.cancel` / `toas.step` / `toas.continue` targeting.

Remaining architectural/protocol gaps (non-clobbering disk re-hydration on mid-run `didClose`/unload, LSP `PrefixIndex` mid-run edit divergence, and LSP 3.17 focus-without-inspection) are recorded in `tasks/open/260626-transcript-parallelism-design-pressures.md`.

## Deliverables
- design & evaluation table above (candidate targets, client-agnostic `toas host` seam, live multi-transcript comparison)
- shipped non-Vim adapters: `src/toas/lsp/*`, `docs/helix-lsp.md`, `vscode/*`
- disposition: adopt Vim `:ToasBoard`, `toas lsp` / Helix, and VS Code / Antigravity sidebar; defer Web until a concrete consumer exists

## Done When
- [x] candidate frontends and seam requirements are explicit
- [x] non-Vim paths (`toas lsp` / Helix + VS Code / Antigravity) are shipped and exercised live against Vim baseline
- [x] bounded regressions uncovered in live multi-transcript testing are fixed and verified; remaining protocol gaps are recorded in `tasks/open/260626-transcript-parallelism-design-pressures.md`

## Release Note

Fixed concurrent Vim run frame-stealing across shared `toas host` channels, hardened Vim hidden-buffer undo finalization across active buffers, and updated `toas lsp` to track Helix buffer switches via document inspection requests for argument-less `toas.step` / `toas.cancel` / `toas.continue`.
