Filed as: 261228-test-performance-and-vim-timer-sweep
FKA:
AKA: test speed sweep; macos vim timer flakes; vader batching; scale test timeouts
Legacy index:

keywords: tooling, perf, active, testing, vim, timing, ci

# Harden Vim timer tests and scale down slow test bottlenecks

## Intent

1. Fix the 3 Vim timer test failures observed on hosted `macos-latest` CI
   (run `52323850048` on `0.0.15.0`).
2. Scale down unnecessary subprocess launches and production-sized test timeouts
   across the top timing hotspots (`232.30s` cumulative CPU time, `24.98s` wall
   at 12 workers, `6,075` tests) without weakening behavioral coverage.

## Baseline (2026-12-28, `da569a31`, 12 workers, `--no-cov`)

- Total cumulative test time: `232.30s` (`24.98s` wall) across `6,075` tests.
- `tests/test_vim_vader_unit.py`: `26.54s` (`42` specs, `1` Vim spawn each).
- `tests/test_vim_plugin_local_host_projection_cases.py`: `22.30s` (`33` cases,
  `1` Python + `1` Vim spawn each).
- `tests/test_vim_plugin_real_host_time_limit.py`: `9.40s` (`4` cases,
  `timeout_s=1` + `1.2s` sleeps).
- `tests/test_shell_time_limit.py`: `4.02s` (`9` cases, `timeout_s=1` + `0.85–1.2s` sleeps).
- `tests/test_delegated_skill_worker.py`: `7.04s` (`47` cases, `0.5s–2.0s` sleeps).

## Slices

1. **Slice 1 (macOS Vim timer hardening):** Replace blind short sleeps in
   `outline_vsplit.vim`, `run_marker_recovery.vim`, and
   `streaming_watch_delivery_health.vader` with bounded polls, and stop leaked
   timers in `streaming_watch_delivery_health.vader`'s `After:` block.
2. **Slice 2 (In-process Vim projection driver):** Import and call
   `vim_plugin_local_host_projection_cases.run()` in-process (plus check sibling
   Vim Python test wrappers) instead of spawning `sys.executable` per case.
3. **Slice 3 (Batch Vader specs):** Group the `42` `.vader` specs into parallel
   chunks so xdist pays ~8 Vim boots instead of `42`.
4. **Slice 4 (Scale down real-time test timeouts/sleeps):** Trim production-sized
   waits in `test_shell_time_limit.py`, `vim_plugin_real_host_time_limit.py`,
   and `test_delegated_skill_worker.py`.
