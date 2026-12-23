Filed as: 261222-live-refresh-and-cursor-sync-for-vim-toasoutline
FKA:
AKA: live refresh and cursor sync for vim toasoutline
Legacy index:

keywords: active, feature, vim, outline, cursor-sync

Parent: `260823-intent-tail-focus-trace`
Related: `261222-intention-tail-outline-projection-and-vim-vsplit`

# Live refresh and cursor sync for Vim ToasOutline

## Intent

Keep an open `:ToasOutline` vsplit textually up to date on transcript edits/saves/step finalization and sync its highlighted row with the transcript window cursor.

## In Scope

- [x] Sync the open `:ToasOutline` window's highlighted row (`cursorline`) on `CursorMoved` / `CursorMovedI` in the transcript buffer, selecting the deepest matching item covering the cursor's line (zero subprocess cost).
- [x] Auto-refresh an open `:ToasOutline` buffer on `BufWritePost`, `InsertLeave`, debounced `TextChanged` (default 200ms via `g:toas_outline_debounce_ms`), and async run finalization (`s:toas_replace_run_region` / `s:toas_replace_run_region_with_canonical`).
- [x] Enable visual hanging-indent wrapping (`wrap`, `linebreak`, `breakindent`, `breakindentopt=list:-1`, `formatlistpat`) inside the `:ToasOutline` vsplit.
- [x] Real Vim test coverage in `tests/vim/outline_vsplit.vim` verifying both cursor-row tracking, automatic textual refresh when a new turn is added, and hanging-indent wrap options.

## Acceptance Criteria

1. Moving the cursor across turns in the transcript window moves the selected row in an open `:ToasOutline` vsplit without stealing focus.
2. Adding/editing turns (or finalizing a step) automatically updates an open `:ToasOutline` vsplit.
3. Full `./scripts/check.sh` passes.

## Implementation Evidence (2026-12-22)

- Real Vim verification (`tests/vim/test_outline_vsplit.py` + `tests/vim/outline_vsplit.vim`) confirmed `wrap` / `linebreak` / `breakindent` hanging-indent options, cursor-row tracking across turns including `Ctrl-U` with `matchaddpos("CursorLine", ...)` in the inactive outline window, and live textual refresh + cursor sync on new turn edits.
- Operator verified live in Vim after `:ToasReload` (without closing/reopening the outline split): hanging-indent wrapping and `Ctrl-U` cursor-following highlight work cleanly.
