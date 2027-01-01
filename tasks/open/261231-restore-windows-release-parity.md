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

On main `f1a2d7b0` the scratch candidate fixes two distinct host failures.
The readiness response now identifies the serving process. Older status-only
peers retain the launcher fallback. Windows startup took 9.24, 11.16 and
14.82 seconds against a five-second deadline. The SDK import alone took
6.69 seconds. The candidate starts that import in the background on Windows
and allows ten seconds for readiness. Explicit caller deadlines still apply.

On Windows, two fresh steps around idle expiry used different hosts. Status,
record, board and journal agreed on the PID. Idle exit cleared the record.
Recovery, explicit stop, watch and cancellation worked, with one effect per
completed step, unchanged submissions and append-only journal prefixes.
A cold model fixture completed in 8.23 seconds. Native Vim and MSYS Vim
both displayed the assistant reply. Both async acceptance cases passed.

The candidate also checks native endpoint and path separators, real shell
bindings, and session PATH precedence through direct, bounded and continued
execution. The three changed runtime modules reached 482/482 statements
on all three platforms. The focused suite passed 65 tests on Windows and
Linux and 77 on macOS, including additional profile and stdio cases.

The wider Windows run passed 6,096 tests, skipped 26 and failed 14.
Selecting Git's shell tools before System32 resolved nine failures in
isolation. Cold cancellation passed alone. The archive lacked release
history and used a setup-only version override. Two MCP lifecycle failures
remain in the release review. The path continuation fixture timed out
inside the execution loop. Both native and Git Bash cases passed alone
with the original deadlines. The ordinary suite excluded 17 boundary fixtures
and left 73 statements uncovered on Windows and 70 on Linux. These runs
cannot qualify the candidate for integration.

Before landing, compare the separate Windows work against this candidate.
Reapply the host and portability diffs from the cycle journal to a clean
copy with the original Git history. Use native Vim, Git Bash first on PATH
and a separate MSYS Vim smoke. Obtain full verification of that revision
including the two MCP lifecycle cases and all acceptance scenarios.

## Exit

Verify platform-specific expectations without weakening the assertions.
Check native Vim, standalone host readiness, the next cancellation and
watch actions, and MSYS smoke separately. Resolve remaining failures and
run the full [release gates](../../docs/release-process.md#release-gate)
on the corrected revision. The release review tracks independent coverage
requirements.
