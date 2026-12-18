Filed as: 261218-place-cursor-on-toas-run-when-stepping-from-last-line-in-vim
FKA:
AKA: place cursor on /toas:run when stepping from last line in vim
Legacy index:

keywords: done, bugfix, vim

# Place cursor on /TOAS:RUN when stepping from last line in Vim

## Intent

Ensure invoking `ToasStep` (`<leader>s`) from the last line of the buffer places the cursor on the inserted `## /TOAS:RUN` marker so live streaming scrolls automatically without an extra `G`, while preserving cursor position when stepping from earlier lines.

## Context & Motivation

Between normalizing finalized step output to a single trailing blank line and anchoring streaming/canonicalization updates on `## /TOAS:RUN`, `s:toas_insert_run_region` still restored the pre-insert `winsaveview()`, leaving the cursor on the previous last line. Operators had to press `G` once more after `\s` to land on `## /TOAS:RUN` and start auto-scrolling. Additionally, `s:toas_relabel_run_region` omitted the `'last_line'` end-anchor when replacing the pending region with the real run region.

## In Scope

- [x] Advance the cursor to the inserted `## /TOAS:RUN` line in `s:toas_insert_run_region` when inserting at the end of the buffer with the cursor on the last line.
- [x] Pass `'last_line'` in `s:toas_relabel_run_region` so relabeling never drops the cursor off `## /TOAS:RUN`.
- [x] Verify interactive Vim scrolling, trailing-blank-line follow-on `<leader>s`, and non-last-line cursor preservation in tests.

## Acceptance Criteria

1. Invoking `<leader>s` / `ToasStep` from the last line places the cursor directly on `## /TOAS:RUN <run_id>` and scrolls automatically as streaming output arrives without an extra `G`.
2. Invoking `ToasStep` from an earlier line preserves the cursor position.
3. Full `./scripts/check.sh` passes.
