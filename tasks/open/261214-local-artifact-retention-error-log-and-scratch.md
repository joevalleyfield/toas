Filed as: 261214-local-artifact-retention-error-log-and-scratch
FKA:
AKA: error.log retention, scratch spill cleanup on continuation, toas local hygiene
Legacy index:

keywords: runtime, storage, active, maintainability, usability, spill, logging

# Time-bound `.toas/error.log` and prune `.toas/scratch/` on continuation and 14-day age

## Intent

Keep long-lived dogfooded `.toas/` directories bounded without adding complex
retain/abandon policy machinery (YAGNI). Local runtime artifacts should stay
clean through two simple, automatic rules:

1. **`.toas/error.log` (time-bound):** Retain the last 14 days of JSONL error
   records (each record already carries `"ts": time.time()`). Prune expired
   records when `error.log` exceeds a modest size threshold (e.g. 512 KB) so
   routine writes stay cheap. Also fix the `.toas/.toas/error.log` path typo
   in `src/toas/tools_cluster/shell_ops.py:45`.
2. **`.toas/scratch/` (union of continuation handoff + 14-day age):**
   - **On continuation** (`toas session continue` / `:ToasContinue`): when
     closing a predecessor transcript and creating a handoff successor, prune
     `.toas/scratch/*` files referenced by the predecessor that are not
     referenced by the new successor handoff (or by any other active
     `.toas/session*.md` transcript in the workspace).
   - **Age backstop:** Also prune unreferenced `.toas/scratch/*` files whose
     mtime is older than 14 days (covers abandoned sessions and legacy spills),
     never deleting files referenced by any current `.toas/session*.md`.

## Owning Seams

- `src/toas/runtime/async_activity_store_impl.py` (`error_log`)
- `src/toas/runtime/session_rotation.py` (continuation / handoff creation seam)
- `src/toas/tools_cluster/shell_ops.py` (line 45 `.toas/.toas/error.log` typo)

## Shell diagnostic routing

Verified on `5c17cbb8`. In a fresh workspace, set
`[shell]` with `allowed_commands = ["printf"]` in `.toas/config.toml`.
Write this to `.toas/session.md` and run `TOAS_RPC_MODE=off toas step`.

~~~~markdown
## TOAS:ASSISTANT

```yaml
- tool_name: exec
  args:
    argv: [printf, hello]
```
~~~~

The command succeeds. Its start and completion records appear under
`.toas/.toas/error.log` as a timestamp followed by a Python dictionary
representation. The activity store's `.toas/error.log` uses JSON
objects with numeric `ts`. Changing the path alone would place
unparseable lines in the file this task intends to prune by timestamp.

Decided (cycle). Route shell diagnostic writes to the workspace JSONL
sink using its existing timestamp format. The CLI replay should produce
parseable start and completion records at `.toas/error.log`, with the
nested path absent and the visible result and journal behavior preserved.
Apply this slice independently of retention and scratch deletion.

**Landed (2026-12-15):** Routed `_append_shell_diag` in
`src/toas/tools_cluster/shell_ops.py` through `error_log` in
`src/toas/runtime/async_activity_store_impl.py` (with `default=str` JSON
serialization). Fresh CLI replay confirmed `assistant_shell_start` and
`assistant_shell_ok` JSONL records with numeric `ts` at `.toas/error.log`,
nested `.toas/.toas/error.log` absent, and visible `RESULT` output preserved.
Next slice: 14-day pruning on `error_log()` and continuation + 14-day pruning
on `.toas/scratch/`.

## Acceptance Criteria

1. Writing to `error_log()` when `.toas/error.log` exceeds the prune threshold
   drops records with `ts` older than 14 days while preserving newer records
   and tolerating malformed lines without crashing.
2. `shell_ops.py` writes diagnostics to `.toas/error.log` (not
   `.toas/.toas/error.log`).
3. Running `toas session continue` removes `.toas/scratch/*` files referenced
   in the predecessor transcript unless referenced in the successor handoff or
   another current `.toas/session*.md` transcript.
4. Running `toas session continue` also removes unreferenced `.toas/scratch/*`
   files older than 14 days while keeping recent (<14d) or referenced files
   intact.
5. Durable history (`.toas/events.jsonl` and `.toas/segments/`) is never
   modified by artifact pruning.
6. Tests exercise both seams through public entrypoints (`error_log`,
   `toas session continue`) with 100% coverage, and `scripts/check.sh` passes
   (including the Pylint metrics ratchet).
