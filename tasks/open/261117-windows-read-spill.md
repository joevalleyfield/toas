Filed as: 261117-windows-read-spill
FKA:
AKA:
Legacy index:

keywords: windows, read_file, spill, CI

# Restore read-file spilling on Windows

Status: Implementation ready for CI verification

## Objective

Restore the configured spill threshold for full-file reads of Windows paths in
hyphenated workspaces and make the scratch-resolution error test portable.

## Progress

- Reproduced all four failures from CI at `8c26f8a6` on native Windows.
- Recognize an actual line-range suffix when selecting the bounded spill
  threshold. Compare native paths in the scratch-resolution error test.
- Verified the four regressions locally on Windows. A `toas step` smoke test
  produced the configured 10-line preview and a complete scratch file for an
  unbounded read. The explicit 30-line range stayed inline.
- Passed `scripts/check.sh` on Windows with Git Bash and native Vim. The unit
  suite had 4,124 passes, 8 skips, and 100% coverage. All 17 acceptance tests,
  Ruff, and Mypy passed.
- Verified the existing real-host smoke with Git for Windows' MSYS Vim and
  native Vim before adding the Windows-only MSYS acceptance step to CI. The
  MSYS smoke starts the native host, renders a deterministic reply, and checks
  that Vim exits successfully.
