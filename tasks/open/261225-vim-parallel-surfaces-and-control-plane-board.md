Filed as: 261225-vim-parallel-surfaces-and-control-plane-board
FKA:
AKA: vim parallel surfaces and control-plane board
Legacy index:

keywords: follow-on, feature, surface, implementation, usability, vim, async, transport

Parent: `260626-transcript-parallelism-design-pressures`
Depends on: `261225-control-plane-snapshot-and-per-surface-concurrency`
Blocked by: `261225-control-plane-snapshot-and-per-surface-concurrency`

# Vim Parallel Surfaces and Control-Plane Board

## Intent

Make Vim (client #1) a parallel multi-surface client over the workspace `toas host`: replace the single global active-run bottleneck with per-surface tracking, keep non-visible surfaces disk-first, and add a non-disruptive read-only control-plane vsplit backed by `control_plane_snapshot`.

## Context & Motivation

`vim/plugin/toas.vim` already talks directly to `toas host serve --stdio-json` over `s:toas_host_channel` and keys `s:toas_watch_pump` by `run_id`, but still gates runs on a single global `g:toas_active_run_id`. Once Slice 1 (`261225-control-plane-snapshot-and-per-surface-concurrency`) lands, Vim can drive multiple `.toas/*.md` buffers concurrently and surface their status in a lightweight board split.

## Initial Scope (to refine after Slice 1)

- [ ] Replace global `g:toas_active_run_id` with per-buffer / per-`session_path` active run tracking.
- [ ] Stream live deltas only into currently visible windows; let hidden/background surfaces complete straight to disk and reload on open/focus.
- [ ] Add a read-only control-plane vsplit (`:ToasBoard`) rendered from `control_plane_snapshot` (3-tier layout: attention, active, muted ready/idle).
- [ ] Refresh visible board/outline surfaces reactively on coarse state transitions without stealing focus, moving cursors, or interrupting insert mode.
- [ ] Support jump (`<CR>`), step, cancel, and local seen/dismissed tracking for terminal `run_id`s.

## Out of Scope

- Same-buffer multi-run multiplexing or auto-spawning a new surface/channel on branch.
- `toas lsp` / VS Code / Helix changes (`261225-lsp-multi-uri-runs-and-editor-sidebar`).

## Acceptance Criteria

1. Two open `.toas/*.md` buffers in Vim can run concurrently against one workspace `toas host`; background buffers finish cleanly to disk without hidden-buffer streaming glitches.
2. Visible control-plane vsplit updates non-disruptively and supports jumping to, stepping, and cancelling surfaces.
