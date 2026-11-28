Filed as: 261128-discoverable-session-prompt-seeding
FKA:
AKA: make session prompt seeding discoverable
Legacy index:

keywords: active, feature, surface, implementation, usability

Related: `261111-toas-new-edit-sessions`; `261125-prompt-ref-shortcuts`

# Make session prompt seeding discoverable

## Intent

Show scratch-session operators how to apply a system prompt or choose an existing bootstrap template from CLI help.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.

## Operator evidence

November 28 transcript-tree integration used `toas step --session /tmp/foo.md`.
The operator could find templates through the prompt catalog, but the step
workflow help did not show how those assets enter a fresh transcript.

## Acceptance

- Top-level CLI help points to the existing seeding workflow.
- Step help gives a usable path to an explicit `## TOAS:SYSTEM` turn and
  explains when the existing `session.bootstrap_prompt_ref` applies.
- Inspect both help outputs and exercise the documented path in a fresh
  scratch session. Keep the existing CLI and seed behavior.
