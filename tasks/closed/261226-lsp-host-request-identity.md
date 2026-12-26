# Keep concurrent LSP host requests distinct

Filed as: 261226-lsp-host-request-identity
FKA:
AKA: simultaneous LSP steps; host request collisions
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
keywords: transport, hardening, historical, correctness, async, lsp

## Intent

Start two open transcripts in one workspace with distinct LSP request IDs
before either RUN marker appears. A delayed model completes both runs in the
journal, but one editor step times out before receiving the run ID. The LSP
host bridge can assign the same millisecond-based ID to concurrent requests,
replacing an outstanding response waiter.

## Acceptance

Use distinct host IDs for each request even within one clock tick. Test
concurrent step, cancel, continuation and snapshot requests through the
bridge. Verify actual stdio delivery of both replies and inspect their
provenance. Preserve stream subscriptions and avoid resubmitting work.

## Verification

The bridge now assigns a sequence number to each request. A fixed-clock
test in `tests/test_lsp_adapter.py` produced eight unique IDs across two
requests each for step, cancel, continuation and snapshot. Before the
change, these eight requests shared four IDs.

A second race attached the later commit to the other surface's answer.
The step now pins its selected parent before generation, including n0
for an empty journal. Explicit divergence parents and successor boundaries
take precedence. The operator API test interleaves another commit during
generation for both an empty journal and an existing tip.

Real stdio steps with distinct request IDs and delayed model replies
completed on both surfaces. Both user messages had parent n0 and each
answer had the right user parent. Both original transcripts aligned.
Two concurrent snapshots reported both active run IDs. Targeted cancels
finalized both corresponding runs and recorded their cancellation.

## Release Note

Concurrent LSP steps now deliver both replies to their intended documents
and preserve the selected parent even if another run commits first.
