Filed as: 261226-board-journal-live-run-visibility
FKA:
AKA: journal-backed board; cross-process run visibility via events.jsonl; orphaned start detection
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
Related: `261226-board-host-visibility`; `261225-control-plane-snapshot-and-per-surface-concurrency`

keywords: surface, implementation, follow-on, usability, concurrency, transcript, journal

# Project cross-process runs on the board from events.jsonl

## Intent

Reading `toas board` happens at human speeds and already scans hot
`events.jsonl`. Instead of requiring per-editor sockets or host-selection flags
just to see whether an editor, offline runner, or multi-turn CLI step is
currently running on a transcript, record `session_path`, `host_pid`, and
`timestamp` on durable `kind: "run"` records and project them onto the board
with PID liveness checks so active cross-process runs appear as `active` and
orphaned starts from exited processes appear under `attention` until superseded.

## Delivered

- **`src/toas/graph_record_writers.py`:** Added `RunRecordSpec` and
  `write_run_spec(path, spec)` supporting optional `session_path`, `host_pid`,
  and `timestamp` fields while keeping `write_run_record(...)` backward
  compatible.
- **`src/toas/runtime/async_start_adapter.py`:** `write_run_event(...)` now
  populates `session_path` (from the registered `AsyncRun` or `recovery`),
  `host_pid=os.getpid()`, and `timestamp=time.time()`.
- **`src/toas/runtime/control_plane_journal.py`:** Added `project_journal_runs`
  (folding `kind: "run"` records per `run_id`, checking `is_pid_running(host_pid)`
  to classify live cross-process starts as `running` vs. dead/missing PIDs as
  `orphaned`, and projecting `blocked`/`turn_limit`/terminal statuses), plus
  shared `write_surface_run_record` and `run_with_journal_record`.
- **`src/toas/runtime/offline_runner.py` & `src/toas/cli_session_commands.py`:**
  Emitted `started` + terminal `run` records carrying `session_path` and
  `host_pid` for `toas offline run` and non-preview multi-turn `toas step N`.
- **`src/toas/runtime/control_plane.py`, `src/toas/cli_usage.py`, `docs/capabilities.md`, `docs/helix-lsp.md`:**
  Merged live in-memory runs with journal-projected cross-process runs (live
  in-memory runs win for the same `run_id`; newer runs supersede older orphans),
  added `source` and `host_pid` to snapshot run views, and updated `Scope:` and
  `observer` metadata (`cross_host_visible: true`, `journal_runs_included: true`).

## Release Note

`toas board` now projects cross-process runs from hot `events.jsonl` using `session_path` and `host_pid` liveness checks across editor hosts, `toas offline run`, and multi-turn `toas step N` runs, surfacing orphaned starts under `attention` until superseded.
