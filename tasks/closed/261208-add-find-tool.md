Filed as: 261208-add-find-tool
FKA:
AKA:
Legacy index:

keywords: active, tools, find, discovery

# Add workspace find tool

Add a `find` tool for listing workspace files and directories by glob pattern, type, and depth, reducing model tool-name hallucinations.

## Scope

1. Implement `run_find` in `src/toas/tools_cluster/basic_ops.py` with `path`, `pattern`, `kind` (`file`/`dir`/`any`), `max_depth`, `limit` (default `100`, `None` for unbounded), and `timeout_s`.
2. Register `find` in `src/toas/tools.py`, wire path/timeout normalization in `src/toas/tools_cluster/execution.py`, and advertise it in capability prompts, `capability_help_ops.py`, and `spill_telemetry.py`.
3. Add unit tests covering `rg --files`, Python walk fallback, filtering, limits, timeouts, and validation.

## Acceptance

- `find` is registered in `REGISTRY` and usable via `execute_call` / `step`.
- `basic_ops.py` and all modified modules maintain 100.00% statement coverage, Ruff, and mypy.
