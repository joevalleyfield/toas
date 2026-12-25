Filed as: 261225-vim-parallel-surfaces-and-control-plane-board
FKA:
AKA: vim parallel surfaces and control-plane board
Legacy index:

keywords: follow-on, feature, surface, implementation, usability, vim, async, transport

Parent: `260626-transcript-parallelism-design-pressures`
Depends on: `261225-control-plane-snapshot-and-per-surface-concurrency`

# Vim Parallel Surfaces and Control-Plane Board

## Intent

Make Vim (client #1) a parallel multi-surface client over the workspace `toas host`: replace the single global active-run bottleneck with per-surface tracking, keep non-visible surfaces disk-first, and add a non-disruptive read-only control-plane vsplit backed by `control_plane_snapshot`.

## Context & Motivation

`vim/plugin/toas.vim` already talks directly to `toas host serve --stdio-json` over `s:toas_host_channel` and keys `s:toas_watch_pump` by `run_id`, but still gates runs on a single global `g:toas_active_run_id`. Once Slice 1 (`261225-control-plane-snapshot-and-per-surface-concurrency`) lands, Vim can drive multiple `.toas/*.md` buffers concurrently and surface their status in a lightweight board split.

## Initial Scope (to refine after Slice 1)

- [x] Replace global `g:toas_active_run_id` gating in `ToasCancel` / `ToasContinue` / `ToasStepAsync` with per-buffer active run tracking (`s:toas_active_run_for_buf(bufnr)`) and explicit `session_path` propagation.
- [x] Stream live mid-run deltas (`keep_markers == 1`) only into currently visible windows (`bufwinid(bufnr) != -1`), keeping hidden/background buffers free of mid-run streaming churn while finalizing cleanly on completion and reloading on jump (`<CR>`).
- [x] Add a read-only control-plane vsplit (`:ToasBoard` via `vim/autoload/toas/board.vim` + `vim/syntax/toas_board.vim`) rendered from `control_plane_snapshot` (with `toas board --json` fallback) in the 3-tier layout (`!` attention, `▸` active, muted `ready`/`idle`).
- [x] Refresh visible `:ToasBoard` splits reactively on coarse run transitions without stealing focus, moving cursors, or interrupting insert mode (deferred via `InsertLeave` when not in normal mode, guarded behind `exists('*toas#board#...')`).
- [x] Support jump (`<CR>`), step (`s`), cancel (`c`), refresh (`r`), close (`q`), and client-local seen/dismissed tracking (`d` / jump) for terminal `run_id`s.

## Progress

- 2026-12-25: Implemented Slice 2 (`vim/autoload/toas/board.vim`, `vim/syntax/toas_board.vim`, `vim/plugin/toas.vim`, `tests/vim/board_vsplit.vim`, `tests/vim/test_control_plane_board.py`). Verified with `tests/vim` (`8 passed, 1 skipped`), `tests/test_vim*.py` (`93 passed`), `ruff`, `mypy`, and `check_metrics.py`.

## Release Note

Added Vim parallel surface tracking (buffer-scoped cancel/continue, disk-first hidden buffers with no mid-run hidden streaming) and a non-disruptive read-only `:ToasBoard` control-plane vsplit backed by `control_plane_snapshot`.

## Out of Scope

- Same-buffer multi-run multiplexing or auto-spawning a new surface/channel on branch.
- `toas lsp` / VS Code / Helix changes (`261225-lsp-multi-uri-runs-and-editor-sidebar`).

## Acceptance Criteria

1. Two open `.toas/*.md` buffers in Vim can run concurrently against one workspace `toas host`; background buffers finish cleanly to disk without hidden-buffer streaming glitches.
2. Visible control-plane vsplit updates non-disruptively and supports jumping to, stepping, and cancelling surfaces.
