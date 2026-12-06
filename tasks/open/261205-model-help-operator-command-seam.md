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

## Spike findings (261205, pre-implementation)

Reads: `src/toas/tools_cluster/capability_help_ops.py` (full file);
`src/toas/runtime/operator_command_registry.py` (descriptor and registry
surface).

- `resolve_capability_topic` computes `best_name`/`best_ratio` via
  `SequenceMatcher` and discards the best candidate below the 0.72 ratio;
  the `unknown capability_help topic` error names no candidate and no
  other lane. The nearest-match computation exists and is thrown away.
- `run_capability_help` is tool-shaped end to end: `select_tools_for_topic`
  returns tool names, the summary counts tools, and the result carries
  `tools: list[str]`. A topic whose payload is not tools forks the result
  contract, not just the lookup table — seam 1 is a contract change, not a
  table addition.
- `CapabilityHelpDeps` (frozen dataclass: `registry`, `shell_allowed`,
  `assistant_timeout_s`, `assistant_timeout_source`) is the established
  injection point for cross-lane data. An operator-command snapshot fits
  it; importing `get_default_operator_command_registry()` from
  `tools_cluster` would make model-lane output depend on process-global
  registration state.
- `OperatorCommandDescriptor` already carries `usage` strings and
  `category` values, and `OperatorCommandRegistry.list_descriptors()`
  enumerates them. Sourcing a topic needs no new catalog.
- Descriptors carry no user-only flag and should not gain one: per
  AGENTS.md, every operator command is direct user intent by construction.
  The "which commands are user-only" criterion collapses to one blanket
  statement in the rendered topic ("hand the command to the user; do not
  attempt it"), not per-command metadata.

## Design decision (261205)

Chosen seam: **seam 1** — a `capability_help` topic for operator commands,
sourced from registry descriptors and injected through
`CapabilityHelpDeps`. It is the only candidate that satisfies acceptance
criterion 1 (correct syntax in the model lane without reading source).

Folded in: **seam 2** as a companion fix, not an alternative. Surfacing the
already-computed nearest candidate in the unknown-topic error, plus a
cross-lane pointer ("operator command syntax: user runs /help <topic>"), is
nearly free and fixes an affordance broken independently of this design.

Rejected: **seam 3** (advertised skill/procedure). The cheapest resolution
of the shared pressure is exposure, not a worker; `procedure` packaging
would duplicate a topic at higher cost.

Prediction scope: the sourced topic covers syntax and category. Behavior
prediction beyond the usage strings (e.g. `/config save` flush ordering)
stays operator-lane until the parent's config-key and mutation-visibility
cells (2-4) are dispositioned.

Test story: exercise through the public entrypoints (`run_capability_help`,
`resolve_capability_topic`) via the tool registry facade; assert rendered
usage strings match registry descriptors, and that error paths name the
nearest candidate plus the operator lane.

Open shape questions for the follow-on (deliberately not decided here):
topic name (e.g. `operator-commands`); result-contract variant for a
non-tool topic (e.g. optional `commands` field with an adapted summary);
descriptor-snapshot shape on `CapabilityHelpDeps` (rows of name/usage/
category vs. a registry handle).

## Acceptance Criteria (for the design, not yet for a follow-on)

- [x] A model can obtain correct operator-command syntax for the common
      config/endpoint/target flows without reading source, through an
      advertised model-lane path. (Design: seam 1 sourced topic.)
- [x] The path states which commands are user-only, so the model hands
      over commands instead of attempting them. (Design: blanket
      invariant statement, not per-command metadata.)
- [x] The chosen seam has a test story through a public entrypoint and a
      named first follow-on task. (Named: the seam 1 implementation task
      under Follow-on candidates.)

## Follow-on candidates (open once one seam has an owner)

- `capability_help` operator-command topic (seam 1) — chosen; first
  follow-on to file on go
- Error/description cross-reference wording (seam 2) — folded into the
  seam 1 work as a companion fix
- Search-tool regex-default affordance (separate, from same session)
