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

## Delivered

The producer owns phase, activity and terminality. Vim distinguishes queued
frames, unapplied bytes, deferred redraws, timeout, and explicit loss.
The latest host window and producer sample survive terminal cleanup. The
bounded observer history stays in memory. The v0 reader accepts existing
states and the producer continues to emit progressing, idle and terminal.
See [activity health](../../docs/activity-health.md) for the operator guide.

Earlier slices exposed active producer health on the control-plane board,
resolved Vim health by buffer or board row, separated frame deadlines from
subscribe rotations and honored each run's idle warning configuration.

## Verification

On 03e6a676 a real Vim run with an 80-delta burst completed with six queued
frames, zero terminal transitions and a stale 236-byte producer snapshot.
The terminal event stopped the pump before the projection and completion.
Waiting for completion alone still left four queued replay frames because
a timeout started a second subscription. With the host killed during
silence, Vim reported open delivery until exit.

Reproduce with `:ToasStep` on a fresh USER transcript containing `hello`
and an OpenAI-compatible stream sending `begin `, then the numbers 0 through
79 with spaces after 900 ms, then `end` after 2.2 s. Set
`g:toas_watch_max_frames_per_tick=1`, `g:toas_watch_render_interval_ms=600`
and `g:toas_watch_inter_frame_timeout_ms=1000`. Read `:ToasWatchHealth`
throughout. With the fix, the queue reached 78 frames, then zero while
render remained pending. The redraw caught up before completion. The final
buffer contained the exact answer once, with zero pending, one terminal
transition and terminal producer health at 239 answer bytes.

With normal settings the same answer completed cleanly. A subsequent
`$ echo once >> effects; echo NEXT` step wrote once and rendered NEXT once.
A 6.5 s hold before or after the first token produced idle warnings at
5,343 and 5,137 ms respectively. Both completed with open transport and
no frame timeout. The defaults still distinguish these waits from lost
delivery.

For loss, omit the burst and terminate the host identified by `:ToasHostPid`
after two seconds. The pre-exit timeout showed open transport. After exit
and `:ToasRecover`, Vim reported one loss, zero recoveries, zero terminal
transitions and a stale producer. The marker and partial answer remained.
A fresh `toas board --local` reported the orphaned run from the single
started record. This supports live-only delivery observations.

Public regressions cover the frame budget, replay, render drain, timeout,
loss, recovery and cancellation. The full eight-worker check passed.

## Release Note

Vim watch health distinguishes queued work, delayed redraws and lost delivery
from producer activity. Completed runs retain their final host and producer
samples, and an interrupted watcher points to local board inspection.
