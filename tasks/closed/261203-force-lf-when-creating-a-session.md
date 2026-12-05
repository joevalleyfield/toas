Filed as: 261203-force-lf-when-creating-a-session
FKA:
AKA: force lf when creating a session
Legacy index:

keywords: surface, implementation, historical, usability, cli, transcript, windows

# Force LF when creating a session

## Intent

Add `toas new --lf` so an operator can start a dated transcript with LF
on Windows and open it immediately in Vim.

## Context

A titled session starts with the platform's line ending. Windows writes a
CRLF-terminated title, which Vim detects when launched with `--edit`.
Continuation inherits the predecessor's detected line endings.

## Acceptance Criteria

1. With a slug, `--lf` writes an LF-terminated title. Without a slug,
   it writes one LF so an editor can detect the intended line ending.
2. With `--edit`, Vim opens the created file as LF even when configured
   to try CRLF first. Without `--lf`, ordinary creation keeps its platform
   line endings and untitled files start empty.
3. Continuing from an LF transcript produces an LF successor.
4. If the selected path is taken during creation, preserve the transcript
   byte for byte and report the collision.

## Verification

Actual `toas new --lf --edit` launches opened titled and untitled files in
Vim with `fileformats=dos,unix`. Vim detected `fileformat=unix` for both.
The files contained exactly the LF-terminated title and one LF, respectively.
Actual `toas session continue` generated an LF-only successor and preserved
the predecessor bytes. The Vim probe ran on macOS with CRLF-first detection.

The unit suite passed 4,320 tests with nine skips and 100.00% statement
coverage, including the missing-files check. All 17 acceptance scenarios
passed with the test environment active for their subprocesses. Ruff and
mypy passed.
