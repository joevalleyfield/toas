Filed as: 261216-rationalize-and-wrap-legacy-vim-vader-test-suite
FKA:
AKA: rationalize and wrap legacy vim vader test suite
Legacy index:

keywords: active, tooling, vim, tests, vader, cleanup, harness

# Rationalize and wrap legacy Vim Vader test suite

## Intent

Audit the 52 tests/vim/*.vader specs against the vim_terminal.py PTY/ConPTY drivers, fix or retire the 5 broken/hanging specs, remove 1:1 duplicates, and replace the unguarded run_vader.vim glob with a bounded per-file Python runner wired into verification.

## Context & Motivation

`tests/vim/*.vader` (52 files, added May–June 2026) is currently an unwired, unguarded VimScript unit-test suite sitting alongside the checked `vim_terminal.py` PTY/ConPTY Python drivers (introduced July 2026, made Windows/ConPTY-capable in October 2026).

### Verified baseline audit (2026-12-16)

Running each of the 52 `tests/vim/*.vader` files individually under `vim -Nu NONE -n -i NONE -Es` with `stdin=DEVNULL`, `g:toas_test_root`, `-c "runtime! plugin/vader.vim"`, `-c "source vim/plugin/toas.vim"`, and a 3s per-file timeout:

- **47 PASS** (~11s total; 43 run in `0.01s–0.24s` each, 4 slower channel/decode specs run in `0.95s–2.06s`):
  - Covers fast VimScript-only state-machine invariants not all duplicated in PTY drivers: undo-join collapse, multistep cancel undo checkpoints, `step_count_prefix`, `session_rotate_action`, 12 `streaming_local_host_cancel_*` edge cases, `projection_result_scope_marker_unit`, `transcript_syntax_probe`, structured/partial error summaries, timeout report, delayed projection, burst split, and no-CLI-fallback.
- **4 FAIL** (silent bit-rot while outside CI):
  - `tests/vim/post_generation_canonicalization_undo.vader`
  - `tests/vim/post_generation_telemetry_decorations_undo.vader`
  - `tests/vim/streaming_local_host_terminal_projection_catchup.vader`
  - `tests/vim/streaming_step_and_step_here_parity.vader`
- **1 TIMEOUT (>3s)** (poisons `tests/vim/run_vader.vim`'s `*.vader` glob):
  - `tests/vim/streaming_local_host_transport_parity.vader` — mocks `g:ToasTestLocalHostRequestFn` without mocking `g:ToasTestLocalHostSubscribeFn`, so `ToasWatch(..., '--follow')` tries to talk to a real host for fake run `rlocal123`.

### Failure modes

1. **False "Vader always hangs" signal:** `tests/vim/run_vader.vim` globs all `tests/vim/*.vader` in one un-timed Vim process without setting `g:toas_test_root`, so the single hanging file stalls the whole run.
2. **Agent-shell stdin EOF trap:** Invoking `vim -Es` directly from an agent shell leaves stdin as an open pipe; any setup error before `Vader!`'s `qall!` (e.g. omitting `runtime! plugin/vader.vim` under `-Nu NONE`) drops Vim into Ex mode waiting forever on stdin.
3. **Silent drift and unclear ownership:** Valuable pure-VimScript unit tests rot outside CI while overlapping channel/real-host `.vader` probes duplicate slower `vim_terminal.py` drivers.

### Desired boundary

- **`vim_terminal.py` PTY/ConPTY drivers (Python):** real-process, real-host, real-keystroke, and Windows/MSYS interoperability contracts.
- **Bounded Vader unit runner (Python wrapper + pytest hook):** fast, pure-VimScript state-machine and syntax unit specs retained from `tests/vim/*.vader`, always invoked per-file with `stdin=DEVNULL`, `runtime! plugin/vader.vim`, `g:toas_test_root`, and a strict timeout.

## In Scope

- [ ] Classify all 52 `tests/vim/*.vader` files against `tests/test_vim*.py` and `tests/vim/vim_*.py`:
  - Retain fast pure-VimScript specs with unique coverage.
  - Retire `.vader` specs that are 1:1 superseded by `vim_terminal.py` drivers (especially slow real-host/channel probe `.vader` files).
  - Fix or retire the 4 failing specs and the 1 hanging spec (`streaming_local_host_transport_parity.vader`).
- [ ] Replace `tests/vim/run_vader.vim`'s unguarded `*.vader` glob with a bounded Python runner script that runs each retained `.vader` file with `stdin=DEVNULL`, `runtime! plugin/vader.vim`, `g:toas_test_root`, and an explicit per-file timeout, reporting per-file pass/fail clearly.
- [ ] Wire the retained fast Vader unit suite into `pytest` / `./scripts/check.sh` (scoped cleanly for platforms where `vim -Es` is supported, documenting the boundary in `tests/vim/README.md`).

## Out of Scope

- Porting all ~40 fast VimScript unit specs into heavy PTY/ConPTY drivers.
- Changing `vim/plugin/toas.vim` production semantics unless fixing a real regression uncovered while triaging the 4 failing specs.

## Acceptance Criteria

1. Every file in `tests/vim/*.vader` has an explicit disposition (retained as a passing bounded unit spec, ported, or retired with rationale).
2. Zero `.vader` files fail or hang under the bounded Python runner; `tests/vim/run_vader.vim` no longer silently hangs on a raw `*.vader` glob.
3. The bounded runner enforces `stdin=DEVNULL`, `runtime! plugin/vader.vim`, `g:toas_test_root`, and a per-file timeout, and is wired into `pytest` / `./scripts/check.sh` (with clear platform/documentation notes in `tests/vim/README.md`).
4. `./scripts/check.sh` passes cleanly.
