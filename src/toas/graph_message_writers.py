from __future__ import annotations

import json
from pathlib import Path

from .graph_index_edges import append_index_records, index_path_for, refresh_index_meta
from .graph_io_edges import read_log, utc_epoch_seconds
from .graph_journal_lock_edges import journal_write_lock
from .graph_message_edges import (
    _VIRTUAL_ROOT_SENTINEL_ID,
    _default_parent,
    _lineage,
    list_heads,
    message_channel,
    message_event_map,
    message_events,
    message_id_for,
)
from .transcript import _lcp


def _build_node_metadata(node: dict) -> dict:
    metadata = dict(node.get("metadata", {}))
    for key in ("marker", "telemetry_comment", "duration_ms", "tokens"):
        if key in node and key not in metadata:
            metadata[key] = node[key]
    return metadata


def _resolve_node_parent(
    node: dict,
    channel: str | None,
    prior_events: list[dict],
    resolved: list[dict],
) -> str | None:
    if "parent" in node:
        return node["parent"]
    if channel is None:
        return _default_parent(prior_events + resolved)
    if resolved and message_channel(resolved[-1]) == channel:
        return resolved[-1]["id"]
    raise ValueError("first channel turn in a batch requires an explicit parent")


def _materialize_message_node(
    node: dict,
    *,
    prior_events: list[dict],
    resolved: list[dict],
    existing_by_id: dict[str, dict],
    timestamp_fn,
) -> tuple[dict, bool]:
    channel = message_channel(node)
    parent = _resolve_node_parent(node, channel, prior_events, resolved)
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
        return existing_by_id[node_id], False
    event: dict = {
        "id": node_id,
        "parent": parent,
        "role": node["role"],
        "content": node["content"],
        "metadata": _build_node_metadata(node),
        "timestamp": node.get("timestamp", timestamp_fn()),
    }
    for key in ("turn_id", "provenance"):
        if key in node:
            event[key] = node[key]
    existing_by_id[node_id] = event
    return event, True


def _flush_written_messages(path: str, existing_count: int, to_write: list[dict]) -> None:
    encoded_lines = [
        json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n" for event in to_write
    ]
    try:
        pos = Path(path).stat().st_size
    except FileNotFoundError:
        pos = 0
    index_records: list[tuple[int, int, str]] = []
    for idx, (event, line) in enumerate(zip(to_write, encoded_lines, strict=False)):
        index_records.append((existing_count + idx, pos, event["id"]))
        pos += len(line)
    with open(path, "ab") as f:
        for line in encoded_lines:
            f.write(line)
    index_path = index_path_for(path)
    append_index_records(index_path, index_records)
    refresh_index_meta(path, index_path)


def write_message_events(
    path: str, nodes: list[dict], *, timestamp_fn=utc_epoch_seconds
) -> list[dict]:
    if not nodes:
        return []

    with journal_write_lock(path):
        events = read_log(path)
        existing_by_id = {
            event["id"]: event
            for event in message_events(events)
            if isinstance(event.get("id"), str)
        }
        resolved: list[dict] = []
        to_write: list[dict] = []
        for node in nodes:
            event, is_new = _materialize_message_node(
                node,
                prior_events=events,
                resolved=resolved,
                existing_by_id=existing_by_id,
                timestamp_fn=timestamp_fn,
            )
            resolved.append(event)
            if is_new:
                to_write.append(event)

        if to_write:
            _flush_written_messages(path, len(events), to_write)

    return resolved


def _resolve_channel_base_head(
    events: list[dict],
    *,
    channel: str,
    kind: str,
    main_head_id: str | None,
    continue_from: str | None,
) -> str | None:
    heads = list_heads(events, channel=channel)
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
        return continue_from
    if heads:
        raise ValueError(f"channel already exists: {channel}")
    if main_head_id is not None:
        main_head = message_event_map(events).get(main_head_id)
        if main_head is None or message_channel(main_head) is not None:
            raise ValueError(f"main head not found: {main_head_id}")
    return main_head_id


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
        head_id = _resolve_channel_base_head(
            events,
            channel=channel,
            kind=kind,
            main_head_id=main_head_id,
            continue_from=continue_from,
        )
        lineage = _lineage(events, head_id=head_id) if head_id is not None else []
        prefix = _lcp(projected_turns, lineage)
        nodes = [
            {
                "role": t["role"],
                "content": t["content"],
                "metadata": {"channel": channel, "channel_kind": kind},
            }
            for t in projected_turns[prefix:]
        ]
        if nodes:
            nodes[0]["parent"] = lineage[prefix - 1]["id"] if prefix else _VIRTUAL_ROOT_SENTINEL_ID
        return write_message_events(path, nodes)
