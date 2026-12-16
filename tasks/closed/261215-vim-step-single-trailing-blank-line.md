Filed as: 261215-vim-step-single-trailing-blank-line
FKA:
AKA: vim step trailing blank lines; canonicalized content trailing newline
Legacy index:

keywords: vim, ergonomics, stepping, canonicalization, whitespace

# End Vim step output with exactly one trailing blank line

## Intent

Ensure that after stepping in Vim (`:ToasStep` / `:ToasStepHere`), the buffer ends with exactly one blank line after the finalized/canonicalized content, so the operator can either step again directly with the next heading landing cleanly or press `o` at EOF to start typing.

## Operator scenario

Python's `render_transcript_blocks` emits POSIX text ending in `\n\n` (or `\n\n\n` when message or tool content ends with `\n`). In `vim/plugin/toas.vim`, `s:toas_render_run_body_lines` splits with `split(l:text, "\n", 1)`, turning those into 2–3 trailing empty buffer lines, whereas raw non-projected output or synchronous step fallbacks could leave 0 trailing blank lines.

## Acceptance criteria

- Finalized async step output (both canonical replacement and direct finalization without markers, plus failed replacement projections) ends with exactly one blank line in the Vim buffer regardless of whether the input has 0, 1, 2, or 3+ trailing newlines or whitespace-only trailing lines.
- Synchronous step fallbacks (`ToasStep` and `ToasStepHere`) also normalize appended output to end with exactly one blank line.
- Mid-run streaming renders (`keep_markers == 1`) and undo/viewport behavior remain intact.
- When the cursor is riding the closing run marker (`## /TOAS:RUN ...`) during streaming, finalizing lands the cursor on the trailing blank line at EOF (preserving the cursor screen row) rather than backing up to the second-to-last line.
- Headless Vim tests cover 0, 2, and 3+ trailing newlines, consecutive direct `:ToasStep` runs, cursor anchoring on the trailing blank line, failed replacement projections, and synchronous `:ToasStep` / `:ToasStepHere`.

## Resolution

Implemented in `vim/plugin/toas.vim` with headless Vim coverage in `tests/vim/step_trailing_blank_line.vim`, `tests/test_vim_step_trailing_blank_line.py`, `tests/vim/post_generation_canonicalization_viewport.vim`, and `tests/test_vim_plugin_local_host_projection_cases.py`:

- Added `s:toas_normalize_final_body_lines(lines)` to strip trailing blank/whitespace-only lines and append one trailing `''`, applied to finalized `s:toas_replace_run_region` (`keep_markers == 0`), `s:toas_replace_run_region_with_canonical` Phase 2, and synchronous `ToasStep` / `ToasStepHere` fallbacks.
- Switched finalized replacements from `'last_content'` to `'last_line'` and removed the unused `'last_content'` rewind loop in `s:toas_replace_buffer_region`, so riding the closing run marker lands on the trailing blank line while preserving the viewport screen row.
- Verified with live end-to-end `:ToasStep` inspection and `./scripts/check.sh`.
