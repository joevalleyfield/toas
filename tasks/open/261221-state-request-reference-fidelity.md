Filed as: 261221-state-request-reference-fidelity
FKA:
AKA: state reference indexing; state request projection debt
Legacy index:

keywords: projection, implementation, active, correctness, state-step, decomposition
Parent: `260614-architecture-follow-through-coordination`

# State request reference fidelity

## Intent

An operator can edit a state transcript containing a complete inert block and
request its referenced contents. Ordinary state packets and explicit sequence
inference should resolve the same authored block, including its header, ahead
of the older durable copy. Projection must preserve transcript and journal
bytes. Reduce the maintenance cost of the repeated reference preparation and
resolution paths that currently allow their behavior to diverge.

## Acceptance

- Verify ordinary and sequence projections with an authored replacement for a
  previously durable block, including whole-block and range references.
- Consolidate state request and report reference preparation; preserve existing
  fallback, spill, recursion, and branch behavior.
- Verify the actual operator preview, run the full check and lock in reduced
  design metrics.
