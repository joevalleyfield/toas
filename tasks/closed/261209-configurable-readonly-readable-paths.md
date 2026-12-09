Filed as: 261209-configurable-readonly-readable-paths
FKA:
AKA: workspace.readable_paths; read-only skill and external directory allowlist
Legacy index:

keywords: active, feature, config, tools, skills, security

# Add configurable read-only `workspace.readable_paths` list

Add a `workspace.readable_paths` configuration list with sensible defaults for advertised skill directories (`~/.agents/skills`, `~/.gemini/antigravity/skills`, `~/.gemini/antigravity/builtin/skills`, `~/.config/toas/skills`) and exact list replacement via `toas.toml` or `/config set`, allowing read-only file/search tools to inspect those locations without granting write access or treating them as workspace roots.

## Scope

1. Add `WorkspacePolicy(readable_paths=DEFAULT_READABLE_PATHS)` to `OperatorConfig` (`src/toas/config.py`), `src/toas/config_overrides.py`, and `src/toas/config_parsing.py` so the exact list can be configured (including `[]` to clear).
2. Route read-only file/search tools (`read_file`, `search`, `find`, `get_structure`, `code_survey`) in `src/toas/tools.py` through `_read_only_workspace_path` while keeping mutating tools (`write_file`, `replace_block`, `apply_patch`, etc.) strictly restricted to `workspace_roots`.
3. Add unit tests for default skill-path reads, exact config replacement, and write rejection inside `readable_paths`.

## Acceptance

- Read-only tools can read files inside configured `workspace.readable_paths` (including default skill directories) outside `workspace_roots`.
- Mutating tools still reject paths inside `workspace.readable_paths` when outside `workspace_roots`.
- Configuring `workspace.readable_paths` in `toas.toml` or via `/config set` replaces the list with the exact configured entries.
- Targeted tests, `ruff`, and `mypy` pass.

## Resolution

- Added `DEFAULT_READABLE_PATHS` (`~/.agents/skills`, `~/.gemini/antigravity/skills`, `~/.gemini/antigravity/builtin/skills`, `~/.config/toas/skills`) and `WorkspacePolicy(readable_paths=DEFAULT_READABLE_PATHS)` to `OperatorConfig` (`src/toas/config.py`), `src/toas/config_overrides.py`, and `src/toas/config_parsing.py` (exact list replacement via `toas.toml` or `/config set workspace.readable_paths ...`, including `[]`).
- Added `_resolve_readable_roots`, `_read_only_workspace_path`, and `workspace_policy(readable_paths=...)` in `src/toas/tools.py`, routing read-only inspection tools (`read_file`, `search`, `find`, `get_structure`, `code_survey`) through `_read_only_workspace_path` while keeping mutating tools strictly restricted to `workspace_roots`.
- Added regression tests in `tests/test_config.py` (`test_workspace_readable_paths_defaults_and_exact_replacement`) and `tests/test_tools.py` (`test_readable_paths_allow_read_only_tools_but_disallow_writes`).
