Filed as: 261222-resolve-exec-target-through-cwd-in-run-subprocess
FKA:
AKA: resolve exec target through cwd in run_subprocess
Legacy index:

keywords: active, bugfix, exec, cwd, subprocess, windows

# Resolve exec target through cwd in run_subprocess

## Intent

Make `run_subprocess` resolve raw `argv` executables through `cwd` via `prepare_launch`'s default `resolve_from_cwd=True` instead of bypassing `cwd` resolution.

## Context & Motivation

When `run_subprocess` received a raw `list[str]` (for example when `execute_shell_call` ran with `authorize_launch=None`, or on direct `run_subprocess` calls), line 293 of `src/toas/tools_cluster/shell_ops.py` passed `resolve_from_cwd=False` to `prepare_launch`. That left relative executables like `./hi.sh` and bare names found via relative `PATH` entries like `.` unresolved against the child `cwd` prior to spawning `subprocess.run`.

On POSIX, `execvp` resolves against the child's `cwd` after `chdir`, but on native Windows, `CreateProcessW` resolves against the parent process's `cwd` and `PATH` unless the executable is resolved beforehand. Passing `resolve_from_cwd=True` (the default) makes both the `PreparedLaunch` and raw `argv` paths resolve through `cwd` via `resolve_executable`.

## In Scope

- [x] Drop `resolve_from_cwd=False` in `run_subprocess` (`src/toas/tools_cluster/shell_ops.py`).
- [x] Add cross-platform regression test `test_run_subprocess_resolves_relative_executable_through_cwd` (`tests/test_tools_shell_ops.py`).
- [x] Run full `./scripts/check.sh`.

## Out of Scope

- Changing `validate_shell_args` command-grant matching for bare names or relative paths.
- Changing `shutil.which`'s use of `os.environ["PATHEXT"]` on Windows.

## Acceptance Criteria

1. `run_subprocess` resolves both relative executable paths (`./hi.sh` / `.\hi.cmd`) and bare executables on relative `PATH` entries (`.`) against `cwd`, while keeping `result["argv"]` as the requested argv.
2. Full `./scripts/check.sh` passes (including 100% coverage, acceptance tests, `ruff`, `mypy`, workboard invariants, and Pylint design metrics).

## Release Note

Fixed `run_subprocess` to resolve raw `argv` executables through `cwd` via `prepare_launch`'s default `resolve_from_cwd=True`, restoring Windows/POSIX parity for relative executables and relative `PATH` entries.
