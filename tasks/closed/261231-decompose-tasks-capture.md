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

- [x] Split `src/toas/tasks.py` into cohesive `<= 500`-line module(s) (e.g., separating Markdown document/adapter persistence and models/routing while keeping `toas.tasks` as the public import facade so `src/toas/tools.py` and existing callers continue to work without breakage).
- [x] Unify micro checklist item formatting and inbox review item formatting into single shared helpers used by both capture/write and `verify_physical_event`.
- [x] Decompose `route_and_capture` into clear, small single-responsibility helpers (target classification, parent resolution, target execution, response building) and reduce `route_and_capture`, `TaskTrackerAdapter`, and `LocalMarkdownAdapter` parameter/branch/return/complexity metrics using typed parameter objects or keyword-only arguments where appropriate, keeping `src/toas/tools.py` (`_run_capture_task_thread`) working cleanly.
- [x] Update `tests/test_tasks_capture.py` cleanly if adapter method signatures are tightened (keeping all behavioral assertions intact) and ensure `100.00%` statement coverage on `tasks.py` and any extracted modules.
- [x] Run `uv run python scripts/check_metrics.py --update-ratchet` and verify `scripts/check_metrics.py` and the full `./scripts/check.sh` suite pass.

## Out of Scope

- Changing the `capture_task_thread` tool schema, event JSONL format (`tasks/events.jsonl`), or `tasks/open/` / `tasks/open/inbox.md` Markdown output format.
- Refactoring `src/toas/runtime/operator_command_config_help.py` or `src/toas/llm.py`.

## Acceptance Criteria

1. `src/toas/tasks.py` and any newly extracted module(s) under `src/toas/` are each `<= 500` lines and introduce zero new Pylint design-metric violations (`scripts/check_metrics.py`), eliminating or substantially burning down the `11.24` debt in `tasks.py`.
2. `scripts/metrics_baseline.json` is monotonically lowered via `uv run python scripts/check_metrics.py --update-ratchet`.
3. All existing task-capture behaviors (idempotency, missing-physical-file recovery, micro/macro/blocker/inbox routing, workboard sync, `MarkdownDocument` section editing, and `capture_task_thread` tool execution) remain intact and achieve `100.00%` coverage.
4. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely.

## Closure Evidence

- Decomposed `src/toas/tasks.py` (844 lines) into three cohesive `<= 500`-line modules:
  - `src/toas/tasks_models.py` (225 lines): `TaskCapturePayload`, `TaskCaptureOutcome`, `TaskCaptureEvent`, `TaskBlockRequest`, `TaskTrackerAdapter`, `slugify`, and shared formatting helpers (`first_evidence_line`, `format_micro_item`, `format_why_blocked`, `format_inbox_item`).
  - `src/toas/tasks_markdown.py` (354 lines): `MarkdownDocument` (with `_insert_into_section`) and `LocalMarkdownAdapter` (with unified checklist verification via `_expected_checklist_item` / `_file_contains_checklist_item`, tightened `_resolve_task_file`, keyword-only optional args on `create_standalone_task`, and `TaskBlockRequest` on `mark_task_blocked`).
  - `src/toas/tasks.py` (334 lines): public facade re-exports (`__all__`), `resolve_active_message_id`, and decomposed `route_and_capture` (`_resolve_target_and_parent`, `_classify_target`, `_execute_inbox`, `_execute_micro`, `_execute_macro`, `_execute_blocker`, `_execute_target`, `_build_capture_response`).
- Updated `src/toas/tools.py` (`_run_capture_task_thread`), `tests/test_tools.py`, and `tests/test_tasks_capture.py` for the tightened `TaskCapturePayload` / `TaskBlockRequest` / keyword-only signatures while preserving all behavioral assertions.
- Targeted coverage (`scripts/targeted_coverage.py`) on `toas.tasks`, `toas.tasks_models`, and `toas.tasks_markdown`: 185 passed, 448 statements, 0 missed (100.00% coverage).
- Metrics ratchet (`scripts/check_metrics.py --update-ratchet`): eliminated all 18 entries for `src/toas/tasks.py` (and lowered `src/toas/tools.py:<module>:C0302` from 1160 to 1158); total debt dropped from 206.16 to 194.92 (390 remaining entries).
- Live E2E verification via `toas step --offline --session session.md` in a disposable workspace confirmed `capture_task_thread` execution, `.toas/events.jsonl` `tool_request`/`tool_result` logging, `tasks/events.jsonl` logging, and `tasks/open/1-audit-helper-signatures.md` creation.
- Full repository gate (`./scripts/check.sh`) passed after all edits.

## Release Note

none
