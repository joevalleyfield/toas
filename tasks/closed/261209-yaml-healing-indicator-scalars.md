Filed as: 261209-yaml-healing-indicator-scalars
FKA:
AKA: heal unquoted reserved-indicator YAML scalars
Legacy index:

keywords: historical, runtime, hardening, state-step, yaml-healing

Depends on: `261209-clear-yaml-parse-diagnostics`

# Heal unquoted reserved-indicator scalars in generated YAML

Add a targeted scalar-quoting pass in `src/toas/runtime/yaml_healing.py` for unquoted YAML mapping/list values starting with reserved indicator characters (such as `` ` `` or `@`, e.g. ``done_when: `jj status` on @ ...``), and wire `handle_state_command` (`src/toas/runtime/operator_command_transcript.py`) through it before `yaml.safe_load`.

## Motivation

In `.toas/session-261208-1851-create-a-scratch-workspace.md`, `qwen4` generated:
`done_when: \`jj status\` on @ shows no unintended snapshots or changes`
which failed `yaml.safe_load` because YAML reserves leading `` ` `` and `@`.

## Scope

1. Add a conservative healing pass in `src/toas/runtime/yaml_healing.py` that quotes unquoted scalar values starting with `` ` `` or `@` when `yaml.safe_load` fails.
2. Route `/state` seed YAML parsing in `handle_state_command` (`src/toas/runtime/operator_command_transcript.py`) through the healer (preserving clear diagnostics from `261209-clear-yaml-parse-diagnostics` if healing still fails).
3. Add unit/integration tests for backtick- and `@`-prefixed generated scalars.

## Acceptance

- Generated `/state` YAML containing unquoted `` `...` `` or `@...` values heals cleanly and parses into the initial state turn.
- Unhealable YAML still reports the clear diagnostic from `261209-clear-yaml-parse-diagnostics` formatted for conversation (without landing on `run:failed`).

## Resolution — 2026-12-09

- Generated `/state` seed parsing tries strict YAML first. When the
  scanner rejects a leading backtick or `@`, it checks for a same-line
  block mapping value or list item, quotes the scalar, then retries.
  Existing comments, escaped apostrophes, quoted values, and literal
  block contents retain their YAML meaning.
- Reserved indicators at keys, in flow collections, or without a
  same-line separator keep the existing diagnostic and inert retry
  output. If the complete repair still fails, the response includes
  the original diagnostic and generated YAML. Operator-authored YAML
  follows its existing parsing path.
- At baseline `581ce5fe`, a loopback provider reply containing
  ``done_when: `jj status` on @`` and a list item `- @alice's check`
  produced a rejection. With the change, `toas step` returned
  `## TOAS:STATE [[alpha]]`. Adopting it and adding a USER turn in a
  fresh process produced `## TOAS:STATE/2`. The durable transition's
  input contained both strings and the original literal block. Each
  command preserved the authored bytes and prior journal prefix.
  A valid seed retained its YAML types, and a seed with an unclosed
  flow sequence or a reserved key still produced the inert rejection.
