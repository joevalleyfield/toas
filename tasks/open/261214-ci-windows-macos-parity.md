Filed as: 261214-ci-windows-macos-parity
FKA:
AKA: ci windows macos parity
Legacy index:

keywords: active, ci, windows, macos, tests, coverage

# Restore GitHub CI green across Ubuntu, macOS, and Windows

## Intent

Diagnose and fix the GitHub Actions CI failures observed on `macos-15` and `windows-2022` so the full matrix (`ubuntu-24.04`, `macos-15`, `windows-2022`) passes cleanly with 100% coverage.

## Diagnosed Failures (from runs 48822587774 & 48573065944)

1. **Windows runner setup (`.github/workflows/ci.yml`)**: `rhysd/action-setup-vim@v1` failed with `Unable to locate executable file: unzip` because `C:\Program Files\Git\usr\bin` is not guaranteed on `PATH` in the updated `windows-2022` image.
2. **macOS compact telemetry flake (`tests/test_runtime_step_runtime.py`)**: `test_run_step_end_to_end_with_compact_telemetry` asserted `"s" not in user_node["marker"].split()[-1]` against the message ID token, which fails whenever the generated ID contains `s` or `ms`.
3. **Windows CRLF byte counts (`tests/test_runtime_session_rotation.py`)**: `test_restoration_commands_compactors_toggle_per_filetype_and_wc_comments` and `test_continue_session_respects_toas_toml_restoration_compaction_toggle` wrote fixtures without `newline="\n"`, producing CRLF on Windows and inflating byte counts (also blocking `session_rotation.py` `OSError` coverage).
4. **Windows `uname` check (`tests/test_state_episode_fluidity.py`)**: `test_approve_directive_grants_pending_shell_commands_and_executes_batch` only accepted `Darwin` or `Linux`, rejecting MSYS `MINGW64_NT-*`.
5. **Windows home isolation (`tests/test_tools.py`)**: `test_readable_paths_allow_read_only_tools_but_disallow_writes` set `HOME` without `USERPROFILE`, so `Path.home()` ignored it on Windows (also blocking `tools.py` `readable_paths` coverage).
6. **Windows Vim script path quoting (`tests/test_vim_plugin_local_host_reasoning.py`)**: `test_vim_state_rejection_projects_an_editable_retry` interpolated raw Windows paths into Vim `source`/`edit`/`writefile` commands and omitted `USERPROFILE`.
7. **Windows 100% coverage misses**: `environment_policy.py:185` and `shell_ops.py:265-266` were only covered by POSIX-only tests skipped on Windows.

## Acceptance Criteria

1. Local `./scripts/check.sh` passes with 100% coverage, ruff, and mypy clean.
2. GitHub Actions CI passes on `ubuntu-24.04`, `macos-15`, and `windows-2022`.

## Progress

- 2026-12-14: Diagnosed all 7 live failures from runs 48822587774 and 48573065944; pushed `push-xsppvkntqnlk` (run `49288744976`).
  - `ubuntu-24.04` and `macos-15` both passed.
  - All 7 original Windows failures passed; 4 newer Windows CRLF test failures (`test_cli.py`, `test_runtime_session_rotation.py`) and 4 Windows-only coverage misses (from POSIX-skipped Bash fence tests) surfaced.
- 2026-12-14: Fixed the remaining CRLF writes and added cross-platform coverage for `step_runtime.py`, `step.py`, `execution.py`, and `shell_ops.py`; pushing to re-verify.
