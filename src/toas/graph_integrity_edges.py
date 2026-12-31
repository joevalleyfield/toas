from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from gzip import open as gzip_open
from pathlib import Path

from .graph_message_edges import (
    _VIRTUAL_ROOT_SENTINEL_ID as _VIRTUAL_ROOT_SENTINEL_ID,
)
from .graph_message_edges import (
    message_channel as _message_channel,
)

_REPAIR_ROTATE_HINT = (
    "rotate to a fresh journal or repair with 'toas stitch --in-place' before continuing"
)


class JournalIntegrityError(ValueError):
    """Durable journal failed structural message-graph integrity checks."""


@dataclass(frozen=True)
class HistoryIntegrityIssue:
    code: str
    severity: str
    message: str
    path: str | None = None
    line: int | None = None
    event_id: str | None = None


@dataclass(frozen=True)
class HistoryIntegrityReport:
    issues: list[HistoryIntegrityIssue]

    @property
    def ok(self) -> bool:
        return not any(issue.severity == "fatal" for issue in self.issues)

    @property
    def fatal_issues(self) -> list[HistoryIntegrityIssue]:
        return [issue for issue in self.issues if issue.severity == "fatal"]

    @property
    def warning_issues(self) -> list[HistoryIntegrityIssue]:
        return [issue for issue in self.issues if issue.severity == "warn"]


@dataclass(frozen=True)
class _ValidMessageRecord:
    event_id: str
    parent_id: str | None
    channel: str | None
    role: str
    content: str
    line_number: int | None


def _is_message_event(event: dict) -> bool:
    # Durable history mixes message events with non-message operator/state records.
    # Integrity checks validate only message-event lineage here; records like
    # head/bind/anchor/tool_result live in the same journal without participating.
    return "role" in event or "content" in event


def _message_shape_issue(
    event: dict,
    *,
    source_path: str | None,
    line_number: int | None,
) -> HistoryIntegrityIssue | None:
    if not _is_message_event(event):
        return None
    event_id = event.get("id")
    if not isinstance(event_id, str) or not event_id:
        return HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message="message event is missing a non-empty string id",
            path=source_path,
            line=line_number,
        )
    role, content, parent, metadata = (
        event.get("role"),
        event.get("content"),
        event.get("parent"),
        event.get("metadata"),
    )
    checks = (
        (
            not isinstance(role, str) or not role,
            f"message id {event_id!r} is missing a non-empty string role",
        ),
        (not isinstance(content, str), f"message id {event_id!r} is missing string content"),
        (
            parent is not None and not isinstance(parent, str),
            f"message id {event_id!r} has non-string parent",
        ),
        (
            metadata is not None and not isinstance(metadata, dict),
            f"message id {event_id!r} has non-mapping metadata",
        ),
    )
    failure = next((message for failed, message in checks if failed), None)
    if failure is None:
        return None
    return HistoryIntegrityIssue(
        code="malformed_message_shape",
        severity="fatal",
        message=failure,
        path=source_path,
        line=line_number,
        event_id=event_id,
    )


def _scan_message_records(
    records: Iterable[tuple[dict, int | None]],
    *,
    source_path: str | None,
    source_label: str,
    check_shape: bool,
) -> tuple[
    list[HistoryIntegrityIssue],
    set[str],
    list[_ValidMessageRecord],
    list[tuple[str | None, int | None, str]],
]:
    issues: list[HistoryIntegrityIssue] = []
    seen_ids: dict[str, int | None] = {}
    valid_messages: list[_ValidMessageRecord] = []
    parent_refs: list[tuple[str | None, int | None, str]] = []

    for event, line_number in records:
        if (
            check_shape
            and (
                shape_issue := _message_shape_issue(
                    event, source_path=source_path, line_number=line_number
                )
            )
            is not None
        ):
            issues.append(shape_issue)
            continue
        if not _is_message_event(event):
            continue

        event_id = event.get("id")
        parent_id = event.get("parent")
        if isinstance(event_id, str) and event_id:
            if event_id in seen_ids:
                detail = (
                    f": first seen at line {seen_ids[event_id]}, repeated at line {line_number}"
                    if seen_ids[event_id] is not None and line_number is not None
                    else ""
                )
                issues.append(
                    HistoryIntegrityIssue(
                        code="duplicate_message_id",
                        severity="fatal",
                        message=f"duplicate message id {event_id!r} within {source_label}{detail}",
                        path=source_path,
                        line=line_number,
                        event_id=event_id,
                    )
                )
                continue
            seen_ids[event_id] = line_number
            if isinstance(event.get("role"), str) and isinstance(event.get("content"), str):
                valid_messages.append(
                    _ValidMessageRecord(
                        event_id=event_id,
                        parent_id=parent_id if isinstance(parent_id, str) and parent_id else None,
                        channel=_message_channel(event),
                        role=event["role"],
                        content=event["content"],
                        line_number=line_number,
                    )
                )

        if isinstance(parent_id, str) and parent_id:
            parent_refs.append(
                (event_id if isinstance(event_id, str) else None, line_number, parent_id)
            )

    return issues, set(seen_ids), valid_messages, parent_refs


def _duplicate_sibling_issues(
    valid_messages: list[_ValidMessageRecord],
    *,
    seen_ids: set[str],
    source_path: str | None,
    source_label: str,
) -> list[HistoryIntegrityIssue]:
    has_real_virtual_root = _VIRTUAL_ROOT_SENTINEL_ID in seen_ids
    seen_siblings: dict[tuple[str | None, str | None, str, str], tuple[str, int | None]] = {}
    issues: list[HistoryIntegrityIssue] = []
    for msg in valid_messages:
        normalized_parent = (
            msg.parent_id
            if msg.parent_id is not None
            and (msg.parent_id != _VIRTUAL_ROOT_SENTINEL_ID or has_real_virtual_root)
            else None
        )
        sibling_key = (normalized_parent, msg.channel, msg.role, msg.content)
        if sibling_key not in seen_siblings:
            seen_siblings[sibling_key] = (msg.event_id, msg.line_number)
            continue
        prior_id, prior_line = seen_siblings[sibling_key]
        pair = (
            f"{prior_id!r} (line {prior_line}) and {msg.event_id!r} (line {msg.line_number})"
            if prior_line is not None and msg.line_number is not None
            else f"{prior_id!r} and {msg.event_id!r}"
        )
        issues.append(
            HistoryIntegrityIssue(
                code="duplicate_sibling",
                severity="fatal",
                message=(
                    f"duplicate sibling message under parent {(normalized_parent or _VIRTUAL_ROOT_SENTINEL_ID)!r} "
                    f"(role={msg.role!r}) within {source_label}: {pair} have identical content; "
                    f"{_REPAIR_ROTATE_HINT}"
                ),
                path=source_path,
                line=msg.line_number,
                event_id=msg.event_id,
            )
        )
    return issues


def _missing_parent_issues(
    parent_refs: list[tuple[str | None, int | None, str]],
    *,
    seen_ids: set[str],
    source_path: str | None,
) -> list[HistoryIntegrityIssue]:
    return [
        HistoryIntegrityIssue(
            code="missing_parent",
            severity="fatal",
            message=f"message id {event_id!r} references missing parent {parent_id!r}",
            path=source_path,
            line=line_number,
            event_id=event_id,
        )
        for event_id, line_number, parent_id in parent_refs
        if parent_id != _VIRTUAL_ROOT_SENTINEL_ID and parent_id not in seen_ids
    ]


def _check_source_message_records(
    records: Iterable[tuple[dict, int | None]],
    *,
    source_path: str | None,
    check_shape: bool,
) -> list[HistoryIntegrityIssue]:
    source_label = source_path or "selected graph source"
    issues, seen_ids, valid_messages, parent_refs = _scan_message_records(
        records,
        source_path=source_path,
        source_label=source_label,
        check_shape=check_shape,
    )
    issues.extend(
        _duplicate_sibling_issues(
            valid_messages, seen_ids=seen_ids, source_path=source_path, source_label=source_label
        )
    )
    issues.extend(_missing_parent_issues(parent_refs, seen_ids=seen_ids, source_path=source_path))
    return issues


def ensure_message_graph_integrity(events: list[dict], *, source: str | None = None) -> list[dict]:
    issues = _check_source_message_records(
        ((event, None) for event in events),
        source_path=source,
        check_shape=False,
    )
    if issues:
        first = issues[0]
        raise JournalIntegrityError(
            f"fatal durable-history corruption: {first.code}: {first.message}"
        )
    return events


def _read_jsonl_records_with_lines(path: Path) -> list[tuple[dict, int | None]]:
    open_fn = gzip_open if path.suffix == ".gz" else open
    with open_fn(str(path), "rt", encoding="utf-8") as f:
        return [
            (json.loads(line), line_number)
            for line_number, line in enumerate(f, start=1)
            if line.strip()
        ]


def _logical_history_segment_paths(hot_path: Path) -> list[Path]:
    segments_dir = hot_path.parent / "segments"
    if not segments_dir.exists():
        return []

    ordinals: dict[int, Path] = {}
    for entry in segments_dir.iterdir():
        match = re.fullmatch(r"(\d+)-events\.jsonl(\.gz)?", entry.name)
        if match is None:
            continue
        ordinal = int(match.group(1))
        if ordinal in ordinals:
            raise ValueError(
                f"invalid segment layout for {hot_path}: duplicate sealed segment ordinal {ordinal:06d}"
            )
        ordinals[ordinal] = entry

    if not ordinals:
        return []

    ordered = sorted(ordinals.items())
    expected = 1
    paths: list[Path] = []
    for ordinal, entry in ordered:
        if ordinal != expected:
            raise ValueError(
                f"invalid segment layout for {hot_path}: missing sealed segment ordinal {expected:06d}"
            )
        paths.append(entry)
        expected += 1
    return paths


def fsck_logical_history(path: str) -> HistoryIntegrityReport:
    hot_path = Path(path)
    issues: list[HistoryIntegrityIssue] = []
    try:
        segment_paths = _logical_history_segment_paths(hot_path)
    except ValueError as exc:
        issues.append(
            HistoryIntegrityIssue(
                code="invalid_segment_layout",
                severity="fatal",
                message=str(exc),
                path=str(hot_path.parent / "segments"),
            )
        )
        return HistoryIntegrityReport(issues)

    for source_path in [*segment_paths, hot_path]:
        if not source_path.exists():
            continue
        issues.extend(
            _check_source_message_records(
                _read_jsonl_records_with_lines(source_path),
                source_path=str(source_path),
                check_shape=True,
            )
        )
    return HistoryIntegrityReport(issues)
