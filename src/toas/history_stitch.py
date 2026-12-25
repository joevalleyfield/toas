from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from .graph_index_edges import index_path_for, rebuild_index
from .graph_integrity_edges import ensure_message_graph_integrity
from .graph_message_edges import message_channel

_VIRTUAL_ROOT_SENTINEL_ID = "n0"

TOP_LEVEL_REF_FIELDS: tuple[str, ...] = (
    "related_to",
    "source_message_id",
    "message_id",
    "head_id",
    "node_id",
    "target_head_id",
)
PAYLOAD_REF_FIELDS: tuple[str, ...] = (
    "message_id",
    "node_id",
    "head_id",
    "from_head_id",
    "to_head_id",
    "candidate_parent_id",
    "continuation_parent_id",
    "target_head_id",
    "projection_message_id",
    "source_head_id",
)
PAYLOAD_LIST_REF_FIELDS: tuple[str, ...] = ("source_message_ids",)


@dataclass(frozen=True)
class CollapsedDuplicate:
    duplicate_id: str
    canonical_id: str
    parent_id: str | None
    role: str
    channel: str | None = None


@dataclass(frozen=True)
class ReparentedMessage:
    message_id: str
    old_parent_id: str
    new_parent_id: str


@dataclass(frozen=True)
class HistoryStitchResult:
    status: str
    repaired_events: tuple[dict, ...]
    equivalence_map: dict[str, str]
    collapsed: tuple[CollapsedDuplicate, ...] = ()
    reparented: tuple[ReparentedMessage, ...] = ()
    remapped_record_count: int = 0
    remapped_field_count: int = 0


@dataclass(frozen=True)
class StitchFileOutcome:
    result: HistoryStitchResult
    source_path: Path
    output_path: Path | None = None
    backup_path: Path | None = None
    index_rebuilt: bool = False


def read_jsonl_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def write_jsonl_events_atomic(path: Path, events: list[dict] | tuple[dict, ...]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)
    with NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as tmp:
        tmp.write(text)
        tmp_path = Path(tmp.name)
    os.replace(tmp_path, path)


def is_message_event(event: dict) -> bool:
    return "role" in event or "content" in event


def record_referenced_message_ids(event: dict) -> set[str]:
    refs: set[str] = set()
    for field in TOP_LEVEL_REF_FIELDS:
        value = event.get(field)
        if isinstance(value, str) and value:
            refs.add(value)
    payload = event.get("payload")
    if isinstance(payload, dict):
        for field in PAYLOAD_REF_FIELDS:
            value = payload.get(field)
            if isinstance(value, str) and value:
                refs.add(value)
        for field in PAYLOAD_LIST_REF_FIELDS:
            value = payload.get(field)
            if isinstance(value, list):
                refs.update(item for item in value if isinstance(item, str) and item)
    return refs


def _normalize_parent(parent_id: object, *, has_real_virtual_root: bool) -> str | None:
    if not isinstance(parent_id, str) or not parent_id:
        return None
    if parent_id == _VIRTUAL_ROOT_SENTINEL_ID and not has_real_virtual_root:
        return None
    return parent_id


def _remap_payload(payload: dict, collapsed_map: dict[str, str]) -> tuple[dict | None, int]:
    remapped_fields = 0
    updated_payload: dict | None = None
    for field in PAYLOAD_REF_FIELDS:
        value = payload.get(field)
        if isinstance(value, str) and value in collapsed_map:
            updated_payload = dict(payload) if updated_payload is None else updated_payload
            updated_payload[field] = collapsed_map[value]
            remapped_fields += 1
    for field in PAYLOAD_LIST_REF_FIELDS:
        value = payload.get(field)
        if isinstance(value, list):
            matches = sum(1 for item in value if isinstance(item, str) and item in collapsed_map)
            if matches:
                updated_payload = dict(payload) if updated_payload is None else updated_payload
                updated_payload[field] = [
                    collapsed_map.get(item, item) if isinstance(item, str) else item
                    for item in value
                ]
                remapped_fields += matches
    return updated_payload, remapped_fields


def _remap_non_message_record(event: dict, collapsed_map: dict[str, str]) -> tuple[dict, int]:
    remapped_fields = 0
    updated: dict | None = None

    for field in TOP_LEVEL_REF_FIELDS:
        value = event.get(field)
        if isinstance(value, str) and value in collapsed_map:
            updated = dict(event) if updated is None else updated
            updated[field] = collapsed_map[value]
            remapped_fields += 1

    payload = event.get("payload")
    if isinstance(payload, dict):
        updated_payload, payload_fields = _remap_payload(payload, collapsed_map)
        if updated_payload is not None:
            updated = dict(event) if updated is None else updated
            updated["payload"] = updated_payload
            remapped_fields += payload_fields

    return (updated if updated is not None else dict(event)), remapped_fields


def _fold_message_events(
    events: list[dict],
) -> tuple[list[dict], dict[str, str], list[CollapsedDuplicate], list[ReparentedMessage]]:
    has_real_root = any(
        is_message_event(e) and e.get("id") == _VIRTUAL_ROOT_SENTINEL_ID for e in events
    )
    seen_keys: dict[tuple[str | None, str | None, str, str], str] = {}
    equiv: dict[str, str] = {}
    collapsed: list[CollapsedDuplicate] = []
    reparented: list[ReparentedMessage] = []
    repaired: list[dict] = []

    for event in events:
        event_id, role, content = event.get("id"), event.get("role"), event.get("content")
        if not (
            is_message_event(event)
            and isinstance(event_id, str)
            and event_id
            and isinstance(role, str)
            and isinstance(content, str)
        ):
            repaired.append(dict(event))
            continue

        raw_parent = event.get("parent")
        resolved_parent = (
            equiv.get(raw_parent, raw_parent)
            if isinstance(raw_parent, str) and raw_parent
            else raw_parent
        )
        norm_parent = _normalize_parent(resolved_parent, has_real_virtual_root=has_real_root)
        key = (norm_parent, message_channel(event), role, content)

        if key in seen_keys:
            equiv[event_id] = seen_keys[key]
            collapsed.append(
                CollapsedDuplicate(event_id, seen_keys[key], norm_parent, role, key[1])
            )
            continue

        seen_keys[key] = event_id
        equiv[event_id] = event_id
        if (
            isinstance(raw_parent, str)
            and isinstance(resolved_parent, str)
            and resolved_parent != raw_parent
        ):
            reparented.append(ReparentedMessage(event_id, raw_parent, resolved_parent))
            repaired.append({**event, "parent": resolved_parent})
        else:
            repaired.append(dict(event))

    return repaired, equiv, collapsed, reparented


def _remap_sidecar_records(
    repaired: list[dict], collapsed_map: dict[str, str]
) -> tuple[list[dict], int, int]:
    if not collapsed_map:
        return repaired, 0, 0
    final_events: list[dict] = []
    remapped_record_count = 0
    remapped_field_count = 0
    for event in repaired:
        if is_message_event(event):
            final_events.append(event)
            continue
        remapped_event, field_count = _remap_non_message_record(event, collapsed_map)
        if field_count > 0:
            remapped_record_count += 1
            remapped_field_count += field_count
        final_events.append(remapped_event)
    return final_events, remapped_record_count, remapped_field_count


def stitch_duplicate_siblings(
    events: list[dict], *, source: str | None = None
) -> HistoryStitchResult:
    repaired, equivalence_map, collapsed, reparented = _fold_message_events(events)
    collapsed_map = {
        old_id: new_id for old_id, new_id in equivalence_map.items() if old_id != new_id
    }
    repaired, remapped_record_count, remapped_field_count = _remap_sidecar_records(
        repaired, collapsed_map
    )
    ensure_message_graph_integrity(repaired, source=source)

    return HistoryStitchResult(
        status="stitched" if collapsed else "clean",
        repaired_events=tuple(repaired),
        equivalence_map=equivalence_map,
        collapsed=tuple(collapsed),
        reparented=tuple(reparented),
        remapped_record_count=remapped_record_count,
        remapped_field_count=remapped_field_count,
    )


def create_backup(source_path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = source_path.with_name(f"{source_path.name}.bak.{stamp}")
    suffix = 1
    while candidate.exists():
        candidate = source_path.with_name(f"{source_path.name}.bak.{stamp}.{suffix}")
        suffix += 1
    shutil.copy2(source_path, candidate)
    return candidate


def rebuild_index_if_present(events_path: Path) -> bool:
    idx_path = Path(index_path_for(str(events_path)))
    meta_path = Path(f"{idx_path}.meta")
    if idx_path.exists() or meta_path.exists():
        rebuild_index(str(events_path), str(idx_path))
        return True
    return False


def stitch_events_file(
    events_path: Path,
    *,
    output_path: Path | None = None,
    in_place: bool = False,
    backup: bool = True,
) -> StitchFileOutcome:
    if in_place and output_path is not None:
        raise ValueError("choose only one of --in-place or --output")
    if not events_path.exists():
        raise FileNotFoundError(f"events file not found: {events_path}")

    events = read_jsonl_events(events_path)
    result = stitch_duplicate_siblings(events, source=str(events_path))

    if output_path is not None:
        write_jsonl_events_atomic(output_path, result.repaired_events)
        return StitchFileOutcome(result=result, source_path=events_path, output_path=output_path)

    if not in_place or result.status == "clean":
        return StitchFileOutcome(result=result, source_path=events_path)

    backup_path = create_backup(events_path) if backup else None
    write_jsonl_events_atomic(events_path, result.repaired_events)
    index_rebuilt = rebuild_index_if_present(events_path)

    return StitchFileOutcome(
        result=result,
        source_path=events_path,
        output_path=events_path,
        backup_path=backup_path,
        index_rebuilt=index_rebuilt,
    )
