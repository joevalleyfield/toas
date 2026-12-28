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
