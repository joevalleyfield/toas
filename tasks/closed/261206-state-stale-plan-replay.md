Filed as: 261206-state-stale-plan-replay
FKA:
AKA: state batch re-execution loop; repeated identical tool payloads in state mode
Legacy index:

keywords: runtime, investigation, parked, correctness, state, frontier, transcript, projection
Parent: `260926-state-step-requirements`
Related: `261204-state-batch-grant-and-run-friction`; `261201-preserve-state-batch-result-identity`; `261111-state-transition-fluidity`

# State step ran an identical tool payload four times without reaching inference

Status: DONE; active-frontier replay verified.

## Observed

In `.toas/session-261206-1237-triage-and-close.md` (2026-12-06) the operator
reported a loop at the end of the session where their turns re-submitted an
old tool plan rather than going to inference.

Verified from the transcript:

- Operation indices cycled `o1..o4` four times:
  `1659/1752/1773/1814`, `1846/1939/1960/2001`, `2033/2126/2147/2188`,
  `2221/2314/2335/2376`.
- All four `o1` payloads are byte-identical
  (md5 `08002c109840334da8f7ea8687f75ba4`), each emitting the same
  `ls -a` dot-entries probe and the same ~18.6k result.
- The operator turns interleaved with those executions were repeated
  `Shell policy: add set` grants at `1649`, `1842`, `2029`, `2217`.
- The session ended with the operator writing: `I give up. state-mode is
  fubar at the moment.`

Four executions of an unchanged payload ran, and no inference call happened
on any of those turns. The `p1` component of those identifiers was originally
filed as evidence of a stalled plan index; see the retraction log. It carries
no signal.

## Relationship to existing work

`261204-state-batch-grant-and-run-friction` item 4 attributes a skip to
`src/toas/cli_session_commands.py:999`,
`pending_tool_calls=[] if cleaned_input_turns else ...`. That citation is
wrong: line 999 sits inside the `if preview or preview_response:` branch
and feeds `preview_state_request`. It blanks pending tools in a preview
request and never reaches execution. The "same seam, opposite
consequence" framing filed with this task was built on it and is
withdrawn. Item 4 should be corrected separately.

`261201-preserve-state-batch-result-identity` requires an unchanged operation
to keep its content-derived source ID across reruns. That guarantee is a
constraint on any fix here, not an explanation of the observed replay: nothing
in the verified findings shows it being exercised. A change made under this
task must still not weaken it.

## Verified findings (2026-12-06)

The named next check was executed. Result: state mode has no journal
readback gate for eligibility, and the "no inference" symptom is
explained without any stale index. The identical-payload replay itself is
still unexplained.

- **No plan index is persisted.** `persisted_plan`
  (`src/toas/runtime/session_step_edges.py:260`) is re-derived every step
  from `frontier["content"]` via `_selected_plan_payload`
  (`session_step_edges.py:55`), which calls `select_user_intent_candidates`.
  `write_tool_request_record` (`:278`) and `write_tool_result_record`
  (`:305`) append to the journal; nothing on this path reads it back to
  decide eligibility.
- **Journal readback suppression exists, but only operator-facing.**
  `already_executed_indices` is consumed solely at
  `src/toas/runtime/operator_command_replay.py:672` and `:825`, both
  `/replay` paths, the latter with a `--force` escape hatch. It is not an
  execution gate for state steps and its absence there is not a defect.
- **No inference across operator turns is structural.** In
  `_resolve_state_input_turns` (`src/toas/cli_session_commands.py:479`),
  each appended turn is classified by `_frontier_has_callable_intent`
  (`:579`). If callable, `deps.step_fn(ordinary_transcript, ...)` runs an
  ordinary step over a transcript containing `prefix_and_state` plus the
  input turns, and `intent_resolved` is set (`:593`). `_run_state_step_impl`
  then returns at `:1021`, before `generation_runner` is constructed at
  `:1050`. Four callable operator turns produce four steps with no
  inference call.

## Retraction log

Recorded rather than deleted, because each was asserted confidently before
the evidence held.

- `p1` never advancing is not evidence. `format_result_hierarchical_id`
  (`src/toas/runtime/turn_telemetry.py:640`) renders
  `{parent_handle}.p{p}.o{o}` where `parent_handle` is the turn id. One
  plan per turn yields `p1` correctly. Four turns yielding `p1` is
  expected.
- "No persisted plan index" was first claimed from a grep for
  `plan_index|plan_label|next_plan`, which missed `persisted_plan`. The
  conclusion happens to hold, but not for the reason given.
- A suspected 0-based-enumerate collision against the `max(1, ...)` clamp
  was never verified and is withdrawn.
- `already_executed_indices` was proposed as the missing gate. Name
  matched, mechanism did not.

## Still open

Why the executed payload was byte-identical four times. `frontier=turn` is
the operator grant turn; it is not established that the ordinary step
re-selects the STATE plan instead of the operator's own intent. The source
session is gone, so this needs reproduction, not further reading.

## Next reproduction and acceptance

Keep transcript, stdout, and journal at each step. Run the same fixture
with earlier batch RESULTS kept verbatim, with the grant turn appended
and its receipt omitted, and with all batch RESULTS deliberately removed.
Compare selected intents and operation identities. A shell-policy turn or
observation with adopted results must not re-execute the settled batch.
Removing all results and stepping the exposed plan is an explicit rerun.
Fresh reruns have distinct execution handles for unchanged operation IDs.

The approval receipt fix verifies a related case. With an adopted
approval receipt present, editing the proposal then stepping appends
neither a new grant nor a new execution. The original sequence of
repeated shell-policy turns remains unreproduced.


## CLI control replay (2026-12-06)

With mixed-batch RESULTS adopted verbatim, four successive USER turns
with /shell add set each returned their ordinary shell policy receipt.
Adopting each receipt left the state tool result count unchanged. This
replays grants against a settled plan and does not reproduce the original
repeated executions. Use the retained session to determine how its
frontier differs.


## Reproduction and fix

The retained transcript contains a USER turn with a shell policy
declaration followed by /run. The next USER turn contains another policy
declaration, and the tool RESULT turns follow it. A scratch reproduction
using a harmless counter append emitted one result on the first step.
Adopting that output and stepping again incremented the counter a second
time without inference. The journal linked both /run requests to the
same USER message ID. The active transcript had no new /run directive.

The state adapter used to walk all trailing USER and CONTROL turns and
skip a callable turn if its immediate neighbor began with RESULT. It now
dispatches ordinary intent only from the latest USER or CONTROL turn.
That rule is shared by preview and execution. /run still searches the
preceding transcript for its plan. Journal history does not gate execution.

The regression asserts these shapes through the public CLI:

| Latest turn | Additional side effects | Inference calls |
| --- | --- | --- |
| Adopted output after the policy declaration | 0 | 1 |
| Newly appended /run after adopted output | 1 | 0 |
| Original /run exposed again by deleting later turns | 1 | 0 |
| New observation after /run without adopted output | 0 | 1 |

The scratch matrix also checks the adopted transcript with a fresh journal
and observes zero executions and one inference. Preview leaves the counter
and journal untouched. Live steps preserve the original journal prefix
and issue no command request for historical intent.

Full check passed with 4,402 tests, 100% statement coverage, all 17
acceptance tests, Ruff, and mypy.
