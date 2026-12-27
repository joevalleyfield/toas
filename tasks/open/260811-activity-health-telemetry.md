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

What remains unverified on current operator surfaces is the multi-run /
delayed-first-token workflow: across `toas board` / `:ToasBoard` and Vim
`:ToasWatchHealth` with two running transcripts (one waiting on a delayed first
token, one stalled or delivering normally), can the operator tell which run is
waiting for a model and which has stopped delivering updates?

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

- **Multi-transcript & delayed-first-token visibility:** Exercise `toas board`,
  `:ToasBoard`, and `:ToasWatchHealth` with a delayed first token and two
  concurrent running transcripts to identify concrete gaps in distinguishing
  "waiting for model" from "stopped delivering updates" before adding new
  telemetry.
- **Cutover & adapter evidence:** Distinguish transport/render cutover lag from
  execution stalls, and validate `backlogged` / `transport_lost` and threshold
  defaults against real stall reproductions.
- **Durability question:** Decide whether any stall/failure health summary
  should become a durable record after operator surfaces settle.

## Next Action

Run a bounded investigation (and fix if the seam is clear within V0 boundaries)
exercising two concurrent running transcripts and a delayed first token against
the current board and Vim health surfaces (`src/toas/runtime/control_plane.py`,
`src/toas/runtime/activity_health.py`, `vim/plugin/toas.vim`,
`vim/autoload/toas/board.vim`).
