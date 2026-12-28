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
7. **Slice 7 (done):** Added `--scenarios` batching to
   `tests/vim/vim_plugin_local_host_projection_cases.py` and grouped the 33
   scenarios in `tests/test_vim_plugin_local_host_projection_cases.py` into 6
   thematic subprocess batches (`22.30s -> 13.98s` serial, `1.59s–2.86s` per
   batch, zero in-process `forkpty()` warnings).

## Measured Progress (2026-12-28)

- `--no-cov` (12 workers): `24.98s -> 18.41s` wall (`-26.3%`), `232.30s -> 165.02s`
  cumulative CPU (`-67.3s`, `-29.0%`).
- Full `./scripts/check.sh` (with 100% coverage, 12 workers): `27.06s -> 21.58s`
  wall, `max_fast` `1.48s -> 0.85s` (well below `1.5s` gate), `max_slow=2.92s/5.0s`.

## Remaining Low-Hanging Fruit (Next Follow-Ups)

1. **Hosted CI `-n auto` in `.github/workflows/_checks.yml`**: now that the
   Vim timer flakes and `error.log` lock contention are fixed, parallelizing CI
   runners should cut 4m–8m40s serial CI runs roughly in half.
