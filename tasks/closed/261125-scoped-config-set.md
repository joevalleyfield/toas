# 261125-scoped-config-set

Filed as: 261125-scoped-config-set
FKA:
AKA: scoped config set; /config set --scope
Legacy index:

## Engineering claim — 2026-11-25

Scoped config writes and operator discovery. The workspace CLI reproduced an
unrelated write moving a nested array-table setting to the top level.

## Goal

Allow `/config set <key> <value> [--scope <global|user|workspace|session>]` and `/config unset <key> [--scope <global|user|workspace|session>]` to persist config changes directly into the target `config.toml` file when a file-backed scope (`global`, `user`, `workspace`) is requested, while preserving `session` as the default.

## Acceptance Criteria

- `/config set <key> <value> --scope <global|user|workspace>` validates and coerces `<value>`, updates the resolved `config.toml` atomically with a lockfile, and reports the updated file path.
- `/config unset <key> --scope <global|user|workspace>` removes `<key>` from the resolved `config.toml` atomically.
- `--scope session` (or omitted `--scope`) preserves existing session-override behavior.
- 100% statement coverage on `toas.runtime.scoped_config` and passing tests in `tests/test_runtime_scoped_config.py` and `tests/test_runtime_operator_command_handlers.py`.

- An unrelated file-backed write preserves parsed values in nested array
  tables. If the serialization cannot preserve the parsed document, the
  command reports the error and retains the original file bytes.
- The README and config help explain scope selection and how to verify the
  effective value after the write.

## Verification — 2026-11-25

- Actual local `toas step --control` output was inspected for `/config`,
  `/help config`, `/config paths`, and workspace, redirected global, and
  session set/unset. Workspace and global commands reported the written
  paths. The next step reported the scoped source and the value reverted
  after unset. The user-config round trip ran against a temporary home in
  the existing test.
- A workspace set/unset round trip retained the nested backend generation
  table at its original path. An unrelated edit on a file containing a
  TOML date reported an error and preserved the original bytes. Successful
  edits regenerate the TOML and discard comments.
- Focused config and help tests passed (205) with 100% statement coverage
  for `toas.runtime.scoped_config`. All 17 acceptance scenarios, Ruff, and
  mypy passed independently.
- `scripts/check.sh` remains blocked by repository-wide failures. The
  baseline at `9c1d83d3` had 37 failures and 4,161 passes. The implementation
  rerun had the same 37 failed test cases and 4,164 passes, before adding
  the tuple-array test covered by the final focused run. Failures include
  sandbox-denied socket binds and unavailable bundled skills in the
  source checkout.

## Closure verification — 2026-11-25

- Verified the persistence and discoverability changes from `0d22bc6f`
  on the current lineage. Real `toas step --control` runs showed the
  global and workspace file paths, the session override, and the winning
  source after each unset. The nested array-table value stayed intact.
  A write that would lose a TOML date reported an error and left the file
  byte-for-byte intact. The full suite also exercised the user-scope round
  trip against a temporary home.
- The full `scripts/check.sh` run initially isolated a stale bootstrap
  test fixture from prompt-grant work. After prerequisite commit
  `aeac3866`, the full check passed in a socket-capable environment with
  bundled skills available. The suite had 4,205 passing tests, 9 skipped,
  and 100.00% repository statement coverage. All 17 replay acceptance
  scenarios, Ruff, and mypy passed.

## Status

Closed. Scoped writes, source inspection, and the repository-wide check
gate are verified.
