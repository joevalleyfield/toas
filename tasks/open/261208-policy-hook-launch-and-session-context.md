Filed as: 261208-policy-hook-launch-and-session-context
FKA:
AKA:
Legacy index:

keywords: active, feature, architecture, runtime, policy, safety, execution, grants, hooks

Parent: `261109-payload-bound-execution-safety-hooks`

# Share one prepared launch and wire session context into policy hooks

Follow-on from [the closed payload-bound safety hooks task](../closed/261109-payload-bound-execution-safety-hooks.md) and overnight findings in `6d920678` / `131becc3`.

## Scope

1. **Prepared launch parity:** Share one prepared launch (`argv` / launcher, `script_args`, `cwd`, and effective `env` after environment policy) between `ExecutionRequest` (`payload_hook`) and the child subprocess across `shell`, `shell_script`, `python_script`, `powershell_script`, and `interpreter_script`.
2. **Session context wiring:** Populate `ExecutionRequest.session_path` and `ExecutionContextAccessor.recent_turns` from the active step/session context instead of `None` and `()`.
3. **Unbounded mode interaction:** Clarify whether `require_workspace_paths()` (and `toas policy init`'s preset) should respect `workspace_mode == "unbounded"` or stay strictly root-pinned.

## Acceptance

- Script and shell `payload_hook` calls receive the exact `argv` and `env` used to spawn the subprocess.
- `ExecutionRequest.session_path` and `context_accessor.recent_turns(n)` return live session data when invoked through `step` / `execute_plan` with a session context.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.
