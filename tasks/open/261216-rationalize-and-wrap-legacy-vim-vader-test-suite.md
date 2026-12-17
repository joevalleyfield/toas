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

- [x] Classify all 52 `tests/vim/*.vader` files against `tests/test_vim*.py` and `tests/vim/vim_*.py`:
  - Retain fast pure-VimScript specs with unique coverage (34 retained as-is).
  - Retire `.vader` specs that are 1:1 superseded by `vim_terminal.py` drivers (especially slow real-host/channel probe `.vader` files and false-green zombie specs) (15 retired).
  - Fix or retire the failing specs and the hanging spec (`streaming_local_host_transport_parity.vader`) (3 fixed & retained; 3 broken/hanging retired).
- [x] Replace `tests/vim/run_vader.vim`'s unguarded `*.vader` glob with a bounded Python runner script (`tests/vim/run_vader.py`) that runs each retained `.vader` file with `stdin=DEVNULL`, `runtime! plugin/vader.vim`, `g:toas_test_root`, and an explicit per-file timeout, reporting per-file pass/fail clearly.
- [x] Wire the retained fast Vader unit suite into `pytest` / `./scripts/check.sh` (`tests/test_vim_vader_unit.py`, scoped to POSIX where `vim -Es` + `/dev/stderr` is supported, fetched on POSIX CI in `.github/workflows/ci.yml`, and documented in `tests/vim/README.md`).

## Disposition of All 52 `tests/vim/*.vader` Files

### Fixed & Retained (3)

1. `post_generation_canonicalization_undo.vader` — uncovered a real regression in `vim/plugin/toas.vim` (`fdaa2ff1` cleared `s:toas_run_text` on projection arrival without snapshotting pre-projection raw text for `s:toas_finalize_terminal_run_region`, breaking the canonical-vs-raw undo checkpoint). Fixed in `vim/plugin/toas.vim` via `s:toas_run_pre_projection_raw_text`.
2. `post_generation_telemetry_decorations_undo.vader` — same real `vim/plugin/toas.vim` regression; restored by the same fix.
3. `streaming_step_and_step_here_parity.vader` — failed on macOS due to `/var` vs `/private/var` symlink comparison; fixed assertion to compare `resolve(...)` paths.

### Retired (15)

- **Superseded real-host / raw-channel probes (2):**
  1. `channel_stdio_probe.vader` — failing (referenced deleted `.codex-local/tmp/vim_stdio_probe.py`); superseded by `tests/test_vim_driver_phase3_job_channel_isolated.py`.
  2. `channel_stdio_real_host_probe.vader` — slow real-process `toas host serve` channel probe; superseded by `tests/test_vim_plugin_real_host_smoke.py` and `tests/test_vim_driver_phase3_job_channel_isolated.py`.
- **False-green zombie specs using non-existent `ToasTestHostSubscribeFrames` hook + Vim `assert_*` (ignored by Vader) (4):**
  3. `streaming_local_host_burst_render_shape.vader` — superseded by `tests/test_vim_driver_contract_plugin.py::test_contract_plugin_burst`.
  4. `streaming_local_host_channel_read_pump_latency.vader` — superseded by `tests/test_vim_driver_phase2_async.py` and `tests/test_vim_driver_contract_plugin.py`.
  5. `streaming_local_host_decode_accepts_push_without_ids.vader` — superseded by `tests/test_vim_driver_contract_plugin.py`.
  6. `streaming_local_host_single_line_decode_gate.vader` — superseded by `tests/test_vim_driver_contract_plugin.py`.
- **1:1 duplicates of checked `vim_terminal.py` PTY/ConPTY drivers (7):**
  7. `streaming_local_host_burst_split_regression.vader` — superseded by `tests/test_vim_driver_contract_plugin.py::test_contract_plugin_burst` (and mocked obsolete `stream_subscribe` on `ToasTestLocalHostRequestFn`).
  8. `streaming_local_host_cancel_terminality.vader` — 1:1 duplicate (`rcancel123`) of `tests/test_vim_plugin_local_host_follow_edge_cases.py::test_local_host_follow_watch_converges_to_cancelled_terminal_state`.
  9. `streaming_local_host_projection_lane.vader` — 1:1 duplicate (`rruntimeprojection1`) of `tests/test_vim_plugin_local_host_projection_cases.py::test_local_host_projection_lane_stays_projection_not_assistant_fallback`.
  10. `streaming_local_host_reasoning_block_rendering.vader` — 1:1 duplicate (`rreasoning1`) of `tests/test_vim_plugin_local_host_reasoning.py::test_local_host_reasoning_renders_thinking_block_in_plugin_surface`.
  11. `streaming_local_host_resubscribe_dedups_seq.vader` — 1:1 duplicate (`rresubdedup1`) of `tests/test_vim_plugin_local_host_follow_edge_cases.py::test_local_host_resubscribe_dedups_replayed_event_sequences`.
  12. `streaming_local_host_stream_policy_persists_across_resubscribe.vader` — 1:1 duplicate (`rpolicy1`) of `tests/test_vim_plugin_local_host_follow_edge_cases.py::test_local_host_resubscribe_preserves_stream_policy`.
  13. `streaming_local_host_tool_result_scope_marker.vader` — 1:1 duplicate (`rtoolscope1`) of `tests/test_vim_plugin_local_host_projection_cases.py::test_local_host_tool_result_scope_marker_preserves_user_projection`.
- **Broken/hanging specs superseded by checked drivers and retained specs (2):**
  14. `streaming_local_host_transport_parity.vader` — hanging (>5s timeout; mocked `ToasTestLocalHostRequestFn` without `ToasTestLocalHostSubscribeFn`); superseded by retained `streaming_local_host_cancel_command_parity.vader` and `tests/test_vim_plugin_local_host_follow_edge_cases.py::test_local_host_follow_watch_converges_to_cancelled_terminal_state`.
  15. `streaming_local_host_terminal_projection_catchup.vader` — failing (expected `ToasWatch('--follow')` to call `watch` backfill after `push_complete`, whereas backfill lives in `s:toas_watch_tick` / `s:toas_finalize_terminal_run_region`); superseded by `tests/test_vim_plugin_local_host_projection_cases.py::test_terminal_projection_replaces_same_batch_and_later_streamed_deltas` and retained `streaming_local_host_delayed_projection_after_tool_done.vader`.

### Retained As-Is (34 fast pure-VimScript unit specs)

1. `projection_result_scope_marker_unit.vader`
2. `session_rotate_action.vader`
3. `step_count_prefix.vader`
4. `streaming_cancel_command_parity.vader`
5. `streaming_cancel_terminality.vader`
6. `streaming_dual_consumer_race.vader`
7. `streaming_incremental_watch.vader`
8. `streaming_local_host_cancel_blank_status_fallback.vader`
9. `streaming_local_host_cancel_command_parity.vader`
10. `streaming_local_host_cancel_double_finalization_preserves_multistep.vader`
11. `streaming_local_host_cancel_escalation.vader`
12. `streaming_local_host_cancel_soft_resubscribe_nudge.vader`
13. `streaming_local_host_cancel_status_stability.vader`
14. `streaming_local_host_cancel_terminal_frame_acceptance.vader`
15. `streaming_local_host_cancel_terminal_subscribe_catchup_finalizes_immediately.vader`
16. `streaming_local_host_cancel_terminal_success_events_finalizes_immediately.vader`
17. `streaming_local_host_cancel_terminal_success_finalizes_immediately.vader`
18. `streaming_local_host_cancel_terminal_success_resubscribe_nudge.vader`
19. `streaming_local_host_delayed_projection_after_tool_done.vader`
20. `streaming_local_host_dual_lane_parity.vader`
21. `streaming_local_host_multistep_cancel_undo_checkpoints.vader`
22. `streaming_local_host_no_cli_fallback.vader`
23. `streaming_local_host_partial_failure_summary.vader`
24. `streaming_local_host_step_nonblocking.vader`
25. `streaming_local_host_structured_error_summary.vader`
26. `streaming_local_host_subscribe_follow.vader`
27. `streaming_local_host_timeout_report.vader`
28. `streaming_local_host_tool_lane_final_scope.vader`
29. `streaming_midrun_visibility.vader`
30. `streaming_prompt_progress_disabled_hides_progress.vader`
31. `streaming_prompt_progress_midrun_visibility.vader`
32. `streaming_undojoin_collapse.vader`
33. `streaming_watch_poll_follow_parity.vader`
34. `transcript_syntax_probe.vader`

## Verification

- `uv run python tests/vim/run_vader.py`: 37/37 retained `.vader` specs pass with per-file `stdin=DEVNULL`, `runtime! plugin/vader.vim`, `g:toas_test_root`, and `5.0s` timeout.
- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`: full suite (100% coverage, acceptance, ruff, mypy, workboard invariants, pylint metrics ratchet) passes cleanly.

## Out of Scope

- Porting all ~40 fast VimScript unit specs into heavy PTY/ConPTY drivers.
- Changing `vim/plugin/toas.vim` production semantics unless fixing a real regression uncovered while triaging the 4 failing specs.

## Acceptance Criteria

1. Every file in `tests/vim/*.vader` has an explicit disposition (retained as a passing bounded unit spec, ported, or retired with rationale).
2. Zero `.vader` files fail or hang under the bounded Python runner; `tests/vim/run_vader.vim` no longer silently hangs on a raw `*.vader` glob.
3. The bounded runner enforces `stdin=DEVNULL`, `runtime! plugin/vader.vim`, `g:toas_test_root`, and a per-file timeout, and is wired into `pytest` / `./scripts/check.sh` (with clear platform/documentation notes in `tests/vim/README.md`).
4. `./scripts/check.sh` passes cleanly.
