Filed as: 261229-skip-restaging-run-on-non-zero-exit
FKA:
AKA: skip restaging /run on non-zero exit
Legacy index:

keywords: completed, bugfix, runtime, recovery

# Skip restaging /run on non-zero exit

## Intent

Do not restage `/run` in the user lane when a referenced subprocess completes with a non-zero exit code.

## Context & Motivation

`plan_retry_indices` already avoids staging a retry for completed subprocesses with an integer exit code. However, when `/run` ran inside a mixed user/control turn (such as `/shell add <cmd>\n/run`), `recover_user_candidate` in `src/toas/runtime/frontier_user_execution.py` saw `recovery is None` alongside a failed result (`payload["ok"] is False`) and fell through to `render_mixed_turn_retry_content`, restaging `/run` verbatim in the user lane as if re-running it would behave differently. Additionally, `is_completed_shell_result` only recognized `exec`, `shell`, and `shell_script`, omitting `python_script`, `powershell_script`, and `interpreter_script`.

## Resolution

- Updated `recover_user_candidate` in `src/toas/runtime/frontier_user_execution.py` to return early without staging a `mixed_turn_retry` when a `/run` operator candidate has no staged recovery and every failed result in `emitted` is a completed subprocess (`is_completed_shell_result`).
- Extended `is_completed_shell_result` in `src/toas/runtime/step_result_runtime.py` to include `python_script`, `powershell_script`, and `interpreter_script` alongside `exec`, `shell`, and `shell_script`.
- Added regression tests in `tests/test_runtime_step_runtime.py` covering both `bash exec` and `python exec` non-zero exits inside mixed user `/run` turns.
