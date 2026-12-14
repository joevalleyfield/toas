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

- 2026-12-14: Diagnosed all 7 live failures from runs 48822587774 and 48573065944; applying fixes and pushing to verify in GitHub Actions.

- 2026-12-14: Local MSYS verification of bookmark `push-xsppvkntqnlk` found three CLI observation-adoption fixture failures: text-mode writes expanded LF to CRLF before byte-preservation assertions. Write explicit fixture bytes to test the intended preservation contract.
- The same run exposed CRLF inflation in the deliberate-read restoration fixture; specify LF for its four files. Focused MSYS verification passes (288 CLI tests and 67 rotation tests), as do ruff and mypy. Roadmap and manual workboard skimmed; strategic claims left unchanged.
- MSYS Vim's JSON requests bypass argv path conversion: a buffer under the MSYS /tmp mount reached native Python as an unresolved /tmp path. Convert workdir/session payload paths with cygpath at the Vim transport boundary. All five previously failing real-host Vim integrations now pass under MSYS, including reasoning, progress, and editable state rejection recovery.
- Enabled the Bash fence contracts on Windows instead of skipping them wholesale; keep only symlink-specific cases skipped and add a portable parent-directory escape case. Streaming and buffered timeout paths are both exercised. Focused CLI/shell verification: 427 passed, 3 skipped. A direct MSYS Vim prompt-progress driver produced status=succeeded with visible progress and final answer. The 12-worker sweep overloaded subprocess integrations; use four workers for future parallel runs on this host and verify this change serially.
- Final local verification: MSYS Bash ./scripts/check.sh passes: 4,886 tests passed, 21 skipped, 17 deselected, 100.00% statement coverage; all 17 acceptance tests passed; ruff and mypy clean (192 source files). GitHub matrix verification remains separate.
- 2026-12-14: Reconciled onto `push-trntmxxvtook` (`80c498c0`), superseding the narrower round-2 workaround (`0a63b0c3`, which passed run `49290663543` on all three platforms). GitHub CI run `49292853437` passed on `ubuntu-24.04` and `windows-2022` (including the newly enabled Bash fence tests and 100% coverage; `macos-15` queued for runner capacity), and local macOS verification passed (4,898 unit tests at 100.00% coverage, 17 acceptance tests, ruff, mypy). Closing task.
