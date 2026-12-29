Filed as: 261229-route-toasrecoverystate-over-warm-host-daemon-rpc
FKA:
AKA: route toasrecoverystate over warm host/daemon rpc
Legacy index:

keywords: active, perf, vim, rpc, recovery

# Route ToasRecoveryState over warm host/daemon RPC

## Intent

Move Vim ToasRecoveryState checks onto the persistent host/daemon channel (with CLI fallback) to avoid spawning a fresh toas recover subprocess on every recovery probe, especially on Windows/Trellix/MSYS.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.
