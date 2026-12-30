# Activity health and stall reporting

TOAS uses bounded activity-health observations instead of always-on wire logs
for normal stall diagnosis. Health is observational: reading it does not append
an event, advance a stream cursor, or change run terminality.

## User surfaces

For a Vim run:

```vim
:ToasWatchHealth [run_id]
:ToasWatchDebug [run_id]
```

`ToasWatchHealth` is the compact operator view. When `run_id` is omitted, it
resolves the current transcript buffer's active or most recent run (or the row
under the cursor in `:ToasBoard`) before falling back to `g:toas_active_run_id`.
The compact line shows the latest delivery observation and the last producer
snapshot for that run. The debug view keeps `observer` (Vim), `host_observer`
(the last completed subscribe window), `health` (producer), and the last
20 Vim samples. The host validates the producer and transition payloads
before forwarding them. A missing snapshot appears as `producer=unknown`.

`producer_age_ms` measures time since Vim accepted the snapshot. The
producer's `idle_ms` is its value at sampling time. A nonterminal snapshot
is marked `producer_stale=1` when delivery is lost or stopped, Vim has
applied a newer sequence, or the snapshot is older than the applicable
frame timeout. A terminal snapshot remains the final producer observation.
`last_host_transport` and `host_reason` describe the last window, so the host
can have reported open before Vim observed a channel close.

Runtime clients receive the producer-owned `health` object on `watch` and
`stream_read` responses, as well as on live `control_plane_snapshot` runs
(`toas board`, `toas board --json`, `:ToasBoard`). On the board, active live
runs project producer `health` into `run.health` and surface active progress vs
idle waits in the row detail (for example `llm_request_sending (idle 6s)` before
first stream activity vs `llm_answer (progressing)` or `llm_answer (idle 6s)`
after answer delivery). Producer health and adapter observations remain
separate: the producer owns activity state and phase; Vim/host own delivery,
queue, and transport observations.

## Vocabulary

The producer emits `progressing` for recent activity, `idle` for a wait
before meaningful activity or after the warning window elapses, and
`terminal` for success, failure or cancellation. The v0 validator still
accepts the legacy states `backlogged` and `transport_lost`. Vim reports
those observations through its delivery fields.

Severity is `info`, `warning`, or `critical`. A quiet run is not automatically
transport loss, and a timeout does not identify the model, host, or editor as
the cause. Unknown causes remain `unknown` rather than being guessed.

Producer reasons include `recent_activity`, `no_progress`, `terminal_success`,
`terminal_failure` and `cancelled`.

Adapter transition summaries aggregate `resubscribe`, recovery, transport
loss/recovery, and terminal transitions. They expose counters plus the latest
kind/reason/timestamp; they do not retain one record per poll or frame.

`last_progress_at_ms` is the elapsed time from the run start to the most recent
observed event delivery. It is `null` in host snapshots and `-1` in the Vim
summary when no progress has been observed. `longest_idle_ms` is the largest
measured gap between run start/progress observations; timeout reporting updates
it without inventing a progress timestamp. Both values reset for each run.

## Reading a silent stall

| Vim evidence | Operator action |
| --- | --- |
| `transport=open`, `backlogged=1` | Check the queue and redraw fields again to see whether Vim is catching up. |
| `transport=open`, `backlogged=0`, `producer=idle(warning)` | The latest producer sample shows an idle wait. Check `phase` and `answer_bytes` for the last activity. |
| `timeout=1:subscribe_timeout` | The first-frame or inter-frame window elapsed without delivery. Check transport and producer freshness. |
| `transport=lost`, `terminal=0` | Inspect `toas board --local` in the workspace. The marker and partial text remain available. Use `:ToasRecover` for a matching completed transcript or to check whether a live watcher can reattach. |
| `terminal=1` | Inspect the rendered result or error and the latest producer snapshot. |

`pending` counts queued frames and ingress lines for this pump. `pending_bytes`
counts text waiting for application. `render_pending=1` means a buffer redraw
is due, including during render coalescing. Any of these sets `backlogged=1`.
Vim drains the apply queue and renders dirty text during silence. At terminal
cutover it processes the completion and queued replay frames through the
sequence filter before finalizing. A terminal event can carry an outcome
even if the final host snapshot never arrives.

An open channel may be quiet. A timeout reports silence once per phase until
another acknowledgement or event. Only event delivery resets the progress
clock. The host's `push_complete` rotates the subscribe window. This prevents
a timeout from starting a second subscription while one is outstanding.
`recovery` counts acknowledged resubscriptions. A host observer reporting
loss or a closed channel records `transport_loss` once per transition.
Renewed delivery for that run records `transport_recovery`. A new host
rejecting the run leaves delivery lost. The watcher pauses on channel loss
and retains the last known producer sample.

Health stays live in the editor and host. After host exit a fresh local board
can identify an orphaned run from the journal. A recorded start can survive
without a terminal record, even after a shell command has changed a file.
Use [background step recovery](capabilities.md#after-losing-the-editor-host)
to check each run and its effects before retrying.

## Wire tracing

Raw host and Vim wire traces are forensic tools and are disabled by default.
Enable them only when frame-level investigation is needed:

```sh
TOAS_HOST_STDIO_WIRE_LOG_ENABLED=1
TOAS_HOST_STDIO_DIAG_LOG_ENABLED=1
```

In Vim:

```vim
let g:toas_local_host_wire_log = 1
```

Host diagnostic events still flow through the stdlib DEBUG logger when file
capture is disabled. Structured health and terminal/error responses do not
depend on trace files.

## Producer idle warnings

An async worker resolves the timing policy from the first aligned step's
effective configuration, including the submitted transcript's session overrides.
Ordinary, channel and state steps each use their own resolved configuration.
It keeps that policy in memory for the run, including subsequent bounded turns.
During initial synchronization, before branch resolution, health uses the default.
Both `watch` and `stream_read` use the same producer snapshot builder.
The producer counts accepted output writes in characters for `next_offset`
and in UTF-8 bytes for `health.output_bytes`. This includes both tool progress
and projection writes in process, or decoded stdout chunks for a subprocess.
Poll bounds limit the returned offset and events independently. Health
reports the full live count.

The `default` and `interactive` profiles warn at 5,000 ms. The `patient`
profile warns at 15,000 ms. An explicit `idle_warning_ms` wins over the profile.
The clock measures time since the last meaningful activity, or since run start
while waiting for the first token. At the threshold a running producer reports
`idle` with `warning` severity. Zero warns immediately. Terminal statuses take
precedence.

```toml
[health_timing]
profile = "patient"
idle_warning_ms = 8000
```

Use `/config show health_timing --sources` to inspect authored values and
their sources. A `None` timing field inherits its preset. `/config save`
preserves the profile and explicit fields, including zero. `/config load`
merges those values into the current session.

Only the idle warning window currently follows the selected profile in
producer health. The other four fields round-trip as policy data. Vim uses
`g:toas_watch_first_frame_timeout_ms` (45,000 ms) and
`g:toas_watch_inter_frame_timeout_ms` (15,000 ms) for frame timeouts. Host subscriptions use `TOAS_HOST_SUBSCRIBE_DEADLINE_CAP_S`
or the default profile's 750 ms deadline. Recovery uses adapter-specific timing.

## Verification matrix

The implementation is covered by these test slices:

| Slice | What it protects | Current evidence |
| --- | --- | --- |
| Vim observer payloads | timeout summaries, progress sentinels, transition counters, buffer-local resolution, and compact `:ToasWatchHealth` output | `streaming_watch_delivery_health.vader`, `tests/test_vim_plugin_real_host_smoke.py`, `streaming_local_host_timeout_report.vader`, `streaming_dual_consumer_race.vader`, `streaming_watch_health_two_transcripts.vader` |
| Control-plane board | live `run.health` projection, delayed-first-token vs stalled-stream distinction | `tests/test_control_plane.py`, `tests/vim/test_control_plane_board.py` |
| Timing profiles | independent presets, field overrides and configuration round trips | `tests/test_config.py` and `tests/test_cli.py` |
| Async runs | delayed first token, branch isolation, repeated reads and terminal delivery | `tests/test_run_recovery.py`, `tests/test_runtime_session_host_stream_bridge.py` |

These tests establish contract and integration confidence without treating
synthetic timing as evidence about the eventual cause of a live stall. Real
stall reproductions remain the source for threshold and classification tuning.
