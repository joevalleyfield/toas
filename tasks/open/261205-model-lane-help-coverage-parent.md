Filed as: 261205-model-lane-help-coverage-parent
FKA:
AKA: cross-lane help routing; help survey round 2 (model audience); operator-surface discoverability for models
Legacy index:

Related: `260901-help-system-design-survey` (closed; per decision A 261205 its deferred cross-lane gap is owned here, not there); `261128-native-tool-name-discoverability`

keywords: docs, surface, investigation, inception, usability, discoverability, help, boundaries, parity

# Model-lane help coverage (cross-lane routing parent)

## Intent

Settle the design truth for how a model reaches operator-lane knowledge
(slash-command syntax, config key values, persistence scope, mutation
visibility) and how model-reachable surfaces route to it when it is not
in that lane. Round 1 (`260901-help-system-design-survey`) gated
coverage per surface family from its primary audience; this parent
covers the model-audience positions that gate missed, using a method
seeded by live failures.

## Context & Motivation

The closed survey declared "a cross-family discovery failure requiring
broader indexing" as a reopening trigger, then closed per decision A
(261205): the survey's closure stands as scoped; the realized gap is
owned here and by its children.

2026-12-05 in-session evidence -- four distinct model -> operator
knowledge positions -- places where the model needed operator-lane
knowledge -- all resolved by source reading:

1. Slash-command syntax (`/config endpoint|target`, `/model select`) --
   `capability_help` has no operator-command topic; its error names no
   cross-lane pointer. -> child:
   `261205-model-help-operator-command-seam`
2. Config key allowed values -- model read `config_parsing.py`
   `_CHOICE_MAP`; no model-lane values surface (`/config values` is
   operator lane).
3. Persistence-scope semantics (session vs workspace TOML; what
   `/config save` writes) -- model read `scoped_config.py`.
4. Mutation visibility (`/config save` flush vs same-turn read
   ordering) -- no model-lane documentation at all.

Pattern: the surface nearest a failure position does not route to the
surface that holds the answer. Round 1's gate was per family; the
missing axis is per position.

## In Scope

- Design truth: the cross-lane routing contract -- every model-reachable
  surface (tool error paths, `capability_help`, tool descriptions,
  config projections) names the lane where the answer lives when the
  answer is not in that lane, and marks which commands are user-only.
- Method: failure-position-seeded coverage -- probe the seed positions
  above plus any the probe uncovers; record reachable surfaces,
  answer-holding surface, and the missing pointer per position; disposition
  table with owners.
- Respect round 1's boundary: assets own conceptual guidance and next
  actions; runtime owners supply live state and callable schemas.
  Whether any fix needs a registry is a decision to record, not assume
  (round 1: "no universal registry is required yet").

## Out of Scope

- Reopening or amending `260901-help-system-design-survey` (decision A).
- Human operator-lane help improvements (round 1 lane; closed).
- Individual position fixes (children of this parent).
- Making operator commands model-executable (direct-user-intent
  invariant).

## Decisions

- 261205 (spike in `261205-model-help-operator-command-seam`): no
  universal registry is required. Existing `OperatorCommandRegistry`
  descriptors suffice; model-lane sourcing goes through
  `CapabilityHelpDeps` injection, not a new catalog or the process-global
  registry singleton.
- Proposed routing contract (first cut, from the same spike): a pointer
  names the target lane and the exact command/topic, plus one blanket
  user-only statement; per-command user-only markers are rejected because
  all operator commands are direct user intent by construction.
  Ratification and the disposition table remain open.

## Unscheduled findings

- `resolve_capability_topic` discards its computed nearest candidate below
  the 0.72 ratio; the `unknown capability_help topic` error names no
  candidate. Intra-lane error quality, independent of operator commands.
  Not filed: a one-line fix, and positions 2-4 may open a config-knowledge
  child where it belongs. Revisit if that child opens.
- Operator-command descriptors `shell` and `env` omit the `usage: ` prefix
  their peers carry; the rendered topic shows two formats. Descriptor-data
  defect, not a routing concern.
- Category ordering is registration order, not sorted. Cosmetic; sorting
  is beyond the acceptance criterion but available.

## Acceptance Criteria (design parent)

- [ ] Routing contract stated and agreed (what a pointer must contain:
      target lane, exact command/topic, user-only marker).
- [ ] Seed positions probed with recorded outcomes and a disposition
      table.
- [ ] Each seed position dispositioned with a named owner seam; children
      opened per cohesive feature area (first:
      `261205-model-help-operator-command-seam`).
- [ ] A recorded decision on the registry question (needed / not
      needed).

## Evidence to leave inception

Routing contract agreed and at least three seed positions dispositioned,
each with a named owner seam; where several positions share one feature
area, a single child owns them.
