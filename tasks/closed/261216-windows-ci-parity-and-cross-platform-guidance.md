Filed as: 261216-windows-ci-parity-and-cross-platform-guidance
FKA:
AKA: windows ci parity and cross-platform guidance
Legacy index:

keywords: active, bugfix, ci, windows, msys, tests, docs

# Windows CI parity and cross-platform guidance

## Intent

Fix the two windows-2022 unit test failures (MSYS pwd path assertion and Windows sys.executable exact shell grant) and document Native Windows vs. msysgit verification guidance in AGENTS.md.

## Context & Motivation

GitHub Actions run `#49784655287` (`main`, 2026-12-16) passed on `ubuntu-24.04` and `macos-15` but failed on `windows-2022` with 2 unit test failures:

1. `tests/test_runtime_executable_grants.py::test_policy_init_and_unbounded_workspace_mode_with_cd`: `pwd` from Git's MSYS2 `usr/bin` emits `/c/Users/.../outside`, while the test asserted `str(outside.resolve())` (`C:\Users\...\outside`).
2. `tests/test_tools_shell_ops.py::test_execute_shell_call_assistant_writes_jsonl_diagnostics_to_error_log`: passed `effective_shell_allowed={sys.executable}` directly, which fails `parse_shell_grant` on Windows (`D:\...\python.exe` contains `:` and `\`) instead of using `glob:{sys.executable}` like `state_step.py` / `test_state_episode_fluidity.py`.

## In Scope

- [x] Add `### Cross-Platform Surfaces (Windows and msysgit)` to `AGENTS.md` distinguishing Native Windows vs. msysgit (Git Bash / MSYS2) surfaces and checks.
- [x] Fix both `windows-2022` unit test failures without weakening POSIX assertions.
- [x] Verify green on `windows-2022` CI after push.

## Out of Scope

- Expanding the `windows-2022` CI Vim matrix to run the full pytest Vim suite under MSYS Vim (separate follow-on if desired).

## Acceptance Criteria

1. Local `./scripts/check.sh` passes with 100% coverage, ruff, mypy, workboard invariants, and Pylint ratchet clean.
2. GitHub Actions CI passes on `ubuntu-24.04`, `macos-15`, and `windows-2022`.

## Progress

- 2026-12-16: Added Native Windows vs. msysgit guidance to `AGENTS.md` and fixed both `windows-2022` test failures (`test_policy_init_and_unbounded_workspace_mode_with_cd` and `test_execute_shell_call_assistant_writes_jsonl_diagnostics_to_error_log`).
- 2026-12-16: Verified green across all three platforms in GitHub Actions run `#49959301910` (`ubuntu-24.04`, `macos-15`, and `windows-2022` including 100% coverage and MSYS Vim smoke). Closing task.

## Release Note

none
