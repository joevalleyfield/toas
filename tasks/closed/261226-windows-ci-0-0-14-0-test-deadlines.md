# Unblock Windows CI test deadlines for 0.0.14.0

Filed as: 261226-windows-ci-0-0-14-0-test-deadlines
FKA:
AKA: Windows CI 0.0.14.0 pre-push verification
Legacy index:
keywords: windows, ci, testing, async, vim

## Intent

Pre-push cross-platform verification of `0.0.14.0` on a Windows host uncovered
two test-side deadline failures that would fail `windows-latest` CI:

1. `tests/test_runtime_pre_connect_stage_events.py::test_host_stdio_stream_subscribe_slow_to_header_delivers_pre_connect_stages`
   subscribed with `timeout_s=8.0` without setting
   `TOAS_HOST_SUBSCRIBE_DEADLINE_CAP_S`, hitting the default 0.75 s host
   request deadline cap on Windows before `llm_done`/`run_done` arrived.
2. `tests/vim/test_outline_vsplit.py::test_vim_toas_outline_vsplit_jump_depth_and_toggle`
   used `spawn()`'s 10 s default terminal timeout while running multiple
   synchronous `python -m toas outline` invocations on Windows ConPTY.

## Acceptance

- Set `TOAS_HOST_SUBSCRIBE_DEADLINE_CAP_S="8.0"` in the slow-to-header stdio
  host test environment to match its `timeout_s=8.0` subscription.
- Give `test_vim_toas_outline_vsplit_jump_depth_and_toggle` a 30 s terminal
  timeout.
- Re-verify both tests on a Windows host and run `./scripts/check.sh` locally
  before re-tagging and pushing `0.0.14.0`.

## Verification

- Verified both fixes on a Windows host with native Windows Vim and on macOS
  via `./scripts/check.sh`.
