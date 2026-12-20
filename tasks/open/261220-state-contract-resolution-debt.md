Filed as: 261220-state-contract-resolution-debt
FKA:
AKA: state protocol overlay and turn validation simplification
Legacy index:

keywords: runtime, decomp, active, maintainability, state-step
Parent: `260614-architecture-follow-through-coordination`

# Consolidate state contract resolution

## Intent

Reduce duplicated protocol overlay and turn validation logic in the state
runtime so authored state turns, reference overlays, and model request
projection follow a single contract for each operation.

## Acceptance

- Preserve existing protocol resolution, precedence, validation diagnostics,
  transcript serialization, and journal semantics.
- Converge equivalent overlay paths and repeated field validation.
- Verify the public state surfaces and full gate, and lock in reduced metrics.
