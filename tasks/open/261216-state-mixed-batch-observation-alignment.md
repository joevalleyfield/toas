Filed as: 261216-state-mixed-batch-observation-alignment
FKA:
AKA: state-step mixed-batch observation mismatch
Legacy index:

Related: `261010-rolling-tool-failure-memory`

keywords: active, bugfix, state-step, observation, projection

# Fix state-step mixed-batch observation alignment

## Intent

Reproduce and fix the mixed-batch observation misalignment recorded in `261010-rolling-tool-failure-memory` where a state-step batch containing both failed and completed operations (`[failed, completed, completed]`) produces misordered/merged adopted RESULT blocks and misaligned `observation.tool_outcomes` indices.

## Context

From `tasks/open/261010-rolling-tool-failure-memory.md#adjacent-mixed-batch-observation-mismatch`:
- A 3-operation state batch produced indexed journal results `[failed, completed, completed]`.
- Adopted stdout placed the two successful RESULT blocks first and appended the failure line into the last RESULT block.
- The next model request contained only two `observation.tool_outcomes`: index 0 kept the failure metadata with index 1's payload, index 1 kept index 1's artifact descriptor with index 2's report + the failure line, and index 2 was dropped.

## In Scope

- [ ] Reproduce the mixed-batch (`[failed, completed, completed]` and similar orderings) mismatch deterministically in tests.
- [ ] Fix projection/adoption/observation alignment so every batch operation preserves its exact index, status, payload, and artifact descriptor across adopted stdout, durable journal records, and the next `observation.tool_outcomes` wire packet.
- [ ] Verify end-to-end CLI artifact output and full `./scripts/check.sh` (100% coverage).
