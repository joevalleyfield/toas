Filed as: 261203-force-lf-when-creating-a-session
FKA:
AKA: force lf when creating a session
Legacy index:

keywords: surface, implementation, active, usability, cli, transcript, windows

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
