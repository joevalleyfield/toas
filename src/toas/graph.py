import base64
import hashlib
import json
import re
import subprocess
import time
from collections.abc import Iterable
from dataclasses import dataclass
from gzip import open as gzip_open
from pathlib import Path
from typing import Any

import yaml

from .graph_control_state_edges import (
    POLICY_SCOPES,  # noqa: F401 - compatibility export from the graph facade
)
from .graph_control_state_edges import (
    active_command_context as _active_command_context_core,
)
from .graph_control_state_edges import (
    active_config_overrides as _active_config_overrides_core,
)
from .graph_control_state_edges import (
    active_policy_state as _active_policy_state_core,
)
from .graph_control_state_edges import (
    active_shell_scope_grants as _active_shell_scope_grants_core,
)
from .graph_control_state_edges import (
    active_surface_id as _active_surface_id_core,
)
from .graph_control_state_edges import (
    active_target_selection as _active_target_selection_core,
)
from .graph_control_state_edges import (
    active_workspace_scope as _active_workspace_scope_core,
)
from .graph_control_state_edges import (
    surface_bindings as _surface_bindings_core,
)
from .graph_index_edges import (
    INDEX_RECORD_SIZE,  # noqa: F401 - compatibility export from the graph facade
    LogicalIndexRecord,
)
from .graph_index_edges import (
    append_index_records as _append_index_records,
)
from .graph_index_edges import (
    find_index_by_id as _find_index_by_id,
)
from .graph_index_edges import (
    find_logical_index_by_id as _find_logical_index_by_id,
)
from .graph_index_edges import (
    find_logical_indexes_by_id as _find_logical_indexes_by_id,
)
from .graph_index_edges import (
    index_path_for as _index_path_for,
)
from .graph_index_edges import (
    read_index as _read_index,
)
from .graph_index_edges import (
    read_logical_index as _read_logical_index,
)
from .graph_index_edges import (
    rebuild_index as _rebuild_index,
)
from .graph_index_edges import (
    rebuild_logical_index as _rebuild_logical_index,
)
from .graph_index_edges import (
    refresh_index_meta as _refresh_index_meta,
)
from .graph_index_edges import (
    seek_index_by_position as _seek_index_by_position,
)
from .graph_index_edges import (
    seek_logical_index_by_position as _seek_logical_index_by_position,
)
from .graph_journal_lock_edges import journal_write_lock
from .graph_message_edges import (
    has_reasoning_blocks as _has_reasoning_blocks,
)
from .graph_message_edges import (
    lineage_or_message_events as _lineage_or_message_events_core,
)
from .graph_message_edges import (
    message_channel as _message_channel,
)
from .graph_message_edges import (
    message_event_map as _message_event_map_core,
)
from .graph_message_edges import (
    message_events as _message_events_core,
)
from .graph_message_edges import (
    message_lineage as _message_lineage_core,
)
from .graph_message_edges import (
    message_view as _message_view_core,
)
from .graph_message_edges import (
    project_llm_input_from_messages as _project_llm_input_from_messages_core,
)
from .graph_message_edges import (
    strip_reasoning_blocks as _strip_reasoning_blocks,
)
from .graph_record_writers import (
    write_anchor_record as _write_anchor_record_core,
)
from .graph_record_writers import (
    write_command_context_record as _write_command_context_record_core,
)
from .graph_record_writers import (
    write_config_load_resolution_record as _write_config_load_resolution_record_core,
)
from .graph_record_writers import (
    write_config_override_record as _write_config_override_record_core,
)
from .graph_record_writers import (
    write_policy_override_record as _write_policy_override_record_core,
)
from .graph_record_writers import (
    write_surface_bind_record as _write_surface_bind_record_core,
)
from .graph_record_writers import (
    write_surface_guardrail_record as _write_surface_guardrail_record_core,
)
from .graph_record_writers import (
    write_surface_rebind_record as _write_surface_rebind_record_core,
)
from .graph_record_writers import (
    write_surface_select_record as _write_surface_select_record_core,
)
from .graph_record_writers import (
    write_workspace_scope_record as _write_workspace_scope_record_core,
)
from .graph_rotation_edges import (
    HotLogRotationPressure,
)
from .graph_rotation_edges import (
    evaluate_hot_log_rotation_pressure as _evaluate_hot_log_rotation_pressure,
)
from .graph_rotation_edges import (
    maybe_seal_hot_journal as _maybe_seal_hot_journal,
)
from .graph_stitch_edges import (
    RootPrefixStitchProof,
    SelectedScopeLcpStitch,
)
from .graph_stitch_edges import (
    cold_enrichment_records_for_hot_message as _cold_enrichment_records_for_hot_message,
)
from .graph_stitch_edges import (
    prove_root_prefix_stitch as _prove_root_prefix_stitch,
)
from .graph_stitch_edges import (
    selected_scope_lcp_stitch as _selected_scope_lcp_stitch,
)
from .shell_intent import (
    extract_user_structured_shell_command,
    extract_user_tail_shell_command_with_status,
    shell_argv_from_command,
    strip_inert_regions,
)
from .tools_cluster.registry import SPILL_CONTROLS
from .transcript import _lcp, render_transcript

_AUTO_GIT_SHA = object()
_VIRTUAL_ROOT_SENTINEL_ID = "n0"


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


def strip_reasoning_blocks(content: str) -> str:
    return _strip_reasoning_blocks(content)


def has_reasoning_blocks(content: str) -> bool:
    return _has_reasoning_blocks(content)


def read_log(path: str) -> list[dict]:
    from .graph_rotation_edges import recover_staged_rollover_carryover

    recover_staged_rollover_carryover(path)
    p = Path(path)
    if not p.exists():
        return []
    return _read_jsonl_records(p)


def evaluate_hot_log_rotation_pressure(
    path: str,
    *,
    soft_limit_bytes: int | None = None,
    previous_size_bytes: int | None = None,
    explicit_request: bool = False,
) -> HotLogRotationPressure:
    return _evaluate_hot_log_rotation_pressure(
        path,
        soft_limit_bytes=soft_limit_bytes,
        previous_size_bytes=previous_size_bytes,
        explicit_request=explicit_request,
    )


def maybe_seal_hot_journal(
    path: str,
    *,
    configured_limit_mb: int,
    events: list[dict],
    head_id: str | None = None,
    carryover_records: list[dict] | None = None,
):
    return _maybe_seal_hot_journal(
        path,
        configured_limit_mb=configured_limit_mb,
        events=events,
        head_id=head_id,
        carryover_records=carryover_records,
    )


def prove_root_prefix_stitch(cold_lineage: list[dict], hot_lineage: list[dict]) -> RootPrefixStitchProof:
    return _prove_root_prefix_stitch(cold_lineage, hot_lineage)


def cold_enrichment_records_for_hot_message(
    cold_events: list[dict],
    proof: RootPrefixStitchProof,
    hot_message_id: str,
) -> list[dict]:
    return _cold_enrichment_records_for_hot_message(cold_events, proof, hot_message_id)


def selected_scope_lcp_stitch(selected_histories: list[tuple[str, list[dict]]]) -> SelectedScopeLcpStitch:
    return _selected_scope_lcp_stitch(selected_histories)


def selected_history_sources(
    path: str,
    source_tokens: list[str] | None,
) -> list[tuple[str, list[dict]]]:
    hot_path = Path(path)
    tokens = source_tokens or ["hot"]
    selected_paths: list[tuple[str, Path]] = []
    for token in tokens:
        if token == "hot":
            selected_paths.append(("hot", hot_path))
        elif token == "segments":
            selected_paths.extend(
                (_segment_source_id(segment_path), segment_path)
                for segment_path in _logical_history_segment_paths(hot_path)
            )
        elif token in {"all", "cold", "local", "workspace"}:
            raise ValueError(f"reserved source selector {token!r}")
        else:
            source_path = Path(token)
            if not source_path.exists():
                raise ValueError(f"source path does not exist: {token}")
            selected_paths.append((str(source_path.resolve()), source_path))

    seen_paths: set[Path] = set()
    selected_histories: list[tuple[str, list[dict]]] = []
    for source_id, source_path in selected_paths:
        resolved = source_path.resolve()
        if resolved in seen_paths:
            raise ValueError(f"duplicate source path: {source_path}")
        seen_paths.add(resolved)
        selected_histories.append((source_id, _read_jsonl_records(source_path)))
    return selected_histories


def read_logical_history(path: str) -> list[dict]:
    hot_path = Path(path)
    sources = _logical_history_segment_paths(hot_path)
    if hot_path.exists():
        sources.append(hot_path)

    events: list[dict] = []
    for ordinal, source_path in enumerate(sources):
        source_events: list[dict] = []
        for record in _read_jsonl_records(source_path):
            if record.get("kind") == "rollover_carryover":
                # The writer places this boundary after a copy of records from
                # the preceding source. Retain that prefix if this is the only
                # surviving start of history.
                if ordinal > 0:
                    source_events.clear()
            else:
                source_events.append(record)
        events.extend(source_events)
    return events


def fsck_logical_history(path: str) -> HistoryIntegrityReport:
    hot_path = Path(path)
    issues: list[HistoryIntegrityIssue] = []
    segment_paths: list[Path] = []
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

    records: list[tuple[dict, Path, int]] = []
    for source_path in [*segment_paths, hot_path]:
        if not source_path.exists():
            continue
        records.extend(_read_jsonl_records_with_source(source_path))

    seen_message_ids_by_source: dict[Path, dict[str, int]] = {}
    message_ids_by_source: dict[Path, set[str]] = {}
    parent_refs: list[tuple[str, Path, int, str]] = []
    for event, source_path, line_number in records:
        issue = _message_shape_issue(event, source_path=source_path, line_number=line_number)
        if issue is not None:
            issues.append(issue)
            continue
        if not _is_message_event(event):
            continue
        event_id = event["id"]
        source_seen = seen_message_ids_by_source.setdefault(source_path, {})
        prior_line = source_seen.get(event_id)
        if prior_line is not None:
            issues.append(
                HistoryIntegrityIssue(
                    code="duplicate_message_id",
                    severity="fatal",
                    message=(
                        f"duplicate message id {event_id!r} within {source_path}: "
                        f"first seen at line {prior_line}, repeated at line {line_number}"
                    ),
                    path=str(source_path),
                    line=line_number,
                    event_id=event_id,
                )
            )
            continue
        source_seen[event_id] = line_number
        message_ids_by_source.setdefault(source_path, set()).add(event_id)
        parent_id = event.get("parent")
        if isinstance(parent_id, str) and parent_id:
            parent_refs.append((event_id, source_path, line_number, parent_id))

    for event_id, source_path, line_number, parent_id in parent_refs:
        if parent_id == _VIRTUAL_ROOT_SENTINEL_ID:
            continue
        if parent_id not in message_ids_by_source.get(source_path, set()):
            issues.append(
                HistoryIntegrityIssue(
                    code="missing_parent",
                    severity="fatal",
                    message=f"message id {event_id!r} references missing parent {parent_id!r}",
                    path=str(source_path),
                    line=line_number,
                    event_id=event_id,
                )
            )

    return HistoryIntegrityReport(issues)


def _read_jsonl_records(path: Path) -> list[dict]:
    open_fn = gzip_open if path.suffix == ".gz" else open
    with open_fn(str(path), "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _read_jsonl_records_with_source(path: Path) -> list[tuple[dict, Path, int]]:
    open_fn = gzip_open if path.suffix == ".gz" else open
    with open_fn(str(path), "rt", encoding="utf-8") as f:
        return [
            (json.loads(line), path, line_number)
            for line_number, line in enumerate(f, start=1)
            if line.strip()
        ]


def _is_message_event(event: dict) -> bool:
    # Durable history mixes message events with non-message operator/state records.
    # Fsck should validate only message-event shape here; records like head/bind/
    # anchor/tool_result live in the same journal but are not message lineage.
    return "role" in event or "content" in event


def _message_shape_issue(
    event: dict,
    *,
    source_path: Path,
    line_number: int,
) -> HistoryIntegrityIssue | None:
    if not _is_message_event(event):
        return None
    event_id = event.get("id")
    if not isinstance(event_id, str) or not event_id:
        return HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message="message event is missing a non-empty string id",
            path=str(source_path),
            line=line_number,
        )
    role = event.get("role")
    if not isinstance(role, str) or not role:
        return HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message=f"message id {event_id!r} is missing a non-empty string role",
            path=str(source_path),
            line=line_number,
            event_id=event_id,
        )
    content = event.get("content")
    if not isinstance(content, str):
        return HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message=f"message id {event_id!r} is missing string content",
            path=str(source_path),
            line=line_number,
            event_id=event_id,
        )
    parent = event.get("parent")
    if parent is not None and not isinstance(parent, str):
        return HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message=f"message id {event_id!r} has non-string parent",
            path=str(source_path),
            line=line_number,
            event_id=event_id,
        )
    metadata = event.get("metadata")
    if metadata is not None and not isinstance(metadata, dict):
        return HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message=f"message id {event_id!r} has non-mapping metadata",
            path=str(source_path),
            line=line_number,
            event_id=event_id,
        )
    return None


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


def _segment_source_id(segment_path: Path) -> str:
    match = re.fullmatch(r"(\d+)-events\.jsonl(\.gz)?", segment_path.name)
    return match.group(1) if match is not None else str(segment_path.resolve())


def utc_epoch_seconds() -> int:
    return int(time.time())


def _toas_git_sha(cwd: Path | None = None) -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=cwd or Path.cwd(),
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    sha = result.stdout.strip()
    return sha or None


def toas_provenance_payload(
    *, timestamp: int | None = None, git_sha: str | None | object = _AUTO_GIT_SHA
) -> dict:
    payload: dict = {
        "timestamp": utc_epoch_seconds() if timestamp is None else timestamp,
        "writer": "toas",
        "event_schema": 1,
    }
    resolved_git_sha = _toas_git_sha() if git_sha is _AUTO_GIT_SHA else git_sha
    if isinstance(resolved_git_sha, str) and resolved_git_sha:
        payload["git_sha"] = resolved_git_sha
    return payload


def write_toas_provenance_record(
    path: str, *, timestamp: int | None = None, git_sha: str | None = None
) -> dict:
    record = {
        "kind": "toas_provenance",
        "payload": toas_provenance_payload(timestamp=timestamp, git_sha=git_sha),
    }
    append_nodes(path, [record])
    return record


def read_index(index_path: str) -> list[tuple[int, int, str]]:
    return _read_index(index_path)


def seek_index_by_position(index_path: str, n: int) -> tuple[int, int, str] | None:
    return _seek_index_by_position(index_path, n)


def find_index_by_id(index_path: str, message_id: str) -> tuple[int, int, int] | None:
    return _find_index_by_id(index_path, message_id)


def rebuild_index(events_path: str, index_path: str | None = None) -> str:
    return _rebuild_index(events_path, index_path)


def read_logical_index(events_path: str) -> list[LogicalIndexRecord]:
    return _read_logical_index(events_path)


def seek_logical_index_by_position(events_path: str, n: int) -> LogicalIndexRecord | None:
    return _seek_logical_index_by_position(events_path, n)


def find_logical_index_by_id(events_path: str, message_id: str) -> LogicalIndexRecord | None:
    return _find_logical_index_by_id(events_path, message_id)


def find_logical_indexes_by_id(events_path: str, message_id: str) -> list[LogicalIndexRecord]:
    return _find_logical_indexes_by_id(events_path, message_id)


def rebuild_logical_index(events_path: str) -> list[str]:
    return _rebuild_logical_index(events_path)


def project_llm_input_from_messages(messages: list[dict]) -> list[dict]:
    return _project_llm_input_from_messages_core(messages)


def message_view(events: list[dict], head_id: str | None = None) -> list[dict]:
    return _message_view_core(events, head_id=head_id, lineage_fn=_lineage)


def message_lineage(events: list[dict], head_id: str | None = None) -> list[dict]:
    return _message_lineage_core(events, head_id=head_id, lineage_fn=_lineage)


def branch_policy_records(events: list[dict], *, head_id: str | None = None) -> dict[str, list[dict]]:
    """Partition policy records into selected-lineage evidence and legacy fallback."""
    lineage_ids = {event.get("id") for event in message_lineage(events, head_id=head_id)}
    supported = {
        "policy_override",
        "config_override",
        "config_load_resolution",
        "shell_scope_grant",
        "target_selection",
        "command_context",
        "workspace_scope",
    }
    visible: list[dict] = []
    fallback: list[dict] = []
    for event in events:
        if event.get("kind") not in supported:
            continue
        source_id = event.get("related_to")
        if isinstance(source_id, str):
            if source_id in lineage_ids:
                visible.append(event)
        else:
            fallback.append(event)
    return {"visible": visible, "legacy_fallback": fallback}


def branch_policy_provenance(events: list[dict], *, head_id: str | None = None) -> dict[str, object]:
    """Present selected branch policy evidence by domain without reducing fallback."""
    records = branch_policy_records(events, head_id=head_id)
    domain_for_kind: dict[object, str] = {
        "config_override": "config",
        "config_load_resolution": "config",
        "shell_scope_grant": "shell_grants",
        "target_selection": "target",
        "command_context": "command_context",
        "workspace_scope": "workspace_scope",
    }
    domains: dict[str, list[dict]] = {}
    for event in records["visible"]:
        kind = event.get("kind")
        payload = event.get("payload")
        source_id = event.get("related_to")
        if not isinstance(payload, dict) or not isinstance(source_id, str):
            continue
        if kind == "policy_override":
            key = payload.get("key", "")
            if key in {"shell.allowed", "shell.allowed_commands"}:
                domain = "shell_grants"
            elif key == "llm.target":
                domain = "target"
            else:
                domain = "config"
        else:
            domain = domain_for_kind[kind]
        domains.setdefault(domain, []).append(
            {"kind": kind, "source_message_id": source_id, "payload": payload}
        )
    return {
        "head_id": head_id,
        "domains": domains,
        "legacy_fallback": records["legacy_fallback"],
    }


def active_command_context(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> tuple[str, str | None]:
    return _active_command_context_core(events, head_id=head_id, lineage_ids=lineage_ids)


def active_workspace_scope(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> tuple[str, list[str]]:
    return _active_workspace_scope_core(events, head_id=head_id, lineage_ids=lineage_ids)


def bind_parent_id(events: list[dict], bind_index: int | None, head_id: str | None = None) -> str | None:
    message_events = [
        event
        for event in _lineage_or_message_events_core(events, head_id=head_id, lineage_fn=_lineage)
        if "id" in event
    ]
    if bind_index is None:
        if not message_events:
            return None
        return message_events[-1]["id"]

    if bind_index <= 0:
        if not message_events:
            return None
        first_parent = message_events[0].get("parent")
        if isinstance(first_parent, str) and first_parent:
            return first_parent
        return message_events[0]["id"]

    if bind_index - 1 >= len(message_events):
        return None
    return message_events[bind_index - 1]["id"]


def write_anchor_record(path: str, *, offset: int, node_id: str) -> dict:
    return _write_anchor_record_core(path, offset=offset, node_id=node_id, append_nodes_fn=append_nodes)


def write_command_context_record(
    path: str,
    *,
    cwd: str,
    previous_cwd: str | None = None,
    source_message_id: str | None = None,
) -> dict:
    return _write_command_context_record_core(
        path,
        cwd=cwd,
        previous_cwd=previous_cwd,
        source_message_id=source_message_id,
        append_nodes_fn=append_nodes,
    )


def write_workspace_scope_record(
    path: str,
    *,
    mode: str,
    roots: list[str],
    source_message_id: str | None = None,
) -> dict:
    return _write_workspace_scope_record_core(
        path,
        mode=mode,
        roots=roots,
        source_message_id=source_message_id,
        append_nodes_fn=append_nodes,
    )


def write_config_override_record(path: str, nested: dict, *, source_message_id: str | None = None) -> dict:
    return _write_config_override_record_core(path, nested, source_message_id=source_message_id, append_nodes_fn=append_nodes)


def write_config_load_resolution_record(path: str, payload: dict, *, source_message_id: str | None = None) -> dict:
    return _write_config_load_resolution_record_core(
        path,
        payload,
        source_message_id=source_message_id,
        append_nodes_fn=append_nodes,
    )


def write_policy_override_record(
    path: str,
    *,
    key: str,
    scope: str,
    action: str,
    value: object = None,
    source_message_id: str | None = None,
) -> dict:
    return _write_policy_override_record_core(
        path,
        key=key,
        scope=scope,
        action=action,
        value=value,
        source_message_id=source_message_id,
        append_nodes_fn=append_nodes,
    )


def active_policy_state(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> dict[str, Any]:
    return _active_policy_state_core(events, head_id=head_id, lineage_ids=lineage_ids)


def active_shell_scope_grants(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> dict[str, dict[str, set[str]]]:
    return _active_shell_scope_grants_core(events, head_id=head_id, lineage_ids=lineage_ids)


def active_config_overrides(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> dict:
    """Return accumulated nested config overrides from all config_override records."""
    return _active_config_overrides_core(events, head_id=head_id, lineage_ids=lineage_ids)


def active_target_selection(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> str | None:
    return _active_target_selection_core(events, head_id=head_id, lineage_ids=lineage_ids)


def surface_bindings(events: list[dict]) -> dict[str, str]:
    return _surface_bindings_core(events)


def active_surface_id(events: list[dict]) -> str | None:
    return _active_surface_id_core(events)


def write_surface_bind_record(path: str, *, surface_id: str, transcript_path: str, reason: str | None = None) -> dict:
    return _write_surface_bind_record_core(
        path,
        surface_id=surface_id,
        transcript_path=transcript_path,
        reason=reason,
        append_nodes_fn=append_nodes,
    )


def write_surface_select_record(path: str, *, surface_id: str) -> dict:
    return _write_surface_select_record_core(path, surface_id=surface_id, append_nodes_fn=append_nodes)


def write_surface_rebind_record(
    path: str,
    *,
    surface_id: str,
    from_head_id: str,
    to_head_id: str,
    reason: str,
) -> dict:
    return _write_surface_rebind_record_core(
        path,
        surface_id=surface_id,
        from_head_id=from_head_id,
        to_head_id=to_head_id,
        reason=reason,
        append_nodes_fn=append_nodes,
    )


def write_surface_guardrail_record(
    path: str,
    *,
    surface_id: str,
    candidate_parent_id: str,
    decision: str,
    reason: str,
    override: bool,
) -> dict:
    return _write_surface_guardrail_record_core(
        path,
        surface_id=surface_id,
        candidate_parent_id=candidate_parent_id,
        decision=decision,
        reason=reason,
        override=override,
        append_nodes_fn=append_nodes,
    )


def write_command_request_record(
    path: str,
    *,
    command: str,
    args: list[str],
    related_to: str | None = None,
    target_head_id: str | None = None,
    policy_overlay: bool = False,
) -> dict:
    request_id = f"c{len(read_log(path))}"
    payload: dict = {"id": request_id, "command": command, "args": args}
    if target_head_id is not None:
        payload["target_head_id"] = target_head_id
    if policy_overlay:
        payload["policy_overlay"] = True
    record = {"kind": "command_request", "payload": payload}
    if related_to is not None:
        record["related_to"] = related_to
    append_nodes(path, [record])
    return record


def write_command_result_record(
    path: str,
    *,
    request_id: str,
    ok: bool,
    content: str,
    context_update: dict | None = None,
    workspace_update: dict | None = None,
    spill_telemetry: list[dict] | None = None,
) -> dict:
    payload: dict = {"ok": ok, "content": content}
    if context_update is not None:
        payload["context_update"] = context_update
    if workspace_update is not None:
        payload["workspace_update"] = workspace_update
    record = {"kind": "command_result", "payload": payload}
    if spill_telemetry is not None:
        record["spill_telemetry"] = spill_telemetry
    record["related_to"] = request_id
    append_nodes(path, [record])
    return record


def write_staged_recovery_record(
    path: str,
    *,
    related_to: str,
    role: str,
    content: str,
) -> dict:
    """Persist a non-authoritative staged recovery projection for rebuild."""
    record = {
        "kind": "staged_recovery",
        "related_to": related_to,
        "payload": {"role": role, "content": content},
    }
    append_nodes(path, [record])
    return record


def write_execution_queue_record(
    path: str,
    *,
    queue_id: str,
    status: str,
    payload: dict,
) -> dict:
    record = {
        "kind": "execution_queue",
        "payload": {
            "id": queue_id,
            "status": status,
            **payload,
        },
    }
    append_nodes(path, [record])
    return record


def write_lens_artifact_record(
    path: str,
    *,
    action: str,
    title: str | None = None,
    distillation: str | None = None,
    source_pointers: list[str] | None = None,
    use_when: str | None = None,
) -> dict:
    payload: dict = {"action": action}
    if title is not None:
        payload["title"] = title
    if distillation is not None:
        payload["distillation"] = distillation
    if source_pointers is not None:
        payload["source_pointers"] = source_pointers
    if use_when is not None:
        payload["use_when"] = use_when
    record = {"kind": "lens_artifact", "payload": payload}
    append_nodes(path, [record])
    return record


_COORDINATION_STATUSES = {"in_progress", "reached_barrier", "blocked", "off_track"}


def coordination_state_records(events: list[dict]) -> list[dict]:
    records: list[dict] = []
    for event in events:
        if event.get("kind") != "coordination_state":
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        required = ("id", "procedure_id", "step_id", "subject_surface_id", "status", "summary")
        if not all(isinstance(payload.get(key), str) and payload[key] for key in required):
            continue
        status = payload["status"]
        if status not in _COORDINATION_STATUSES:
            continue
        if status == "reached_barrier" and not (payload.get("evidence_refs") or payload.get("operator_attested")):
            continue
        if status == "blocked" and not (payload.get("needs") or payload.get("blocked_by")):
            continue
        if status == "off_track" and not payload.get("exception_reason"):
            continue
        if status not in {"in_progress", "reached_barrier"} and payload.get("cohort_key"):
            continue
        records.append(event)
    return records


def latest_coordination_states(events: list[dict]) -> list[dict]:
    latest: dict[tuple[str, str, str], dict] = {}
    for event in coordination_state_records(events):
        payload = event["payload"]
        key = (payload["procedure_id"], payload["step_id"], payload["subject_surface_id"])
        latest[key] = event
    return list(latest.values())


def write_coordination_state_record(path: str, *, payload: dict) -> dict:
    event = {"kind": "coordination_state", "payload": dict(payload)}
    if len(coordination_state_records([event])) != 1:
        raise ValueError("invalid coordination state")
    append_nodes(path, [event])
    return event


def ensure_anchor_record(path: str, *, offset: int, node_id: str) -> dict | None:
    events = read_log(path)
    for event in reversed(events):
        if event.get("kind") != "anchor":
            continue
        payload = event["payload"]
        if payload["offset"] == offset and payload["node_id"] == node_id:
            return None
        break
    return write_anchor_record(path, offset=offset, node_id=node_id)


def write_tool_request_record(
    path: str, *, message_id: str, plan: list[dict] | dict, metadata: dict | None = None
) -> dict:
    record = {"kind": "tool_request", "related_to": message_id, "payload": plan}
    if metadata:
        record["metadata"] = metadata
    append_nodes(path, [record])
    return record


def write_tool_result_record(
    path: str, *, message_id: str, payload: dict, spill_telemetry: list[dict] | None = None,
    metadata: dict | None = None,
) -> dict:
    record = {
        "kind": "tool_result",
        "related_to": message_id,
        "payload": payload,
    }
    if spill_telemetry is not None:
        record["spill_telemetry"] = spill_telemetry
    if metadata:
        record["metadata"] = metadata
    append_nodes(path, [record])
    return record


def append_state_step_records(path: str, records: list[dict]) -> None:
    """Append typed state-step facts without allocating message-event IDs."""
    allowed = {
        "state_transition",
        "state_diff",
        "state_snapshot",
        "state_observation",
        "state_tool_request",
        "state_tool_result",
        "state_projection_selection",
        "state_key_designation",
    }
    if any(record.get("kind") not in allowed for record in records):
        raise ValueError("state-step record batch contains an unsupported record kind")
    append_nodes(path, records)


def state_step_records(path: str) -> list[dict]:
    """Return state-step facts in durable append order."""
    allowed = {
        "state_transition",
        "state_diff",
        "state_snapshot",
        "state_observation",
        "state_tool_request",
        "state_tool_result",
        "state_projection_selection",
        "state_key_designation",
    }
    return [record for record in read_log(path) if record.get("kind") in allowed]


def write_llm_call_record(
    path: str,
    *,
    request_messages: list[dict],
    requested_model: str,
    response_model: str | None = None,
    response_content: str | None = None,
    response_tool_calls: list[dict] | None = None,
    native_tool_advertisement: dict | None = None,
    reasoning_content: str | None = None,
    content_origin: str | None = None,
    error: str | None = None,
    error_class: str | None = None,
    duration_ms: int | None = None,
    usage: dict | None = None,
    attempt: int | None = None,
    max_attempts: int | None = None,
    trace_mode: str = "minimal",
    transport_mode: str | None = None,
    effort: str | None = None,
    target: str | None = None,
    endpoint_id: str | None = None,
    endpoint_base_url: str | None = None,
    provider: str | None = None,
    message_id: str | None = None,
    transition_id: str | None = None,
    **_extra: Any,
) -> dict:
    payload: dict = {
        "requested_model": requested_model,
        "trace_mode": trace_mode,
        "input_count": len(request_messages),
    }
    if trace_mode == "full":
        payload["messages"] = request_messages
    if native_tool_advertisement is not None:
        payload["native_tool_advertisement"] = native_tool_advertisement
    if response_model is not None:
        payload["response_model"] = response_model
    if response_content is not None:
        response_payload: dict[str, object] = {"content": response_content}
        if trace_mode == "full" and reasoning_content is not None:
            response_payload["reasoning_content"] = reasoning_content
        response_payload["has_reasoning_blocks"] = has_reasoning_blocks(response_content)
        payload["response"] = response_payload
    if response_tool_calls is not None:
        payload.setdefault("response", {})["tool_calls"] = response_tool_calls
    if reasoning_content is not None:
        payload["response_has_reasoning_content"] = True
    if isinstance(content_origin, str) and content_origin and content_origin != "answer":
        payload["response_content_origin"] = content_origin
    if error is not None:
        payload["error"] = error
    if error_class is not None:
        payload["error_class"] = error_class
    if isinstance(duration_ms, int):
        payload["duration_ms"] = duration_ms
    if usage is not None:
        payload["usage"] = usage
    if isinstance(attempt, int):
        payload["attempt"] = attempt
    if isinstance(max_attempts, int):
        payload["max_attempts"] = max_attempts
    if isinstance(transport_mode, str) and transport_mode:
        payload["transport_mode"] = transport_mode
    for field_name, field_value in (
        ("effort", effort),
        ("target", target),
        ("endpoint_id", endpoint_id),
        ("endpoint_base_url", endpoint_base_url),
        ("provider", provider),
    ):
        if isinstance(field_value, str) and field_value and not (field_name == "effort" and field_value == "unset"):
            payload[field_name] = field_value
    if message_id is not None:
        payload["message_id"] = message_id
    if transition_id is not None:
        payload["transition_id"] = transition_id

    record = {"kind": "llm_call", "payload": payload}
    append_nodes(path, [record])
    return record


def write_compaction_projection_record(
    path: str,
    *,
    projection_message_id: str,
    source_message_ids: list[str],
    source_head_id: str | None,
    prompt_ref: str,
) -> dict:
    payload: dict = {
        "projection_message_id": projection_message_id,
        "source_message_ids": list(source_message_ids),
        "prompt_ref": prompt_ref,
        "selected": True,
    }
    if source_head_id is not None:
        payload["source_head_id"] = source_head_id
    record = {"kind": "compaction_projection", "payload": payload}
    append_nodes(path, [record])
    return record


def write_concept_graph_projection_record(
    path: str,
    *,
    projection_message_id: str,
    source_message_ids: list[str],
    source_head_id: str | None,
    prompt_ref: str,
    artifact_path: str | None = None,
    content_digest: str | None = None,
) -> dict:
    payload: dict = {
        "projection_message_id": projection_message_id,
        "source_message_ids": list(source_message_ids),
        "prompt_ref": prompt_ref,
        "selected": True,
    }
    if source_head_id is not None:
        payload["source_head_id"] = source_head_id
    if isinstance(artifact_path, str) and artifact_path:
        payload["artifact_path"] = artifact_path
    if isinstance(content_digest, str) and content_digest:
        payload["content_digest"] = content_digest
    record = {"kind": "concept_graph_projection", "payload": payload}
    append_nodes(path, [record])
    return record


def write_session_successor_record(
    path: str,
    *,
    predecessor_path: str,
    successor_path: str,
    continuation_parent_id: str | None,
    seed_prompt_ref: str,
) -> dict:
    payload = {
        "predecessor_path": predecessor_path,
        "successor_path": successor_path,
        "seed_prompt_ref": seed_prompt_ref,
    }
    if isinstance(continuation_parent_id, str) and continuation_parent_id:
        payload["continuation_parent_id"] = continuation_parent_id
    record = {"kind": "session_successor", "payload": payload}
    append_nodes(path, [record])
    return record


def active_compaction_projection(events: list[dict], *, head_id: str | None = None) -> dict | None:
    lineage_ids = {event["id"] for event in message_lineage(events, head_id=head_id)}
    for event in reversed(events):
        if event.get("kind") != "compaction_projection":
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict) or payload.get("selected") is not True:
            continue
        projection_message_id = payload.get("projection_message_id")
        if isinstance(projection_message_id, str) and projection_message_id in lineage_ids:
            return event
    return None


def write_run_record(
    path: str,
    *,
    run_id: str,
    status: str,
    workdir: str | None = None,
    detail: str | None = None,
) -> dict:
    payload: dict = {"run_id": run_id, "status": status}
    if isinstance(workdir, str) and workdir:
        payload["workdir"] = workdir
    if isinstance(detail, str) and detail:
        payload["detail"] = detail
    record = {"kind": "run", "payload": payload}
    append_nodes(path, [record])
    return record


def write_backend_lifecycle_record(
    path: str,
    *,
    action: str,
    status: str,
    mode: str,
    pid: int | None = None,
    detail: str | None = None,
) -> dict:
    payload: dict = {"action": action, "status": status, "mode": mode}
    if isinstance(pid, int) and pid > 0:
        payload["pid"] = pid
    if isinstance(detail, str) and detail:
        payload["detail"] = detail
    record = {"kind": "backend_lifecycle", "payload": payload}
    append_nodes(path, [record])
    return record


def _lineage(events: list[dict], head_id: str | None = None) -> list[dict]:
    event_map = _message_event_map_core(events)
    if not event_map:
        return []

    if head_id is None:
        head = next(
            (event for event in reversed(_message_events_core(events)) if "id" in event and _message_channel(event) is None),
            None,
        )
    else:
        head = event_map.get(head_id)
        if head is None:
            matches = resolve_message_id_matches(events, head_id)
            if len(matches) > 1:
                raise ValueError(f"ambiguous message id prefix: {head_id}")
            if len(matches) == 1:
                head = event_map[matches[0]]
        if head is None:
            for _eid, ev in event_map.items():
                if _message_channel(ev) is not None:
                    continue
                meta = ev.get("metadata")
                if isinstance(meta, dict):
                    if meta.get("turn_id") == head_id or meta.get("handle") == head_id:
                        head = ev
                        break
                    if "marker" in meta:
                        from .runtime.turn_telemetry import parse_turn_stamp

                        if parse_turn_stamp(meta["marker"]).get("id") == head_id:
                            head = ev
                            break
            if head is None:
                from .runtime.turn_telemetry import allocate_turn_handle, is_actual_turn

                actual_idx = 0
                for ev in _message_events_core(events):
                    if _message_channel(ev) is not None or not is_actual_turn(ev):
                        continue
                    if allocate_turn_handle(actual_idx) == head_id:
                        head = ev
                        break
                    actual_idx += 1

    if head is None:
        return []

    lineage = []
    current: dict | None = head
    while current is not None:
        lineage.append(current)
        parent_id = current.get("parent")
        current = event_map.get(parent_id) if isinstance(parent_id, str) else None

    lineage.reverse()
    return lineage


def _lineage_position_map(events: list[dict], head_id: str | None = None) -> dict[str, int]:
    return {
        event["id"]: index
        for index, event in enumerate(_lineage(events, head_id=head_id))
    }


def list_heads(events: list[dict], *, channel: str | None = None) -> list[dict]:
    message_events = [
        event for event in _message_events_core(events) if "id" in event and _message_channel(event) == channel
    ]
    if not message_events:
        return []

    parent_ids = {event["parent"] for event in message_events if event.get("parent") is not None}
    heads = [event for event in message_events if event["id"] not in parent_ids]
    heads.sort(key=lambda event: _message_id_sort_key(event["id"]))
    return heads


def _message_id_sort_key(message_id: str) -> tuple[int, int | str]:
    if len(message_id) > 1 and message_id[0] == "n" and message_id[1:].isdigit():
        return (0, int(message_id[1:]))
    return (1, message_id)


def summarize_event(event: dict) -> str:
    if "role" in event and "content" in event:
        first_line = event["content"].splitlines()[0] if event["content"] else ""
        annotations: list[str] = []
        metadata = event.get("metadata")
        if isinstance(metadata, dict):
            intent_execution = metadata.get("intent_execution")
            if isinstance(intent_execution, dict):
                intent_id = intent_execution.get("id")
                if isinstance(intent_id, str) and intent_id:
                    annotations.append(f"intent:{intent_id}")
            queue_update = metadata.get("queue_update")
            if isinstance(queue_update, dict):
                queue_id = queue_update.get("id")
                if isinstance(queue_id, str) and queue_id:
                    annotations.append(f"queue:{queue_id}")
        suffix = f" [{' '.join(annotations)}]" if annotations else ""
        return f"{event['id']} {event['role']}: {first_line}{suffix}"

    kind = event.get("kind", "unknown")
    if kind == "anchor":
        return f"anchor node_id={event['payload']['node_id']} offset={event['payload']['offset']}"
    if kind == "command_context":
        payload = event["payload"]
        prev = payload.get("previous_cwd")
        if prev:
            return f"command_context cwd={payload['cwd']} previous_cwd={prev}"
        return f"command_context cwd={payload['cwd']}"
    if kind == "workspace_scope":
        payload = event["payload"]
        return f"workspace_scope mode={payload.get('mode')} roots={len(payload.get('roots', []))}"
    if kind == "command_request":
        payload = event["payload"]
        return f"command_request /{payload.get('command')}"
    if kind == "command_result":
        payload = event["payload"]
        status = "ok" if payload.get("ok", True) else "error"
        return f"command_result related_to={event.get('related_to', '-')} {status}"
    if kind == "execution_queue":
        payload = event.get("payload", {})
        queue_id = payload.get("id", "-")
        status = payload.get("status", "unknown")
        return f"execution_queue id={queue_id} status={status}"
    if kind == "lens_artifact":
        payload = event.get("payload", {})
        action = payload.get("action", "unknown")
        title = payload.get("title")
        if isinstance(title, str) and title:
            return f"lens_artifact action={action} title={title}"
        return f"lens_artifact action={action}"
    if kind == "intent":
        payload = event.get("payload", {})
        intent_id = payload.get("intent_id", "-")
        status = payload.get("status", "unknown")
        title = payload.get("title")
        if isinstance(title, str) and title:
            return f"intent id={intent_id} status={status} title={title}"
        return f"intent id={intent_id} status={status}"
    if kind == "coordination_state":
        payload = event.get("payload", {})
        return "coordination_state id={id} {procedure}/{step} {surface} [{status}]".format(
            id=payload.get("id", "-"), procedure=payload.get("procedure_id", "-"),
            step=payload.get("step_id", "-"), surface=payload.get("subject_surface_id", "-"),
            status=payload.get("status", "unknown"),
        )
    if kind == "tool_request":
        return f"tool_request related_to={event['related_to']}"
    if kind == "tool_result":
        payload = event["payload"]
        status = "ok" if payload.get("ok", True) else "error"
        return f"tool_result related_to={event['related_to']} {status}"
    if kind == "llm_call":
        status = "error" if "error" in event["payload"] else "ok"
        model = (
            event["payload"].get("response_model")
            or event["payload"].get("requested_model")
            or event["payload"].get("model")
        )
        duration = event["payload"].get("duration_ms")
        usage = event["payload"].get("usage")
        extras = []
        if isinstance(duration, int):
            extras.append(f"duration_ms={duration}")
        if isinstance(usage, dict) and isinstance(usage.get("total_tokens"), int):
            extras.append(f"tokens={usage['total_tokens']}")
        suffix = f" {' '.join(extras)}" if extras else ""
        return f"llm_call model={model} {status}{suffix}"
    if kind == "run":
        payload = event.get("payload", {})
        run_id = payload.get("run_id", "-")
        status = payload.get("status", "unknown")
        return f"run id={run_id} status={status}"
    if kind == "backend_lifecycle":
        payload = event.get("payload", {})
        action = payload.get("action", "?")
        status = payload.get("status", "unknown")
        mode = payload.get("mode", "?")
        return f"backend_lifecycle action={action} status={status} mode={mode}"
    return kind


def alignment_anchor_index(
    events: list[dict],
    transcript: str,
    *,
    head_id: str | None = None,
) -> int:
    lineage_positions = _lineage_position_map(events, head_id=head_id)
    if not lineage_positions:
        return 0

    anchors = [event for event in events if event.get("kind") == "anchor"]
    anchors.sort(key=lambda event: event["payload"]["offset"], reverse=True)

    for anchor in anchors:
        payload = anchor["payload"]
        node_id = payload["node_id"]
        if node_id not in lineage_positions:
            continue

        messages = [
            {"role": event["role"], "content": event["content"]}
            for event in _lineage(events, head_id=node_id)
        ]
        for spaced in (False, True):
            prefix = render_transcript(messages, spaced=spaced)
            if payload["offset"] != len(prefix):
                continue
            if transcript.startswith(prefix):
                return lineage_positions[node_id] + 1

    return 0


def project_transcript(events: list[dict], head_id: str | None = None) -> str:
    overlay_requests: dict[str, str] = {}
    overlay_results: dict[str, list[dict]] = {}
    staged_recoveries: dict[str, dict[str, str]] = {}
    for record in events:
        payload = record.get("payload", {})
        related_to = record.get("related_to")
        if record.get("kind") == "command_request" and payload.get("policy_overlay") and related_to:
            overlay_requests[payload["id"]] = related_to
        if record.get("kind") == "command_result" and related_to in overlay_requests:
            overlay_results.setdefault(overlay_requests[related_to], []).append(
                {"role": "result", "marker": "### RESULT", "content": payload["content"]},
            )
        if record.get("kind") == "staged_recovery" and isinstance(related_to, str) and isinstance(payload, dict):
            staged_recoveries[related_to] = {
                "role": str(payload.get("role", "user")),
                "content": str(payload.get("content", "")),
            }
    lineage = _lineage(events, head_id=head_id)
    messages = []
    for event in lineage:
        msg: dict[str, Any] = {"role": event["role"], "content": event["content"]}
        metadata = event.get("metadata")
        if isinstance(metadata, dict):
            if "marker" in metadata:
                msg["marker"] = metadata["marker"]
            if "telemetry_comment" in metadata:
                msg["telemetry_comment"] = metadata["telemetry_comment"]
        messages.append(msg)
        if isinstance(event_id := event.get("id"), str):
            messages.extend(overlay_results.get(event_id, []))
    if lineage and isinstance(tip_id := lineage[-1].get("id"), str) and tip_id in staged_recoveries:
        messages.append(staged_recoveries[tip_id])
    return render_transcript(messages, spaced=True)


def lineage_messages(events: list[dict], head_id: str | None = None) -> list[dict]:
    return [
        {"role": event["role"], "content": event["content"]}
        for event in _lineage(events, head_id=head_id)
    ]


def project_llm_input(events: list[dict], head_id: str | None = None) -> list[dict]:
    return project_llm_input_from_messages(lineage_messages(events, head_id=head_id))


_YAML_BLOCK_RE = re.compile(r"```yaml\s*\n(.*?)\n```", re.DOTALL)


def _normalize_tool_call(item: object) -> tuple[dict | None, str | None]:
    if not isinstance(item, dict):
        return None, "expected mapping"

    name_fields = {
        field_name: item.get(field_name)
        for field_name in ("tool_name", "operation", "name", "tool")
        if item.get(field_name) is not None
    }
    distinct_names: list[object] = []
    for field_value in name_fields.values():
        if not any(field_value == existing for existing in distinct_names):
            distinct_names.append(field_value)
    if len(distinct_names) > 1:
        if set(name_fields) == {"tool_name", "operation"}:
            return None, "conflicting callable keys: tool_name and operation"
        return None, "conflicting callable keys: tool_name, operation, name, tool"
    name = next(iter(name_fields.values()), None)

    command = item.get("command")
    cmd = item.get("cmd")
    if command is not None and cmd is not None and command != cmd:
        return None, "conflicting shell command keys: command and cmd"
    command_text = command if command is not None else cmd

    if name is None and isinstance(command_text, str) and command_text.strip():
        normalized_shell, shell_error = _normalize_shell_call_from_command(command_text)
        if normalized_shell is None:
            return None, shell_error
        return normalized_shell, None

    if name is not None and command_text is not None:
        return None, "conflicting callable keys: shell command with tool_name/operation"

    if not isinstance(name, str) or not name.strip():
        return None, "missing callable name"

    args = item.get("args")
    arguments = item.get("arguments")
    params = item.get("params")
    parameters = item.get("parameters")
    provided_arg_fields = {
        field_name: field_value
        for field_name, field_value in (
            ("args", args),
            ("arguments", arguments),
            ("params", params),
            ("parameters", parameters),
        )
        if field_value is not None
    }
    distinct_arg_values: list[object] = []
    for field_value in provided_arg_fields.values():
        if not any(field_value == existing for existing in distinct_arg_values):
            distinct_arg_values.append(field_value)
    if len(distinct_arg_values) > 1:
        if "parameters" not in provided_arg_fields:
            return None, "conflicting argument keys: args, arguments, params"
        return None, "conflicting argument keys: args, arguments, params, parameters"
    normalized_args = next(iter(provided_arg_fields.values()), None)
    if normalized_args is None:
        normalized_args = {}
    if not isinstance(normalized_args, dict):
        return None, "arguments must be a mapping"

    raw_name = name.strip()
    canonical_name = "exec" if raw_name == "shell" else raw_name

    if canonical_name == "exec":
        # A misplaced sequence can still be valid YAML, leaving the arguments
        # mapping empty. Recover only an explicit local shell call with no
        # other misplaced payload fields.
        misplaced_argv = item.get("argv")
        if (
            not normalized_args
            and isinstance(misplaced_argv, list)
            and misplaced_argv
            and misplaced_argv[0]
            and all(isinstance(part, str) for part in misplaced_argv)
            and {"operation", "tool_name"} & name_fields.keys()
            and {"args", "arguments", "params", "parameters"} & item.keys()
            and item.keys() <= {
                "operation", "tool_name", "args", "arguments", "params", "parameters",
                "argv", "intent", "intention", *SPILL_CONTROLS,
            }
        ):
            normalized_args = {"argv": misplaced_argv}
        command = normalized_args.get("command")
        cmd = normalized_args.get("cmd")
        argv = normalized_args.get("argv")
        if command is not None and cmd is not None and command != cmd:
            return None, "conflicting shell command keys: command and cmd"
        command_text = command if command is not None else cmd
        if argv is not None and command_text is not None:
            normalized_shell, _ = _normalize_shell_call_from_command(command_text)
            if normalized_shell is None or normalized_shell["args"]["argv"] != argv:
                return None, "conflicting shell payload keys: argv with command/cmd"
            normalized_args.pop("cmd", None)
            normalized_args["command"] = normalized_shell["args"]["command"]
            normalized_args["argv"] = normalized_shell["args"]["argv"]
        elif argv is None and command_text is not None:
            if not isinstance(command_text, str) or not command_text.strip():
                return None, "invalid shell command: command/cmd must be a non-empty string"
            normalized_shell, shell_error = _normalize_shell_call_from_command(command_text)
            if normalized_shell is None:
                return None, shell_error
            normalized_args.pop("cmd", None)
            normalized_args["command"] = normalized_shell["args"]["command"]
            normalized_args["argv"] = normalized_shell["args"]["argv"]

    intent_values = [
        scope[key]
        for scope in (item, normalized_args)
        for key in ("intent", "intention")
        if scope.get(key) is not None
    ]
    normalized_intent = next(iter(intent_values), None)
    if any(value != normalized_intent for value in intent_values):
        return None, "conflicting intent keys: intent and intention"
    normalized: dict = {
        "tool_name": canonical_name,
        "args": {
            key: value
            for key, value in normalized_args.items()
            if key not in ("intent", "intention") and key not in SPILL_CONTROLS
        },
    }
    if normalized_intent is not None:
        if not isinstance(normalized_intent, str):
            return None, "intent must be a string"
        trimmed = normalized_intent.strip()
        if trimmed:
            normalized["intention"] = trimmed
    for spill_key in SPILL_CONTROLS:
        top_val = item.get(spill_key)
        arg_val = normalized_args.get(spill_key)
        if top_val is not None and arg_val is not None and top_val != arg_val:
            return None, f"conflicting spill control key: {spill_key}"
        val = top_val if top_val is not None else arg_val
        if val is not None:
            normalized[spill_key] = val
    label = item.get("label")
    if label is not None:
        if not isinstance(label, str) or not label.strip():
            return None, "label must be a non-empty string"
        normalized["label"] = label.strip()
    target = item.get("target")
    if target is not None:
        if not isinstance(target, str) or not target.strip():
            return None, "target must be a non-empty string"
        normalized["target"] = target.strip()
    for io_key in ("out", "err", "stdin"):
        val = item.get(io_key)
        if val is None and isinstance(item.get("args"), dict):
            val = item["args"].get(io_key)
        if val is not None:
            if not isinstance(val, str) or not val.strip():
                return None, f"{io_key} must be a non-empty string"
            normalized[io_key] = val.strip()
    for append_key in ("append_out", "append_err"):
        val = item.get(append_key)
        if val is None and isinstance(item.get("args"), dict):
            val = item["args"].get(append_key)
        if val is not None:
            if not isinstance(val, bool):
                return None, f"{append_key} must be a boolean"
            normalized[append_key] = val
    continue_on_error = item.get("continue_on_error")
    if continue_on_error is not None:
        if not isinstance(continue_on_error, bool):
            return None, "continue_on_error must be a boolean"
        normalized["continue_on_error"] = continue_on_error
    return normalized, None


def _normalize_shell_call_from_command(command: str) -> tuple[dict | None, str | None]:
    if not isinstance(command, str) or not command.strip():
        return None, "missing shell command"
    cleaned = command.strip("\n") if "\n" in command else command.strip()
    if "\n" in cleaned:
        argv = ["sh", "-lc", cleaned]
    else:
        parsed = shell_argv_from_command(cleaned)
        argv = parsed if parsed is not None else ["sh", "-lc", cleaned]
    return {"tool_name": "exec", "args": {"argv": argv, "command": cleaned}}, None


def normalize_tool_plan(parsed: object) -> tuple[list[dict] | None, str | None]:
    if isinstance(parsed, dict):
        if "pending_tools" in parsed and isinstance(parsed["pending_tools"], list):
            return normalize_tool_plan(parsed["pending_tools"])
        normalized, error = _normalize_tool_call(parsed)
        if normalized is None:
            return None, error
        return [normalized], None
    if isinstance(parsed, list):
        plan: list[dict] = []
        for item in parsed:
            normalized, error = _normalize_tool_call(item)
            if normalized is None:
                return None, error
            plan.append(normalized)
        return plan, None
    return None, "expected mapping or list of mappings"


def _as_tool_plan(parsed: object) -> list[dict] | None:
    plan, _ = normalize_tool_plan(parsed)
    return plan


def extract_plan_with_status(content: str, *, yaml_position: str = "tail") -> tuple[list[dict] | None, bool]:
    matches = _YAML_BLOCK_RE.findall(strip_inert_regions(content))
    if not matches:
        return None, False

    if yaml_position == "tail":
        try:
            parsed = yaml.safe_load(matches[-1])
        except yaml.YAMLError:
            return None, False
        return _as_tool_plan(parsed), False

    if yaml_position == "first":
        try:
            parsed = yaml.safe_load(matches[0])
        except yaml.YAMLError:
            return None, False
        return _as_tool_plan(parsed), False

    if yaml_position == "any":
        plans: list[list[dict]] = []
        for block in matches:
            try:
                parsed = yaml.safe_load(block)
            except yaml.YAMLError:
                continue
            plan = _as_tool_plan(parsed)
            if plan is not None:
                plans.append(plan)
        if len(plans) == 1:
            return plans[0], False
        if len(plans) > 1:
            return None, True
        return None, False

    raise ValueError(f"invalid yaml_position: {yaml_position}")


def extract_plan(content: str, *, yaml_position: str = "tail"):
    plan, _ = extract_plan_with_status(content, yaml_position=yaml_position)
    return plan


def extract_user_shell_plan(content: str):
    tail_command, tail_complete = extract_user_tail_shell_command_with_status(content)
    if tail_command is not None and tail_complete:
        if "\n" not in tail_command and shell_argv_from_command(tail_command) is None:
            return None
        return [{"tool_name": "shell_script", "args": {"script": tail_command}}]

    plan, _ = extract_plan_with_status(content, yaml_position="tail")
    if isinstance(plan, list) and len(plan) == 1:
        call = plan[0]
        if call.get("tool_name") == "exec":
            args = call.get("args")
            if isinstance(args, dict):
                argv = args.get("argv")
                if isinstance(argv, list) and all(isinstance(part, str) for part in argv) and argv:
                    return [call]

    command = extract_user_structured_shell_command(content)
    if command is None:
        return None
    if "\n" in command:
        return [{"tool_name": "exec", "args": {"argv": ["sh", "-lc", command], "command": command}}]
    argv = shell_argv_from_command(command)
    if argv is None:
        return [{"tool_name": "exec", "args": {"argv": ["sh", "-lc", command], "command": command}}]
    return [{"tool_name": "exec", "args": {"argv": argv, "command": command}}]


_CROCKFORD_BASE32_TABLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz234567",
    "0123456789abcdefghjkmnpqrstvwxyz",
)


def message_id_for(
    *,
    parent: str | None,
    role: str,
    content: str,
    channel: str | None = None,
) -> str:
    """Return the deterministic SHA-256 Crockford Base32 ID for a message event."""
    normalized_parent = parent if parent is not None else _VIRTUAL_ROOT_SENTINEL_ID
    payload: dict[str, Any] = {
        "parent": normalized_parent,
        "role": role,
        "content": content,
    }
    if channel is not None:
        payload["channel"] = channel
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    b32 = base64.b32encode(hashlib.sha256(encoded).digest()).decode("ascii").rstrip("=").lower()
    return f"m_{b32.translate(_CROCKFORD_BASE32_TABLE)}"


def format_short_message_id(
    target_id: str,
    known_ids: Iterable[str],
    *,
    width: int = 7,
) -> str:
    """Format a content-addressed ID as a 7-char prefix with '*' at the uniqueness boundary."""
    if not target_id.startswith("m_") or len(target_id) <= 2 + width:
        return target_id
    body = target_id[2:]
    other_bodies = [
        other[2:]
        for other in known_ids
        if other != target_id and other.startswith("m_") and len(other) > 2
    ]
    unique_len = 1
    while unique_len < len(body) and any(other.startswith(body[:unique_len]) for other in other_bodies):
        unique_len += 1
    display_len = max(width, unique_len)
    shown = body[:display_len]
    return f"m_{shown[:unique_len]}*{shown[unique_len:]}"


def resolve_message_id_matches(events: list[dict], ref: str) -> list[str]:
    """Return matching message IDs in events for an exact ID or (optionally '*'-hinted) prefix."""
    event_map = _message_event_map_core(events)
    clean = ref.replace("*", "")
    if not clean:
        return []
    if clean in event_map:
        return [clean]
    if clean.startswith("m_"):
        return [eid for eid in event_map if eid.startswith(clean)]
    return [eid for eid in event_map if eid.startswith(clean) or eid.startswith(f"m_{clean}")]


def _default_parent(events: list[dict]) -> str:
    return next(
        (event["id"] for event in reversed(_message_events_core(events)) if _message_channel(event) is None),
        _VIRTUAL_ROOT_SENTINEL_ID,
    )


def write_message_events(
    path: str, nodes: list[dict], *, timestamp_fn=utc_epoch_seconds
) -> list[dict]:
    if not nodes:
        return []

    with journal_write_lock(path):
        events = read_log(path)
        existing_by_id = {
            event["id"]: event
            for event in _message_events_core(events)
            if isinstance(event.get("id"), str)
        }
        resolved: list[dict] = []
        to_write: list[dict] = []
        for node in nodes:
            metadata = dict(node.get("metadata", {}))
            if "marker" in node and "marker" not in metadata:
                metadata["marker"] = node["marker"]
            if "telemetry_comment" in node and "telemetry_comment" not in metadata:
                metadata["telemetry_comment"] = node["telemetry_comment"]
            if "duration_ms" in node and "duration_ms" not in metadata:
                metadata["duration_ms"] = node["duration_ms"]
            if "tokens" in node and "tokens" not in metadata:
                metadata["tokens"] = node["tokens"]
            channel = _message_channel(node)
            if "parent" in node:
                parent = node["parent"]
            elif channel is None:
                parent = _default_parent(events + resolved)
            elif resolved and _message_channel(resolved[-1]) == channel:
                parent = resolved[-1]["id"]
            else:
                raise ValueError("first channel turn in a batch requires an explicit parent")
            node_id = (
                node["id"]
                if "id" in node
                else message_id_for(
                    parent=parent,
                    role=node["role"],
                    content=node["content"],
                    channel=channel,
                )
            )
            if node_id in existing_by_id:
                resolved.append(existing_by_id[node_id])
                continue
            event = {
                "id": node_id,
                "parent": parent,
                "role": node["role"],
                "content": node["content"],
                "metadata": metadata,
                "timestamp": node.get("timestamp", timestamp_fn()),
            }
            if "turn_id" in node:
                event["turn_id"] = node["turn_id"]
            if "provenance" in node:
                event["provenance"] = node["provenance"]
            existing_by_id[node_id] = event
            resolved.append(event)
            to_write.append(event)

        if to_write:
            encoded_lines = [
                json.dumps(e, ensure_ascii=False).encode("utf-8") + b"\n"
                for e in to_write
            ]
            try:
                current_size = Path(path).stat().st_size
            except FileNotFoundError:
                current_size = 0
            current_line_count = len(events)
            pos = current_size
            index_records = []
            for idx, (event, line) in enumerate(zip(to_write, encoded_lines, strict=False)):
                if "id" in event:
                    index_records.append((current_line_count + idx, pos, event["id"]))
                pos += len(line)

            with open(path, "ab") as f:
                for line in encoded_lines:
                    f.write(line)

            if index_records:
                _append_index_records(_index_path_for(path), index_records)
                _refresh_index_meta(path, _index_path_for(path))

    return resolved


def append_nodes(path: str, nodes: list[dict]) -> None:
    if not nodes:
        return
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with journal_write_lock(path):
        with open(path, "a", encoding="utf-8") as f:
            for n in nodes:
                f.write(json.dumps(n, ensure_ascii=False) + "\n")


def write_projected_channel_turns(
    path: str,
    *,
    channel: str,
    kind: str,
    projected_turns: list[dict],
    main_head_id: str | None = None,
    continue_from: str | None = None,
) -> list[dict]:
    """Append the unmatched suffix of the ordered turns supplied for inference.

    For resumption, pass the channel head ID observed when preparing the
    projection. The writer rechecks that head under the journal lock.
    """
    if not channel or not kind:
        raise ValueError("channel ID and kind must be nonempty")
    if continue_from is not None and main_head_id is not None:
        raise ValueError("channel continuation cannot select a main head")

    with journal_write_lock(path):
        events = read_log(path)
        heads = list_heads(events, channel=channel)
        head_id = main_head_id
        if continue_from is not None:
            if not heads:
                raise ValueError(f"channel not found: {channel}")
            if len(heads) != 1:
                raise ValueError(f"channel has multiple heads: {channel}")
            head = heads[0]
            if head["metadata"].get("channel_kind") != kind:
                raise ValueError(f"channel kind does not match: {channel}")
            if head["id"] != continue_from:
                raise ValueError(f"channel head changed: {channel}")
            head_id = continue_from
        elif heads:
            raise ValueError(f"channel already exists: {channel}")
        elif main_head_id is not None:
            main_head = _message_event_map_core(events).get(main_head_id)
            if main_head is None or _message_channel(main_head) is not None:
                raise ValueError(f"main head not found: {main_head_id}")

        lineage = []
        if head_id is not None:
            lineage = _lineage(events, head_id=head_id)
        prefix = _lcp(projected_turns, lineage)
        nodes = [
            {
                "role": turn["role"],
                "content": turn["content"],
                "metadata": {"channel": channel, "channel_kind": kind},
            }
            for turn in projected_turns[prefix:]
        ]
        if nodes:
            nodes[0]["parent"] = lineage[prefix - 1]["id"] if prefix else _VIRTUAL_ROOT_SENTINEL_ID
        return write_message_events(path, nodes)
