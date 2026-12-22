Filed as: 261222-offline-replay-paused-results
FKA:
AKA: missing session replay loses tool observations; offline blocked transcript reconstruction
Legacy index:

keywords: runtime, offline, projection, recovery, correctness, active

Related: `261221-multi-plan-command-decision-handoff`; `260627-history-affordances-semantic-restaging`

# Preserve paused execution results when reconstructing offline sessions

## Intent

Reconstruct the observed outcomes of a blocked offline run when the working
transcript is absent, so the next model call knows which operations completed,
which were blocked and which remain unattempted.

## Verified gap (2026-12-22)

Create a transcript with two callable plans containing, in order,
`touch prefix-marker`, `mkdir denied-marker`, `touch suffix-marker`. Use an
executable grant policy allowing only the first command. Run
`toas offline run --max-turns 1` to obtain the allow/deny block, delete only
the transcript, then run `toas offline resume <id> --reply deny --max-turns 4`.
Use a local deterministic model endpoint returning a quiescent response.

The fresh CLI exits 0 with `quiescent (1 turn(s))` and the original journal
bytes and prefix side effect are intact, but the actual HTTP model request lacks
both `[OK] exec` and `[BLOCKED] exec` observations. It contains the original
plan including suffix-marker and the deny instruction. With the session left
intact, the identical experiment's outgoing model input contains both RESULT
observations. This was reproduced with the denial in either plan (indices 0
and 1). Without the results, the model cannot distinguish completed work from
unattempted work and may propose repeating side effects.

`src/toas/runtime/offline_runner.py:_load_or_replay_session` reconstructs the
missing session through `src/toas/graph.py:project_transcript`, which projects
message history and selected control overlays but not unadopted tool results.
The behavior is not specific to compound request payloads.

## Acceptance

- Missing-session offline resume reconstructs the completed and denied
  observations from the paused execution and preserves the original plan.
  The next model input conveys these facts and the operator's decision.
- No attempt is executed twice, and original message and tool history remains
  immutable. Existing operator-edited transcript safeguards remain effective.
- Cover both allow and deny and the single/compound plan representations in
  the actual fresh-process replay artifact and model request.

## Resolution (2026-12-22)

Added `src/toas/runtime/offline_replay_edges.py` (`reconstruct_paused_transcript`)
and wired `src/toas/runtime/offline_runner.py:_load_or_replay_session` to use it
when reconstructing a missing paused working transcript. Instead of dropping
unadopted `## RESULT` observations via message-only `project_transcript`, the
reconstructor locates the paused step's `tool_result` records in `events.jsonl`
before the `block` record (matching `command_decision_id` / `execution_id` for
`allow_deny` and `bash exec` blocks, or the contiguous paused-step results before
adopted recovery turns for `authorization` blocks), formats each payload via
`shape_result_content`, and places the `### RESULT` turns right after the
source frontier message without duplicating earlier already-adopted results.

Verified via unit/integration tests and fresh-process `python -m toas offline`
CLI runs against a local HTTP model endpoint with `session.md` deleted before
resume across single-plan and compound multi-plan (`plan_index` 0 and 1)
representations for both `allow` and `deny`, plus `bash exec` and
`authorization` free-text blocks and multi-turn lineages. Original journal bytes
and completed prefix side effects remained untouched, unattempted suffix
operations never ran, and the outgoing model request contained `[OK] exec` and
`[BLOCKED] exec` observations alongside the original plan and operator reply.
Existing `_is_transcript_edited`, `--force`, and `transcript_sha256` safeguards
remain intact.

## Release Note

Missing-session `toas offline resume` now reconstructs the paused execution's
completed and blocked `### RESULT` observations from `events.jsonl` alongside the
original plan, so the next model call sees what succeeded, what was blocked, and
what remains unattempted.
