Filed as: 261208-expand-default-readonly-shell-commands
FKA:
AKA: default allowed shell commands; expand shell allowlist
Legacy index:

keywords: active, ux, shell, policy, low-hanging-fruit

# Expand default read-only allowed commands for shell / shell_script

Add common safe read-only inspection commands (such as `which`, `printenv`, `pwd`, `ls`, etc., as appropriate under the shell policy) to the default allowed command set so models don't burn probe turns hitting allowlist denials.

## Context

Observed in `.toas/session-261208-1851-create-a-scratch-workspace.md`: `shell_script` / `shell` blocked `which` and `printenv` during read-only environment probing, forcing multiple retry turns and fallback to `python_script`. (Intended as a short-lived ergonomic improvement alongside the longer-term scripted-heuristics / inference work.)

## Scope

1. Review the default `shell.allowed_commands` list in `src/toas/config.py` / `src/toas/tools_cluster/` and add safe read-only inspection commands (`which`, `printenv`, `pwd`, etc.) while preserving execution safety boundaries.
2. Update any tests asserting the exact default allowed-command set.

## Acceptance

- Common read-only probe commands (`which`, `printenv`, etc.) succeed by default without requiring manual `/shell add`.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.
