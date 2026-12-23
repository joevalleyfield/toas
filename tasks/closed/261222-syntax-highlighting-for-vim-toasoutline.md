Filed as: 261222-syntax-highlighting-for-vim-toasoutline
FKA:
AKA: syntax highlighting for vim toasoutline
Legacy index:

keywords: active, feature, vim, outline, syntax

Parent: `260823-intent-tail-focus-trace`
Related: `261222-intention-tail-outline-projection-and-vim-vsplit`

# Syntax highlighting and file jumps for Vim ToasOutline

## Intent

Add `vim/syntax/toas_outline.vim` with theme-owned highlight links (dimmed bullets/handles, colored L1 headings, distinct code/tentative spans) and bind `gf` / `Ctrl-]` in `:ToasOutline` to open backticked `path[:line]` targets in a split without wiping the outline.

## In Scope

- [x] Add `vim/syntax/toas_outline.vim` linking `toasOutlineL1` (`Title`), `toasOutlineL3` / `toasOutlineBullet` / `toasOutlineHandle` / `toasOutlineEmpty` (`Comment`), `toasOutlineTentative` (`PreProc`), and `toasOutlineCode` (`Constant`).
- [x] Refresh open `toas_outline` syntax in `s:toas_reload_finish` (`:ToasReload`).
- [x] Map `gf` and `<C-]>` in `:ToasOutline` to `s:toas_outline_open_file()` to open backticked `path[:line]` (or `<cfile>`) in a split off the transcript window while keeping the outline open.
- [x] Extend `tests/vim/outline_vsplit.vim` to verify syntax groups (`toasOutlineBullet`, `toasOutlineL1`, `toasOutlineHandle`) and `Ctrl-]` opening `demo_target.txt:3` without wiping the outline.

## Acceptance Criteria

1. `:ToasOutline` applies `toas_outline` syntax with dimmed markers/handles and highlighted L1 headings, and refreshes on `:ToasReload`.
2. `gf` and `Ctrl-]` on a backticked `path[:line]` open the file in a split off the transcript window while keeping the outline intact.
3. Full `./scripts/check.sh` passes.

## Implementation Evidence (2026-12-22)

- Real Vim test (`tests/vim/test_outline_vsplit.py`) verified syntax highlight groups and `Ctrl-]` jumping to `demo_target.txt:3` while keeping the outline split open.
- Operator verified live in Vim.
