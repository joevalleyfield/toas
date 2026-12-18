Filed as: 261217-test-suite-speed-and-timing-ratchet
FKA:
AKA: test speed; pytest xdist check.sh; slow test marker; test timing ratchet
Legacy index:

keywords: historical, tooling, perf, testing, ci, ratchet, governance

# Test Suite Speed And Timing Ratchet

Reduce full `scripts/check.sh` runtime from ~105s down toward ~15s (and fast
inner-loop runs down toward ~5s) while keeping 100.00% statement coverage and
adding a deliberate, non-flaky timing ratchet to detect regressions.

## Current Reality

- `scripts/check.sh` runs all 5,233 pytest tests serially with coverage (~105s
  on macOS), making the 17 `--no-cov` acceptance tests (1.75s) faster than
  the "fast" unit/integration suite.
- Running pytest under `pytest-xdist` exposed a lazy-import monkeypatch leak in
  `src/toas/cli_state_step.py` (10 failures in
  `tests/test_cli_session_commands_state_step.py` under default `--dist load`).
- Two monolithic Vim tests (`test_vim_vader_unit_suite` at ~9.3s and
  `test_real_host_time_limit_keys` at ~7.1s) cap parallel wall time even with
  many workers.
- There is no `slow` marker separating pure-Python fast tests from real
  Vim/subprocess/timer tests, and no timing ratchet to catch newly introduced
  slow tests.

## Desired Reality

- `scripts/check.sh` runs pytest in parallel using a CPU-count heuristic (never
  hardcoding a fixed worker count) with 100.00% merged coverage.
- Monolithic Vim/time-limit tests are split into independent parametrized cases
  so parallel workers clear the critical path quickly.
- Needlessly long CPU/timer outliers are tightened where the contract allows.
- Genuine slow/subprocess/Vim/real-timer tests carry `@pytest.mark.slow` so an
  inner-loop `pytest -m "not slow"` run completes in ~4–6s while `check.sh`
  still runs the full suite at 100% coverage.
- A timing ratchet detects newly slow tests (and optionally gates wall time on
  this host) without causing flaky CI failures on slower hosted runners.

## Plan

1. Fix the `cli_state_step.py` xdist monkeypatch leak and enable CPU-heuristic
   parallel pytest in `scripts/check.sh`.
2. Split `test_vim_vader_unit.py` and `test_vim_plugin_real_host_time_limit.py`
   into parallelizable parametrized tests.
3. Tighten remaining 1–2s CPU/timer outliers where safe.
4. Register and apply `@pytest.mark.slow` for a ~4–6s fast inner loop.
5. Add a deliberate test-timing ratchet script and wire it into `scripts/check.sh`.

## Progress

- **2026-12-17 (Step 1):** Fixed lazy-import monkeypatch leak in
  `src/toas/cli_state_step.py` (`step_runtime_mod._frontier_has_callable_intent`)
  and enabled CPU-heuristic xdist parallelism in `scripts/check.sh`
  (`TOAS_PYTEST_WORKERS` override, otherwise `min(max(1, n - 2 if n > 4 else n), 12)`).
  Measured full pytest+coverage time dropped from `104.68s` to `23.45s`
  (`5233 passed, 9 skipped`, 100.00% coverage).
- **2026-12-17 (Step 2):** Parametrized `tests/test_vim_vader_unit.py` per
  `.vader` spec (38 parallel items calling `run_vader_spec` directly) and split
  `tests/test_vim_plugin_real_host_time_limit.py` into 4 independent scenario
  tests (`--scenario` CLI flag on `vim_plugin_real_host_time_limit.py`).
  Full pytest+coverage dropped from `23.45s` to `18.15s` (`5273 passed,
  9 skipped`, 100.00% coverage; entire `check.sh` in `24.53s`).
- **2026-12-17 (Step 3):** Replaced pathological `"x" * 4500` in
  `test_replace_block_mismatch_diagnostics_bounds_large_overlap` with a
  non-degenerate 4,800-char prefix (`1.96s -> 0.24s`) and split
  `test_user_lane_async_step_double_remove_and_timeout_intact` into two
  independent parallelizable tests (`2.31s -> 1.25s + 1.02s`).
- **2026-12-17 (Step 4):** Registered `@pytest.mark.slow` in `pyproject.toml`,
  auto-marked Vim/PTY tests in `tests/conftest.py`, and tagged
  `test_state_execution_experiment.py`,
  `test_runtime_host_stdio_llm_standin_integration.py`,
  `test_shell_time_limit.py`, and 4 individual real-timer/e2e tests.
  Fast inner loop (`pytest -n auto -m "not acceptance and not slow" --no-cov`)
  ran `5129 passed, 8 skipped in 6.19s` (slowest non-slow test: `0.68s`).
- **2026-12-17 (Step 5):** Added `--timing-report=<path>` collector in
  `tests/conftest.py` and `scripts/check_test_timing.py`, wired into
  `scripts/check.sh`. Enforces generous budgets (`max_fast=1.5s`,
  `max_slow=5.0s`, `max_wall=35.0s` for `workers >= 4`), gating locally on
  multi-core hosts (`mode=gate`) and warning on CI or serial runs (`mode=warn`),
  overridable via `TOAS_TIMING_RATCHET=gate|warn|off`.
  Verified full `scripts/check.sh` passed in `24.89s` total (`5274 passed,
  9 skipped`, 100.00% coverage in `18.16s`, timing ratchet `max_fast=0.72s/1.5s`,
  `max_slow=2.27s/5.0s`, `wall=17.39s/35.0s`).

## Closure (2026-12-17)

Completed all five steps:
1. Fixed `cli_state_step.py` lazy-import monkeypatch leak and parallelized
   `scripts/check.sh` with a CPU-count xdist heuristic (`104.68s -> 23.45s`).
2. Split monolithic Vader (`9.33s`) and real-host Vim time-limit (`7.06s`)
   tests into parallel items (`23.45s -> 18.15s`).
3. Tightened the pathological `"x" * 4500` diff fixture (`1.96s -> 0.24s`) and
   split the sequential user time-limit test (`2.31s -> 1.25s + 1.02s`).
4. Registered and applied `@pytest.mark.slow` (145 slow tests) for a `~6s`
   fast inner loop (`5129` tests, `max_fast=0.72s`).
5. Added zero-overhead timing reporting and `scripts/check_test_timing.py`
   ratchet to `scripts/check.sh`.

## Release Note

none
