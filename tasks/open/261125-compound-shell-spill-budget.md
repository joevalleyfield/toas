# 261125-compound-shell-spill-budget

Filed as: 261125-compound-shell-spill-budget
FKA:
AKA: compound shell spill threshold; shell_script spill scaling
Legacy index:

## Goal

Scale default `threshold_lines` and `threshold_bytes` for compound shell commands (`&&`, `||`, `;`, multiline scripts) by the number of logical subcommands, capped at 500 lines (and `DEFAULT_SPILL_SAFETY_BRAKE_BYTES`), unless an explicit `spill` or `threshold_lines` argument is provided.

## Acceptance Criteria

- `compound_shell_command_count(script)` in `src/toas/shell_grants.py` counts logical subcommands via `_iter_logical_shell_spans`.
- `apply_shell_spill_options` in `src/toas/tools_cluster/shell_ops.py` scales `threshold_lines` (capped at `500`) and `threshold_bytes` (capped at `DEFAULT_SPILL_SAFETY_BRAKE_BYTES`) when `span_count > 1` and no explicit `spill`/`threshold_lines` is given.
- Both `execute_shell_call` and `_run_shell_script` use `apply_shell_spill_options`.
- Tests verify scaling, 500-line cap, explicit override precedence, and 100% coverage on affected modules.
