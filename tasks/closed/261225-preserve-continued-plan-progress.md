Filed as: 261225-preserve-continued-plan-progress
FKA:
AKA: continued failures; partial plan retries
Legacy index:

keywords: runtime, implementation, historical, correctness, recovery, projection

Parent: `260803-tool-intent-ingress-separation`
Depends on: `260803-first-failure-plan-recovery`

# Preserve continued plan progress across correction and adoption

## Intent

A failed read with `continue_on_error: true`
can precede a successful append and a second failed read. On c90c78c1,
adopting the corrected retry repeats the append in split USER and bounded
`/run` plans. Grouped USER gives no retry and assistant YAML loses the second
failure. The operator needs one editable retry, all other unresolved work
visible, and each completed effect recorded exactly once.

## Acceptance

Use attempted results and original positions across assistant, USER and
referenced plans. Preserve authorization, offline feedback, authored operands,
selection boundaries and ordinary first-failure staging. Exercise correction
and completion through fresh CLI steps with immutable journal prefixes,
checking requests, results, next projection and the actual append count.

## Closure

Recovery now uses the attempted result count for the untouched tail and
the original failure positions for the retry. Authorization retains priority.
A stopping failure comes first, then other editable failures in order. Each
successful edit promotes the next visible staged block. Direct USER plans
with continuation share this path. The direct edit retains user authority
and every remaining reference retains its original selection and bounds.

Fresh macOS steps reproduced the original append and corrected both reads
across grouped and split USER, YAML, Python toolsets, plain and bounded
`/run`. Repeating the first retry preserved the second edit. The append
stayed at `x`, the inner and outer suffixes ran once in order, and submitted
bytes and journal prefixes matched. The bounded split reference resumed at
`p5.. --bounded`. The next request included the adopted observations in order.
The CLI regression checks each correction, retry, selector and journal.

## Release Note

Correcting a continued plan now preserves completed work and stages other
failed calls for editing before the untouched tail. Remaining `/run`
references retain their original selection and bounds.
