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
- 261217 (probing positions 2-4): **registry decision confirmed -- not
  needed**. Existing `OperatorCommandRegistry` descriptors (position 1)
  plus packaged `src/toas/assets/help/config.yaml` and `capability_help`
  config routing (positions 2-4) cover all four seed positions without a
  universal help registry.
- 261217 (**cross-lane routing contract ratified**):
  1. Every model-reachable surface (`capability_help` topics,
     `capability_help` error paths, config help projections) names the
     target operator lane and exact operator command/topic (e.g.
     `/help <topic>`, `/help config <topic>`, `/config values <key>`,
     `/config paths`, `/config show --sources`) whenever live state or
     authoritative execution lives in the operator lane.
  2. Every model-lane surface that renders or routes to operator commands
     carries one blanket user-only statement (`operator commands: the
     user runs them, not the model. hand the exact command over; do not
     attempt it.`); per-command user-only flags are rejected because all
     operator commands are direct user intent by construction.
  3. Conceptual guidance (scope semantics, persistence, mutation
     visibility) lives in `src/toas/assets/help/config.yaml`, while live
     state and callable schemas stay with runtime owners (preserving
     round 1's asset vs runtime boundary).

## Seed Position Probe & Disposition Table

| # | Position | Reachable model-lane surfaces | Answer-holding surface | Missing pointer / gap | Disposition & owner seam |
| --- | --- | --- | --- | --- | --- |
| 1 | Slash-command syntax (`/config endpoint\|target`, `/model select`) | `capability_help(topic="operator-commands")`, `capability_help(topic="config.models")`, unknown-topic error | `OperatorCommandRegistry` descriptors (`/help commands`, `/help config models`) | Previously no operator-command topic and no cross-lane error pointer; `shell`/`env` descriptors omitted `usage: ` prefix | **Closed** in `261205-model-help-operator-command-seam`; descriptor-prefix and nearest-candidate defects fixed in `src/toas/runtime/operator_command_shell.py` and `src/toas/tools_cluster/capability_help_ops.py` |
| 2 | Config key allowed values | `capability_help(topic="config")`, `capability_help(topic="config.values")` (aliases `choices`, `allowed-values`, `enums`) | Operator lane `/config values <key>` (backed by `config_parsing.py` `_CHOICE_MAP`) | `config.values` returned no matches; `capability_help` config responses omitted the blanket user-only statement and `capability_help` detail omitted `config`/`config.<topic>` | **Route-only (implemented)**: `src/toas/assets/help/config.yaml` (`values` topic) + `src/toas/tools_cluster/capability_help_ops.py` (blanket user-only header + advertised `config`/`config.<topic>`). Direct model-lane categorical projection deferred unless an observed need justifies injecting `config_value_choices` via `CapabilityHelpDeps` |
| 3 | Persistence-scope semantics (session vs workspace/user/global TOML; what `/config save` writes) | `capability_help(topic="config")`, `capability_help(topic="config.persistence")` (aliases `scopes`, `scope`, `save`, `durability`) | `src/toas/assets/help/config.yaml` (conceptual) + operator lane `/config paths`, `/config show --sources`, `/help config persistence` | `config.save`/`config.scopes`/`config.persistence` returned no matches; overview omitted default `.toas/config.toml` path and full-effective vs single-key `--scope` distinction | **Asset-documented + routed (implemented)**: `src/toas/assets/help/config.yaml` (`persistence` topic + overview) + `src/toas/tools_cluster/capability_help_ops.py` (verified against `scoped_config.py` and `operator_command_config_help.py`) |
| 4 | Mutation visibility (`/config save` flush vs same-turn read ordering) | `capability_help(topic="config.persistence")` (aliases `flush`, `visibility`, `mutation`) | `src/toas/assets/help/config.yaml` (conceptual) + operator lane `/help config persistence`, `/config show --sources` | No model-lane documentation of step-commit flush or next-step effect ordering | **Asset-documented + routed (implemented)**: `src/toas/assets/help/config.yaml` (`persistence` topic) + `src/toas/tools_cluster/capability_help_ops.py` (verified against `session_step_edges.py:_apply_config_saves` and `operator_command_config_help.py`) |

## Unscheduled findings

- **Resolved (261217)**: `resolve_capability_topic` in
  `src/toas/tools_cluster/capability_help_ops.py` now includes
  `operator-commands` in candidate matching and surfaces the computed
  nearest candidate (`(did you mean '<candidate>'?)`) when non-empty on
  unknown topics alongside the operator-lane pointer.
- **Resolved (261217)**: Operator-command descriptors `shell` and `env`
  in `src/toas/runtime/operator_command_shell.py` now include the
  `usage: ` prefix matching all other 32 descriptors.
- Category ordering is registration order, not sorted. Cosmetic; sorting
  is beyond the acceptance criterion but available.

## Acceptance Criteria (design parent)

- [x] Routing contract stated and agreed (what a pointer must contain:
      target lane, exact command/topic, user-only marker).
- [x] Seed positions probed with recorded outcomes and a disposition
      table.
- [x] Each seed position dispositioned with a named owner seam; children
      opened per cohesive feature area (first:
      `261205-model-help-operator-command-seam`; positions 2-4 settled
      directly on `src/toas/assets/help/config.yaml` and
      `src/toas/tools_cluster/capability_help_ops.py`).
- [x] A recorded decision on the registry question (needed / not
      needed).

## Evidence to leave inception

Routing contract agreed and all four seed positions dispositioned with
named owner seams, backed by concrete model-lane pointers on
`capability_help` and `src/toas/assets/help/config.yaml` plus resolution
of both logged unscheduled findings.
