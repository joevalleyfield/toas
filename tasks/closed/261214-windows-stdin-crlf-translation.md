Filed as: 261214-windows-stdin-crlf-translation
FKA:
AKA: Windows subprocess stdin CRLF translation
Legacy index:

keywords: runtime, shell, windows, bug, fix, parity

# Preserve UTF-8 LF stdin bytes in non-streaming shell subprocesses on Windows

## Root Cause

`_run_subprocess_with_timeout_diagnostics` in `src/toas/tools_cluster/shell_ops.py`
passed `text=True` to `subprocess.run`. On Windows, `text=True` translates
`input="hello\n"` to `b"hello\r\n"`, causing POSIX `bash` `read -r` to retain
the trailing `\r`, `printf '%s'` to emit `b"hello\r"`, and Python's universal
newline decoding to turn that `\r` into `\n` (`b"hello\n"` instead of `b"hello"`).

## Fix & Verification

- Switched `_run_subprocess_with_timeout_diagnostics` to binary pipes (`input.encode("utf-8")`) and explicit UTF-8 `\r\n` → `\n` decoding on stdout/stderr, matching `shell_streaming.py`.
- Added `test_run_subprocess_with_stdin_input_preserves_lf_bytes` in `tests/test_tools_shell_ops.py`.
- Verified 4,905 passed, 100.00% coverage, Ruff, Mypy, workboard invariants, and Pylint metrics ratchet (1 entry lowered).

## Release Note

Fixed Windows CRLF translation on shell subprocess stdin so redirected USER Bash and YAML `shell_script` fences preserve exact LF input bytes across platforms.
