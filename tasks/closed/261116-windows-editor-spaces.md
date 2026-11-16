Filed as: 261116-windows-editor-spaces
FKA:
AKA: toas edit spaces in path; windows execvp quoting
Legacy index:

keywords: historical, cli, windows, defect, session-files
Depends on:
Related:

# Make `toas edit` / `toas new --edit` space-in-paths safe on Windows

Status: CLOSED 2026-11-16; Windows `_default_exec` uses `subprocess.run` with `shutil.which` instead of `os.execvp`

## Objective

`src/toas/cli_session_files.py::_open_in_editor` invokes `os.execvp(parts[0], parts)`.
On POSIX, `execvp` passes `argv` directly to the kernel, so paths containing spaces are preserved.
On Windows, CPython/MSVC's `os.execvp` joins `argv` with spaces without quoting, so a path such as
`C:\Users\me\OneDrive - WithASpace\Projects\toas\.toas\session.md` is split by the child process
(`vim` reports `Too many edit arguments: "-"`), and `os.execvp` also detaches from the console.

## Acceptance Criteria

- On Windows (`os.name == "nt"`), `_open_in_editor` launches the editor via `subprocess.run`
  (resolving `parts[0]` with `shutil.which` so `.cmd`/`.bat` shims also work) and exits with the
  editor's return code (`raise SystemExit(result.returncode)`), so `CreateProcess` quotes paths
  containing spaces properly.
- On POSIX, `os.execvp` behavior is preserved.
- Existing `exec_fn` test injection continues to work, and unit tests cover the Windows path
  with a space-and-hyphen target path.
