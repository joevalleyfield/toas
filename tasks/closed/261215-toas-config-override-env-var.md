Filed as: 261215-toas-config-override-env-var
FKA:
AKA: TOAS_CONFIG_OVERRIDE; config override env var
Legacy index:

keywords: config, implementation, active, contract, overrides, defaults

# Support `TOAS_CONFIG_OVERRIDE` highest-precedence file config layer

## Intent

Allow callers (such as `transcript-tree`'s `scripts/distill-toas` or isolated automation) to supply an explicit TOML config file via `TOAS_CONFIG_OVERRIDE` that layers above workspace `.toas/config.toml` and `toas.toml` while remaining below session and transient transcript overrides.

## Implementation

1. **`src/toas/config.py`**: Added `override_config_path()` and appended its resolved path to `discover_config_paths()` when `TOAS_CONFIG_OVERRIDE` is set to a non-blank path.
2. **`src/toas/runtime/operator_command_config_help.py`**: Updated `/config show` precedence help to list `override (TOAS_CONFIG_OVERRIDE)` between `session` and `workspace`.
3. **`src/toas/runtime/scoped_config.py` & `src/toas/runtime/scoped_shell_config.py`**: Unpacked `discover_config_paths(...)` with trailing `*_` so scoped config/shell writers continue to resolve `global`/`user`/`workspace` paths cleanly when `TOAS_CONFIG_OVERRIDE` adds a 6th discovered path.
4. **`tests/conftest.py` & `tests/test_config.py`**: Isolated `TOAS_CONFIG_OVERRIDE` in `isolate_user_config` and added tests for discovery order, precedence over user/workspace config, blank-value handling, and scoped writer compatibility.

## Verification

- Real CLI E2E check (`TOAS_RPC_MODE=off` with `TOAS_CONFIG_OVERRIDE` set): verified `/config paths` lists the override file last (`[present]`) and `/config show llm.model` reports the override value over workspace `toas.toml`.
- Full `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passed with 100.00% statement coverage, acceptance tests, Ruff, mypy, workboard invariants, and design-metric ratchet.

## Release Note

Added `TOAS_CONFIG_OVERRIDE` to layer an explicit TOML config file above user and workspace config files (below session and transient overrides), reflected in `/config paths` and `/config show`.
