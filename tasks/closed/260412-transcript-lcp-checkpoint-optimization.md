Filed as: 365-transcript-lcp-checkpoint-optimization-for-modifier-resolution
FKA: 365-transcript-lcp-checkpoint-optimization-for-modifier-resolution
AKA: lcp optimization; modifier checkpoint; transcript replay
Legacy index: 365

keywords: runtime, investigation, performance, lcp, modifier

# Transcript LCP Checkpoint Optimization

Optimize transcript-modifier resolution (`/shell`, `/env`, related command-derived state) using LCP/checkpoint state recovery plus tail replay.

## Decision

Closed 2026-11-24. Rejected the checkpoint proposal.

The proposed checkpoints would cache the environment overrides and shell
permissions derived from transcript entries. The prefix comparison itself
already works on parsed messages in memory. In a local warm-cache benchmark
with synthetic histories, a fully matching prefix took 0.84 ms for 10,000
turns and 4.56 ms for 50,000 turns. The default hot journal soft limit is 4 MB.

The investigation found no measured operator latency problem that warrants
adding checkpoint state and validating it across transcript edits and branches.
The cause of the reported production hangs remains unverified. This closure
creates no performance follow-up.

## Original Proposal

## Why Now

Correctness fixes should land first, but full transcript rescans each step are unnecessary once we can recover effective state at a known checkpoint and apply only tail deltas.

## Scope

- define checkpoint state shape for modifier-derived effective runtime state
- recover modifier state at bind/LCP or nearest prior checkpoint
- replay only tail modifier commands to frontier
- preserve exact behavior parity with correctness-first implementation
- benchmark and document expected performance and replay-scale wins

## Intended Behavior

- modifier resolution remains semantically identical to full replay
- step-time overhead scales with tail size rather than full transcript size

## Constraints

- no hidden mutable semantics outside durable history
- checkpoint data must be reconstructible and auditable
- optimization must not change user-visible behavior

## Done When

- checkpoint/tail approach is implemented and tested against full-replay parity
- performance improvement is measured and documented
