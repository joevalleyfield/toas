Filed as: 261223-windows-paths-in-shell-and-workspace-add
FKA:
AKA: windows paths in shell and workspace add; shell add windows path; workspace add windows path; msys path grant
Legacy index:

keywords: active, bugfix, runtime, usability, compatibility, windows, msys, shell-grants, workspace

Related: `261015-native-control-path-parsing`; `261210-allow-slash-in-shell-grants`; `438-vim-msysgit-path-normalization-compatibility`

# Windows paths in shell and workspace add

## Intent

Make absolute Windows and MSYS paths work ergonomically in /shell add and /workspace add without backslash stripping, space/paren rejection, or slash-direction mismatch.

## Context & Motivation

Operators on Windows (native Win32 and msysgit / Git Bash) cannot reliably spell absolute executable or directory paths in `/shell add` and `/workspace add` without hitting hidden parsing, validation, and matching traps.

Concrete failure modes verified in the codebase:

1. **`/shell` controls strip backslashes on Windows**: `split_operator_command` (`src/toas/runtime/operator_command_parse.py:18-28`) disables backslash escaping only for `cd`, `workspace add|remove`, and `config load|save`. `/shell add` (and `remove|unset|allow|deny|config add|remove`) falls through to `shlex.split`, silently eating unquoted or double-quoted `\` separators (e.g., `C:\msys64\ucrt64\bin\cmake.exe` becomes `C:msys64ucrt64bincmake.exe`).
2. **Exact/prefix shell grants reject spaces and parentheses**: `_EXACT_RE` and `_PREFIX_RE` (`src/toas/shell_grants.py:11-13`) only allow `^(?:[A-Za-z]:[\\/])?[A-Za-z0-9._+/\\-]+$`. Common Windows install paths like `C:\Program Files\CMake\bin\cmake.exe` or `C:\Program Files (x86)\...` fail validation unless wrapped in `glob:`.
3. **Shell grant matching is literal-string sensitive to slash/drive spelling**: `shell_command_decision` (`src/toas/shell_grants.py:332-337`) compares `candidate == grant.pattern` verbatim without path normalization, so `C:\...\cmake.exe`, `C:/.../cmake.exe`, and `/c/.../cmake.exe` do not match each other when the operator and model use different conventions (or when `ShellScriptCommandSegmenter` unquotes a double-quoted token with `shlex.split`).
4. **`/workspace add` rejects MSYS drive paths on Win32 Python**: `_resolve_workspace_arg` (`src/toas/runtime/operator_command_workspace.py:155-158`) relies on `Path(path_arg).is_absolute()`. On Win32 Python, `/c/Users/...` is drive-relative rather than absolute, so it resolves against `command_cwd` as `C:\c\Users\...` and fails `not a directory`.

Desired property: an operator on native Windows or msysgit can copy-paste an absolute path (drive-letter backslash, drive-letter forward-slash, quoted path with spaces/parens, or MSYS `/c/...` path) into `/shell add` or `/workspace add` and have it parse, validate, persist, and match cleanly.

## In Scope

- [x] Include `/shell` mutation controls (`add`, `remove`, `unset`, `allow`, `deny`, `config add|remove`) in Windows literal-backslash control tokenization (`operator_command_parse.py`) without breaking POSIX escaping or `--scope` flag parsing.
- [x] Allow valid Windows path characters (spaces, parentheses) in path-shaped exact/prefix shell grants (`shell_grants.py`) while keeping non-path token validation tight and preserving transcript/handoff round-tripping (`shlex.join` / replay).
- [x] Define and implement Windows/MSYS path normalization for shell grant matching (and double-quoted command segmentation) so `C:\...`, `C:/...`, and `/c/...` resolve consistently on Windows.
- [x] Support MSYS `/c/...` drive-path translation in `/workspace add` / `/workspace remove` (and `/cd` if sharing the same resolver) on Win32 Python.
- [x] Update operator help/docs if the canonical spelling or examples need clarification, and add cross-platform unit tests covering native Windows and MSYS spellings.

## Out of Scope

- Changing POSIX-only shell grant semantics on macOS/Linux.
- Broadly loosening shell grant syntax to allow arbitrary shell metacharacters (`;`, `|`, `&`, `$`, backticks) in exact grants.

## Acceptance Criteria

1. On Windows, `/shell add C:\msys64\ucrt64\bin\cmake.exe` and `/shell add "C:\Program Files\CMake\bin\cmake.exe"` (and `Program Files (x86)`) parse and validate without requiring `glob:` or manual backslash doubling.
2. A granted Windows executable path matches whether the model invokes it with `C:/...`, `C:\...`, or (under msysgit) `/c/...`, and survives session handoff/replay without corrupting the declaration.
3. On Win32 Python, `/workspace add` accepts `C:\...`, `C:/...`, quoted paths with spaces, and MSYS `/c/...` paths (resolving to the real Windows directory).
4. Cross-platform tests (including Windows-path unit tests runnable on POSIX and CI `windows-2022`) pass with 100% coverage and clean `./scripts/check.sh`.

## Implementation Progress & Verification Gate

- Implemented on macOS (local host verification + stubbed Windows-path / MSYS-path tests + live `toas step` inspection):
  - `src/toas/runtime/operator_command_parse.py`: `split_operator_command` now preserves literal backslashes on Windows for `/shell add|remove|unset|allow|deny` and `/shell config add|remove`.
  - `src/toas/runtime/policy.py` & `src/toas/runtime/session_rotation.py`: `_parse_shell_declaration` (`Shell policy: ...`) and `_render_successor_replay` route through `split_operator_command` so unquoted/double-quoted/single-quoted Windows grants round-trip cleanly across adoption and session handoff/replay.
  - `src/toas/shell_grants.py`: `_GRANT_TOKEN_RE` permits spaces, parentheses, and `~` in Windows drive (`C:\...`, `C:/...`), UNC (`\\server\share\...`), and MSYS (`/c/...`) paths while rejecting non-path space/paren tokens, POSIX space paths, colons, and shell metacharacters; `shell_command_decision` normalizes slash direction, MSYS `/c/...` drives, UNC prefixes, and Windows casefolding across `exact`, `prefix:`, and `glob:` grants without altering POSIX semantics on macOS/Linux.
  - `src/toas/cli_session_commands.py`: `_approve_pending_shell_commands` checks `shell_command_allowed` so `/approve` recognizes already-granted executables across Windows/MSYS spellings.
  - `src/toas/runtime/operator_command_workspace.py`: `_resolve_workspace_arg` and `_resolve_cd_target` share `_resolve_path_against_cwd` with MSYS `/c/...` -> `C:\...` normalization on Win32.
  - `docs/capabilities.md`: documented Windows/MSYS path support for `/shell`, `Shell policy:`, `/workspace`, and `/cd`.
- Cycle 261224-0258 found a remaining launch defect at the Win32 executable resolver. Grant matching accepted `/c/...`, but the native child process would receive a path rooted on the current drive under `\c\...`. The resolver now shares MSYS drive translation with the workspace controls, while durable tool results retain the submitted argv.
- The installed-CLI acceptance test writes and adopts the grants, steps the generated successor overlay, and launches a bounded executable with workspace roots outside the repository. It checks the actual output, exact durable grants and argv, append-only journal prefixes, and unchanged authored transcript bytes. The `windows-2022` acceptance lane selects both direct native launch and an initialized Git Bash launch. The local macOS arm exercises the same handoff with POSIX paths.
- Verified on macOS with `./scripts/check.sh` (5,796 unit tests, 100% coverage, 18 acceptance cases, and all quality gates). The fresh-process acceptance run executed both local probes after the policy replay and recorded both successful results in the existing journal.
- **Windows host verification (2026-12-24 on a local Windows 11 host, `10.0.26300.10253`, Python 3.12.13, Git for Windows `C:\Program Files\Git\bin\bash.exe`):**
  - Initial Windows run caught two test-only defects that would have failed `windows-2022` CI:
    1. `tests/acceptance/test_windows_path_workflow.py`: hardcoded `test "$MSYSTEM" = MINGW64`, whereas modern Git for Windows / MSYS2 login shells set `MSYSTEM=UCRT64` (`uname -s` = `MINGW64_NT-10.0-26300`). Broadened the initialized-shell check to `MINGW*|UCRT*|CLANG*|MSYS`.
    2. `tests/test_shell_grants.py`: asserted `shell_command_allowed("/c/MY/TOOL", ["/c/my/tool"]) is False` and `shell_command_allowed("./SCRIPTS/check.sh", ["./scripts/check.sh"]) is False` unconditionally, which fails on `win32` where path matching is case-insensitive. Updated to assert `is (sys.platform == "win32")`.
  - After fixing both tests, re-ran on Windows:
    - `tests/acceptance/test_windows_path_workflow.py -m acceptance -v --no-cov` with `TOAS_ACCEPTANCE_MSYS_BASH="C:\Program Files\Git\bin\bash.exe"`: **2 passed** (`native_cli` and `git_bash`) in 39.92s.
    - `tests/test_shell_grants.py` plus the `Git\usr\bin` policy/grant/decision tests: **49 passed** in 2.58s.
  - Re-verified full macOS `./scripts/check.sh` at 100.00% coverage. Closing task.

## Release Note

Absolute Windows drive, UNC, quoted space/parenthesis, and MSYS `/c/...` paths now parse, validate, persist across session continuation, and match consistently across `/shell`, `Shell policy:`, `/workspace`, `/cd`, and Win32 executable launches, verified on Windows in both native CLI and initialized Git Bash environments.
