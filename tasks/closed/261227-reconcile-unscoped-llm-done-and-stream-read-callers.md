Filed as: 261227-reconcile-unscoped-llm-done-and-stream-read-callers
FKA:
AKA: unscoped llm_done fallback; stream_read.out callers; watch pump llm_done
Legacy index:

keywords: transport, implementation, active, correctness, legacy, stream, watch, vim

Parent: `260614-legacy-and-fidelity-adapter-precedence`
Related: `261227-stream-projection-and-terminal-precedence`; `261227-stream-read-cursor-fidelity`

# Reconcile unscoped llm_done and stream_read.out callers

## Intent

Operators observing live or polled async runs via `toas watch --follow`,
`cli_demo_async_client`, or Vim's nonblocking `:ToasStep` host timer pump must
not see child or unscoped `llm_done` terminate an active run while the outer
run is still running (or before `projection_delta` and `run_done` arrive), while
preserving explicit display adaptations and legacy fallbacks only where outer
status or canonical `events` are absent.

## Verified Findings

Audit against actual callers of `stream_read.out` and unscoped/child `llm_done`
on `28e54be6`:

1. **`toas watch` (`src/toas/cli_async_commands.py`)**: `_emit_watch_batch`
   returns `terminal=True` on `not event.get("lane") and is_terminal_event("llm_done")`
   (via `event_classification._EVENT_POLICIES["llm_done"].terminal=True`) even
   when `response["status"] == "running"`, exiting `run_watch --follow` before
   delayed `projection_delta` or `run_done` arrives.
2. **Demo async client (`src/toas/cli_demo_async_client.py`)**: `_print_envelopes`
   treats `not lane and kind == "llm_done"` as `terminal=True` and
   `_DemoReads.consume` forces `status, terminal = "done", True` even when
   `payload["status"] == "running"`.
3. **Vim timer pump (`vim/plugin/toas.vim`)**: `s:toas_watch_pump_frame_to_response`
   writes `a:pump.last_status = l:event_status` for both `llm_done`
   (`lane == 'llm_answer', phase == 'end'`) and `run_done`. If the host
   subscribe window hits EOF or timeout (`s:toas_watch_pump_tick`) between
   `llm_done` and `projection_delta`/`run_done`, the timer pump treats
   `a:pump.last_status` as outer run completion instead of keeping `llm_done`
   tentative like `ToasWatch --follow` does.
4. **Runtime exception fallback (`src/toas/runtime/async_activity_store_impl.py`)**:
   `finalize_terminal_state` exception recovery calls `_terminal_event_kind_and_lane(run)`,
   emitting only `llm_done` (`lane="llm_answer"`) without `run_done`
   (`lane="run"`) when `llm_activity_seen` is set.
5. **`stream_read.out` callers**: All production consumers (`cli_async_commands`,
   `cli_demo_async_client`, `vim/plugin/toas.vim`, `lsp/`, `stream_subscribe_runtime`)
   already read canonical `events` (and `watch_async_step` reads `stream_view["out"]`
   only for `len(out)` wakeup offset). Only `render_stream_read_text` retains a
   legacy fallback to `payload.get("out")` when `events` is absent (not a list),
   matching `docs/protocol-notes.md`.

## Acceptance

- `toas watch` (`run_watch`) and `cli_demo_async_client` (`_DemoReads.consume` /
  `_print_envelopes`) never treat child or unscoped `llm_done` as outer run
  completion while outer `status == "running"`; legacy `llm_done` outer
  terminality applies only when outer `status` is absent (`""` / `None` /
  `"unknown"`), while `run_done`, `cancelled`, `error`, and explicit terminal
  `status` remain authoritative.
- Vim's timer watch pump (`s:toas_watch_pump_frame_to_response`) keeps `llm_done`
  tentative (`last_llm_status`, consulted only on `push_complete complete=v:true`
  when outer `payload.status` is absent) and never sets `a:pump.last_status`
  from child `llm_done` alone.
- `async_activity_store_impl.finalize_terminal_state` always emits outer
  `run_done` (`lane="run", phase="end"`) even on its exception fallback path.
- Explicit display adaptations (`[progress]` / `[final transcript]`, Vim live
  preview, `render_stream_read_text` `events`-absent fallback) remain intact.
- Verify with targeted regressions, actual CLI/Vim/host inspection, and full
  `./scripts/check.sh` (with `NO_PROXY`/`no_proxy` for `127.0.0.1,localhost`).
- Update `tasks/open/260614-legacy-and-fidelity-adapter-precedence.md` with the
  reconciled caller disposition for `stream_read.out` and unscoped `llm_done`.

## Resolution (2026-12-28)

- Extracted shared `is_outer_terminal_event()` in `src/toas/runtime/event_classification.py` and updated `src/toas/cli_async_commands.py` (`_emit_watch_batch` / `run_watch`) and `src/toas/cli_demo_async_client.py` (`_print_envelopes` / `_DemoReads.consume`) so child or unscoped `llm_done` (and child-lane `error`) never terminate observation while outer `status == "running"`. Legacy `llm_done` outer terminality applies only when outer `status` is absent (`""` / `None` / `"unknown"`).
- Updated `vim/plugin/toas.vim` (`s:toas_watch_pump_ensure_state`, `s:toas_watch_pump_frame_to_response`) so child `llm_done` writes `pump.last_llm_status` instead of `pump.last_status`, preventing premature completion on EOF or `HARVEST_TIMEOUT` before `projection_delta`/`run_done`, while consulting `last_llm_status` as a legacy fallback on `push_complete complete=v:true` when outer `payload.status` and `last_status` are absent.
- Updated `src/toas/runtime/async_activity_store_impl.py` (`finalize_terminal_state`) so its exception fallback emits `error` (`lane="run"`), optional `llm_done` (`lane="llm_answer"` when `llm_activity_seen`), and always `run_done` (`lane="run", phase="end"`).
- Audited `stream_read.out` callers (`src/` and `vim/`) and `event_classification.py`: confirmed only `render_stream_read_text` retains the `events`-absent `out` fallback (while `watch_async_step` reads `len(out)` only for wakeup offset), clarified the `llm_done` policy comment in `event_classification.py`, and updated `tasks/open/260614-legacy-and-fidelity-adapter-precedence.md`.

## Release Note

Prevent child `llm_done` events from prematurely terminating `toas watch`, the async demo client, and Vim's nonblocking watch pump while a run is still active, and ensure runtime exception finalization always emits outer `run_done`.
