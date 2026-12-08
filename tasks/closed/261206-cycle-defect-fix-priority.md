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
a follow-on.

Subsequent scheduler-triggered cycles on 2026-12-06 and 2026-12-07
demonstrated the prioritized path:

- `2026-12-06T23:03`: resumed and verified persistent Vim state-batch result
  attribution (`947e1ed1`).
- `2026-12-07T08:58`: picked up the ready
  [state-batch recovery task](../closed/261201-preserve-state-batch-result-identity.md),
  implemented and verified `9fe06a76` (`feat(state): recover recorded batch attempts by ordinal`),
  and closed the owning task in one handoff.
- `2026-12-07T18:55`: followed up on the reproduced `/done` recovery defect and
  landed `8729c9a4` (`fix(state): persist and reuse episode exit handoffs`).
