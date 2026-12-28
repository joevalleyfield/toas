Filed as: 261228-host-serve-eof-and-ppid-one
FKA:
AKA: host serve EOF loop; ppid 1 PermissionError; vim owner-pid
Legacy index:

keywords: transport, bugfix, closed, host, liveness, vim, runtime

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

## Resolution

1. **Stdin EOF in `--stdio-json` mode (`src/toas/runtime/session_host_process.py`):**
   `_serve_loop_sync()` now logs `EXIT_STDIN_EOF` and returns cleanly when
   `io.read_line()` returns empty bytes (stdin EOF), instead of sleeping and
   looping indefinitely. Detached `serve_session_host()` (without
   `TOAS_HOST_STDIO_JSON`, `stdin=DEVNULL`) retains its `probe_process()` poll
   loop until owner exit.
2. **Implicit `PPID == 1` on POSIX (`src/toas/cli_host_commands.py`, `src/toas/runtime/session_host_process.py`):**
   - `run_host(["serve", ...])` exits cleanly before entering `serve_session_host`
     when `--owner-pid` was omitted, `os.name != "nt"`, `os.getppid() == 1`, and
     `TOAS_HOST_IGNORE_OWNER_CHECK` is not enabled.
   - `_owner_alive_state()` (shared between `serve_session_host` and
     `_build_sync_host_io`) treats `PermissionError` on `owner_pid == 1` on
     POSIX (`os.name != "nt"`) as dead (`False`) rather than `"permission"`,
     while preserving explicit `--owner-pid` parsing, `TOAS_HOST_IGNORE_OWNER_CHECK`,
     and non-PID-1 `PermissionError` behavior.
3. **Explicit `--owner-pid` in Vim `local_host` (`vim/plugin/toas.vim`, test callers):**
   Restored `--owner-pid string(getpid())` in `s:toas_host_ensure_started()` for
   `local_host` (omitted only when `has('win32unix')`, where MSYS Vim's
   `getpid()` is an MSYS PID rather than the native Win32 parent PID), added
   `s:toas_host_reset('exit')` in `s:toas_host_stop_on_exit()`, and updated
   `g:ToasTestLocalHostStartCmd` test callers to pass `--owner-pid` outside
   `win32unix`.

## Release Note

Stdio session hosts (`toas host serve --stdio-json`) now exit promptly on stdin
EOF, implicit POSIX `PPID == 1` orphans no longer survive indefinitely via
`PermissionError`, and Vim `local_host` passes `--owner-pid` (outside MSYS
`win32unix`) and stops its active host job on exit.
