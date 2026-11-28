Filed as: 261128-native-tool-name-discoverability
FKA:
AKA: investigate guessed native tool names
Legacy index:

keywords: active, feature, surface, investigation, parked, usability

Related: `260803-tool-intent-ingress-separation`; `261127-share-advertisement-lane`

# Investigate guessed native tool names

## Intent

Identify why the model guessed external harness tool names before changing advertisement or error feedback.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.

## Intake disposition

Deferred. During the November 28 transcript-tree integration, a fresh
`## TOAS:USER` scratch transcript stepped with `-n 4` against local
Qwen3.8-27B-Q8_0 produced native-style `Read` and `Bash` calls rejected
as unknown tools. The effective advertisement profile and outbound request
from that run were not captured in the intake report.

Revisit with the effective lane, visible registry names, and the outbound
prompt/schema from the same failing run. If the request already advertised
the right names, investigate model response or feedback. If advertisement
was absent, first check the existing lane selection and session seeding.
Keep the existing explicit native opt-in while gathering this evidence.
