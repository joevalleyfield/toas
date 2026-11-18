Filed as: 261118-user-shell-yaml-env
FKA:
AKA: user shell env arg ignored
Legacy index:

keywords: shell, env, user, yaml, shell_ops

# Honor `env` argument in user-context `shell` calls

Status: CLOSED

## Objective

Ensure `args["env"]` on YAML `shell` calls executed in `context="user"` is
validated and merged into `env_overrides` passed to `run_user_shell`, matching
assistant-context `shell` behavior.

## Acceptance Criteria

- `execute_shell_call(..., context="user")` validates `args.get("env")` as a
  mapping of string keys and values.
- Valid `args["env"]` entries are merged over `env_overrides` and passed to
  `run_user_shell`.
- Invalid `args["env"]` raises `RuntimeError` with the user shell command
  error prefix.
- Targeted tests and full `pytest` suite pass with 100% coverage.
