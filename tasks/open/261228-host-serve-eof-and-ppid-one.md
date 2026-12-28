Filed as: 261228-host-serve-eof-and-ppid-one
FKA:
AKA: host serve EOF loop; ppid 1 PermissionError; vim owner-pid
Legacy index:

keywords: transport, bugfix, deferred, host, liveness, vim, runtime

Related: `261228-lsp-host-owner-liveness`

# Prevent stdio session hosts from surviving parent exit via EOF or PPID 1

## Context

While clearing orphaned `toas host serve` processes on 2026-12-28 (see
`tasks/closed/261228-lsp-host-owner-liveness.md`), two pytest orphans
(`75867`, `76079`, from `test_vim_state_rejection_projects_an_editable_retry`,
session leader `Ss`, `PPID=1`, fds 0/1/2 on `PIPE`) survived 1d 15h without
`--owner-pid` and without `TOAS_HOST_IGNORE_OWNER_CHECK=1`.

## Evidence

- `vim/plugin/toas.vim:5286` (since `be593c4e`) and
  `tests/test_vim_plugin_local_host_reasoning.py:82` omit `--owner-pid`, so
  `src/toas/cli_host_commands.py:120` falls back to `os.getppid()`.
- If the parent exits before `os.getppid()` executes, `owner_pid` becomes `1`
  on POSIX. `os.kill(1, 0)` raises `PermissionError`, which
  `src/toas/runtime/session_host_process.py` treats as `"permission"` (alive
  indefinitely).
- `_serve_loop_sync()` (`src/toas/runtime/session_host_process.py:213-217`)
  sleeps and loops indefinitely on stdin EOF (`not line`, `READ_EOF_NO_FRAME`),
  locked in by `test_serve_session_host_stdio_json_sleeps_on_empty_stdin`.

## Desired Property

A `toas host serve --stdio-json` process spawned by Vim or a test should exit
promptly once its owning editor/process terminates, even if the parent exits
during host startup or stdin closes without an explicit stop command.

## Next Step

Decide whether to (a) pass `--owner-pid` again from `vim/plugin/toas.vim` and
`tests/test_vim_plugin_local_host_reasoning.py`, (b) treat an implicit
`os.getppid() == 1` on POSIX as already orphaned, and/or (c) exit cleanly on
true stdin EOF while updating `test_serve_session_host_stdio_json_sleeps_on_empty_stdin`
if EOF-stay-alive is no longer needed.
