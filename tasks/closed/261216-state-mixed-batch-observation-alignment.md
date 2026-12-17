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

- [x] Reproduce / audit the mixed-batch (`[failed, completed, completed]` and similar orderings) mismatch deterministically in tests.
- [x] Verify projection/adoption/observation alignment so every batch operation preserves its exact index, status, payload, and artifact descriptor across adopted stdout, durable journal records, and the next `observation.tool_outcomes` wire packet.
- [x] Verify end-to-end CLI artifact output and full `./scripts/check.sh` (100% coverage).

## Root Cause and Resolution (2026-12-17)

- **Root cause (verified from git/jj history):** At baseline `3e7f999d` (when the Qwen probe in `261010-rolling-tool-failure-memory` ran), `src/toas/cli_session_commands.py` collected `result_nodes` only from outcomes that had `outcome.get("result")` (completed operations) and appended `outcome_failure_lines` onto the end of `rendered_results`. For `[failed, completed, completed]`, stdout therefore emitted only two `### RESULT` blocks with the failure diagnostic appended inside the second (West) block. On the next inference, positional reconciliation in `_reconcile_tool_outcomes` zipped 3 `prior_outcomes` against 2 `user_results`, shifting index 1's payload onto index 0, shifting index 2's payload + the failure line onto index 1, and dropping index 2.
- **Already-landed runtime fix (verified):** Commit `76a7418c4a64` (`fix(state): preserve batch result identity and explicit user intent`, closing `tasks/closed/261201-preserve-state-batch-result-identity.md`) replaced that flattening/append renderer with `state_batch_result_nodes()` (in `src/toas/runtime/state_step.py`, invoked by `src/toas/cli_state_projection.py:emit_batch_or_terminal`) and `_identified_batch_observation()`. Every batch outcome — including failed outcomes without result nodes — now renders its own `### RESULT state_result=<transition_id>/<operation_id>/<index>/<part>` block, and compound observation correlates each adopted section back to its journal `state_tool_result` by unique tag rather than position.
- **Regression coverage added:** Added `test_state_mixed_batch_preserves_alignment_across_stdout_journal_and_wire_packet` in `tests/test_cli_session_commands_state_step.py` covering `[failed, completed, completed]`, `[completed, failed, completed]`, and `[failed, failed, completed]` across the full model-inferred `STATE/1` -> `STATE/2` (batch) -> execute -> verbatim adoption -> `STATE/3` flow, asserting exact alignment of index, status, `operation_id`, `error`, payload content (with no cross-slot leakage), and `captured_artifact` descriptors across adopted stdout, durable `state_tool_result` journal records, and the next `observation.tool_outcomes` wire packet.
- **End-to-end CLI verification:** Ran `python -m toas prompt state/swe_v1` followed by three fresh `python -m toas step` subprocesses against a deterministic loopback SSE responder for the exact `[failed, completed, completed]` (`east-final.txt` absent, `east-fallback.txt` = silver, `west-report.txt` = juniper) scenario. Step 2 emitted three distinct `### RESULT state_result=.../{0,1,2}/0` blocks in exact order (failed primary first, East fallback second, West report third), and Request 2 delivered all three aligned `observation.tool_outcomes` (`index` 0 failed with `captured_artifact=None`, `index` 1 completed with `east_fallback`, `index` 2 completed with `west_report`, `user_results=None`).
- **Status:** Ready to close.
