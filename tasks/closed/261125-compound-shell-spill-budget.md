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

## Completion evidence — 2026-11-27

- Implemented initially in `5c5c2585`. Verification found that the user-plan
  adapter lost the script for budget calculation, and multi-command stdout
  starting with `head` could be presented as an importable single-file block.
  The user-plan adapter now retains the script for budget calculation.
  Compound stdout uses the ordinary inert stdout renderer. A standalone
  `head` still produces an importable file block.
- Mode-only `spill` suppresses compound scaling. An explicit threshold equal
  to the built-in default remains explicit under a different workspace
  default. Ordinary reads still inherit workspace spill settings and bounded
  reads still have their larger budgets.
- Ran `TOAS_RPC_MODE=off toas step` in isolated directories with two local
  fixture files. User `$` shorthand, user YAML `shell` and `shell_script`,
  and assistant registry `shell_script` all kept 60 lines inline and spilled
  90 at the 80-line budget. The 500-line and 100,000-byte caps kept 500 lines
  and 99,999 bytes inline, and spilled 501 lines and 100,999 bytes.
  Exercised `&&`, `||`, semicolons, and multiline structured commands.
- Inspected final `RESULT` projections and journal entries. Spill previews
  carried a scratch path and visible ranges, and the scratch content matched
  the durable stdout. The budget applies to the final projection. During
  execution the CLI may stream the command's stdout separately.
- Verified `spill: tail`, `threshold_lines: 20` with `spill: head@70`, and
  `threshold_lines: 40` with a configured 70-line default. Five CLI regression
  cases failed on the original implementation and passed after the fix.
- The full `scripts/check.sh` gate passed with 4,226 tests, 9 skips, and
  100.00% statement coverage. All 17 acceptance scenarios, Ruff, and mypy
  passed.
