Filed as: 261231-decompose-tasks-capture
FKA:
AKA: decompose tasks.py; capture_task_thread burn-down
Legacy index:

keywords: tooling, decomp, active, maintainability, decomposition

Related: `260627-release-process-and-weekly-release-lane`

# Decompose tasks.py and eliminate task-capture duplication

## Intent

Decompose `src/toas/tasks.py` (844 lines, 11.24 normalized design-metric debt — the #1 debt file in the repo) into cohesive `<= 500`-line module(s) with zero new Pylint design-metric violations, eliminate duplicated micro/inbox item formatting and monolithic branching in `route_and_capture`, and update `scripts/metrics_baseline.json` via `--update-ratchet` while preserving all `capture_task_thread` / `route_and_capture`, `LocalMarkdownAdapter`, `MarkdownDocument`, and `TaskTrackerAdapter` behavior.

## Context & Motivation

`src/toas/tasks.py` currently carries `11.24` normalized design-metric debt points across 18 baseline entries:

1. **Monolithic routing and capture flow (`6.73` debt in `route_and_capture`):** `route_and_capture` combines payload validation, idempotency lookup/recovery, target classification (`inbox`, `micro`, `blocker`, `macro`), parent task resolution, target execution, event logging, and workboard sync in one 205-line function (`35/12` branches, `32/15` locals, `101/50` statements, `28/12` McCabe complexity, `8/6` args, `8/4` positional args).
2. **Duplicated item formatting across write and verification paths (`0.57` debt in `LocalMarkdownAdapter.verify_physical_event`):** `verify_physical_event` re-implements the micro checklist formatting (`title` + first `evidence` line) from `route_and_capture` and the inbox item formatting (`Review captured item: ... - Evidence: ...`) from `route_to_inbox`.
3. **Wide adapter argument lists (`2.84` debt across `TaskTrackerAdapter` and `LocalMarkdownAdapter`):** `create_standalone_task` (`6/4` positional args) and `mark_task_blocked` (`7/6` args, `7/4` positional args) duplicate multi-parameter signatures across the abstract base class and concrete adapter.
4. **Module length and helper complexity (`1.10` debt):** `<module> C0302` (`844/500` lines), `LocalMarkdownAdapter._resolve_task_file` (`8/6` returns), and `MarkdownDocument.edit_task_section` (`13/12` branches).

## In Scope

- [ ] Split `src/toas/tasks.py` into cohesive `<= 500`-line module(s) (e.g., separating Markdown document/adapter persistence and models/routing while keeping `toas.tasks` as the public import facade so `src/toas/tools.py` and existing callers continue to work without breakage).
- [ ] Unify micro checklist item formatting and inbox review item formatting into single shared helpers used by both capture/write and `verify_physical_event`.
- [ ] Decompose `route_and_capture` into clear, small single-responsibility helpers (target classification, parent resolution, target execution, response building) and reduce `route_and_capture`, `TaskTrackerAdapter`, and `LocalMarkdownAdapter` parameter/branch/return/complexity metrics using typed parameter objects or keyword-only arguments where appropriate, keeping `src/toas/tools.py` (`_run_capture_task_thread`) working cleanly.
- [ ] Update `tests/test_tasks_capture.py` cleanly if adapter method signatures are tightened (keeping all behavioral assertions intact) and ensure `100.00%` statement coverage on `tasks.py` and any extracted modules.
- [ ] Run `uv run python scripts/check_metrics.py --update-ratchet` and verify `scripts/check_metrics.py` and the full `./scripts/check.sh` suite pass.

## Out of Scope

- Changing the `capture_task_thread` tool schema, event JSONL format (`tasks/events.jsonl`), or `tasks/open/` / `tasks/open/inbox.md` Markdown output format.
- Refactoring `src/toas/runtime/operator_command_config_help.py` or `src/toas/llm.py`.

## Acceptance Criteria

1. `src/toas/tasks.py` and any newly extracted module(s) under `src/toas/` are each `<= 500` lines and introduce zero new Pylint design-metric violations (`scripts/check_metrics.py`), eliminating or substantially burning down the `11.24` debt in `tasks.py`.
2. `scripts/metrics_baseline.json` is monotonically lowered via `uv run python scripts/check_metrics.py --update-ratchet`.
3. All existing task-capture behaviors (idempotency, missing-physical-file recovery, micro/macro/blocker/inbox routing, workboard sync, `MarkdownDocument` section editing, and `capture_task_thread` tool execution) remain intact and achieve `100.00%` coverage.
4. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely.
