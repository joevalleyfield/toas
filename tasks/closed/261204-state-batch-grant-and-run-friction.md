Filed as: 261204-state-batch-grant-and-run-friction
Related: `261111-state-transition-fluidity`, `260926-state-step-requirements`
keywords: state-step, shell, grants, operator-ergonomics, ux

# State-batch shell grant harvesting and `/run` friction

Status: OPEN; dogfood UX observation

## Observed in `brlcad/.toas/session-261204-1818-build-brlcad.md` (2026-12-04)

1. **Manual grant harvesting**: When a `STATE` turn proposes a `pending_tools`
   batch of shell commands (e.g. `uname`, `cmake`, `gcc`, `make`, `git`,
   `nproc`, `python3`), 6 fail with `tool shell disallows command: ...`.
   The operator has to manually harvest every disallowed command name into
   `/shell add ...`. A `/shell add --pending` (or `grant-pending`) helper
   would eliminate that manual extraction.
2. **`/run` vs. `STATE` batch (`continue_on_error: true`)**: After granting
   with `/shell add`, issuing `/run` in a `STATE` transcript routes through
   normal plan-execution semantics, which halts on the first error
   (`cat /etc/os-release` exit 1) and ignores `STATE/2`'s
   `continue_on_error: true`, leaving the remaining pending tools unrun.
3. **Model prose instead of JSON on `STATE [[alpha]]`**: Local model
   (`Qwen3.8-27B`) occasionally emitted conversational prose on the first
   state step (`invalid state-step JSON response`), requiring a retry.
4. **Approve-and-run friction with branch-isolated grants**: Now that
   state-step shell grants are strictly branch-isolated, granting via
   `/shell add <cmds>` after a `STATE` turn emits a `## TOAS:USER`
   `Shell policy: add ...` turn, and leaving that turn at the frontier made
   `pending_tools` go unrun.

   Correction (2026-12-06): this item originally attributed the skip to
   `src/toas/cli_session_commands.py:999`,
   `pending_tool_calls=[] if cleaned_input_turns else ...`. That citation is
   wrong. Line 999 is inside the `if preview or preview_response:` branch and
   feeds `preview_state_request`, so it blanks pending tools in a preview
   request only and never reaches execution. The same misattribution was
   copied into `261206-state-stale-plan-replay` and is withdrawn there too.
   The observed symptom stands; its mechanism is unestablished. `_frontier_has_callable_intent`
   at `:979` is also preview-only. On the non-preview path,
   `_resolve_state_input_turns` classifies each appended turn and an early
   return at `:1021` skips generation construction once
   `intent_resolved` is set — see `261206-state-stale-plan-replay` for the
   verified chain.

## Approval contract (clarified 2026-12-05)

- A USER or CONTROL `/approve` turn adds the missing session shell grants
  for the pending batch and executes it on that step. The approval turn is
  the grant source. The pending STATE turn identifies the proposal.
- The RESULT is a receipt. Show the exact grants added, their session scope,
  and the batch outcome. The grant takes effect on the approval step.
  A matched prefix containing the approval can reuse its policy. Removing
  the approval removes its effect on that branch even if the receipt remains.
- User-authored `/run` adopts the selected action and runs it in the unbounded
  user lane without installing reusable grants. State batch continuation
  after an error is a separate open behavior in the original report.
- **Out of scope**: Adding `/shell add --pending` (possible future
  follow-on, left out of scope here).

## Local CLI verification

The `/approve` path landed in `28876dff`, with path grants in `3ba3b1af`
and approval-turn lineage in `5c7d5847`. At `08b02210`, a fresh local CLI
step on a pending `uname -s` batch with a CONTROL `/approve` turn returned
`Darwin`. The journal recorded a session policy override attached to the
approval turn and a completed state tool result. Removing that turn and
stepping in a fresh process refused `uname` and appended a failed state
tool result while retaining the original journal prefix. Neither step
needed a model call.

This replay exercised state batch approval with one operation. The
`/run` batch-cadence question in the original report is still open. See
[user adoption and source references](260831-transcript-source-reference-operations.md#user-adoption-and-authority-2026-12-05)
for the authority contract.

On 2026-12-05, a fresh RPC-off CLI step of the same fixture confirmed that
the override is recorded on the approval turn before any RESULT adoption.
Stdout showed the successful shell execution and `Darwin`. It omitted the
added `uname` session grant.

## Approval receipt and adopted output (2026-12-06)

An RPC-off CLI step with CONTROL /approve printed the exact session grant
["uname"] in a CONTROL RESULT and Darwin in the batch RESULT. The
regression test keeps the approval and receipt, edits the pending batch
to request whoami, and verifies the next step sends inference and appends
neither a shell grant nor a state tool result. The existing branch
isolation test checks that removing approval loses the grant.

Separate CLI reproduction: a STATE batch with continue_on_error set to
true read East, failed on a missing file, and read West on an ordinary
state step. A USER /run over that proposal read East, stopped at the
missing file, and offered a retry plus /run p1.o3.. for West. This used
the ordinary user lane and appended no state tool result. Decide
whether that lane should inherit the proposal's batch error cadence.

The separate stale-plan report owns the repeated batch investigation.

## `USER /run` batch error cadence (2026-12-07)

Decision: `USER /run` over a `STATE` proposal inherits the proposal's
`continue_on_error: true` cadence in the ordinary user lane.

Implemented in `source_reference_operations.py` and `step.py`
(`_execute_plan_user_context(..., continue_on_error=...)`), skipping
failure-recovery prompt generation when `continue_on_error` is true.
Verified by `test_user_run_over_state_proposal_inherits_continue_on_error`
for both `read_file` and `shell` batches.
