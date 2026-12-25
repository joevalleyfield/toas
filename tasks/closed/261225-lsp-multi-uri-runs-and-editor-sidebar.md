Filed as: 261225-lsp-multi-uri-runs-and-editor-sidebar
FKA:
AKA: lsp multi-uri runs and editor sidebar
Legacy index:

keywords: follow-on, feature, surface, implementation, usability, transport, async

Parent: `260626-transcript-parallelism-design-pressures`
Depends on: `261225-control-plane-snapshot-and-per-surface-concurrency`
Related: `261225-vim-parallel-surfaces-and-control-plane-board`

# LSP Multi-URI Runs and Editor Sidebar

## Intent

Remove the single-run bottleneck in `toas lsp` (`LspServer._active_run`), key `SubprocessHostBridge` by `workdir`, make `toas.cancel` and `toas.continue` URI-targeted, and expose the host's `control_plane_snapshot` to VS Code / Antigravity IDE (sidebar) and Helix while keeping `src/toas/lsp/` a thin transport adapter.

## Context & Motivation

`src/toas/lsp/server.py` currently holds a single `self._active_run: _ActiveRun | None` and `src/toas/lsp/host_bridge.py` pins one `self._workdir` on the first opened file. Once Slice 1 (`261225-control-plane-snapshot-and-per-surface-concurrency`) establishes the runtime/host snapshot and per-surface concurrency guard, `toas lsp` and `vscode/` can mirror the same contract cleanly.

## Initial Scope (to refine after Slice 1)

- [x] Replace `LspServer._active_run` with per-URI `_active_runs: dict[str, _ActiveRun]` (1 active run per URI, concurrent across URIs).
- [x] Key `SubprocessHostBridge` hosts by resolved `workdir` (one `toas host` per workspace).
- [x] Make `toas.cancel` and `toas.continue` target the specified/active URI instead of blocking globally.
- [x] Expose `control_plane_snapshot` (and coarse update notifications) to `vscode/` sidebar TreeView and LSP clients (Helix) without moving semantic joins into `src/toas/lsp/`.

## Progress

- 2026-12-25: Implemented Slice 3 (`src/toas/lsp/server.py`, `src/toas/lsp/stream_runner.py`, `src/toas/lsp/host_bridge.py`, `src/toas/lsp/board.py`, `vscode/package.json`, `vscode/extension.js`, `vscode/media/toas.svg`, `vscode/test_extension.js`, `docs/helix-lsp.md`, `vscode/README.md`, `docs/capabilities.md`, `tests/test_lsp_adapter.py`). Verified 100.00% `toas.lsp` coverage, Node extension harness, live `toas lsp` board smoke, and full `./scripts/check.sh` gate.

## Release Note

Added multi-URI concurrent runs and per-workspace `toas host` management in `toas lsp`, URI-targeted `toas.cancel` / `toas.continue`, `toas/controlPlaneSnapshot`, `toas/controlPlaneChanged`, `toas.board`, and a thin VS Code / Antigravity **TOAS Control Plane** sidebar TreeView.

## Out of Scope

- Vim plugin changes (`261225-vim-parallel-surfaces-and-control-plane-board`).
- Same-buffer multi-run multiplexing or branch-to-channel spawning.

## Acceptance Criteria

1. Multiple open `.toas/*.md` URIs stream concurrently in `toas lsp` with URI-scoped cancel/continue and per-workspace host isolation.
2. VS Code / Antigravity sidebar renders the host `control_plane_snapshot` as a thin view (open, step, cancel, local seen/dismissed tracking) with no durable sidecar state.
