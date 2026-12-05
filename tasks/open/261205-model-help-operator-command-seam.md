Filed as: 261205-model-help-operator-command-seam
FKA:
AKA: model-lane help for slash commands; capability_help operator-command topic; how do I add a target
Legacy index:

keywords: runtime, config, surface, tooling, inception, usability, help, boundaries, defaults

Parent: `261205-model-lane-help-coverage-parent`
Related: `261204-skill-delegated-isolated-inference`; `261128-native-tool-name-discoverability`

# Model-side help for operator commands

## Intent

Define where model-side discovery of operator-command (slash command)
syntax belongs. Today a model that needs to hand a user the exact command
to type — or predict its behavior — has no advertised model-lane path to
that knowledge and falls back to reading source.

## Context & Motivation

Observed 2026-12-05 in-session: asked to hand over exact commands for
`/config endpoint ...`, `/config target ...`, and `/model select`. The
model-side `capability_help` tool has no operator-command topic (topics
are tool groups: core, editing, shell, debug, all, or a tool name), and
its error message offers no pointer to the operator lane. Resolution
required reading `operator_config_endpoint_ops.py` and
`operator_command_config_help.py` for usage strings — which worked, but
shouldn't have been necessary.

This is a concrete, cheap instance of the same pressure as
`261204-skill-delegated-isolated-inference`: a bounded subtask (a
lookup) consuming the main thread's reasoning budget. The difference is
the resolution shape: this lookup never needed delegation infrastructure.
The usage strings already exist in the operator-command registry
(`OperatorCommandDescriptor`) and the config key catalog
(`config_parsing.py` `_CHOICE_MAP`); they are just not advertised to the
model lane. Cheapest resolution of the shared pressure is exposure, not
a worker.

The repo already draws the intended lane split (AGENTS.md: "Keep direct
user intent distinct from model-addressable capability"); this task is
about the help/discovery surface across that split, not collapsing it.

This is the cross-lane discovery gap that `260901-help-system-design-survey`
declared as a reopening trigger and closed without dispositioning. The
survey's coverage gate was per-family and per-scenario, and its three
discovery scenarios (configuration, history inspection, focused capability
lookup) all resolved to the *tool* capability lane; it explicitly drew
`capability_help` (model lane) as distinct from operator help but never
dispositioned the model-audience x operator-command-lane cell -- a model
that must convey or predict slash-command syntax. The in-session failure
above is the "cross-family discovery failure" reopening trigger that
survey named.

Evidence to leave inception: a chosen design from the candidate seams
below, with an acceptance story and a named owner for the first
follow-on.

## In Scope

- Design truth: which surface answers "how do I type X?" for the model,
  and what it may cite (usage strings, help topics, config key catalog).
- Candidate seams (to evaluate, not pre-adopt):
  1. A `capability_help` topic for operator commands, sourced from the
     existing operator-command registry descriptors.
  2. Cross-referencing in tool descriptions / error paths: unknown
     `capability_help` topics and tool-description text point at the
     operator lane ("operator command syntax: user runs /help <topic>").
  3. An advertised skill or procedure for "help the operator with a
     command" that packages the lookups (usage strings, config key
     choices, persistence-scope semantics).
- What the model may *predict* vs. must *ask the user to run* (e.g.
  `/config save` flush ordering: same-turn reads are not guaranteed to
  see the write — observed twice 2026-12-05).

## Out of Scope

- Fixing the `search` tool's non-obvious `regex` default and the weak
  0-match message (separate tooling/affordance seam; same session).
- Making slash commands model-executable (would violate the direct-user-
  intent invariant).
- General help-catalog refactors beyond the model/operator seam.
- Delegation-worker infrastructure (owned by
  `261204-skill-delegated-isolated-inference`).

## Acceptance Criteria (for the design, not yet for a follow-on)

- [ ] A model can obtain correct operator-command syntax for the common
      config/endpoint/target flows without reading source, through an
      advertised model-lane path.
- [ ] The path states which commands are user-only, so the model hands
      over commands instead of attempting them.
- [ ] The chosen seam has a test story through a public entrypoint and a
      named first follow-on task.

## Follow-on candidates (open once one seam has an owner)

- `capability_help` operator-command topic (seam 1)
- Error/description cross-reference wording (seam 2)
- Search-tool regex-default affordance (separate, from same session)
