Filed as: 261208-policy-hook-launch-and-session-context
FKA:
AKA:
Legacy index:

keywords: active, feature, architecture, runtime, policy, safety, execution, grants, hooks

Parent: `261109-payload-bound-execution-safety-hooks`

# Share one prepared launch and wire session context into policy hooks

Bind policy requests to the child they're authorizing and supply the session context needed to inspect that request.

Follow-on from [the closed payload-bound safety hooks task](../closed/261109-payload-bound-execution-safety-hooks.md) and overnight findings in `6d920678` / `131becc3`.

## Scope

1. **Prepared launch parity:** Share one prepared launch (`argv` / launcher, `script_args`, `cwd`, and effective `env` after environment policy) between `ExecutionRequest` (`payload_hook`) and the child subprocess across `shell`, `shell_script`, `python_script`, `powershell_script`, and `interpreter_script`.
2. **Session context wiring:** Populate `ExecutionRequest.session_path` and `ExecutionContextAccessor.recent_turns` from the active step/session context instead of `None` and `()`.
3. **Unbounded mode interaction:** Clarify whether `require_workspace_paths()` (and `toas policy init`'s preset) should respect `workspace_mode == "unbounded"` or stay strictly root-pinned.

## Acceptance

- Script and shell `payload_hook` calls receive the exact `launch_argv`, `cwd`, and `env` used to spawn the subprocess. `argv` retains the requested runtime token and flags for matching.
- `ExecutionRequest.session_path` and `context_accessor.recent_turns(n)` return live session data when invoked through `step` / `execute_plan` with a session context.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Prepared launch parity implemented (2026-12-08)

On baseline `ed23b10f`, the public plan regression resolved a shell launcher
in the child directory while the hook reported no launcher. A fresh CLI
session also reported the inherited launcher and the tool argument overrides
while a USER PATH declaration and a replacement profile selected the active
launcher and effective child environment. The [prior task's CLI reproduction](../closed/261109-payload-bound-execution-safety-hooks.md#remaining-launch-and-transcript-context-gaps)
still applies to that baseline.

The assistant hook and spawn now use one prepared launch. `launch_argv`
includes the inline script or the planned file operand. File-backed lanes
choose that operand before authorization and open it after approval.
`env` is the read-only full subprocess environment after transcript overlays,
platform normalization, and profile application. `env_overrides` is the
read-only effective delta from the process environment, including removals
as `None`. Prefix matchers still get the requested token and flags. An
unresolved bare launcher fails with a missing-file error without deferring
launcher selection to the subprocess.

Run `uv run pytest tests/test_runtime_executable_grants.py --no-cov -q` to
exercise all five launch lanes, requested-token matching, child-directory
PATH lookup, replacement profiles, unset and empty PATH, read-only request
environment, and denial before artifact creation. Fresh macOS CLI steps
with `--session` confirmed hook and child launch parity across all lanes,
including the resulting file path and its cleanup, durable paired request and
result records, and a byte-identical authored session. An explicit USER
follow-up after result adoption dispatched without invoking the assistant
hook and extended the existing journal. The PowerShell and generic lanes
used an explicit harmless POSIX launcher in this verification. The full
check passed with 4,483 tests, nine skips, 100.00% statement coverage,
17 acceptance scenarios, Ruff, and mypy.

PM repeated the CLI checks on the integrated revision. All five allowed
launches agreed with their hooks on the selected executable and
replacement-profile values. For script launches, the child echoed the
exact operand the hook saw. Denied inline and file-backed launches
returned editable retries without child output or a file artifact.
Each step preserved the authored transcript and the journal prefix.

The task stays open. Next wire `session_path` to the selected session and
`recent_turns` to the submitted transcript through ordinary and state plan
dispatch. Define behavior for stateless callers and source-reference
execution. The `require_workspace_paths()` preset still needs its separate
unbounded-mode decision.
