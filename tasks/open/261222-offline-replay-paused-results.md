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
