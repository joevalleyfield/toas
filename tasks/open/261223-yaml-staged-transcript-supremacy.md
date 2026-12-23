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
