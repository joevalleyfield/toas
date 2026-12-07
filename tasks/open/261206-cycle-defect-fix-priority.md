Filed as: 261206-cycle-defect-fix-priority
FKA:
AKA: prioritize clear defect fixes in pm-engineering cycles
Legacy index:

keywords: active, docs, governance, correctness, workboard

Related: `261205-consolidate-pm-engineering-cycle-output`; `261206-gemini-rest-cancellation-changes-to-failure`

# Prioritize clear defect fixes in PM-engineering cycles

The scheduled TOAS cycle reads the repository runbook. Recent cycles
filed the reproduced Gemini REST cancellation regression and separately
routed more evidence to it. The runbook now gives ready fixes priority and
carries implementation authority through the handoff.

## Acceptance

- The PM resumes unblocked fixes and selects ready defects ahead of
  exploratory work unless urgent operator direction takes precedence.
- The Engineer can carry a reproduced defect through verification in one
  handoff. The PM integrates the fix or leaves the exact next action on
  the owning task.
- A subsequent scheduled cycle demonstrates this path on a ready defect.

## Progress

Three sequential manual cycles used the scheduled instruction and the
revised runbook on 2026-12-06:

- `8f6b46f9` fixed the reproduced
  [Gemini REST cancellation defect](../closed/261206-gemini-rest-cancellation-changes-to-failure.md).
- `1076ebab` fixed ordinary step preview's shell execution and failure
  audit side effects on the
  [existing preview task](../closed/261206-support-preview-request-and-preview-response-for-all-conversation-types.md).
- `95cda579` verified and closed the already implemented
  [mixed-turn RESULT alignment](../closed/261206-preserve-transcript-result-nodes-across-mixed-turn-retry-alignment.md).

Each cycle passed the full check and integrated locally. No cycle opened
a follow-on. The first scheduler-triggered cycle under this runbook has
still to be observed.
