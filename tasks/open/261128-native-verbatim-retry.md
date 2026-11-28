Filed as: 261128-native-verbatim-retry
FKA:
AKA: make native-derived retries executable verbatim
Legacy index:

keywords: active, bugfix, runtime, correctness, recovery

Parent: `260803-tool-intent-ingress-separation`
Related: `261128-journal-assistant-recovery-attempt`

# Make native-derived retries executable verbatim

## Intent

An operator who supplies the missing prerequisite can step the emitted native-derived retry verbatim.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.

## Claim and acceptance

Claimed for the PM-engineering cycle. The parent records a three-call replay
where the generated JSON-in-YAML retry retained list punctuation and the
next step generated instead of reading the newly supplied file.

- Before and after verification uses the ordinary transcript step.
- Applying the retry verbatim executes only the failed operation without an
  extra model request. The suffix is inert in the retry and promoted in order
  after success.
- Confirm successful retry journal facts and append-only history. Keep
  original block-style YAML source recovery and provider provenance intact.
