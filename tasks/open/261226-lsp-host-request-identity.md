# Keep concurrent LSP host requests distinct

Filed as: 261226-lsp-host-request-identity
FKA:
AKA: simultaneous LSP steps; host request collisions
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
keywords: transport, hardening, active, correctness, async, lsp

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
