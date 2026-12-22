Filed as: 261221-mixed-proposal-recovery-and-extract-parity
FKA:
AKA: mixed assistant proposal recovery; python toolset /run recovery; /extract active fence parity
Legacy index:

keywords: runtime, recovery, source-reference, extract, stage, run, active, correctness

Parent: `260831-transcript-source-reference-operations`
Related: `260901-source-reference-recovery-integration`; `260901-retry-materialization-adapters`; `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`

# Mixed-proposal recovery and `/extract` / `/stage` / `/run` parity

## Intent

Ensure a concrete mixed assistant proposal (combining YAML, `json exec`,
`python exec toolset=...`, or executable language/write/replace fences) recovers
source-preservingly on failure without running or dropping the remaining plan,
and reconcile shipped `/extract`, `/stage`, and `/run` behavior across all
active executable fence lanes.

## Context & Verified Gaps

1. **Mixed assistant frontier recovery drops or overruns remaining plans (`src/toas/runtime/step_runtime.py:994-996,1074-1102,1167-1199`)**:
   - `following_candidates` is only populated when
     `candidate.get("toolset", "toas") is None or feeds_back_tool_errors()`. In
     interactive `toas step`, a failure in a leading YAML, `json exec`, or
     `python exec toolset=toas` plan sets `has_following_scope=False`, so later
     candidates still execute *after* emitting the `Retry failed operation`
     user turn.
   - Even when `following_candidates` is populated (e.g., `write`, `replace`,
     `bash exec`), non-authorization failures skip line 1074 and stage only the
     failed candidate's `plan`, silently dropping `following_candidates`.
   - `_append_plan_recovery_consequence` checks `has_python_toolset_fence(frontier_content)`
     across the whole turn and calls `extract_plan_source(frontier_content, plan=plan)`
     on the concatenated multi-candidate plan, losing authored YAML/fence source
     in mixed turns or leaving `ref('bN')` dangling without its `block_id=`
     inert fence.

2. **`/run` fails to preserve `python exec toolset=...` and non-timeout fences (`src/toas/runtime/source_reference_operations.py:91-106,272-292`)**:
   - Multi-operation `python exec toolset=...` falls through `_candidate_operation_sources`
     as `"unknown"`, dumping YAML in `Retry failed operation`.
   - Single-operation `python exec toolset=...`, `write`, and `replace` fences
     are passed unconditionally to `materialize_executable_fence_timeout`,
     which refuses them (`patched fence is not executable`) and wraps the retry
     in an inert block even though `write_file`/`replace_block` declare no
     `timeout_s` and toolset calls carry `timeout_s` as a per-call kwarg.

3. **`/extract` lags `/stage` and `/run` (`src/toas/runtime/frontier_resolution.py:368-497`)**:
   - `extract_frontier_assistant_candidates` discovers only unmarked YAML,
     XML `<tool_call>` (plus malformed XML repairs), and `json exec`, and orders
     YAML ahead of explicit fences instead of preserving true source order.
   - Active `python exec toolset=...`, `bash exec`, `python exec`, `write`,
     `replace`, and `# toas:` body-marker fences supported by `toas step`,
     `/stage`, and `/run` return no candidates on `/extract`.

## Acceptance Criteria

1. **Mixed assistant proposal recovery (`step_runtime.py`, `frontier_resolution.py`)**:
   - Failing on an earlier candidate in a mixed assistant turn (both
     authorization denials and non-shell interactive failures) stops subsequent
     candidates from executing and preserves all remaining operations in
     `Remaining forward plan` (preserving completed shell stop-without-retry
     behavior).
   - Recovery preserves the failed candidate's closest authored source form
     (YAML stays YAML, executable fences keep their fence form, `python exec
     toolset=...` stays Python toolset and resolves/carries any referenced
     `block_id=` blocks so the retry turn is directly steppable) rather than
     applying a turn-wide `has_python_toolset_fence` rewrite.
   - Fixing the retry and stepping promotes and runs the staged remaining plan
     cleanly.

2. **`/run` & `/stage` source-preserving recovery (`source_reference_operations.py`)**:
   - `/run` over single- or multi-operation `python exec toolset=...` preserves
     `python exec toolset=...` on failure (materializing `timeout_s` as a
     keyword argument only when the failed tool's registry schema declares
     `timeout_s` and it is unset, and keeping any `ref(...)` blocks
     self-contained), plus `Remaining referenced assistant source (bounded): /run ...`.
   - `/run` over executable fences whose tool declares no `timeout_s` (such as
     `write` / `replace`) preserves the authored fence cleanly without an
     inert `"Timeout could not be safely materialized"` refusal.

3. **`/extract` parity (`frontier_resolution.py`, `operator_command_replay.py`)**:
   - `extract_frontier_assistant_candidates` / `/extract` discovers all active
     executable fence lanes (`python exec toolset=...`, `bash exec`, `python exec`,
     `write`, `replace`, body-marker `# toas:` fences, `json exec`, XML, YAML)
     in true source order matching `/stage` and `/run` (`p1`, `p2`, ...).
   - `projection_shape="auto"` preserves authored fences verbatim (including
     referenced `block_id=` inert blocks for `python exec toolset=...`),
     `"yaml"` and `"shell"` render their respective projections, invalid fences
     report in `skipped`, and plain inert fences remain unextracted.

4. **Verification**:
   - Focused tests covering mixed assistant proposals, `/run` on `python exec toolset=toas`
     (including `ref(...)`) and `write`/`replace` fences, and `/extract` parity
     with `/stage` and `/run`.
   - End-to-end CLI / artifact check inspecting real rendered recovery and
     `/extract` outputs.
   - Full `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
     passes with 100.00% coverage, Ruff, mypy, workboard invariants, and
     design-metric ratchet.

## Release Note

Mixed assistant proposals (combining YAML, `json exec`, `python exec toolset=...`, and active language/`write`/`replace`/`# toas:` fences) now recover source-preservingly on failure without dropping or overrunning remaining plans, while `/run` and `/extract` share consistent source-ordered fence discovery, `ref(...)`/search context preservation, and registry-aware timeout materialization.

## Completion Evidence

- Mixed proposal recovery (`src/toas/runtime/step_runtime.py`, `src/toas/runtime/step_result_runtime.py`, `src/toas/runtime/plan_recovery_projection.py`, `src/toas/runtime/toolset_fence_lanes.py`, `src/toas/runtime/frontier_resolution.py`):
  - `_route_frontier_consequence_path` passes `following_candidates` regardless of `toolset`; `should_stop_following_candidates` halts subsequent candidates whenever `recovery_staged` or `authorization_denied` holds while keeping completed-shell non-zero stop-without-retry intact.
  - `resolve_recovery_plan_parts` and `resolve_remainder_source` preserve each failed candidate's authored source form (including `ref(...)` inert blocks and `search` context) and preserve authored YAML spans, `python staged toolset=...`, or `yaml staged` across remaining operations.
- `/run` and `/stage` recovery (`src/toas/runtime/source_reference_operations.py`):
  - `_candidate_operation_sources` and `_materialize_retry_projection` recognize single- and multi-operation `python exec toolset=...`, `json exec toolset=...`, `yaml exec`, `write`, and `replace` fences, inject `timeout_s` only when declared in `REGISTRY` and unset, preserve `ref(...)`/search blocks, and skip timeout materialization for tools without `timeout_s`.
- `/extract` parity (`src/toas/runtime/frontier_resolution.py`, `src/toas/runtime/yaml_healing.py`):
  - `extract_frontier_assistant_candidates` discovers all active fence lanes, XML, and YAML/loose commands in true source order matching `p1, p2, ...`, preserves `ref(...)`/search context under `projection_shape="auto"`, reports invalid active fences in `skipped`, and leaves plain inert/`yaml staged` blocks unextracted.
- Verified with focused tests in `tests/test_runtime_step_runtime.py`, `tests/test_runtime_source_reference_operations.py`, `tests/test_step_frontier.py`, and `tests/test_cli_session_commands.py`, real `toas step` CLI artifact inspection, `scripts/check_metrics.py`, and full `./scripts/check.sh`.

