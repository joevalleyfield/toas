Filed as: 261206-state-mode-shorthand-intent-gap
FKA:
AKA: dollar shorthand suppressed in state mode; user intent lane gap; shell candidates disabled
Legacy index:

keywords: runtime, investigation, active, contract, frontier, shell, transcript, parity
Parent: `260926-state-step-requirements`
Related: `261206-state-stale-plan-replay`; `261204-state-batch-grant-and-run-friction`; `260803-tool-intent-ingress-separation`

# Execute explicit USER shorthand after a RESULT heading in state mode

Status: DONE; regression, fresh CLI replay, and full check verified

## Reproduction

In the retained session-261206-1237-triage-and-close.md transcript,
the USER turn immediately before STATE/4 starts with a RESULT heading
and an inert shell output fence. After the closing fence, the operator
added prose about jj followed by a final dollar-prefixed jj st command.
The state adapter skipped that entire USER turn because its body began
with RESULT. Request preview consequently reported inference and the
live step sent the text to the model without running the command.

The RESULT heading is interior to the USER turn. The state adapter now
checks an explicit final-line shell prompt in that turn through the
ordinary user intent lane. The selection path receives the whole turn,
so the existing inert-fence rules still apply. An adopted RESULT on the
following turn settles the command for inference. The intermediate
journal-stitching selectors cited during initial triage do not control
that execution path.

## Verification

- The CLI regression first reproduced preview's incorrect infer phase.
  After the fix, preview reported resolve_user_intent without executing or
  appending history. The live step ran the appended command, ignored the
  command-shaped text in the inert fence, and recorded the full USER turn
  with one tool result. Adopting the result advanced to STATE/4 with no
  second tool result.
- A fresh RPC-off CLI process used the exact USER turn from the retained
  session on a scratch jj repository. Its output showed exit 0 and the
  jj working copy and parent. The original session file was read only.

- Full check passed with 4,398 tests, 100% statement coverage, all 17
  acceptance tests, Ruff, and mypy.
