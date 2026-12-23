Filed as: 261223-yaml-staged-transcript-supremacy
FKA:
AKA: promote yaml staged in any user turn; staged remainder promotion
Legacy index:
keywords: runtime, implementation, active, transcript, authority, correctness
Related: `260803-first-failure-plan-recovery`; `261221-python-toolset-recovery-fidelity`; `261223-reversible-view-flipping-for-staged-tool-calls`

# Promote staged YAML consistently in USER turns

## Intent

Make `yaml staged` mean the same thing in any USER turn. Stepping it promotes
its plan to an editable executable block in the next USER turn without invoking
inference or executing the staged tools. A preceding failed action must leave
the remainder staged. Assistant-authored staged fences remain inert.

## Evidence and acceptance

Verified against main `69131967`: with a standalone USER turn containing
`yaml staged` and an `echo` operation, `toas step --preview-request` reports
`phase: infer` and includes the staged block in the request. Existing promotion
runs only inside `_append_plan_recovery_consequence` after a successful plan.

- Standalone staged plan and staged remainder following successful shell,
  plan, or mixed action both promote through the ordinary step path.
- Failed preceding action prevents promotion; existing retry/recovery is
  preserved. ASSISTANT staged content and explicitly inert regions cannot
  grant execution authority.
- Preview observes no inference or side effects. Stepping the adopted promoted
  USER turn in a fresh process executes the operation exactly once, with
  authored source and append-only journal behavior intact.

## Outcome

The frontier collector recognizes a single valid authored staged plan only in
non-inert USER turns. Promotion is a deferred consequence after successful
active actions, shared by ordinary and channel stepping, and does not produce
a tool request or invoke inference. The user adopts an editable active fence
on a subsequent step. Mixed retries preserve staged source (including a
referenced Python operand that would otherwise be cut away); explicit staged
ASSISTANT content no longer participates in active-plan failure recovery.
Existing automatic recovery of active assistant plan suffixes is preserved.

Verified with fresh CLI subprocesses in four scenarios (standalone, direct
shell, mixed success, mixed failure then repaired retry). Preview reported
`no_inference`; promotion retained a YAML comment, produced no file, and each
fresh adopted step appended exactly six bytes to a marker once. The failed
mixed turn emitted a staged retry without executing the pending write. The
repaired turn did not repeat its successful prefix. Original transcript text
and the prior journal bytes were unchanged by each step, and there were no
`llm_call` records. Tests also cover inline channels, `!inert`, bracket and backtick/tilde fenced examples, assistant
staged-only/mixed, a failed `/run` with staged YAML before or after the command,
and Python staged recovery with referenced exact-text operands.

Full `./scripts/check.sh` passed on macOS: 5702 tests, 47 skipped, 37,571
statements at 100% coverage, 17 acceptance tests, timing gate, Ruff, Mypy,
workboard, and design-metric ratchet (debt 341.81).

## Release Note

A valid `yaml staged` fence in a USER turn now promotes into an editable
executable YAML fence even when it stands alone or follows shell/other
successful actions. Failed actions preserve the staged plan for repair;
promotion stays local and requires the next adopted step to execute its tools.
