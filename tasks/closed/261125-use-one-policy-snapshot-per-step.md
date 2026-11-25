Filed as: 261125-use-one-policy-snapshot-per-step
FKA:
AKA: use one policy snapshot per step
Legacy index:

keywords: active, refactor, policy, runtime, mixed-turn

Related: `261125-persist-user-and-workspace-policy-in-config-files`; `261112-in-turn-policy-overlays`

# Use one policy snapshot per step

## Intent

Remove generic same-turn config replay while preserving ordered mixed-turn execution and recovery.

## Requirements

- Compose policy at step setup. Successful policy writes take effect on the next step.
- Delete both generic in-loop config replay paths and the executor’s mutable config reference. Preserve ordered mixed commands, immediate directory and workspace context changes, and first-failure recovery.
- Preserve branch reconstruction and explicit config import replay. Continuation may stage restoration work for user execution. Its shell operations do not depend on same-step assistant grant changes.

## Acceptance

A policy write followed by inspection in the same step sees the step snapshot. The next step sees the change. Verify relative execution after a directory change and retry after a failed mixed command. Check the diff for removal of temporary policy replay and mutable executor config.

## Completion

Step setup passes its file snapshot through to branch reconstruction. Removed temporary event replay and mutable executor configuration from the mixed-turn loop. Ordered context changes, recovery, and explicit configuration-import replay remain covered.

A mixed `/shell add` and `/shell list` kept the prior snapshot, and the following step reported the new grant. Spill policy tests exercise the same snapshot rule on mixed tool turns.
