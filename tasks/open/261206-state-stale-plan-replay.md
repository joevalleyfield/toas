Filed as: 261206-state-stale-plan-replay
FKA:
AKA: stale plan replay; state batch re-execution loop; plan index never advances
Legacy index:

keywords: runtime, investigation, active, correctness, state, frontier, transcript, projection
Parent: `260926-state-step-requirements`
Related: `261204-state-batch-grant-and-run-friction`; `261201-preserve-state-batch-result-identity`; `261111-state-transition-fluidity`

# State step re-executes a settled plan instead of advancing to inference

Status: OPEN; correctness investigation with recorded evidence

## Observed

In `.toas/session-261206-1237-triage-and-close.md` (2026-12-06) the operator
reported a loop at the end of the session where their turns re-submitted an
old tool plan rather than going to inference.

Verified from the transcript:

- Plan label stayed `p1` and operation indices cycled `o1..o4` four times:
  `1659/1752/1773/1814`, `1846/1939/1960/2001`, `2033/2126/2147/2188`,
  `2221/2314/2335/2376`.
- All four `o1` payloads are byte-identical
  (md5 `08002c109840334da8f7ea8687f75ba4`), each emitting the same
  `ls -a` dot-entries probe and the same ~18.6k result.
- The operator turns interleaved with those executions were repeated
  `Shell policy: add set` grants at `1649`, `1842`, `2029`, `2217`.
- The session ended with the operator writing: `I give up. state-mode is
  fubar at the moment.`

So four full plan executions ran against unchanged input, with no plan-index
advance and no inference call.

## Relationship to existing work

`261204-state-batch-grant-and-run-friction` item 4 records the opposite
symptom for the same frontier classification: a `Shell policy: add ...`
turn at the frontier makes `_run_state_step_impl` see non-empty
`cleaned_input_turns` and *skip* `pending_tools`
(`src/toas/cli_session_commands.py:999`,
`pending_tool_calls=[] if cleaned_input_turns else ...`).

This report is the inverse: the batch was *re-run*, not skipped. Same
frontier-classification seam, different and worse consequence, because
re-execution repeats side effects and never yields progress.

`261201-preserve-state-batch-result-identity` requires an unchanged
operation to keep its content-derived source ID across reruns. That
stability guarantee is being read here as license to re-execute
indefinitely, instead of as a signal that the plan is already consumed and
the step should advance to inference. The two tasks are not in conflict, but
this one must not be "fixed" by weakening the identity guarantee that task
asks for.

## Hypothesis (unverified)

`_resolve_state_input_turns` is documented as resolving appended USER and
CONTROL turns "through the ordinary step runtime," and it renders an
`ordinary_transcript` that still contains the STATE turn. If the ordinary
runtime re-harvests the STATE plan from that rendered text on each operator
turn while state-mode plan bookkeeping never advances, the replay is
structural rather than a race.

Next check: locate where the plan index is persisted versus where it is
read on the state-mode path. If the reader is not the writer's counterpart,
the loop is structural.

## Acceptance shape

Given a settled plan and an operator grant or observation turn appended at
the frontier, a state step must either advance the plan index or report the
batch as already consumed. It must not re-execute operations whose inputs
are unchanged. Reproduce from the `1659..2376` trace.
