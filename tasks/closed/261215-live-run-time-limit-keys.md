Filed as: 261215-live-run-time-limit-keys
FKA:
AKA: adjust the active run's time limit from vim
Legacy index:

keywords: inception, surface, usability, vim, shell, timeout

Related: `260803-language-exec-fenced-block-lane`

# Adjust the active run's time limit from Vim

## Intent

Give the operator one keystroke to double the active shell run’s remaining time and another to remove its time limit. Both actions give immediate feedback.

## Operator scenario

A USER or ASSISTANT shell run is still making progress as its deadline
approaches. The operator wants to keep the current process running. A
prompt for a new duration can take longer than the time left.

## Acceptance criteria

- One Vim keystroke doubles the time remaining at the moment the active
  run accepts the action. With 5 seconds left, the new deadline is about
  10 seconds away. Repeated presses use the updated time remaining.
- Another Vim keystroke removes the active run's time limit. The shell
  continues until it exits or the operator cancels it.
- Both actions give immediate feedback in Vim. Show the updated time
  remaining or that the run has no time limit. If the run already
  timed out, say so and leave its terminal result intact.
- The controls apply to the current invocation in either shell lane.
  Existing cancellation remains available.

## Implementation

- **Live shell time-limit controller** (`src/toas/runtime/shell_time_limit.py`):
  - `LiveShellTimeLimit` tracks the active shell subprocess's monotonic deadline under a lock and supports atomic `double` (doubles the time remaining at acceptance; repeated presses compound on the updated remaining time) and `remove` (clears the deadline so the process runs until exit or cancellation).
  - `active_shell_run(run)` binds the active `AsyncRun` in `_run_in_process_worker`, and `wait_for_process_with_time_limit` is used by both streaming (`run_streaming_subprocess`) and non-streaming/redirected (`run_captured_subprocess_with_time_limit`) subprocess execution in `src/toas/tools_cluster/shell_streaming.py` and `src/toas/tools_cluster/shell_ops.py` (covering both USER and ASSISTANT shell lanes).
  - Cancellation (`<leader>x` / `cancel`) terminates the running subprocess promptly via `ShellRunCancelled` even after its time limit has been removed.
  - Once a shell times out, `timed_out` remains latched on the run's controller so subsequent time-limit actions report `already_timed_out` and leave the terminal result intact.
- **RPC / host contract** (`src/toas/runtime/request_contract.py`, `src/toas/runtime/request_handlers.py`):
  - Added the `time_limit` op (`run_id`, `action` in `{"double", "remove"}`, optional `workdir`), routed over both `local_host` and daemon RPC.
- **Vim surface** (`vim/plugin/toas.vim`):
  - `<leader>t` (`:ToasDoubleTimeLimit`) — doubles the active shell run's remaining time.
  - `<leader>T` (`:ToasRemoveTimeLimit`) — removes the active shell run's time limit.
  - Both give immediate command-line feedback (`redraw` + `echomsg`, independent of `g:toas_notice_enabled`) showing the updated remaining time, that the run has no time limit, or that the run already timed out without modifying the buffer or terminal result.

## Verification

- Unit & integration tests (`tests/test_shell_time_limit.py`): 100% statement coverage on `src/toas/runtime/shell_time_limit.py`; covers deterministic doubling (5s -> 10s -> 20s), limit removal, already-unlimited, already-timed-out with intact terminal result, already-finished, payload validation, captured/streaming paths, and live USER + ASSISTANT shell lanes with cancellation.
- Real-host Vim PTY end-to-end tests (`tests/test_vim_plugin_real_host_time_limit.py` / `tests/vim/vim_plugin_real_host_time_limit.py`): exercises actual `<leader>t`, `<leader>T`, and `<leader>x` keystrokes against `toas host serve` for doubling past timeout, removing limit + cancelling, already-timed-out preservation, and unlimited `$ ...` user shell runs.
- Full check suite: `./scripts/check.sh` (pytest + 100% coverage, acceptance tests, ruff, mypy, workboard check, pylint metrics ratchet).

The documentation follow-through reran the real-host Vim probe directly.
The command with a one-second limit completed its 1.2-second sleep after Vim
reported 1.9 seconds remaining. Removing the limit let the second command run past its
original one-second deadline and `<leader>x` cancelled it. An already-timed-out
command retained identical transcript content after the key press. A separate
real-host run removed the one-second limit from a workspace-granted assistant
shell call, confirmed the notice in Vim’s message history, and completed the
1.4-second sleep with `exit=0`.

The [README](../../README.md#vim-persistent-channel-recommended-editor-flow)
lists the keys and the [capability reference](../../docs/capabilities.md#vim-live-shell-time-limits)
covers the Ex commands and statuses.

## Release Note

In Vim, press `<leader>t` to double the active shell command's remaining time
or `<leader>T` to remove its limit. Vim shows the result immediately, and
`<leader>x` still cancels the run.
