Filed as: 261209-yaml-healing-indicator-scalars
FKA:
AKA: heal unquoted reserved-indicator YAML scalars
Legacy index:

keywords: open, feature, state-step, yaml-healing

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
