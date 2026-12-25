Filed as: 261225-preserve-continued-plan-progress
FKA:
AKA: continued failures; partial plan retries
Legacy index:

keywords: runtime, implementation, active, correctness, recovery, projection

Parent: `260803-tool-intent-ingress-separation`
Depends on: `260803-first-failure-plan-recovery`

# Preserve continued plan progress across correction and adoption

## Intent

Claimed for implementation. A failed read with `continue_on_error: true`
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
