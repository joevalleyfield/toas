Filed as: 261118-tighten-shell-ops-validation
FKA:
AKA: converge shell_ops validation and spill tail
Legacy index:

keywords: shell_ops, refactor, converge, validation

# Tighten `shell_ops` validation and converge `execute_shell_call` tail

Status: CLOSED

## Objective

Eliminate duplicated `timeout_s`/`cwd`/`env` validation between
`validate_shell_args` and `validate_shell_script_args`, and converge the
`parse_spill_spec` tail in `execute_shell_call` across `assistant` and `user`
contexts.

## Acceptance Criteria

- `validate_shell_args` and `validate_shell_script_args` share a single
  workspace execution-arg validation helper.
- `execute_shell_call` converges on a single `parse_spill_spec` tail after
  diverging on `assistant` vs `user` execution.
- Targeted coverage on `toas.tools_cluster.shell_ops` and full `pytest` suite
  pass with 100% coverage.
