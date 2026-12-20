Filed as: 261220-scope-tactical-workarounds-in-compaction-handoff-prompts
FKA:
AKA: scope tactical workarounds in compaction handoff prompts
Legacy index:

keywords: active, feature, prompts, compaction, handoff, epistemology

# Scope tactical workarounds in compaction handoff prompts

## Intent

Separate durable rules from session-observed workarounds in compaction/handoff_v1 and handoff_v2 by keeping workarounds under Observations with scope, anchor, and event-based revisit when triggers.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.

## Verification (2026-12-20)

- Updated [handoff_v2.txt](../../src/toas/assets/prompts/compaction/handoff_v2.txt) and [handoff_v1.txt](../../src/toas/assets/prompts/compaction/handoff_v1.txt) to keep tactical tool/parser workarounds under `Observations` with `scope`, `anchor`, and event-based `revisit when` triggers, and reserve `Policy / Procedure Updates` for durable rules / invariants.
- Added `test_handoff_prompts_scope_workarounds_under_observations` in [test_prompts.py](../../tests/test_prompts.py).
- Verified `uv run pytest tests/test_prompts.py --no-cov -q` (`93 passed in 0.44s`), `uv run ruff check tests/test_prompts.py` (`All checks passed!`), and inspected the rendered output of `uv run toas prompt compaction/handoff_v2`.
