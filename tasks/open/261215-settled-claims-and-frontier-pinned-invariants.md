Filed as: 261215-settled-claims-and-frontier-pinned-invariants
FKA:
AKA: settled claims and frontier-pinned invariants
Legacy index:

keywords: inception, feature, projection, state, intent, claims

Related: `260823-intent-tail-focus-trace`; `261111-state-transition-fluidity`

# Settled claims and frontier-pinned invariants

## Intent

Keep operator-confirmed conventions and settled claims durable across dense sessions, starting with an expanded intent trailer and graduating to delta-based branch-folded claims projected near the frontier.

## Context & Motivation

During dense analytical sessions (for example, `awk` scripts over windows of dense
CSV comparing datasets with different coordinate conventions), settled invariants
established early in the transcript get buried under tool output. Even frontier
models then regress to naive readings of raw column labels or jump to conclusions
that contradict already-settled transforms.

Full `/state` mode solves drift by replacing chat history with a structured state
object, but is too heavy when exploratory work still needs ordinary conversational
stepping. This task captures the lightweight middle ground between the intent
trailer and `state-step`:

1. **Stage 1 (prompt-only experiment, zero runtime code):** Expand the per-turn
   intent trailer schema with `settled:` (operator-confirmed conventions/claims
   carried forward verbatim) alongside `intent:` and `open:` (tentative
   hypotheses). Test in real sessions after updating to current auto-spill
   behavior to see what schema sticks and where models drop or paraphrase
   `settled:` items.
2. **Stage 2 (mechanical delta-based durability, if Stage 1 earns its keep):**
   Store claim mutations as durable branch-scoped deltas (`add` / `replace` /
   `retire`) entered by either operator or model, with explicit provenance
   (`operator` vs. `model`). TOAS folds active claims along the branch and
   projects them near the frontier on every inference, so settled claims remain
   durable until explicitly swapped—without requiring full `/state` mode or
   relying on the model to re-copy them verbatim each turn.

## In Scope

- [ ] Stage 1: Try the expanded `intent / settled / open` prompt trailer on a
      real multi-turn data-analysis session and record where drift still occurs.
- [ ] Stage 2 (conditional on Stage 1 evidence): Define the minimal delta record
      shape, operator-vs-model authority boundary, and near-frontier projection
      seam for ordinary conversational transcripts.

## Out of Scope

- Replacing full `/state` episodes or rewriting `state-step` projection matrices.
- Automated NLP fact-checking of arbitrary assistant prose.

## Acceptance Criteria

1. Stage 1 prompt experiment is exercised on a real session and the observed
   schema/drift evidence is recorded here before opening implementation slices.
2. If promoted to Stage 2, settled claims survive branch folding and projection
   without model re-emission and cannot be silently overwritten by unconfirmed
   model hypotheses.
