Filed as: 261229-harden-cancel-completion-and-board-waiting-races
FKA:
AKA: cancel completion race; board waiting poll
Legacy index:

keywords: bugfix, runtime, vim, concurrency, cancel, board

# Harden cancel-completion and board waiting-transition races

## Intent

Prevent escalated run cancellation from overwriting an already-succeeded run or racing ahead of `cancel_requested`, and ensure `:ToasBoard` keeps polling transient `running` rows until they settle onto `[host slot]` or `waiting`.

## Context

Cross-platform verification of the `0.0.16.0` candidate on a Linux host surfaced two timing races under parallel load:

1. **Cancel vs. completion race (`src/toas/runtime/async_activity_store_impl.py`, `src/toas/runtime/async_step_runtime_worker.py`)**:
   - `_close_cancel_observed_run` and `_force_cancel_run` invoked `cancel_closer()` before recording `cancel_closing` / `cancel_requested`, and guarded the final lock only with `run.status == "cancelled"`. Closing the HTTP response allowed `_run_in_process_worker` to wake up, observe `cancel_requested == False`, emit `projection_done`/`llm_done`/`run_done` with `status="succeeded"`, and then have its `run.status` overwritten to `"cancelled"`.
2. **Board waiting poll gap (`vim/autoload/toas/board.vim`)**:
   - `toas#board#refresh` only scheduled bounded self-polling for `status == 'cancelling'`, so a board opened before a queued run finished transitioning from initial `running` (`execution_state == ''`) into `waiting` could remain stale if the `waiting` event raced with the initial snapshot fetch.

## Completion evidence

- `src/toas/runtime/async_activity_store_impl.py`: added `AsyncRun.is_cancel_requested()`, recorded `run.meta["cancel_closing"] = True` before closing/killing active runs, skipped already-terminal runs (`TERMINAL_RUN_STATUSES` / `{"succeeded", "failed"}`) without overwriting outcomes, and extracted `_escalate_cancelling_run` so escalated cancels report `already_terminal` if the run finished concurrently.
- `src/toas/runtime/async_step_runtime_worker.py`: checked `run.is_cancel_requested()` consistently across cancellation checks, worker completion status, and `step_bounded(..., is_cancelled=...)`.
- `vim/autoload/toas/board.vim`: extended `toas#board#refresh` bounded self-polling to cover transient `running` rows whose `execution_state` is still empty alongside `cancelling` rows, and paused refreshes only in Insert/Replace modes (`mode() =~# '^[iR]'`) so timer refreshes do not stall when `mode()` is `'c'` (`vim -es` Ex mode).
- `tests/test_daemon_run_store.py`: added regression tests covering terminal preservation in `_close_cancel_observed_run` / `_force_cancel_run`, `already_terminal` escalation when `cancel_closer` completes `succeeded`, and worker `cancel_closing` completion.
- `tests/test_vim_plugin_local_host_projection_cases.py`: gave the 33-scenario Windows `vim.EXE` projection batch `45.0s` headroom (`20.0s` on POSIX) to match `-o timeout=60` under Windows process startup overhead.
- Updated `scripts/metrics_baseline.json` via `scripts/check_metrics.py --update-ratchet` (1 entry lowered; debt reduced to `222.11`).

## Release Note

Hardened run-cancellation escalation against concurrent stream completion and ensured `:ToasBoard` polls transient `running` rows until queued runs settle into `waiting` or `[host slot]`.
