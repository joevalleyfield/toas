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
