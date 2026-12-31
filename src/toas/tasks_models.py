"""Data contracts, adapter interface, and shared item formatters for task capture."""

from __future__ import annotations

import abc
import re
from dataclasses import asdict, dataclass


@dataclass
class TaskCapturePayload:
    title: str
    kind: str
    evidence: str = ""
    blocks_progress: bool = False
    active_task_id: str | None = None
    scope_hint: str = ""

    def validate(self) -> None:
        if not isinstance(self.title, str):
            raise TypeError("title must be a string")
        if not isinstance(self.kind, str):
            raise TypeError("kind must be a string")
        if not isinstance(self.evidence, str):
            raise TypeError("evidence must be a string")
        if not isinstance(self.blocks_progress, bool):
            raise TypeError("blocks_progress must be a boolean")
        if self.active_task_id is not None and not isinstance(self.active_task_id, str):
            raise TypeError("active_task_id must be a string or None")
        if not isinstance(self.scope_hint, str):
            raise TypeError("scope_hint must be a string")


@dataclass
class TaskCaptureOutcome:
    target: str
    file_path: str
    directive: str
    summary: str
    active_message_id: str | None = None

    def validate(self) -> None:
        if not isinstance(self.target, str):
            raise TypeError("target must be a string")
        if not isinstance(self.file_path, str):
            raise TypeError("file_path must be a string")
        if not isinstance(self.directive, str):
            raise TypeError("directive must be a string")
        if not isinstance(self.summary, str):
            raise TypeError("summary must be a string")
        if self.active_message_id is not None and not isinstance(self.active_message_id, str):
            raise TypeError("active_message_id must be a string or None")


@dataclass
class TaskCaptureEvent:
    capture_id: str
    timestamp: str
    payload: TaskCapturePayload
    outcome: TaskCaptureOutcome
    version: str = "1"

    def validate(self) -> None:
        if not isinstance(self.capture_id, str):
            raise TypeError("capture_id must be a string")
        if not isinstance(self.timestamp, str):
            raise TypeError("timestamp must be a string")
        if not isinstance(self.version, str):
            raise TypeError("version must be a string")
        if not isinstance(self.payload, TaskCapturePayload):
            raise TypeError("payload must be a TaskCapturePayload")
        if not isinstance(self.outcome, TaskCaptureOutcome):
            raise TypeError("outcome must be a TaskCaptureOutcome")
        self.payload.validate()
        self.outcome.validate()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> TaskCaptureEvent:
        if not isinstance(data, dict):
            raise TypeError("event data must be a dictionary")
        version = data.get("version", "1")
        p_data = data.get("payload")
        if not isinstance(p_data, dict):
            raise TypeError("payload must be a dictionary")
        payload = TaskCapturePayload(
            title=p_data.get("title", ""),
            kind=p_data.get("kind", ""),
            evidence=p_data.get("evidence", ""),
            blocks_progress=p_data.get("blocks_progress", False),
            active_task_id=p_data.get("active_task_id"),
            scope_hint=p_data.get("scope_hint", ""),
        )
        o_data = data.get("outcome")
        if not isinstance(o_data, dict):
            raise TypeError("outcome must be a dictionary")
        outcome = TaskCaptureOutcome(
            target=o_data.get("target", ""),
            file_path=o_data.get("file_path", ""),
            directive=o_data.get("directive", ""),
            summary=o_data.get("summary", ""),
            active_message_id=o_data.get("active_message_id"),
        )

        event = cls(
            capture_id=data.get("capture_id", ""),
            timestamp=data.get("timestamp", ""),
            payload=payload,
            outcome=outcome,
            version=version,
        )
        event.validate()
        return event


@dataclass(frozen=True)
class TaskBlockRequest:
    """Parameters for marking a parent task file as blocked by another task."""

    parent_task_file: str
    blocker_task_file: str
    why_blocked: str
    capture_id: str
    active_message_id: str | None = None
    resume_condition: str | None = None
    suggested_resume_action: str | None = None


class TaskTrackerAdapter(abc.ABC):
    @abc.abstractmethod
    def log_event(self, event: TaskCaptureEvent) -> None:
        """Log the capture event to the ledger."""

    @abc.abstractmethod
    def find_existing_event(
        self,
        title: str,
        kind: str,
        active_task_id: str | None,
        capture_id: str | None = None,
    ) -> TaskCaptureEvent | None:
        """Find an existing capture event in the ledger matching the signature or capture_id."""

    @abc.abstractmethod
    def verify_physical_event(self, event: TaskCaptureEvent) -> bool:
        """Verify if the physical changes of the event exist on the filesystem."""

    @abc.abstractmethod
    def get_next_task_id(self) -> int:
        """Return the next unique task ID (1-based integer)."""

    @abc.abstractmethod
    def edit_task_section(self, task_file: str, section: str, item_text: str) -> bool:
        """Insert a checklist item into a target section of a task markdown file."""

    @abc.abstractmethod
    def create_standalone_task(
        self,
        task_id: int,
        title: str,
        kind: str,
        *,
        evidence: str = "",
        active_task_id: str | None = None,
        active_message_id: str | None = None,
    ) -> str:
        """Create a new standalone task file and return its relative path."""

    @abc.abstractmethod
    def mark_task_blocked(self, request: TaskBlockRequest) -> bool:
        """Mark parent task as blocked and inject blocker / resume metadata."""

    @abc.abstractmethod
    def route_to_inbox(
        self,
        title: str,
        kind: str,
        evidence: str = "",
        active_task_id: str | None = None,
    ) -> str:
        """Route to a review inbox task (e.g. tasks/open/inbox.md) and return path."""


def slugify(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text or "task"


def first_evidence_line(evidence: str) -> str:
    """Return the first non-empty stripped line from evidence, or empty string."""
    stripped = evidence.strip()
    return stripped.splitlines()[0] if stripped else ""


def format_micro_item(title: str, evidence: str = "") -> str:
    """Format a micro checklist item shared by capture writes and physical verification."""
    ev_line = first_evidence_line(evidence)
    return f"{title} ({ev_line})" if ev_line else title


def format_why_blocked(title: str, evidence: str = "") -> str:
    """Format the Why Blocked summary line from a task title and optional evidence."""
    ev_line = first_evidence_line(evidence)
    return f"{title} - {ev_line}" if ev_line else title


def format_inbox_item(
    title: str,
    kind: str,
    evidence: str = "",
    active_task_id: str | None = None,
) -> str:
    """Format an inbox review checklist item shared by inbox writes and verification."""
    parent_suffix = f", active_task_id: {active_task_id}" if active_task_id else ""
    item_text = f"Review captured item: {title} (kind: {kind}{parent_suffix})"
    if evidence:
        ev_summary = evidence.strip().replace("\n", " ")
        if len(ev_summary) > 80:
            ev_summary = ev_summary[:77] + "..."
        item_text += f" - Evidence: {ev_summary}"
    return item_text
