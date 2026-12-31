"""Task-thread capture routing, orchestration, and public tasks facade."""

from __future__ import annotations

import datetime
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from .graph import bind_parent_id, read_log
from .tasks_markdown import LocalMarkdownAdapter, MarkdownDocument
from .tasks_models import (
    TaskBlockRequest,
    TaskCaptureEvent,
    TaskCaptureOutcome,
    TaskCapturePayload,
    TaskTrackerAdapter,
    format_micro_item,
    format_why_blocked,
    slugify,
)

__all__ = [
    "LocalMarkdownAdapter",
    "MarkdownDocument",
    "TaskBlockRequest",
    "TaskCaptureEvent",
    "TaskCaptureOutcome",
    "TaskCapturePayload",
    "TaskTrackerAdapter",
    "resolve_active_message_id",
    "route_and_capture",
    "slugify",
]

_MICRO_KINDS = frozenset(
    {
        "risk",
        "risks",
        "unknown",
        "unknowns",
        "todo",
        "next_actions",
        "next_action",
        "cleanup",
    }
)

_MICRO_SECTION_BY_KIND = {
    "risk": "Risks",
    "risks": "Risks",
    "unknown": "Unknowns",
    "unknowns": "Unknowns",
}


@dataclass(frozen=True)
class _CaptureExecutionPlan:
    capture_id: str
    target: str
    task_id: int | None
    is_recovery: bool
    parent_path: str | None
    active_message_id: str | None


@dataclass(frozen=True)
class _CaptureResult:
    target: str
    file_path: str
    directive: str
    summary: str


def resolve_active_message_id(workspace_root: Path) -> str | None:
    preferred = workspace_root / ".toas" / "events.jsonl"
    legacy = workspace_root / "events.jsonl"
    events_path = preferred if preferred.exists() else (legacy if legacy.exists() else preferred)

    if not events_path.exists():
        return None

    try:
        events = read_log(str(events_path))
        return bind_parent_id(events, None)
    except Exception:
        return None


def _build_capture_response(
    *,
    capture_id: str,
    target: str,
    file_path: str,
    directive: str,
    summary: str,
) -> dict:
    return {
        "tool_name": "capture_task_thread",
        "ok": True,
        "summary": summary,
        "directive": directive,
        "capture_id": capture_id,
        "target": target,
        "path": file_path,
    }


def _extract_task_id(file_path: str) -> int | None:
    match = re.match(r"^tasks/open/(\d+)-", file_path)
    return int(match.group(1)) if match else None


def _classify_target(payload: TaskCapturePayload) -> str:
    if not payload.title.strip():
        return "inbox"
    if payload.blocks_progress:
        return "blocker" if payload.active_task_id else "inbox"
    scope = payload.scope_hint.lower()
    if scope in ("micro", "node") or (
        payload.kind.lower() in _MICRO_KINDS
        and payload.active_task_id
        and scope not in ("macro", "standalone")
    ):
        return "micro"
    return "macro"


def _resolve_target_and_parent(
    adapter: LocalMarkdownAdapter,
    target: str,
    payload: TaskCapturePayload,
) -> tuple[str, str | None]:
    if target not in ("micro", "blocker") or not payload.active_task_id:
        return target, None
    parent_file = adapter._resolve_task_file(payload.active_task_id)
    if parent_file is None:
        return "inbox", None
    return target, parent_file.relative_to(adapter.workspace_root).as_posix()


def _create_task_for_payload(
    adapter: LocalMarkdownAdapter,
    payload: TaskCapturePayload,
    plan: _CaptureExecutionPlan,
) -> tuple[int, str]:
    resolved_id = plan.task_id if plan.task_id is not None else adapter.get_next_task_id()
    file_path = adapter.create_standalone_task(
        resolved_id,
        payload.title,
        payload.kind,
        evidence=payload.evidence,
        active_task_id=payload.active_task_id,
        active_message_id=plan.active_message_id,
    )
    return resolved_id, file_path


def _execute_inbox(adapter: LocalMarkdownAdapter, payload: TaskCapturePayload) -> _CaptureResult:
    file_path = adapter.route_to_inbox(
        payload.title, payload.kind, payload.evidence, payload.active_task_id
    )
    return _CaptureResult(
        target="inbox",
        file_path=file_path,
        directive="continue",
        summary=f"Routed low-confidence task to review inbox: {file_path}",
    )


def _execute_micro(
    adapter: LocalMarkdownAdapter,
    payload: TaskCapturePayload,
    plan: _CaptureExecutionPlan,
) -> _CaptureResult:
    section = _MICRO_SECTION_BY_KIND.get(payload.kind.lower(), "Next Actions")
    item_text = format_micro_item(payload.title, payload.evidence)
    assert payload.active_task_id is not None
    if adapter.edit_task_section(payload.active_task_id, section, item_text):
        return _CaptureResult(
            target="micro",
            file_path=plan.parent_path or "",
            directive="continue",
            summary=(
                f"Appended checklist item under section {section} "
                f"in active task {payload.active_task_id}"
            ),
        )
    file_path = adapter.route_to_inbox(
        payload.title, payload.kind, payload.evidence, payload.active_task_id
    )
    return _CaptureResult(
        target="inbox",
        file_path=file_path,
        directive="continue",
        summary=f"Editing active task failed, routed task to review inbox: {file_path}",
    )


def _execute_macro(
    adapter: LocalMarkdownAdapter,
    payload: TaskCapturePayload,
    plan: _CaptureExecutionPlan,
) -> _CaptureResult:
    resolved_id, file_path = _create_task_for_payload(adapter, payload, plan)
    return _CaptureResult(
        target="macro",
        file_path=file_path,
        directive="continue",
        summary=f"Created standalone task {resolved_id}: {file_path}",
    )


def _execute_blocker(
    adapter: LocalMarkdownAdapter,
    payload: TaskCapturePayload,
    plan: _CaptureExecutionPlan,
) -> _CaptureResult:
    resolved_id, blocker_path = _create_task_for_payload(adapter, payload, plan)
    assert payload.active_task_id is not None
    success = adapter.mark_task_blocked(
        TaskBlockRequest(
            parent_task_file=payload.active_task_id,
            blocker_task_file=blocker_path,
            why_blocked=format_why_blocked(payload.title, payload.evidence),
            capture_id=plan.capture_id,
            active_message_id=plan.active_message_id,
        )
    )
    if success:
        return _CaptureResult(
            target="blocker",
            file_path=blocker_path,
            directive="pause",
            summary=(
                f"Created blocker task {resolved_id} and marked parent task "
                f"{payload.active_task_id} blocked"
            ),
        )
    file_path = adapter.route_to_inbox(
        payload.title, payload.kind, payload.evidence, payload.active_task_id
    )
    return _CaptureResult(
        target="inbox",
        file_path=file_path,
        directive="continue",
        summary=f"Failed to mark parent task blocked, routed task to review inbox: {file_path}",
    )


def _execute_target(
    adapter: LocalMarkdownAdapter,
    payload: TaskCapturePayload,
    plan: _CaptureExecutionPlan,
) -> _CaptureResult:
    handlers = {
        "inbox": lambda: _execute_inbox(adapter, payload),
        "micro": lambda: _execute_micro(adapter, payload, plan),
        "macro": lambda: _execute_macro(adapter, payload, plan),
        "blocker": lambda: _execute_blocker(adapter, payload, plan),
    }
    return handlers[plan.target]()


def route_and_capture(
    workspace_root: Path,
    payload: TaskCapturePayload,
    *,
    capture_id: str | None = None,
) -> dict:
    payload.validate()
    adapter = LocalMarkdownAdapter(workspace_root)

    existing = adapter.find_existing_event(
        title=payload.title,
        kind=payload.kind,
        active_task_id=payload.active_task_id,
        capture_id=capture_id,
    )
    if existing and adapter.verify_physical_event(existing):
        return _build_capture_response(
            capture_id=existing.capture_id,
            target=existing.outcome.target,
            file_path=existing.outcome.file_path,
            directive=existing.outcome.directive,
            summary=existing.outcome.summary,
        )

    actual_capture_id = (
        existing.capture_id if existing else (capture_id or f"cap_{uuid.uuid4().hex[:12]}")
    )
    raw_target = existing.outcome.target if existing else _classify_target(payload)
    task_id = _extract_task_id(existing.outcome.file_path) if existing else None
    target, parent_path = _resolve_target_and_parent(adapter, raw_target, payload)
    active_message_id = resolve_active_message_id(workspace_root)

    plan = _CaptureExecutionPlan(
        capture_id=actual_capture_id,
        target=target,
        task_id=task_id,
        is_recovery=existing is not None,
        parent_path=parent_path,
        active_message_id=active_message_id,
    )
    result = _execute_target(adapter, payload, plan)

    outcome = TaskCaptureOutcome(
        target=result.target,
        file_path=result.file_path,
        directive=result.directive,
        summary=result.summary,
        active_message_id=active_message_id,
    )
    outcome.validate()

    if not plan.is_recovery:
        event = TaskCaptureEvent(
            capture_id=actual_capture_id,
            timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            payload=payload,
            outcome=outcome,
        )
        event.validate()
        adapter.log_event(event)

    adapter._sync_workboard()
    return _build_capture_response(
        capture_id=actual_capture_id,
        target=result.target,
        file_path=result.file_path,
        directive=result.directive,
        summary=result.summary,
    )
