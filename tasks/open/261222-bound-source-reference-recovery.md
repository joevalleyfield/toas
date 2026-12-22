Filed as: 261222-bound-source-reference-recovery
FKA:
AKA: selected plan recovery widens to later plans
Legacy index:
Parent: `260831-transcript-source-reference-operations`
Related: `260907-extraction-execution-boundary`; `261221-mixed-user-reference-turn-recovery`

keywords: runtime, implementation, active, correctness, source-reference, recovery, authority

# Keep retry within the selected assistant plan

## Intent

An operator selecting one candidate with `/stage p1` or `/run p1` must be able to edit a failed operation and resume the selected plan without adopting any later candidate.

## Verified failure

On `9ddbab73`, a transcript with a YAML plan (echo PREFIX, read missing.txt, echo TAIL) followed by an optional `bash exec` fence writing `unselected.txt` was stepped through `/extract`, `/stage p1`, and the emitted `/run p1`. Inspection and staging had no tool side effects. The read failed, and recovery emitted `/run p1.o3..` after an editable read. Fixing the path and stepping that recovery executed the tail and the unselected shell fence, creating the file under direct-user authority. The tail selector crosses plan boundaries by design, so it cannot represent the remainder of a single selected plan. No user decision authorized the additional plan.

## Acceptance

The retry renders only the selected remaining operations (including when one fails again), skips the unselected fence and completed prefix, and preserves journal bytes and explicit cross-plan tail semantics. Verify actual CLI output and the subsequent edited step.
