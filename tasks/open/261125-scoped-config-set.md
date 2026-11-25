# 261125-scoped-config-set

Filed as: 261125-scoped-config-set
FKA:
AKA: scoped config set; /config set --scope
Legacy index:

## Goal

Allow `/config set <key> <value> [--scope <global|user|workspace|session>]` and `/config unset <key> [--scope <global|user|workspace|session>]` to persist config changes directly into the target `config.toml` file when a file-backed scope (`global`, `user`, `workspace`) is requested, while preserving `session` as the default.

## Acceptance Criteria

- `/config set <key> <value> --scope <global|user|workspace>` validates and coerces `<value>`, updates the resolved `config.toml` atomically with a lockfile, and reports the updated file path.
- `/config unset <key> --scope <global|user|workspace>` removes `<key>` from the resolved `config.toml` atomically.
- `--scope session` (or omitted `--scope`) preserves existing session-override behavior.
- 100% statement coverage on `toas.runtime.scoped_config` and passing tests in `tests/test_runtime_scoped_config.py` and `tests/test_runtime_operator_command_handlers.py`.
