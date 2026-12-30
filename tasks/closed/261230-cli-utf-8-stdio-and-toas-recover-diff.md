Filed as: 261230-cli-utf-8-stdio-and-toas-recover-diff
FKA:
AKA: cli utf-8 stdio and toas recover --diff
Legacy index:

keywords: active, bugfix, runtime, surface, implementation, usability, compatibility, transcript, vim

# CLI UTF-8 stdio and toas recover --diff

## Intent

Prevent Windows codepage crashes when redirecting CLI output containing Unicode and add built-in unified diff inspection to toas recover.

## Context & Motivation

When Vim or LSP reports a recovery mismatch (`buffer differs. Inspect with toas recover <run_id>`), operators had no built-in way to diff the session against the recovered transcript. Redirecting `toas recover <run_id> > file` on Windows then crashed with `UnicodeEncodeError: 'charmap' codec can't encode character '\U0001f6a8' ... character maps to <undefined>` because `cli.main()` left redirected stdio on the Windows ANSI codepage instead of UTF-8.

## In Scope

- [x] Reconfigure CLI `stdin`/`stdout`/`stderr` to UTF-8 in `src/toas/cli_dispatch.py:dispatch_main()` when supported by the stream.
- [x] Add `toas recover --diff` in `src/toas/cli_recovery.py` to print a unified diff between the current session (from `--session`, `--stdin`, or the run's recorded `session_path`) and the recovered transcript, or a clear no-differences status line.
- [x] Update `toas recover` usage text and Vim/LSP `"buffer differs"` hints to point to `toas recover <run_id> --diff`.
- [x] Add regression tests covering non-UTF-8 `TextIOWrapper` stdout with `\U0001f6a8` and all `toas recover --diff` paths.

## Out of Scope

- Changing `RunRecovery.state()` matching semantics without a concrete reproduction of a false-positive `"diverged"` diff.

## Acceptance Criteria

1. Running `toas recover <run_id>` (or any CLI command via `cli.main()`) with a `cp1252` `TextIOWrapper` stdout emits valid UTF-8 for Unicode characters such as `\U0001f6a8` without `UnicodeEncodeError`.
2. `toas recover <run_id> --diff` prints a unified diff against the recorded session file (or `--session` / `--stdin`), handles missing trailing newlines cleanly, and reports a clear status line when there are no differences.
3. Vim and LSP `"buffer differs"` messages suggest `toas recover <run_id> --diff`.
4. `./scripts/check.sh` passes with 100% coverage.

## Closure

Implemented UTF-8 stdio reconfiguration in `src/toas/cli_dispatch.py:dispatch_main()`, added `toas recover --diff` in `src/toas/cli_recovery.py`, updated usage and Vim/LSP mismatch hints, and verified end-to-end CLI output plus full `./scripts/check.sh` (6058 passed, 100.00% coverage, ruff, mypy, workboard, and metrics ratchet).

## Release Note

CLI commands now reconfigure `stdin`/`stdout`/`stderr` to UTF-8 when supported, preventing Windows codepage errors when redirecting Unicode transcript output. `toas recover` now supports `--diff` to display a unified diff against the current session file or stdin, and Vim/LSP recovery-mismatch messages point directly to `toas recover <run_id> --diff`.
