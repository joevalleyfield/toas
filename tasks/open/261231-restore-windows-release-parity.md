Filed as: 261231-restore-windows-release-parity
FKA:
AKA: Windows release checks, native Vim, async host, environment paths
Legacy index:
keywords: tooling, hardening, active, compatibility, windows, vim, async, environment

Related: `260627-release-process-and-weekly-release-lane`; `261216-windows-ci-parity-and-cross-platform-guidance`

# Restore Windows release parity

## Intent

Qualify the same local async, environment and editor workflows on native
Windows as on POSIX. An operator should be able to start a detached run,
cancel it from a fresh process and see completion in the editor. A selected
environment must reach the command with the intended PATH order.

## Evidence and reproduction

On `6269384c`, Python 3.12.13, native Vim 9.2 and installed Vader, the
December 31 Windows review reported 27 failures and 14 errors in the
ordinary suite. The separate MSYS Vim smoke passed. Start with these
focused checks in a disposable checkout with the locked dependencies.

```bash
uv run pytest --no-cov -q tests/test_cli_async_commands.py::test_run_step_async_local_backend_ensures_host_when_missing
uv run pytest --no-cov -q tests/test_tools_shell_ops.py::test_apply_environment_policy_layers_active_profiles_session_overrides_and_bindings
uv run pytest --no-cov -q tests/test_vim_vader_unit.py
uv run pytest tests/acceptance -m local_first_async_cancel --no-cov -q
```

The endpoint assertion expected `/tmp/host.sock` where the native Path
rendered `\tmp\host.sock`. The PATH assertion expected colons where the
environment composer used semicolons. The Vader runner executed on Windows
despite its documented POSIX scope. The cancellation scenario initially
failed before admission while other tests ran. Establish what persists
under isolated execution before changing runtime behavior.

## Exit

Verify platform-specific expectations without weakening the assertions.
Check native Vim, standalone host readiness, the next cancellation and
watch actions, and MSYS smoke separately. Resolve remaining failures and
run the full [release gates](../../docs/release-process.md#release-gate)
on the corrected revision. The release review tracks independent coverage
requirements.
