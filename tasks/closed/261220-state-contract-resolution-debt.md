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

## Result

Consolidated both protocol overlay paths, tool-list normalization, state
marker defaults and repeated field validation. Validation diagnostic text,
ordering and authored protocol precedence are preserved. The state module
lost 58 lines and its normalized design debt dropped from 34.27 to 30.51
(global 389.35 to 385.59); the ratchet records these reductions. Focused
state suites passed all 245 cases. The loopback-enabled complete
`scripts/check.sh` passed 5,449 tests (9 skipped), with 35,904 statements
at 100% coverage, 17 acceptance cases, timing ratchet, Ruff, mypy, workboard
and design-metric checks.

An actual `toas step` seeded `/state --template swe_v1 --blank Manual goal`.
A fresh `toas step --preview-request-pretty` after adopting the seed and
editing in a default-protocol reference, instruction override, and
`tools: [read_file]` rendered the expected state, explicit instruction,
only the read-file definition and subsequent user input. Both transcript
and journal SHA-1 hashes were identical before and after preview.

Remaining release debt is 1.28 points below the required reduction.
This contract consolidation is complete.

## Release Note

none
