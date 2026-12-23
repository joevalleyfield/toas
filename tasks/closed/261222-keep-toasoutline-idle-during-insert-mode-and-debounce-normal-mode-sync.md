Filed as: 261222-keep-toasoutline-idle-during-insert-mode-and-debounce-normal-mode-sync
FKA:
AKA: keep toasoutline idle during insert mode and debounce normal-mode sync
Legacy index:

keywords: active, bugfix, vim, outline, cursor-sync

Parent: `260823-intent-tail-focus-trace`
Related: `261222-live-refresh-and-cursor-sync-for-vim-toasoutline`

# Keep ToasOutline idle during Insert mode and debounce Normal-mode sync

## Intent

Keep `:ToasOutline` completely out of the way during Insert mode and active streaming runs, switch background refreshes to non-blocking `job_start()`, suppress `--N lines--` messages, and debounce Normal-mode cursor sync (150ms) and textual refresh (300ms).

## In Scope

- [x] Drop `CursorMovedI` and guard cursor sync + refresh with `mode() ==# 'n'` and `!s:toas_buf_has_active_run(bufnr)`.
- [x] Debounce `CursorMoved` cursor sync (`g:toas_outline_cursor_debounce_ms`, default `150` ms) and `InsertLeave` / `TextChanged` / post-finalization refresh (`g:toas_outline_debounce_ms`, default `300` ms).
- [x] Run background refreshes asynchronously via `job_start()` + `ch_sendraw` (stopping any superseded in-flight outline job), wrap buffer edits and `lcd!` in `silent!`, skip no-op rewrites, and drop bare `redraw` from `s:toas_outline_sync_cursor`.
- [x] Update `tests/vim/outline_vsplit.vim` to cover debounced Normal-mode cursor sync and async job refresh.

## Acceptance Criteria

1. Typing in Insert mode, pressing `<Esc>`, scrolling rapidly, and live assistant streaming remain smooth with no stray keys or `--N lines--` messages.
2. Outline cursor highlight and textual content stay synced once settled in Normal mode.
3. Full `./scripts/check.sh` passes.

## Implementation Evidence (2026-12-22)

- Real Vim tests (`tests/vim/test_outline_vsplit.py`, `tests/vim/test_run_marker_recovery.py`, `tests/vim/test_post_generation_viewport.py`) passed.
- Operator verified live in Vim after `:ToasReload` that scrolling, Insert mode, streaming, and 150ms Normal-mode cursor sync behave cleanly.
