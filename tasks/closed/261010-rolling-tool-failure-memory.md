# Rolling Tool Failure Memory in Compound Observation

Filed as: 261010-rolling-tool-failure-memory
FKA:
AKA: rolling failure memory; recent tool attempt memory; dead end tracking; observation failure trail
Legacy index:

keywords: runtime, observation, state-step, error-recovery, in-context-learning, inception

Parent: `260926-state-step-requirements`
Related: `261009-batch-tool-non-fatal-execution-mode`

Status: CLOSED 2026-12-22 (unreproduced / superseded). Maintain a compact rolling log of recent tool attempts and failures in observation to prevent repeating dead ends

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
difference is adjacent to the [state result history investigation](../closed/261010-state-result-history-sideslip.md).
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

## Live Qwen comparison probe

On 2026-11-30 at baseline `3e7f999d`, two independent scratch sessions
started from `toas prompt state/swe_v1` and used local llama.cpp
Qwen3.8-27B-Q8_0. Each asked the model to compare an East report and a
West report using three named read-only paths. Both summaries existed,
and the named primary `east-final.txt` was absent in both sessions.
The input files were checked before every step and remained unchanged.
Each CLI step ran in a fresh process. The probe captured stdout and
stderr, verified the journal byte prefix, and forwarded and captured
actual model requests and responses on loopback.

- **Batch, three CLI steps and two model requests.** Qwen read the absent
  primary and the two available summaries in one batch. The tool step
  made no model request. Qwen's next response recorded the missing
  primary in `notes.findings` and reported East as silver and West as
  juniper from the available summaries. There was no later model turn
  in which the original failure could have dropped from observation.
- **Primary first, seven CLI steps and four model requests.** Qwen
  proposed an isolated primary read. The first post-failure request
  contained that failure. Qwen wrote the failure into
  `notes.uncertainties`, added progress saying it would retry, and
  proposed the identical normalized call, `read_file({"path":
  "east-final.txt"})`. The retry failed with unchanged inputs and no
  intervening tool execution. After the second failure, Qwen updated
  progress to say the primary was still absent and recorded both
  failures in `notes.uncertainties`. It then read both summaries.
  The final request contained the two successful reads and no failed
  tool outcome, while the missing-primary note remained. Qwen's
  response used the fallback without proposing another read. Its
  completion JSON omitted the required `tool_calls` field, so TOAS
  surfaced a validation error and the step exited one.

Across two trials, one reached a later request after the failure had
dropped from observation. It retained the missing-file note and did
not repeat the failed read there. The single repeated read occurred
while the preceding failure was still present and explicitly
acknowledged. This supports investigating why Qwen retried unchanged
input in that workflow and leaves the rolling-memory hypothesis open.
Wait for an operator trace that repeats a failure after the failed
outcome and any explicit note have dropped before testing a memory
hint. No runtime code changed. The full suite was not rerun.

### Adjacent mixed-batch observation mismatch

The batch trial produced three indexed journal results, `failed`,
`completed`, `completed`, for the primary, East fallback, and West
report respectively. On verbatim adoption, stdout placed the two
successful RESULT blocks first, then put the failure line in the West
RESULT block. Request two contained only two observation outcomes:
index 0 kept the primary failure metadata but acquired the East fallback
payload, and index 1 kept the East fallback artifact descriptor but
carried the West report and the primary failure line. The West outcome
at index 2 was absent. The packet still contained both captured
artifact descriptors in state. Qwen completed the comparison despite
the mismatched observation. This is a separate projection issue from
when outcomes expire. Reproduce the same mixed batch deterministically
and compare adopted stdout, indexed journal facts, and the wire packet
before choosing a repair. See also the
[state result history investigation](../closed/261010-state-result-history-sideslip.md).

**Resolution note (2026-12-17, see `261216-state-mixed-batch-observation-alignment`):**
This adjacent mismatch was fixed in commit `76a7418c4a64`
(`261201-preserve-state-batch-result-identity`), which replaced the
flattened-results-plus-appended-failure-lines renderer with per-outcome
`state_result=<transition>/<operation>/<index>/<part>` blocks via
`state_batch_result_nodes` and tag-based correlation in
`_identified_batch_observation`. Verified end-to-end via fresh `toas step`
CLI runs and locked in with parametrized regression tests in
`tests/test_cli_session_commands_state_step.py::test_state_mixed_batch_preserves_alignment_across_stdout_journal_and_wire_packet`
for `[failed, completed, completed]`, `[completed, failed, completed]`, and
`[failed, failed, completed]`.

## Closure (2026-12-22)

Closed at operator request as unreproduced and likely superseded. The Nov 30
live Qwen probe did not reproduce post-eviction repetition (the single retry
occurred while the failed outcome was still present in observation). The sibling
Oct 10 rebranching issue (`261010-state-result-history-sideslip`) was fixed
2026-12-11, and the adjacent mixed-batch observation alignment mismatch was
fixed 2026-12-17 (`76a7418c4a64`). Reopen or link back here if a concrete
post-eviction repeat trace surfaces in later operator use.

## Release Note

none
