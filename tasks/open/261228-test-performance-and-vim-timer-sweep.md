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

1. **Slice 1 (done, `7580ca5f`):** Replaced blind short sleeps in
   `outline_vsplit.vim`, `run_marker_recovery.vim`, and
   `streaming_watch_delivery_health.vader` with bounded polls, and added
   `timer_stopall()` in `streaming_watch_delivery_health.vader`'s `After:` block
   to fix the leaked-timer duplicate subscription failure on `macos-latest`.
2. **Slice 2 (tested & reverted):** Calling `pexpect.spawn()` (`os.forkpty()`)
   in-process inside multi-threaded xdist+coverage workers saved ~8s `--no-cov`
   but caused macOS kernel fork-lock contention under `--cov` (`28.0s` wall,
   41 extra `forkpty()` warnings). Reverted in favor of keeping `forkpty()` out
   of xdist workers; future batching should pass `--scenarios` to a small number
   of child processes instead.
3. **Slice 3 (done, `aca543e7`):** Added `run_vader_specs()` in
   `tests/vim/run_vader.py` and batched the `42` `.vader` specs into `8`
   parallel chunks in `tests/test_vim_vader_unit.py` (`26.54s -> 6.68s` serial,
   `-19.9s`).
4. **Slice 4 (done, `ae01e766`):** Set `poll_interval=0.01` on all `13`
   remaining loopback `HTTPServer.serve_forever()` call sites across `11` test
   files (eliminating `0.5s` default `shutdown()` idle waits) and trimmed two
   oversized sleeps in `test_delegated_skill_worker.py`.
5. **Slice 5 (done, `5992b30f`):** Added `isolate_live_repo_error_log` in `tests/conftest.py`
   after `cProfile` revealed that live repo `.toas/error.log` (`9.3 MB`,
   `30,901` lines) was triggering `_prune()` + `30,901 × json.loads()` under
   `journal_write_lock` on every `execute_shell_call()` test lacking
   `monkeypatch.chdir(tmp_path)`. Dropped `max_fast` under `--cov` from
   `1.44s–1.86s` down to `0.86s/1.5s`.
6. **Slice 6 (done, `1e713319`):** Replaced O(N²) JSON-line `_prune()` / `_expired()` in
   `src/toas/runtime/error_log.py` with O(1) size-based rotation (`512 KB` ×
   `3` backups via `os.replace`, rotating before append so `.toas/error.log`
   always holds the newest record).
7. **Slice 7 (done, `e36b5864`, superseded by Slice 9):** Grouped the 33
   projection scenarios into 6 subprocess batches (`22.30s -> 13.98s`).
8. **Wave 1 — Production YAML + sysmon (`2171805d`):** Added `CSafeLoader`
   (`src/toas/yaml_loader.py`), `lru_cache` on packaged YAML assets, and
   `COVERAGE_CORE=sysmon` in `scripts/check.sh`.
9. **Wave 1 — Portable `vim -es -S` unit runner (`fc4b8b9f`):** Added
   `tests/vim/vim_unit_runner.py` and migrated all 33 projection cases + 4
   follow edge cases to single-boot headless `vim -es -S` (`17.02s -> 1.44s`,
   11.8× faster, Windows-safe, zero PTY/`forkpty()`).
10. **Wave 1 — Python integration subprocess trims (`ba619f46`):** Trimmed
    redundant subprocesses across 5 Python integration test files
    (`20.51s -> 8.76s`, `-57.3%`).
11. **Wave 2 — Portable headless Vader + pure VimScript consolidation
    (`d3fa0428`):** Replaced POSIX-only `/dev/stderr` Vader runner with
    portable headless `vim -es -S` JSON runner (8 -> 2 Vim boots, Windows skip
    guard removed, 7 Windows backslash `:scriptnames` regexes fixed) and
    consolidated 5 pure VimScript files into 1 `0.36s` boot (`2.53s -> 0.36s`).
12. **Wave 2 — Real-host Vim/Neovim boundary optimization (`a03c722d`):**
    Added warm persistent `toas.cli.main` worker for multi-invocation `.vim`
    tests, consolidated redundant editor+host boots, and moved non-PTY drivers
    to headless `vim -es -S` (`~44s -> 12.25s` serial).
13. **Wave 2 — Production config caching + non-Vim suite + CI parallelism
    (`f54da71f`, `bf06476a`):** Cached packaged `defaults.toml` &
    `default_operator_config()` in `src/toas/config.py`, fast-pathed
    `conftest.py` write guard, trimmed heavy non-Vim tests, and enabled
    `-n auto --dist loadscope` in CI and `scripts/check.sh`.
14. **Wave 3 — Vim/Neovim timer floor & PTY close delays (`328bd9eb`):**
    Added testability knobs `g:toas_watch_timeout_min_ms` (default 1000) and
    `g:toas_watch_poll_sleep_ms` (default 100) in `vim/plugin/toas.vim`,
    reused syntax buffer in `transcript_syntax_probe.vader`, batched all 42
    Vader specs into 1 Vim boot (`2.42s`), shared Neovim real-host boot, and
    trimmed POSIX PTY close delays (`19.26s -> 14.57s` Vim CPU).
15. **Wave 3 — Production hot paths & `conftest.py` long tail (`0fdb116b`):**
    `cProfile`-guided wins across 14 `src/toas/` modules (section-only
    `apply_overrides`, sparse `build_config_sources`, LibYAML `CSafeDumper`,
    direct `os.environ` lookup in `policy.py`, fast-path transcript/fence/inert
    scanning, cached `parse_shell_grant` & bundled skill discovery, lazy
    `mkdir` in `journal_write_lock`) plus session-scoped env isolation and
    cached parent realpaths in `tests/conftest.py`.
16. **Wave 3 — Heavy non-Vim test subprocess/server trims (`cdd082a0`):**
    Shared module-scoped servers and moved redundant subprocesses in-process
    across 9 heavy test files, and fixed the `watch_b` cancel-timeout race in
    `test_runtime_host_stdio_llm_standin_integration.py`.
17. **Wave 3 — Revert `COVERAGE_CORE=sysmon` & drain standin stderr (`2434519c`):**
    Fixed undrained `stderr=asyncio.subprocess.PIPE` in
    `test_runtime_host_stdio_llm_standin_integration.py` and reverted to
    default `ctrace`.
18. **Wave 3.5 — Self-updating LPT xdist scheduling & lazy test imports:**
    Added `_ModuleTimingCache` (persisting per-module `setup+call+teardown`
    totals to `.pytest_cache/v/toas/module_timings`) and LPT module ordering in
    `pytest_collection_modifyitems` with `loadscopereorder = False` in
    `tests/conftest.py` so `LoadScopeScheduling` schedules heavy modules first
    instead of sorting by item count (11/12 workers now finish within `0.38s`
    of each other). Lazy-imported `openai`/`httpx` in `test_openai_responses.py`
    and `test_user_agent_transport.py` (`1.82s -> 1.49s` 12-worker boot), and
    replaced the 1.0s idle bailout in
    `test_host_stdio_user_lane_tool_pacing_shape` with an 8.0s deadline.

## Measured Progress (2026-12-28)

- **Cumulative test CPU (`--no-cov`):** `232.30s -> 116.89s` (Wave 1, `-49.7%`)
  `-> 65.21s` (Wave 2, `-71.9%`) `-> 54.87s` (Wave 3, **`-76.4%`**, **`4.23×` faster**).
  - Vim/Neovim bucket: `101.61s -> 56.81s -> 19.26s -> 14.57s` (**`-85.7%`**, **`6.97×` faster**).
  - Non-Vim bucket (5,960 tests): `130.69s -> 60.08s -> 45.95s -> 40.30s` (**`-69.2%`**, **`3.24×` faster**).
- **Parallel wall (`-n 12 --no-cov`):** `24.98s -> 15.27s -> 14.17s -> 10.56s`
  `-> 8.42s` (LPT + lazy imports, **`-66.3%`**, **`2.97×` faster**).
- **Full `./scripts/check.sh` pytest (100.00% coverage):** `27.06s -> 18.00s`
  `-> 16.15s -> 13.92s` (**`-48.6%`**, `max_fast=0.98s/1.5s`, `max_slow=2.83s/5.0s`).
- **Windows host verification:** `274 passed, 1 skipped` on native Windows Vim
  9.2 + Win32 Python (the 1 skipped is Vader only because `tests/vendor/vader.vim`
  isn't pre-cloned on that host; CI now fetches `vader.vim` on Windows too).

## Next Wave Candidates (toward >90% / <= 23.2s CPU)

The remaining `54.87s` is now very flat (no single file > `3.4s`):
- Top files: `test_cli.py` (`3.39s`, 370 tests), `test_vim_vader_unit.py`
  (`2.58s`, 42 specs in 1 boot), `test_control_plane_board.py` (`2.37s`),
  `test_state_execution_experiment.py` (`2.35s`, real `jj` CLI),
  `test_cli_session_commands.py` (`2.27s`, 144 tests),
  `test_runtime_session_rotation.py` (`1.67s`, 119 tests),
  `test_release_helpers.py` (`1.61s`, real `git`/`setuptools_scm`).
- Getting below `23.2s` from here requires structural test-architecture shifts
  (e.g., in-memory/tmpfs workspace fixtures or shared read-only fixtures across
  the ~5,960 fast tests averaging ~6.7ms each, and/or moving real-PTY/real-CLI
  integration tests into a separate boundary tier).
