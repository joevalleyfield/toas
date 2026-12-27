Filed as: 260811-activity-health-telemetry
FKA:
AKA: bounded activity health; stall detection telemetry; run health snapshot; transport stall summary
Legacy index:

keywords: runtime, transport, vim, async, stream, telemetry, logging, defaults, active, performance

Parent: `260614-architecture-follow-through-coordination`
Depends on:
Blocks:
Related: `260602-transport-equivalence-certification`; `260530-shell-lane-spawn-semantics`

# Bounded Activity Health Telemetry For Stall Detection

Define and implement a low-volume activity-health signal that makes runtime and
transport stalls diagnosable without using always-on wire logs as the normal
observability surface.

## Current Reality

V0 health infrastructure is implemented and documented in
[docs/activity-health.md](../../docs/activity-health.md):

- Producer snapshots (`activity_health.v0` via `build_activity_health`) run on
  `watch` / `stream_read` responses without advancing `next_seq` or appending
  durable records.
- Timing policy (`HealthTimingProfile`: `default`, `interactive`, `patient`,
  configurable under `[health_timing]`) resolves with `override > profile > default`
  precedence and defaults producer idle warning to 5s.
- Host `push_complete` and Vim (`:ToasWatchHealth`, `:ToasWatchDebug`) expose
  bounded observer metrics and validated `transition_summary` counters; raw
  wire/diagnostic tracing is opt-in (`TOAS_HOST_STDIO_WIRE_LOG_ENABLED=1`,
  `TOAS_HOST_STDIO_DIAG_LOG_ENABLED=1`, `g:toas_local_host_wire_log=1`).

What has been verified and fixed on current operator surfaces (within V0):

- **Control-plane board (`toas board` / `toas board --json` / `:ToasBoard`):**
  `snapshot_runs()` and `_build_run_view()` now attach `build_activity_health`
  as `run.health` on live runs, and `_active_run_detail()` distinguishes
  pre-first-token waits (`llm_request_sending` / `llm_request_sending (idle Xs)`)
  from active streaming (`llm_answer (progressing)`) and post-activity stalls
  (`llm_answer (idle Xs)`).
- **Host subscribe & Vim `:ToasWatchHealth` / `:ToasWatchDebug`:**
  `session_host_stream_bridge` validates and forwards producer `health` on
  `push_complete` (separate from `observer`); `:ToasWatchHealth` and
  `:ToasWatchDebug` without arguments resolve the current buffer's active or
  latest run (or `:ToasBoard` cursor row) instead of leaking
  `g:toas_active_run_id`, and display `run=`, `delivery_idle_ms=`, and a
  separate `producer=...` summary.
- **Adapter timing independence:** Vim's `first_frame_timeout_ms` and
  `inter_frame_timeout_ms` windows now track real event delivery
  (`last_progress_ms` / `timeout_window_started_ms`) instead of resetting on
  `push_ack` or host 750 ms `window_complete` rotations.

## Contract & Decisions

- Producer owns activity `state` (`progressing`, `idle`, `backlogged`,
  `transport_lost`, `terminal`), `severity` (`info`, `warning`, `critical`),
  `phase`, and `reason`. Transport adapters emit separate `observer`
  measurements and never rewrite producer phase or terminality.
- Health reads are purely observational: never advance cursors or append
  durable history records on polls/timeouts.
- Raw wire tracing remains an explicit opt-in forensic tool.
- Timing fields stay independently overridable rather than coupled multipliers.

## Open Fronts

- **Cutover & adapter evidence:** Distinguish transport/render cutover lag from
  execution stalls, and validate `backlogged` / `transport_lost` and threshold
  defaults against real stall reproductions.
- **Durability question:** Decide whether any stall/failure health summary
  should become a durable record after operator surfaces settle.

## Next Action

Exercise `backlogged` / `transport_lost` / cutover lag against real stall
reproductions and decide whether any stall/failure summary needs a durable
record.
