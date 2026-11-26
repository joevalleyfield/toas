Filed as: 261126-pm-local-intake
FKA:
AKA: verify pm discovery of local task intake
Legacy index:

keywords: active, governance, tooling, contract, workboard, intake

# Verify PM discovery of local task intake

## Intent

Verify that the next PM cycle discovers TOAS intake policy and records a disposition for an incoming note.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.

## Acceptance

- A PM run discovers TOAS intake by following repository instructions.
- The temporary subdirectory inspection note receives a clear disposition.
- If the note is accepted, its durable successor appears in the normal task
  queue and the generated workboard reflects the promotion.

## Progress

- The generic PM skill starts discovery at the target project's root and
  scoped instructions. TOAS routes PM runs from `AGENTS.md` to the local
  intake policy. Intake notes stay ignored until the PM records accepted
  work in the tracked queue.
- The existing subdirectory inspection note remains local. Its disposition
  is pending the next PM cycle.
