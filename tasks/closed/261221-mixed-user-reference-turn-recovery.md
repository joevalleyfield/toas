Filed as: 261221-mixed-user-reference-turn-recovery
FKA:
AKA: mixed user reference recovery; /run mixed turn suffix drop
Legacy index:

keywords: runtime, recovery, source-reference, mixed-turn, run, active, correctness

Parent: `260831-transcript-source-reference-operations`
Related: `260907-extraction-execution-boundary`; `261221-mixed-proposal-recovery-and-extract-parity`

# Mixed user/reference turn failure recovery

## Intent

Preserve unattempted trailing user/control operations (such as `/shell ...`,
`/config ...`, YAML plans, executable fences, or `$ ...` shell commands) when an
earlier `/run` reference fails in a mixed `## TOAS:USER` or `## TOAS:CONTROL`
turn, keeping source order and `mixed_turn_retry` recovery semantics intact.

## Context & Verified Gap

Probed at baseline `5ab828e4`:

- In `src/toas/runtime/source_reference_operations.py` (`_run`, lines 281–345)
  and `src/toas/runtime/step_runtime.py` (`_handle_user_or_control_frontier`,
  lines 1309–1347), `/run` calls `_append_plan_recovery_consequence(...)` directly
  and emits a node with `"recovery_transition": "frontier"` containing only the
  failed operation's retry and `/run pN.oM..` tail.
- `_handle_user_or_control_frontier` sees `recovery_transition == "frontier"` and
  breaks immediately without appending the trailing remainder of the mixed
  user/control turn (`content[end_of_run:]`) or marking the recovery node as a
  `mixed_turn_retry` (`metadata: {"transient_projection": "mixed_turn_retry"}`,
  `provenance: {"source": "adopted", "mixed_turn_retry": True}`).
- Contrast: if `/run` fails with a completed shell non-zero exit code in a
  mixed turn, `_mixed_turn_retry_content` runs and keeps the trailing turn
  operations; when `/run` fails on a non-shell tool (`read_file`, `write_file`,
  `replace_block`, `python_script` error, or timeout), all subsequent
  operations in the mixed user/control turn are silently dropped.

## Acceptance Criteria

1. When `/run` fails on an operation inside a mixed `## TOAS:USER` or
   `## TOAS:CONTROL` turn that contains subsequent operations (slash commands,
   YAML plans, executable fences, or user shell commands):
   - Preceding completed operations in the turn remain recorded once and are not
     included in the retry turn.
   - The failed `/run` operation is rendered in its authored retry form (with
     registry-aware timeout materialization where applicable), followed by
     `Remaining referenced assistant source (bounded): /run ...` when the
     selected assistant range has remaining operations, followed in source order
     by the unattempted trailing suffix of the user/control turn.
   - Any enclosing policy overlay (`<!-- TOAS:POLICY -->` ... `<!-- /TOAS:POLICY -->`)
     around the failed turn continues to be preserved consistently with
     `_mixed_turn_retry_content`.
   - The emitted retry node uses `mixed_turn_retry` semantics so stepping the
     edited retry turn runs the fixed operation, the remaining `/run` reference,
     and the trailing user/control operations in order without re-running the
     already-completed prefix.
2. Standalone `/run` turns (single-candidate user/control turns) preserve their
   existing recovery projection and persistence behavior.
3. Focused tests verify mixed `/run` recovery (both single-op and multi-op `/run`
   with preceding and following user commands/plans, plus editing and stepping
   the emitted retry turn), end-to-end CLI output is inspected, and full
   `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
   passes.

## Release Note

Mixed `## TOAS:USER` and `## TOAS:CONTROL` turns containing `/run` now preserve unattempted trailing turn operations, enclosing `<!-- TOAS:POLICY -->` framing, and `mixed_turn_retry` semantics when `/run` fails, so adopting and stepping the edited retry runs the fixed operation, any remaining `/run` tail, and the trailing turn operations in source order without re-running the completed prefix.

## Completion Evidence

- Extracted unified `render_mixed_turn_retry_content` (with `_mixed_plan_remainder_body`) in `src/toas/runtime/plan_recovery_projection.py` and `_mixed_turn_retry_node` in `src/toas/runtime/step_runtime.py`:
  - When `_handle_user_or_control_frontier` encounters a `recovery_transition == "frontier"` node from `/run` inside a mixed turn (`recover_on_failure` is `True`), it wraps the rendered retry/remainder/note content with the unattempted trailing suffix after `/run`, preserves any enclosing `<!-- TOAS:POLICY -->` ... `<!-- /TOAS:POLICY -->` overlay, and emits a `mixed_turn_retry` node (`metadata: {"transient_projection": "mixed_turn_retry"}`, `provenance: {"source": "adopted", "mixed_turn_retry": True}`, `recovery_transition: "frontier"`) under `frontier["role"]`.
  - Standalone `/run` turns (`recover_on_failure` is `False`) preserve their existing non-transient adopted recovery node and persistence behavior.
  - Unmaterializable-timeout inert previews (`retry_note is not None`) keep the trailing turn operations outside the closed `text toas-output potency=inert` fence.
- Verified with focused tests in `tests/test_runtime_step_runtime.py` and `tests/test_cli.py`, real `toas step` CLI runs inspecting stdout and `.toas/events.jsonl` across user, control, policy-overlay, cascading failure, and `retry_note` scenarios, `scripts/check_metrics.py --update-ratchet`, and full `./scripts/check.sh`.
