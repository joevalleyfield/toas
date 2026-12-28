Filed as: 261228-retire-stream-read-aggregate
FKA:
AKA: stream_read.out retirement; output watermark
Legacy index:

keywords: transport, implementation, active, legacy, stream, watch, runtime

Parent: `260614-legacy-and-fidelity-adapter-precedence`
Depends on: `261227-reconcile-unscoped-llm-done-and-stream-read-callers`

# Retire the stream_read aggregate

## Intent

Following an async run should transfer only new events and current metadata.
An empty resume currently resends every prior progress and projection write.
The producer also retains a second text buffer to supply the offset and
health counters.

## Reproduction and acceptance

In a disposable workspace with a loopback model, run `toas step --async 2`
on a user shell line `$ printf first; sleep 1; printf second; printf "é%.0s" {1..16384}; printf x >> effects`.
Poll `stream_read` and resume with its `next_seq` and `next_offset`. At
`454186d7` the empty daemon window carried 33,243 characters of old text
(66,011 UTF-8 bytes). The host returned the same aggregate after a subscription
resumed across its deadline.

Remove outgoing `out` and count accepted writes incrementally. Preserve
event payloads, independent bounds, output-only wakeups, terminal status,
health and diagnostics. Keep input support for older peers without events.
Compare daemon and host reads, live progress, completed watch, recovery,
explicit continuation and journal prefix. Document client migration.

## Verified closure

The daemon and host now return only the event window and metadata.
The worker counts accepted text in characters and UTF-8 bytes as it writes.
Watch and follow use the character watermark. Health reports the live byte
count even under a poll cap. The demo renderer accepts legacy `out` only
from older peers without an event list. [Client migration](../../docs/protocol-notes.md#read-windows-and-display)
describes how to resume and render.

With the shell input above and a loopback reply of `draft answer`, both
transports reported 33,243 characters and 66,011 bytes. The empty daemon
payload (UTF-8 JSON) fell from 66,482 to 439 bytes. The stdio host response
frame fell from 66,559 to 516 bytes. Host subscription resumed after a request
deadline at sequence 3 and delivered all 45 events exactly once, matching
the host poll. The daemon poll capped at sequence 44 ended on `llm_done`
with status `running`. Its next read delivered only `run_done`.

Live watch labeled progress and final transcript. Completed watch and recovery
matched the baseline byte for byte. The submitted session stayed intact until
explicit adoption. A fresh `toas step` appended `y` to the single `x` in
`effects`, preserving the journal prefix and the original recovery.
Tests cover partial subprocess writes, cancellation and failure, independent
bounds, output growth without events and event delivery without output growth.

## Release Note

Daemon and stdio host `stream_read` responses omit cumulative `out`.
Read `events` and resume with both returned cursors to avoid replaying prior output.
