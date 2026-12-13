# Investigate Vim result scrolling at end of turn

Filed as: 261212-vim-end-of-turn-scroll
FKA:
AKA: canonicalization viewport jump, output scrolls off screen
Legacy index:
keywords: surface, investigation, inception, usability, vim

The operator reports that end-of-turn canonicalization can scroll completed
output entirely above the viewport when the cursor is on the last line,
leaving that line at the top of the window. Reproduction is pending.
The result should stay visible when following a turn to completion.

Replay a bounded Vim run in a window shorter than its output, with the cursor
at the final line. Capture cursor line, first and last visible lines, and
the run region before and after streaming, final projection, and
canonicalization. Use those observations to locate the jump and specify
viewport behavior for cursor-following and scrolled-back operators.

## Reproduction & Resolution (2026-12-12)

Replayed in real Vim (`vim -u NONE -N -n`, 10×80 pty, `winheight=9`) calling `s:toas_replace_buffer_region` directly:

- **Before fix (`shrink_0_before` → `shrink_1_after`):** Replacing lines `5..34` (30 lines) with `5..19` (15 lines) while cursor sat at line 34 (`topline=26`, `w0=26`, `w$=34`) independently clamped both `lnum` and `topline` to `new_last=19`, leaving line 19 pinned at the top of the window (`w0=19, w$=19`) with the entire completed output scrolled above the viewport.
- **Root cause:** `vim/plugin/toas.vim:1763-1771` clamped `l:view.lnum` and `l:view.topline` separately to `l:new_last` (or `l:anchor_line` for `last_content`) without preserving the cursor's screen-row offset when `topline` was inside the replaced region.
- **Fix:** Capture `l:orig_lnum`, `l:orig_topline`, and `l:cursor_offset = max([0, l:orig_lnum - l:orig_topline])` before clamping. When `l:orig_topline < l:orig_lnum && l:view.topline >= l:view.lnum && l:orig_topline >= a:start && l:orig_topline <= a:end`, pull `l:view.topline` back to `max([1, l:view.lnum - l:cursor_offset])`.
- **After fix:**
  - `shrink` (30→15 lines): `lnum=19 topline=11 w0=11 w$=19` (all 9 lines visible).
  - `shrink` with trailing blanks (`last_content`): `lnum=19 topline=11 w0=11 w$=19 $=21`.
  - explicit `zt` (`orig_topline == orig_lnum`): `lnum=19 topline=19 w0=19 w$=19` (preserved).
  - scrolled back mid-region (`lnum=15 topline=10`): `lnum=15 topline=10 w0=10 w$=18` (preserved).
  - shrink shorter than window (`new_last=6`): `lnum=6 topline=1 w0=1 w$=6` (entire buffer visible).

## Public command verification (2026-12-12)

A real Vim terminal exercised `:ToasStep` and its watch timer with a
deterministic RPC fixture. The fixture streamed 40 lines before returning a
shorter terminal projection. The cursor followed the tail in a nine-row
window. Both revisions started completion at cursor line 51, with lines 43
through 51 visible. Before the fix (`c4de0ab2`), the cursor ended at line 17
with lines 17 through 18 visible, showing only the final answer line and a
blank. With the fix (`61ef4427`), the cursor ended at line 17 with lines 9
through 17 visible, showing answer lines 4 through 12. The projected buffer
and authored transcript bytes matched across both runs.

The [terminal regression](../../tests/vim/test_post_generation_viewport.py)
drives the same public command in a real Vim window. It verifies the
terminal projection, the on-disk authored transcript, and that the cursor
keeps its row in the window. The replay failed on the pre-fix plugin
with an offset of zero and passed on the fixed plugin with an offset of eight.
