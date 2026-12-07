Filed as: 261206-preserve-transcript-result-nodes-across-mixed-turn-retry-alignment
FKA:
AKA: preserve transcript result nodes across mixed_turn_retry alignment
Legacy index:

keywords: historical, bugfix, transcript, lcp, mixed-turn-retry, result-nodes

# Preserve transcript RESULT nodes across mixed_turn_retry alignment

## Intent

Stop deleting transcript RESULT nodes before LCP alignment when bound_log contains a mixed_turn_retry, so outcomes and user-edited results remain in durable lineage and llm-input.

## Context & Motivation

Observed in `.toas/session-261205-2101-advertise-operator-command-syntax-to-the-model.md` on turn `victor-4` (`n612` in `.toas/events.jsonl`):
- The user authored a mixed turn (`$ ./scripts/check.sh` + `/shell add "./scripts/check.sh"`).
- `$ ./scripts/check.sh` succeeded (`victor-4.p1.o1 OK shell`) and `/shell add "./scripts/check.sh"` failed (`victor-4.p1.o2 ERROR slash_command`).
- `_handle_user_or_control_frontier` (`src/toas/runtime/step_runtime.py:1433-1484`) staged a `mixed_turn_retry` recovery node (`n613`, `parent=n612`) while projecting both `### RESULT` blocks into the transcript.
- On the next `toas step` (`whiskey-4`, `n614`), `src/toas/runtime/step_runtime.py:408-415` deleted `## RESULT` / `### RESULT` nodes from `nodes` at the `mixed_turn_retry` index before LCP alignment (`del nodes[index:end]`).
- As a result, `n614` diverged directly from `n612`, `victor-4.p1.o1` and `victor-4.p1.o2` were never persisted as durable `role="user"` message nodes, and the model (`xray-4` through `delta-5`) never saw the green `./scripts/check.sh` output in `llm-input` even though it remained visible in the user's transcript.

This violates transcript/LCP supremacy: literal transcript content (results, error results, and user edits to results) must reach the durable lineage and `llm-input` unless explicitly filtered by an operator-authorized view (such as `/compact` or channel filtering).

Existing mixed-turn recovery tests live in `tests/test_cli.py:4520-4628`.

## In Scope

- [x] Stop persisting `mixed_turn_retry` as a durable message node / shadow-head ahead of unpersisted `### RESULT` blocks; keep `head` at the executed source node and persist any staged retry metadata as a non-message, non-authoritative record (`related_to` the source message) so `project_transcript` (`toas transcript`) can project it only while the source node has no child messages.
- [x] Remove the pre-LCP `del nodes[index:end]` stripping in `src/toas/runtime/step_runtime.py:408-415` so `## RESULT` / `### RESULT` nodes in the transcript are preserved in durable lineage and `llm-input`.
- [x] Update/replace any calcified `mixed_turn_retry` tests in `tests/test_cli.py:4514-4660` that assert the shadow-head workaround, while keeping partial mixed-turn recovery working when the user edits the staged retry block or branches off after projected results.
- [x] Add regression coverage for a mixed turn with an initial succeeded intent and later failed intent followed by a new user turn after the projected `### RESULT` blocks, asserting both results appear in durable lineage and `llm-input`.

## Progress Evidence

- `src/toas/runtime/step_runtime.py`: removed pre-LCP `del nodes[index:end]` and `mixed_turn_retry` durable-alignment branches in `_build_new_transcript_nodes`; marked `_handle_user_or_control_frontier` staged recovery nodes with `metadata={"transient_projection": "mixed_turn_retry"}`.
- `src/toas/runtime/session_step_edges.py`: extended `is_transient_projection_node` to exclude `mixed_turn_retry` nodes from `persisted_message_nodes` (no shadow-head).
- `src/toas/graph.py` & `src/toas/runtime/step_result_runtime.py`: added `write_staged_recovery_record` (`kind="staged_recovery"`, `related_to=source_message_id`) and projected it in `project_transcript` only when `related_to` is the tip of the lineage.
- `tests/test_cli.py`: added `test_mixed_step_preserves_projected_results_and_edits_in_llm_input` covering succeeded+failed mixed turn followed by operator-edited `### RESULT` and a new turn; existing mixed-turn tests all passed without modification.
- Verification: `uv run ruff check src tests` clean, `uv run mypy` clean across 190 files, `./scripts/check.sh` reached 100.00% coverage (29380 statements, 0 missed across 186 files) with 4371 passed, 9 skipped, 17 deselected, and 8 unrelated `127.0.0.1` loopback proxy failures (`Direct IP access is not allowed`) in `test_runtime_host_stdio_llm_standin_integration.py` (5) and `test_vim_plugin_*` (3).

## Out of Scope

- Changing `## TOAS:ASSISTANT` / `## TOAS:USER` turn-header decoration visibility in `llm-input`.
- General `/compact` or channel-filtered projection work.

## Acceptance Criteria

1. `## RESULT` / `### RESULT` blocks present in the transcript around a `mixed_turn_retry` are preserved in durable message lineage and projected into `llm-input` (including any user edits to those blocks).
2. Existing mixed-turn recovery tests in `tests/test_cli.py` continue to pass, and a new regression test covers the `victor-4` / `whiskey-4` sequence.
3. `./scripts/check.sh` passes with 100% coverage, ruff, and mypy clean.

## Completion evidence

Implementation landed in `d4f023db`. A fresh CLI replay at `1076ebab` ran
`$ echo victor-ok` followed by an invalid shell grant. It emitted a successful
shell RESULT, a failed grant RESULT, and the staged retry. The source was the
only durable message, with the retry stored in a separate `staged_recovery`
record. `toas transcript` reconstructed the retry while the source remained
the tip.

A second process adopted the two RESULT blocks, changed the successful
body to `victor-edited`, and stepped a new `/shell list` turn. The edited
body and the original grant error were durable messages and appeared
together in `toas llm-input`. The current `toas transcript` projection
stopped staging the old retry. A separate workspace adopted the retry with
a corrected `/shell add echo` and recorded the grant. Both replays kept
the original journal bytes as an exact prefix and recorded the initial
shell request once.

The full `./scripts/check.sh` passed with 4,395 tests, 9 skipped, 100%
statement coverage, all 17 acceptance tests, Ruff, and mypy. The loopback
tests ran with proxy variables unset. No additional runtime change was
needed for closure.
