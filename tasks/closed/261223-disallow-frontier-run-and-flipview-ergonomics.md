Filed as: 261223-disallow-frontier-run-and-flipview-ergonomics
FKA:
AKA: disallow frontier /run and flipview ergonomics
Legacy index:

Related: `260831-transcript-source-reference-operations`

keywords: active, feature, shell, grants, flip-view, ergonomics

# Disallow frontier /run and FlipView ergonomics

## Intent

Report all disallowed shell_script commands at once, add /run [<target>] [--bounded] for compact disallow resolution, stage compact /run on shell disallow frontiers, and extend toas flip-view / :ToasFlipView to cycle user disallow resolution shapes (run, grant-session, grant-workspace, edit, plus named bounded).

## Context & Motivation

When an assistant `bash exec` fence hit `shell.allowed_commands`, TOAS reported only the first disallowed command and duplicated the entire fence into a `## TOAS:USER` `Retry failed operation` turn, giving no low-friction way to run once compactly, grant for the session/workspace and run, or opt into partial assistant boundedness.

## In Scope

- [x] Report all unique disallowed commands in `validate_shell_script_args` (`src/toas/tools_cluster/shell_ops.py`).
- [x] Add `--bounded` flag to `/run` (`src/toas/runtime/source_reference_operations.py`) to authorize blocked commands while retaining assistant workspace/timeout bounds.
- [x] Stage compact `/run` (or `/run pN` / `/run pN..` when multi-plan) on assistant `bash exec` disallow frontiers (`src/toas/runtime/step_runtime.py`).
- [x] Extend `toas flip-view` / `:ToasFlipView` for user disallow frontiers (`src/toas/runtime/disallow_frontier_views.py`, `src/toas/runtime/staged_call_views.py`) cycling `run` → `grant-session` → `grant-workspace` → `edit`, plus named `bounded`.

## Out of Scope

- Changing non-authorization failure recovery (`Retry failed operation`) or legacy YAML auto-staging.

## Acceptance Criteria

1. Multi-command `shell_script` disallows list all disallowed commands in source order without duplicates.
2. `/run [<selector>] [--bounded]` executes with assistant workspace/timeout bounds and command-allowlist override; `/stage --bounded` and duplicate `--bounded` are rejected.
3. Disallowed `bash exec` fences stage compact `/run` (or `/run pN` / `/run pN..`).
4. `toas flip-view` / `:ToasFlipView` cycles `run` → `grant-session` → `grant-workspace` → `edit` (plus named `bounded`) on both compact `/run` and legacy `Retry failed operation` disallow frontiers, while preserving assistant call-view flipping.
5. Full `./scripts/check.sh` passes at 100% coverage with zero metric regressions.

## References

- [260831-transcript-source-reference-operations.md](../open/260831-transcript-source-reference-operations.md)
- [2026-08-29-user-mediated-action-roundtrip.md](../../docs/notes/2026-08-29-user-mediated-action-roundtrip.md)
- [2026-08-29-authority-capability-policy-matrix.md](../../docs/notes/2026-08-29-authority-capability-policy-matrix.md)

## Closure

Implemented and verified with full `./scripts/check.sh` (5,779 tests, 100.00% coverage, 17 acceptance tests, ruff, mypy, workboard invariants, and Pylint design-metrics ratchet).
