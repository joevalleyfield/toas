Filed as: 261222-protect-and-recover-vim-run-streaming-markers
FKA:
AKA: protect and recover vim run streaming markers
Legacy index:

keywords: active, bugfix, vim, streaming, recovery, markers

# Protect and recover Vim RUN streaming markers

## Intent

Prevent accidental edits like `\ss` from breaking live Vim streaming by snapping damaged RUN marker `InsertEnter` back to Normal mode, tolerating and repairing damaged markers in `s:toas_find_run_region`, and adding `:ToasRecover` to reattach to an active or completed run.

## Context & Motivation

When stepping from the bottom of `session.md`, `s:toas_insert_run_region` parks the cursor at column 0 of `## /TOAS:RUN <run_id>`. A double-tapped `\ss` sends the second `s` to Vim's normal-mode `substitute`, deleting `#` and entering Insert mode. On the next timer tick, `s:toas_find_run_region` fails exact equality and calls `s:toas_stop_run_watcher`, discarding watcher state even though the backend run is still alive or finished.

## In Scope

- [x] `InsertEnter` guard on active `RUN` start/end marker lines: if the line was already modified when entering Insert mode (e.g. `s`, `S`, `cc`, `C`, `cw`), immediately restore the canonical marker and return to Normal mode (`stopinsert`); leave `o` (new line below) and `A` (marker still intact) untouched.
- [x] Tolerant `s:toas_find_run_region` fallback when exact match misses: locate damaged start/end marker lines by `run_id` or cached position + `TOAS:RUN` shape, and repair them back to canonical markers when not in Insert mode.
- [x] Preserve watcher state (`s:toas_pause_run_watcher`) if the entire `RUN` region is deleted, and add `:ToasRecover [run_id]` to repair/re-insert missing `RUN` markers and resume watching/finalizing.
- [x] Real Vim integration tests covering `\ss` InsertEnter snap-back, legal `o` and `A`, Normal-mode damage self-healing (`x`/`dw`), and full deletion + `:ToasRecover`.

## Acceptance Criteria

1. Pressing `s` (or `S`/`C`) on an active `## /TOAS:RUN <id>` line restores the marker and snaps back to Normal mode; `o` and `A` remain in Insert mode.
2. Normal-mode damage to a `RUN` marker is tolerated and repaired by `s:toas_find_run_region` without killing the stream.
3. Deleting the closing marker or whole `RUN` block pauses the watcher cleanly, and `:ToasRecover` re-inserts the missing marker(s) and resumes watching.
4. Full `./scripts/check.sh` passes.

## Implementation Evidence (2026-12-22)

- Real Vim verification (`tests/vim/test_run_marker_recovery.py` + `tests/vim/run_marker_recovery.vim`) passed all 7 scenarios: `s` and `S` snap back to Normal mode with marker restored, `o` and `A` stay in Insert mode, Normal-mode `xxxx` damage auto-repairs on watcher tick, `dd` on the closing marker recovers via `:ToasRecover`, and full `RUN` block deletion recovers and finalizes the canonical assistant turn.
- Full `./scripts/check.sh` passed (5,641 passed, 9 skipped, 100.00% statement coverage across 36,700 statements, 17/17 acceptance tests, Ruff, mypy, workboard invariants, and Pylint design-metric ratchet at debt `344.08`).
