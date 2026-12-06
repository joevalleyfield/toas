Filed as: 261206-state-mode-shorthand-intent-gap
FKA:
AKA: dollar shorthand suppressed in state mode; user intent lane gap; shell candidates disabled
Legacy index:

keywords: runtime, investigation, active, contract, frontier, shell, transcript, parity
Parent: `260926-state-step-requirements`
Related: `261206-state-stale-plan-replay`; `261204-state-batch-grant-and-run-friction`; `260803-tool-intent-ingress-separation`

# Explicit `$ ` shorthand is not executed inside a state transcript

Status: OPEN; contract question, needs a recorded decision

## Observed

An explicit final-line `$ ...` user shell shorthand runs in an ordinary
transcript. The operator confirmed this directly at 2026-12-06 18:50:06
(`$ jj st` returned jj status).

In `.toas/session-261206-1237-triage-and-close.md` the same shorthand at
line `1279` did not run. The operator reported it as: `I was surprised my
jj didn't run.` and later confirmed it runs outside state mode but not
inside it.

## Source evidence

- `src/toas/runtime/intent_arbitration_edges.py:177` defaults
  `include_shell_candidates: bool = True`, and `:211` harvests via
  `_shell_candidates_from_content`.
- Both state-mode plan selectors in
  `src/toas/runtime/session_step_edges.py` (`:64` and `:83`) hard-code
  `include_shell_candidates=False` alongside `shell_command=None` and
  `shell_argv=None`.
- `src/toas/runtime/step_runtime.py:1854`
  `_frontier_has_callable_intent` *does* test `shell_command`,
  `shell_argv`, and `loose_command`, so state mode detects executable
  intent at the frontier but its own selectors refuse to harvest it.
  Detection without extraction.

The asymmetry is the defect surface: state mode uses the shell candidate to
route (`StepOutcome(completed=False, quiescent=True, turns_executed=1)`
when intent is unresolved) while never executing it.

## Contract tension

`AGENTS.md` "Current Model" already records that explicit user shell
shorthand at the frontier, written as a final `$ ...` line, "is executed
through a separate user-intent path" and is not subject to the bounded
policy of the model-addressable registry `shell` tool. No state-mode
carve-out is documented there. State mode therefore diverges from the
recorded contract rather than merely being undocumented.

The `AGENTS.md` invariant "Keep direct user intent distinct from
model-addressable capability, even when they share result shapes" argues
for keeping the two paths distinct. It does not argue for dropping the
shorthand at the state frontier.

No comment, test, or task records the suppression as deliberate.

## Decision needed

Choose and record one:

1. **Defect.** Harvest shell candidates in the state-mode selectors so the
   documented user-intent path holds inside state transcripts. Keep the
   ordinary-runtime delegation that `_resolve_state_input_turns` already
   performs, and keep policy isolation between the user lane and the
   registry `shell` tool.
2. **Contract.** State transcripts do not accept `$ ...` shorthand. Then
   say so in `AGENTS.md`, and surface a diagnostic when a `$ ` line is
   present and ignored, instead of silently dropping it.

Option 2 is acceptable but must not stay silent: the observed cost was an
operator believing their command had run, plus several wasted turns while
the model re-probed jj state by hand.

Related, and distinct: an earlier reading of this session attributed the
gap to distrust of shorthand arriving inside a tool-result tail. That was
wrong. The shorthand never executed; the model's caution was a separate
and reasonable reaction to text appearing in tool output.
