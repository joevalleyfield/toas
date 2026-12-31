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
under isolated execution before changing runtime behavior. All 19 acceptance
scenarios passed in isolation. With native Vim selected explicitly, ten
targeted editor tests and the Vader suite passed.

## Standalone host identity

The fresh CLI test exposed a separate runtime discrepancy. Run
`uv run pytest --no-cov -q tests/test_runtime_session_host_ipc.py::test_fresh_cli_local_async_step_board_watch_recover_runs_once`.
In an empty workspace, put `## TOAS:USER`, a blank line and
`$ echo once >> effects` in `.toas/session.md`. Run `toas step --async`,
then `toas watch RUN_ID --follow`, `toas board --local --json`,
`toas recover RUN_ID`, `toas host stop` and `toas watch RUN_ID`.
The Windows fixture yielded one effect and a recoverable result. The host
record named the launcher while the journal and board named its child.
The host record, board and cleanup should use the serving process identity.

Idle expiry reproduced the consequence. The server exited on Windows but
left the host record behind because cleanup compared its own PID with the
launcher PID. Explicit stop cleared the record. The status response can
identify the serving process at readiness. Preserve the launcher fallback
for existing status-only peers and terminate the launcher on startup failure.

## Progress and next action

Two scratch patches against `6269384c` are ready for review. The identity
patch uses the serving PID from the existing status response. The initial
record, journal and board agreed on Windows after the change. Idle expiry
cleared the record on both Windows and Linux. Watch and recovery showed the
same result before and after stopping the host, with one effect. Targeted
coverage reached 290/290 statements in both modules on all three platforms.
The 203-test Windows host slice passed. Linux had one timing failure in the
broader slice after the same test passed in the original suite.

The portability patch uses native endpoints, PATH separators and the
actual shell family for profile bindings. Eight focused cases passed on
Windows and Linux. The macOS review passed 79 related tests. Apply the
identity patch first, then the portability patch in a disposable checkout.
The local cycle journal records both patch locations. Rerun the full
Windows suite with native Vim selected, isolate remaining host, stdio
and workspace failures, and verify all release gates before landing.

## Exit

Verify platform-specific expectations without weakening the assertions.
Check native Vim, standalone host readiness, the next cancellation and
watch actions, and MSYS smoke separately. Resolve remaining failures and
run the full [release gates](../../docs/release-process.md#release-gate)
on the corrected revision. The release review tracks independent coverage
requirements.
