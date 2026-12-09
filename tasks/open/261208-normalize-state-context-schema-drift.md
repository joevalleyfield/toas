Filed as: 261208-normalize-state-context-schema-drift
FKA:
AKA: state.context key drift cleanup; 3B model state_patch normalization
Legacy index:

keywords: active, ux, state-step, schema, low-hanging-fruit

# Normalize misplaced top-level state keys out of state.context

Prevent small-expert models (e.g. 3B active experts) from drifting top-level state keys (`status`, `risks`, `open_questions`, `next_steps`) into `state.context`, either via prompt tightening, deterministic post-merge cleanup in `state_step.py`, or both.

## Context

Observed in `.toas/session-261208-1851-create-a-scratch-workspace.md`: the model nested `status`, `risks`, and `open_questions` inside `state.context` alongside the top-level `state` keys.

## Scope

1. Decide between / combine:
   - Deterministic harness normalization (e.g. promoting/deduplicating misplaced `status`/`risks`/`open_questions`/`next_steps` from `state.context` when top-level keys already exist or belong at root).
   - Tightening `swe_v1` / state-step instructions so the schema boundary for `context` vs. top-level `state` is explicit.
2. Add regression tests for `state_patch` normalization.

## Acceptance

- Misplaced top-level state keys inside `state.context` are prevented or normalized cleanly without losing data.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.
