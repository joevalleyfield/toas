Filed as: 261229-waiting-run-board-cancel-and-recovery
FKA:
AKA: cancel waiting transcript; board cancel refresh; waiting run recovery
Legacy index:

keywords: runtime, surface, active, correctness, usability, concurrency, vim, lsp, cancel, recovery

Parent: `260626-transcript-parallelism-design-pressures`
Related: `261229-waiting-run-board-visibility`; `261226-recover-closed-editor-runs`; `261226-pin-async-surface-target`

# Identify, cancel, and recover around a waiting transcript

## Intent

Ensure an operator with concurrent transcripts on one host can identify a waiting transcript on the board, cancel it (whether its editor buffer is open, hidden, or closed), and recover or continue the other transcript without confusing their results or leaving stale board or buffer state.

## Context

`261229-waiting-run-board-visibility` shipped runtime/board waiting visibility (`[host slot]` vs `waiting for <target>`) and runtime cancellation tests, while `261226-recover-closed-editor-runs` and `261226-pin-async-surface-target` shipped closed-editor recovery and admission pinning. Inspecting the end-to-end editor and recovery paths uncovered concrete gaps:

1. **Vim hidden/closed buffer cancellation and board refresh (`vim/plugin/toas.vim`, `vim/autoload/toas/board.vim`)**:
   - `s:toas_replace_run_region` exits early when `a:keep_markers && bufwinid(l:bufnr) == -1`, so cancelling or failing a run whose buffer is hidden (for example after switching to the other transcript or `:ToasBoard`) leaves `status: running` stale in that buffer instead of updating to `[cancelled]`/`[failed]`.
   - `s:toas_finalize_terminal_run_region` only notifies `:ToasBoard` (`schedule_refresh`) inside `s:toas_replace_run_region` when `!a:keep_markers` and the buffer is loaded in a window, so `:ToasBoard` stays stale on `cancelling` (or `running` for closed buffers) until manually refreshed.
   - `toas#board#cancel_current()` calls `ToasCancel(l:run_id)`, which resolves `s:toas_workdir()` instead of `b:toas_board_workdir` and unconditionally overwrites `g:toas_active_run_id` with the cancelled run ID even when another transcript remains active.
   - Check and verify how a cancelled waiting transcript behaves on subsequent `:ToasStep`, `:ToasRecover`, `toas#board#jump`, and `toas#board#step_current` alongside continuing or recovering the other transcript.
2. **LSP waiting-state board notifications (`src/toas/lsp/stream_runner.py`, `src/toas/lsp/server.py`)**:
   - `LspServer` emits `toas/controlPlaneChanged` on `started`, `cancelling`, `completed`, and `continued`, but not when a stream reports `waiting` or `syncing` transitions, leaving board subscribers stale on `running` while queued.
   - Verify the full LSP concurrent flow (`a.md` executing, `b.md` waiting, cancelling `b.md` open or detached/closed, recovering and continuing `a.md`) end-to-end without result cross-contamination.

## Acceptance

- Reproduce and verify the scenario in both real headless Vim (`toas host serve`) and `LspServer`:
  1. Start transcript A holding `[host slot]` and transcript B queued as `waiting for .toas/a.md [...]`.
  2. Confirm `:ToasBoard`, `toas board`, and `toas/controlPlaneSnapshot` distinguish the slot holder from the waiting transcript, and LSP emits `toas/controlPlaneChanged` on `waiting`/`syncing` transitions so board subscribers stay current.
  3. Cancel waiting transcript B (from `:ToasBoard` `c` / `ToasCancel` with B hidden or closed, and via LSP `toas.cancel` with B open or detached), confirming:
     - `:ToasBoard` refreshes to show B cancelled while A keeps running with `[host slot]`.
     - B's hidden buffer (when loaded) updates its `## TOAS:RUN` region to cancelled without touching A, and B executes no transcript or tool work.
     - Board cancel honors `b:toas_board_workdir` and does not clobber `g:toas_active_run_id` while A remains active.
  4. Let A complete (including after closing and reopening A), recover A explicitly when un-adopted (`:ToasRecover` / `toas.recover`), and continue A (plus verify B's recovery/step checks never surface A's result or confuse surfaces).
- Inspect actual rendered `:ToasBoard` / `toas board` / recovery output from the verified scenario.
- Pass `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`.

## Completion evidence

- `vim/plugin/toas.vim`:
  - Removed the `a:keep_markers && bufwinid(l:bufnr) == -1` early exit from `s:toas_replace_run_region` so hidden transcript buffers update `## TOAS:RUN` blocks on `cancelling`, `cancelled`, and `failed`.
  - Wired `s:toas_board_notify('schedule_refresh')` on `waiting`/`syncing` stage transitions and run status changes in `s:toas_watch_tick` / `s:toas_apply_watch_events`, in `ToasCancel`, in `ToasStepHere`, and unconditionally at terminal finalization in `s:toas_finalize_terminal_run_region`.
  - Updated `ToasCancel` to accept/honor an explicit or `b:toas_board_workdir` workdir and avoid clobbering `g:toas_active_run_id` / `g:toas_last_run_status` when another run remains active (also guarding `s:toas_watch_tick` with `s:toas_is_run_active` / `s:toas_first_other_active_run`).
  - Added `s:toas_strip_inactive_run_regions` in `ToasStep`, `ToasStepAsync`, and `ToasStepHere` so re-stepping a transcript after cancellation (including via `toas#board#step_current`) cleanly strips leftover inactive `## TOAS:RUN` regions before saving/stepping without affecting active runs or `:ToasRecover` safety.
- `vim/autoload/toas/board.vim`:
  - Updated `toas#board#cancel_current()` to pass `b:toas_board_workdir` to `ToasCancel(l:run_id, l:workdir)`.
  - Added bounded auto-polling in `toas#board#refresh` while a visible `:ToasBoard` displays a transient `cancelling` row (for closed buffers whose local watcher has stopped) until the host transitions it to `cancelled`.
- `src/toas/lsp/progress.py`, `src/toas/lsp/stream_runner.py`, `src/toas/lsp/server.py`:
  - Added `ProgressTracker.last_stage` and `StreamContext.on_stage` so `LspServer` emits deduplicated `toas/controlPlaneChanged` notifications on `waiting` and `syncing` stream transitions alongside `started`, `cancelling`, `completed`, and `continued`.
- Tests & inspection:
  - Added `tests/vim/waiting_board_cancel_recovery.vim` and `test_vim_waiting_run_board_cancel_and_recovery` in `tests/vim/test_control_plane_board.py`, exercising real `toas host serve` + headless Vim across `[host slot]` vs `waiting` board identification, hidden-buffer and closed-buffer waiting cancel from `:ToasBoard`, `b:toas_board_workdir` resolution, `g:toas_active_run_id` preservation, closing/reopening `a.md` mid-run with explicit `:ToasRecover` + continuation, and `b.md` recovery refusal + board `s` re-step.
  - Added `test_lsp_waiting_run_board_cancel_and_recovery` in `tests/test_lsp_adapter.py` covering `toas/controlPlaneChanged` on `waiting`/`syncing`, `toas/controlPlaneSnapshot` / `toas.board`, open and closed `toas.cancel` on waiting `b.md`/`b2.md`, and `didClose` -> `didOpen` -> `toas.recover` -> `toas.continue` on `a.md`.
  - Inspected rendered `:ToasBoard` (`running 0s  [host slot] llm_request_sending` + `waiting 0s  waiting for .toas/a.md [...]` -> `! .toas/b.md  cancelled 0s  cancelled`), `toas board`, and `toas recover` outputs from the live test run.
  - Verified in scratch workspace (`env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost PYTHONPATH="$PWD/src" uv run --no-sync`):
    - `scripts/targeted_coverage.py --cov toas.lsp --fail-under 100 --max-missing-files 0 -- tests/test_lsp_adapter.py tests/test_run_recovery.py -q`: `40 passed`, `1249/1249` statements (100.00%, 0 missing across all 12 `toas.lsp` modules).
    - `pytest tests/vim tests/test_vim_*.py --no-cov -q`: `42 passed, 2 skipped` (`pytest tests/vim --no-cov -q`: `16 passed, 1 skipped`).
    - `pytest tests/test_lsp_adapter.py tests/test_control_plane.py tests/test_run_recovery.py --no-cov -q`: `55 passed`.
    - `ruff check src tests`, `ruff format --check src tests`, `mypy` (283 source files), `scripts/check_metrics.py`, and `tasks/scripts/sync_workboard.py --check` all pass.

## Release Note

Waiting transcripts on a shared host can now be cancelled cleanly from `:ToasBoard` or LSP whether open, hidden, or closed—refreshing board views on `waiting`/`syncing` and `cancelling`→`cancelled` transitions, preserving the active run, and keeping recovery and re-step separate for both transcripts.
