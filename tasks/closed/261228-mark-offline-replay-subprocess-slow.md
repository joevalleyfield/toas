Filed as: 261228-mark-offline-replay-subprocess-slow
FKA:
AKA: 12-worker timing ratchet; test_cli_offline_fresh_process_missing_session_replay
Legacy index:

keywords: tests, verification, active, timing, ratchet, offline

# Mark fresh-process offline replay test as slow

## Intent

Running `scripts/check.sh` with its default 12-worker cap repeatedly tripped
`scripts/check_test_timing.py`'s `1.5s` fast-test ratchet under contention,
forcing recent cycles to override `TOAS_PYTEST_WORKERS=8`.

## Reproduction and Decision

Benchmarking both worker counts on the clean tree (`8093cda0`, 18 CPUs,
`--no-cov`):

- `workers=12`: 24.16s wall time; **only** 3 parametrized cases failed the
  `1.5s` fast-test budget:
  - `tests/test_offline_runner.py::test_cli_offline_fresh_process_missing_session_replay[None-allow]` (`1.75s`)
  - `tests/test_offline_runner.py::test_cli_offline_fresh_process_missing_session_replay[1-allow]` (`1.64s`)
  - `tests/test_offline_runner.py::test_cli_offline_fresh_process_missing_session_replay[1-deny]` (`1.62s`)
- `workers=8`: 26.55s wall time; passed with `max_fast=1.39s/1.5s`,
  `max_slow=2.95s/5.0s`.

`test_cli_offline_fresh_process_missing_session_replay` starts a loopback
`ThreadingHTTPServer` and spawns two fresh `python -m toas offline`
subprocesses per case. At `workers=8` it already sat at `1.39s/1.5s`. Marking
it `@pytest.mark.slow` (matching other fresh-subprocess tests) fixes the real
classification gap while keeping `scripts/check.sh`'s faster 12-worker default.

## Verified Closure

Added `@pytest.mark.slow` to
`tests/test_offline_runner.py::test_cli_offline_fresh_process_missing_session_replay`
and verified with full `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
at the default 12-worker cap.

## Release Note

None (test classification only).
