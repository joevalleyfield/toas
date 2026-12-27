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

`ToasWatchHealth` is the compact operator view. It reports transport state,
pending events, timeout status, decode/apply/render timing, resubscription and
recovery counts, transport transitions, terminal transitions, and the latest
transition. `ToasWatchDebug` retains the structured observer object and a
bounded recent history for deeper inspection.

Host stream clients receive the host observer on `push_complete`. It includes
bounded pacing counters, progress timing, and a `transition_summary` for
timeout, upstream transport loss, and terminal outcomes.

The observer contract is validated at the Vim/host boundary. Vim uses `-1`
for an absent progress timestamp in its compact status line; host payloads use
`null`. Invalid health enums, counters, transition kinds, and transition
reasons are rejected rather than exposed as malformed summaries.

Runtime clients receive the producer-owned `health` object on `watch` and
`stream_read` responses. Producer health and adapter observations are separate:
the producer owns activity state and phase; Vim/host own delivery, queue, and
transport observations.

## Vocabulary

Producer state is one of:

- `progressing`: recent meaningful producer activity;
- `idle`: no meaningful activity yet, or the warning window has elapsed;
- `backlogged`: an observer has evidence of queued consumer work;
- `transport_lost`: an observer has explicit transport-loss evidence;
- `terminal`: the producer has reached success, failure, or cancellation.

Severity is `info`, `warning`, or `critical`. A quiet run is not automatically
transport loss, and a timeout does not identify the model, host, or editor as
the cause. Unknown causes remain `unknown` rather than being guessed.

Common producer reasons are `recent_activity`, `no_progress`,
`consumer_backlog`, `subscribe_timeout`, `host_unavailable`,
`terminal_success`, `terminal_failure`, and `cancelled`.

Adapter transition summaries aggregate `resubscribe`, recovery, transport
loss/recovery, and terminal transitions. They expose counters plus the latest
kind/reason/timestamp; they do not retain one record per poll or frame.

`last_progress_at_ms` is the elapsed time from the run start to the most recent
observed event delivery. It is `null` in host snapshots and `-1` in the Vim
summary when no progress has been observed. `longest_idle_ms` is the largest
measured gap between run start/progress observations; timeout reporting updates
it without inventing a progress timestamp. Both values reset for each run.

## Reading a silent stall

When no event arrives, the timeout reporter is the evidence. A Vim health line
with `timeout=1:subscribe_timeout` means the subscribe window crossed its
configured first-frame or inter-frame timeout. It also reports pending queue
depth and retry/recovery counters. The report is throttled to one update per
silent timeout phase and resets when a subscribe acknowledgement arrives.

Interpretation:

- timeout with `transport=open`, no pending events, and no recovery: the
  observer knows only that delivery made no progress;
- timeout followed by a resubscription and recovery: the stream window was
  renewed, but the cause remains unknown;
- explicit `transport=lost`: the adapter observed host/channel failure;
- terminal failure: use the terminal error and producer health as authoritative
  failure evidence, not the adapter timeout alone.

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
`g:toas_watch_first_frame_timeout_ms` and `g:toas_watch_inter_frame_timeout_ms`
for frame timeouts. Host subscriptions use `TOAS_HOST_SUBSCRIBE_DEADLINE_CAP_S`
or the default profile's 750 ms deadline. Recovery uses adapter-specific timing.

## Verification matrix

The implementation is covered by three complementary test slices:

| Slice | What it protects | Current evidence |
| --- | --- | --- |
| Vim observer payloads | timeout summaries, progress sentinels, transition counters, and compact `:ToasWatchHealth` output | focused Vader observer suites pass |
| Timing profiles | independent presets, field overrides and configuration round trips | `tests/test_config.py` and `tests/test_cli.py` |
| Async runs | delayed first token, branch isolation, repeated reads and terminal delivery | `tests/test_run_recovery.py` |

These tests establish contract and integration confidence without treating
synthetic timing as evidence about the eventual cause of a live stall. Real
stall reproductions remain the source for threshold and classification tuning.
