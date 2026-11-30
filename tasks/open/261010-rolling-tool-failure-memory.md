# Rolling Tool Failure Memory in Compound Observation

Filed as: 261010-rolling-tool-failure-memory
FKA:
AKA: rolling failure memory; recent tool attempt memory; dead end tracking; observation failure trail
Legacy index:

keywords: runtime, observation, state-step, error-recovery, in-context-learning, inception

Parent: `260926-state-step-requirements`
Related: `261009-batch-tool-non-fatal-execution-mode`

Status: OPEN; maintain a compact rolling log of recent tool attempts and failures in observation to prevent repeating dead ends

## Context and Motivation

Under state-step's single-turn ephemeral observation model, tool outcomes disappear from context on subsequent turns unless the model manually summarizes them into `state.notes`.

When a tool attempt fails (such as issuing a command with an invalid relative path), the model adapts on the immediate next turn, but several turns later it has no memory of the earlier failure and repeats the exact same failing command. Without a trail of recent attempts, the model lacks opportunity for in-context learning across turns.

## Intent

Provide a compact rolling record of recent tool attempts and failure outcomes in the compound observation so the model retains awareness of recent dead ends and avoids repeating known errors.

## State observation retention probe

On 2026-11-30 at baseline `36229295`, two scratch workspaces started from
`toas prompt state/swe_v1`. In each, five fresh `toas step` processes
produced four captured JSON requests to a deterministic loopback responder.
The operator adopted stdout after each step. The first inference proposed
`read_file` for an absent file. The next step made no model request and
emitted an inert `[FAILED]` result. The first inference after execution
received one failed `read_file` outcome with its missing-file error and
traceback.

After one accepted progress-only state transition, the next request had
updated progress and an empty `observation.tool_outcomes`. The failed file
name was absent from the entire request. It stayed absent after a second
progress update. In the control workspace, the first post-failure proposal
also summarized the absent file under `state.notes.uncertainties`. The
following two requests still had empty tool outcomes and retained that
explicit summary in the current state.

Both journals preserved their byte prefixes at every step. Each recorded
one `state_tool_result` with status `failed`, matched to the original
`state_tool_request` by transition ID and operation index. The failure
remained visible in the adopted working transcript. Read-only
`toas transcript` preserved the historical proposal and omitted the
`[FAILED]` result body, leaving the journal byte-identical. This projection
difference is adjacent to the [state result history investigation](261010-state-result-history-sideslip.md).
The model packet matches the documented single-turn observation contract.
The loopback responder establishes when
evidence drops from model input. It cannot measure repeated behavior in
a local model. Runtime code was unchanged and the full suite was not rerun.

Keep this task open. Capture a local-model run that repeats an identical
failed operation after an intervening state transition despite the existing
notes instruction. Record the operation and normalized arguments, the
intervening state patch, and whether the file or other preconditions changed.
If that evidence warrants a prototype, compare a compact branch-local hint
with the current prompt. Measure repeated failures, prompt overhead, and
whether the model still retries legitimately after an input is repaired.
Use a concise operation/outcome summary for the hint rather than carrying
forward raw result blocks or tracebacks.
