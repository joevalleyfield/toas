Filed as: 261212-conftest-fake-shell-subprocess-does-not-intercept-shell-script-subprocess-path
FKA:
AKA: conftest fake_shell_subprocess does not intercept shell_script subprocess path
Legacy index:

keywords: active, bugfix, conftest, fixture, alias, subprocess, fake_shell_subprocess

Related: `261212-shell-script-parse-failure-silently-bypasses-executable-grant-evaluation`

# conftest fake_shell_subprocess does not intercept shell_script subprocess path

## Intent

`tests/conftest.py:167` patches `shell_ops.run_subprocess`, but `tools.py:54`
binds an import-time alias `run_subprocess_cluster`. The `shell_script` path
calls through the alias, not the original, so the fixture never intercepts it.
Existing `shell_script` tests pass because they assert denial, which happens
before the subprocess call. Any test expecting to run a script forks a real
process while believing the fixture is active. Fix: patch
`tools.run_subprocess_cluster` directly, or assert the patch bound before
proceeding.

## Context & Motivation

### The binding

`src/toas/tools.py:54`:

    from .tools_cluster.shell_ops import run_subprocess as run_subprocess_cluster

This binds the function object at import time. Patching
`shell_ops.run_subprocess` afterwards rebinds only the `shell_ops` module
attribute; `toas.tools.run_subprocess_cluster` still points at the original.
Corroborating: `rg 'def run_subprocess_cluster'` across `src/` matches nothing.

### What the fixture does

`tests/conftest.py:167` uses `patch.object(shell_ops, "run_subprocess",
side_effect=_fake)`. That works for `run_user_shell` and `execute_shell_call`,
which live inside `shell_ops` and resolve the name as a module global at call
time. It does not work for `_run_shell_script`, which lives in `tools.py` and
uses the alias.

### Why existing tests pass anyway

The `shell_script` tests in `tests/test_tools.py` assert denial:

    deny_policy = ExecutableGrantPolicy(default=False)
    denied = execute_plan(
        [{"tool_name": "shell_script", "args": {"script": "echo hi | head -1"}}],
        executable_grant_policy=deny_policy,
        authority="assistant",
        shell_allowed_commands=["echo", "head"],
    )
    assert denied[0]["ok"] is False

Denial happens before `run_subprocess` is reached, so the fixture never had to
intercept that path. Its apparent coverage of `shell_script` is incidental.

### Observed cost

An exploratory probe written against this fixture asserted "no real process
forks" from the fixture's docstring and forked anyway. The probe reported its
safety property from documentation rather than a binding check, and its
"execution unverified" conclusion was derived from a missing observation rather
than an installed recorder. The payload was `echo`, so nothing harmful happened,
but the assertion was wrong.

The fixture docstring states: "Patch shell_ops.run_subprocess so tests can
validate argv/cwd/env without forking a real process." For `shell_script` that
statement is false.

## In Scope

- [x] Make `fake_shell_subprocess` intercept the `shell_script` path, or fail loudly when it cannot.
- [x] Decide whether the fixture should assert its own binding or patch both names.
- [x] Audit existing `shell_script` tests for cases that expect execution rather than denial.

## Out of Scope

- The grant bypass this hid. Tracked as `261212-shell-script-parse-failure-silently-bypasses-executable-grant-evaluation`.
- Restructuring how `tools.py` imports `shell_ops`. Import-time aliases are a legitimate pattern; the fixture is what is wrong.

## Acceptance Criteria

1. A test using `fake_shell_subprocess` that runs a `shell_script` records the subprocess call and forks nothing.
2. The fixture fails loudly rather than silently passing through if it cannot intercept.
3. Existing `shell_script` tests pass unchanged.
4. `./scripts/check.sh` passes.

## Evidence

- `tests/conftest.py:167-203` — fixture body and docstring claim.
- `src/toas/tools.py:54` — import-time alias.
- `.toas/scratch/exploit_deny_all_parse_bypass.py` — first probe patched `shell_ops` and missed; second patched the alias and asserted binding.

## Resolution (2026-12-12)

Patched both `shell_ops.run_subprocess` and `tools.run_subprocess_cluster` with a single `MagicMock(side_effect=_fake)` inside `fake_shell_subprocess` (`tests/conftest.py`), added `input=None` to `_fake` to match `shell_script` calls, and asserted both bindings inside the fixture before yielding. Updated the fixture docstring to name both targets. Added an allowed-script interception assertion in `tests/test_tools.py::test_execute_plan_applies_executable_grant_policy_to_shell_script_commands` confirming `call_count == 1` and `stdout == "ok"` without forking.
