Filed as: 261229-route-toasoutline-over-warm-host-daemon-rpc
FKA:
AKA: route toasoutline over warm host/daemon rpc
Legacy index:

keywords: active, perf, vim, rpc, outline

# Route ToasOutline over warm host/daemon RPC

## Intent

Move Vim :ToasOutline refreshes onto the persistent host/daemon channel (with CLI/job fallback) to avoid spawning a fresh toas subprocess and cold-importing Python modules on every outline refresh, especially on Windows/Trellix/MSYS.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.
