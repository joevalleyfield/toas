Filed as: 261223-allow-single-backtick-fenced-restoration-entries-in-session-continuation
FKA:
AKA: allow single-backtick fenced restoration entries in session continuation
Legacy index:

keywords: active, bugfix, session-continuation, restoration

# Allow single-backtick fenced restoration entries in session continuation

## Intent

Unwrap single-backtick inline code fences around bulleted and unbulleted entries in Files to Restore and Commands to Run so continuation stages them into the successor user turn.

## Context & Motivation

The compaction handoff prompts (`handoff_v1.txt` / `handoff_v2.txt`) illustrate `Files to Restore` entries using inline single-backtick code spans such as ``- `$ cat <filename>` ``. Previously `_shell_entries` in `src/toas/runtime/session_rotation.py` only stripped a leading `- ` bullet and checked `startswith("$ ")`, silently dropping backtick-fenced entries from both `Files to Restore` and `Commands to Run`.

## In Scope

- [x] Unwrap single-backtick inline code fences (and `* ` bullets alongside `- `) in `handoff_shell_entries` (moved alongside `handoff_section` in `src/toas/runtime/session_naming.py`) without mis-parsing multi-span prose lines
- [x] Add unit and continuation staging tests in `tests/test_runtime_session_rotation.py`

## Out of Scope

- Changing handoff prompt templates or non-`$ ` entries

## Acceptance Criteria

1. Single-backtick fenced entries in `Files to Restore` and `Commands to Run` stage cleanly into the subsequent `TOAS:USER` turn on session continuation.
2. Multi-span backtick prose lines are ignored rather than mangled.
3. Full `./scripts/check.sh` passes with 100% coverage.
