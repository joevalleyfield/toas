Filed as: 261205-model-help-operator-command-seam
FKA:
AKA: model-lane help for slash commands; capability_help operator-command topic; how do I add a target
Legacy index:

keywords: runtime, config, surface, tooling, active, usability, help, boundaries, defaults

Parent: `261205-model-lane-help-coverage-parent`
Related: `261204-skill-delegated-isolated-inference`; `261128-native-tool-name-discoverability`

# Model-side help for operator commands

Give the model an advertised way to obtain correct operator-command (slash)
syntax and hand exact commands to the user, without reading source.

## Current Reality

A model that needs to hand a user the exact operator command to type — or
predict its behavior — has no advertised model-lane path to that knowledge
and falls back to reading source.

Observed 2026-12-05: asked for the syntax of `/config endpoint ...`,
`/config target ...`, and `/model select`. Resolution required reading
`operator_config_endpoint_ops.py` and `operator_command_config_help.py`
for usage strings. The model-lane `capability_help` tool has no
operator-command topic (its topics are tool groups: core, editing, shell,
debug, all, or a tool name), and its unknown-topic error names no
candidate and no other lane.

The usage strings already exist — `OperatorCommandDescriptor.usage` and the
config key catalog — they are simply not advertised to the model lane.

## Desired Reality

A model obtains correct operator-command syntax through an advertised
model-lane path, is told which commands are user-only (hand them over, do
not attempt them), and error paths route toward the operator lane.

## Gap Analysis

`capability_help` is tool-shaped end to end: `select_tools_for_topic`
returns tool names, the summary counts tools, and the result carries
`tools: list[str]`. Adding an operator-command topic therefore forks the
result contract, not just a lookup table. The topic must be sourced from
registry descriptors injected through `CapabilityHelpDeps`, not from the
process-global registry singleton. The unknown-topic error additionally
discards its computed nearest candidate and offers no cross-lane pointer.

## Known Facts / Assumptions / Unknowns

- Confirmed: `resolve_capability_topic` computes `best_name`/`best_ratio`
  via `SequenceMatcher` and discards the best candidate below the 0.72
  ratio; the `unknown capability_help topic` error names nothing.
- Confirmed: `run_capability_help` / `select_tools_for_topic` return tool
  names; a non-tool topic requires a result-contract variant.
- Confirmed: `CapabilityHelpDeps` (frozen: `registry`, `shell_allowed`,
  `assistant_timeout_s`, `assistant_timeout_source`) is the established
  injection point for cross-lane data; importing
  `get_default_operator_command_registry()` from `tools_cluster` would
  couple model-lane output to process-global registration state.
- Confirmed: `OperatorCommandDescriptor` carries `usage` and `category`,
  and `OperatorCommandRegistry.list_descriptors()` enumerates them. No new
  catalog is needed.
- Assumption: descriptors need no user-only flag. Per AGENTS.md, every
  operator command is direct user intent by construction, so the
  "user-only" statement is one blanket line, not per-command metadata.
- Unknown: topic name; result-contract variant shape; descriptor-snapshot
  shape on `CapabilityHelpDeps`.

## Investigations

- Topic name (e.g. `operator-commands`).
- Result-contract variant for a non-tool topic (e.g. an optional
  `commands` field with an adapted summary).
- Descriptor-snapshot shape on `CapabilityHelpDeps` (rows of
  name/usage/category vs. a registry handle).

## Transformations

- Add an operator-command topic to `capability_help`, sourced from registry
  descriptors injected through `CapabilityHelpDeps`.
- Render usage strings and category, with a blanket statement that
  operator commands are user-only (hand the command to the user; do not
  attempt it).
- Add a cross-lane pointer to the unknown-topic error path ("operator
  command syntax: user runs /help <topic>").
- Test through the public entrypoints (`run_capability_help`,
  `resolve_capability_topic`); assert rendered usage matches registry
  descriptors and that the error path names the nearest candidate plus the
  operator lane.

## Evidence

- A model obtains correct syntax for the common config/endpoint/target
  flows without reading source, through an advertised model-lane path.
- The rendered topic states that commands are user-only.
- Error paths point at the operator lane.
- Tests pass through the public entrypoint; `./scripts/check.sh` is green.

## Decisions

- Chosen seam: a `capability_help` operator-command topic, sourced from
  registry descriptors and injected via `CapabilityHelpDeps`. Routing
  contract and registry question are owned by
  `261205-model-lane-help-coverage-parent`; cited here, not re-derived.
- Folded in: the cross-lane pointer in error paths (companion fix on the
  same surface).
- Rejected: an advertised skill/procedure. The cheapest resolution is
  exposure, not a worker.
- Topic name: `operator-commands` (was an open shape question).
- Snapshot shape: rows of name/usage/category on `CapabilityHelpDeps`,
  matching the plain-data fields already there; a live registry handle was
  rejected as coupling model-lane rendering to runtime registration state.
- Prediction scope: syntax and category only. Behavior prediction beyond
  the usage strings (e.g. `/config save` flush ordering) stays
  operator-lane until the parent's config-knowledge positions are
  dispositioned.

## Out of Scope

- Fixing the `search` tool's `regex` default and weak 0-match message
  (separate seam, same session).
- Nearest-candidate error surfacing as a standalone fix (parent unscheduled
  finding; may fold into a future config-knowledge child).
- Making slash commands model-executable (direct-user-intent invariant).
- General help-catalog refactors beyond the model/operator seam.

## Open Fronts

- Topic name and result-contract variant (see Investigations).
- Parent positions 2-4 (config-key allowed values, persistence scope,
  mutation visibility) — one config-knowledge child when dispositioned.

## Progress Evidence

Implemented: `capability_help` accepts an `operator-commands` topic, sourced
from `OperatorCommandRegistry.list_descriptors()` and injected as frozen
`OperatorCommandEntry` rows through `CapabilityHelpDeps`. Population happens
at the `tools.py` facade -- the composition root -- so the cluster side stays
free of the process-global singleton.

Production output inspected as an artifact: 32 descriptors render at 35 lines
/ 3054 bytes. `/config endpoint` and `/config target` -- the syntax that
required source reading on 2026-12-05 -- appear verbatim. The line bound
(`threshold_lines=40`) is the binding constraint at 87.5%, not the byte bound.

Verification: `./scripts/check.sh` green (4378 passed, 100% coverage, ruff,
mypy), run in operator context. Targeted re-runs produced two false failures
from test selection and single-file resolution.

Honest caveat on method: this batch was **verified, not red-driven**. The red
was a collection-time `ImportError`, so no behavioral assertion preceded the
production line it drove, and the `commands` key added to every result was a
guess that happened to break no consumer. Do not read a TDD trail into it.

Not addressed: category ordering is registration order, and the
`shell`/`env` descriptors omit the `usage: ` prefix their peers carry.
