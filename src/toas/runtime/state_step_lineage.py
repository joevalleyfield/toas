"""Branch-lineage reconciliation, turn materialization, and state episode closing."""

from __future__ import annotations

import re
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import append_state_step_records, read_log
from ..graph import state_step_records as _state_step_records
from ..graph_message_edges import message_channel
from .state_step_format import parse_state_turn
from .state_step_templates import _merge_patch


@dataclass
class StateLineageReconciliation:
    best_head_id: str | None
    lineage: list[dict[str, Any]]
    lcp: int
    unmaterialized_turns: list[dict[str, Any]]
    parent_id: str | None
    anchored_head_id: str | None = None
    state_message_id: str | None = None


def _extract_explicit_state_anchor(turn: dict[str, Any]) -> tuple[str | None, bool]:
    """Return (anchor_ref, is_explicit_anchor) if a state turn specifies protocol.anchor, an ID marker, or protocol.ref."""
    marker = turn.get("marker")
    if isinstance(marker, str) and (marker_match := re.search(r"\[(m_[a-z0-9*]+)\]", marker)):
        return marker_match.group(1), True
    try:
        parsed = parse_state_turn(turn)
    except ValueError:
        return None, False
    protocol = parsed.get("protocol")
    if isinstance(protocol, dict):
        if isinstance(protocol.get("anchor"), str) and protocol["anchor"].strip():
            return protocol["anchor"].strip(), True
        if isinstance(protocol.get("ref"), str) and protocol["ref"].strip():
            return protocol["ref"].strip(), False
    return None, False


def _resolve_explicit_anchor_lineage(
    *,
    events: list[dict[str, Any]],
    transcript_turns: list[dict[str, Any]],
    state_index: int,
    anchor_ref: str,
    is_explicit_anchor: bool,
) -> StateLineageReconciliation | None:
    from ..graph import message_lineage, resolve_message_id_matches

    matches = resolve_message_id_matches(events, anchor_ref)
    if not matches:
        if is_explicit_anchor:
            raise ValueError(f"explicit state anchor {anchor_ref!r} not found in events")
        return None
    if len(matches) > 1:
        raise ValueError(
            f"ambiguous explicit state anchor {anchor_ref!r} ({', '.join(sorted(matches))})"
        )
    anchor_id = matches[0]
    lineage = message_lineage(events, head_id=anchor_id)
    target_turn = transcript_turns[state_index]
    anchor_node = lineage[-1] if lineage else None
    if (
        anchor_node is not None
        and anchor_node.get("role") == target_turn.get("role")
        and anchor_node.get("content") == target_turn.get("content")
    ):
        return StateLineageReconciliation(
            best_head_id=anchor_id,
            lineage=lineage,
            lcp=0,
            unmaterialized_turns=[],
            parent_id=anchor_node.get("parent"),
            anchored_head_id=anchor_id,
            state_message_id=anchor_id,
        )
    return StateLineageReconciliation(
        best_head_id=anchor_id,
        lineage=lineage,
        lcp=0,
        unmaterialized_turns=transcript_turns[: state_index + 1],
        parent_id=anchor_id,
        anchored_head_id=anchor_id,
        state_message_id=None,
    )


def _select_best_lineage(
    events: list[dict[str, Any]],
    transcript_turns: list[dict[str, Any]],
) -> tuple[str | None, int, list[dict[str, Any]]]:
    from ..graph import list_heads, message_lineage
    from ..transcript import _lcp

    candidates: list[str | None] = [None]
    for head in list_heads(events):
        head_id = head.get("id")
        if isinstance(head_id, str) and head_id not in candidates:
            candidates.append(head_id)

    best_head: str | None = None
    best_lcp = -1
    best_len = -1
    best_lineage: list[dict[str, Any]] = []

    for head_id in candidates:
        lineage = message_lineage(events, head_id=head_id)
        log = [
            {"role": event["role"], "content": event["content"], "id": event.get("id")}
            for event in lineage
        ]
        lcp = _lcp(transcript_turns, log)
        if lcp > best_lcp or (lcp == best_lcp and len(log) > best_len):
            best_head = head_id
            best_lcp = lcp
            best_len = len(log)
            best_lineage = lineage

    return best_head, max(0, best_lcp), best_lineage


def reconcile_state_lineage(
    *,
    events: list[dict[str, Any]],
    transcript_turns: list[dict[str, Any]],
    state_index: int,
) -> StateLineageReconciliation:
    """Reconcile parsed transcript turns against heads and message lineage."""
    best_head, effective_lcp, best_lineage = _select_best_lineage(events, transcript_turns)
    if effective_lcp == 0 and 0 <= state_index < len(transcript_turns):
        anchor_ref, is_explicit_anchor = _extract_explicit_state_anchor(
            transcript_turns[state_index]
        )
        if anchor_ref is not None:
            anchored = _resolve_explicit_anchor_lineage(
                events=events,
                transcript_turns=transcript_turns,
                state_index=state_index,
                anchor_ref=anchor_ref,
                is_explicit_anchor=is_explicit_anchor,
            )
            if anchored is not None:
                return anchored

    if effective_lcp <= state_index:
        unmaterialized = transcript_turns[effective_lcp : state_index + 1]
        parent_id = (
            best_lineage[effective_lcp - 1]["id"]
            if effective_lcp > 0 and effective_lcp - 1 < len(best_lineage)
            else None
        )
        state_message_id = None
    else:
        unmaterialized = []
        parent_id = best_lineage[state_index]["id"] if state_index < len(best_lineage) else None
        state_message_id = parent_id

    return StateLineageReconciliation(
        best_head_id=best_head,
        lineage=best_lineage,
        lcp=effective_lcp,
        unmaterialized_turns=unmaterialized,
        parent_id=parent_id,
        state_message_id=state_message_id,
    )


def materialize_state_turns(
    *,
    events_path: Path | str,
    unmaterialized_turns: list[dict[str, Any]],
    parent_id: str | None,
) -> list[dict[str, Any]]:
    """Persist unmaterialized state or surrounding turns as durable message events."""
    from ..graph import write_message_events

    if not unmaterialized_turns:
        return []

    to_persist = []
    first = True
    for turn in unmaterialized_turns:
        node: dict[str, Any] = {
            "role": turn.get("role", "state"),
            "content": turn.get("content", ""),
        }
        if first:
            node["parent"] = parent_id
            first = False
        metadata = dict(turn.get("metadata", {}))
        if turn.get("marker"):
            metadata["marker"] = turn["marker"]
        if metadata:
            node["metadata"] = metadata
        to_persist.append(node)

    return write_message_events(str(events_path), to_persist)


def ensure_initial_state_snapshot(
    events_path: Path,
    parsed_turn: dict[str, Any],
    message_id: str | None,
) -> None:
    if parsed_turn.get("state_number", 1) != 1 or not message_id:
        return
    state = parsed_turn["state"]
    snapshots = [
        row for row in _state_step_records(str(events_path)) if row.get("kind") == "state_snapshot"
    ]
    if any(
        row.get("message_id") == message_id
        or (row.get("message_id") is None and row.get("state") == state)
        for row in snapshots
    ):
        return
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_snapshot",
                "transition_id": f"seed_{message_id}",
                "state": state,
                "message_id": message_id,
            }
        ],
    )


def _find_existing_handoff(events: list[dict[str, Any]], parent: str | None) -> str | None:
    return next(
        (
            event["content"]
            for event in events
            if (
                event.get("parent") == parent
                and event.get("role") == "assistant"
                and message_channel(event) is None
                and isinstance(metadata := event.get("metadata"), dict)
                and metadata.get("state_episode_handoff") is True
            )
        ),
        None,
    )


def _build_episode_handoff_text(
    events_path: Path,
    events: list[dict[str, Any]],
    *,
    alignment: StateLineageReconciliation,
    state_index: int,
    parsed_turn: dict[str, Any],
) -> str:
    if parsed_turn["turn_type"] == "state":
        current_state = parsed_turn["state"]
    else:
        snapshot = find_lineage_state_snapshot(
            events_path=events_path,
            events=events,
            lineage=alignment.lineage[: min(state_index, alignment.lcp)],
        )
        if snapshot is None:
            raise ValueError("state-diff turn has no earlier accepted state snapshot")
        current_state = _merge_patch(snapshot["state"], parsed_turn["state_patch"])
    summary = [
        f"{label}: {current_state[key]}"
        for key, label in (("goal", "Goal"), ("progress", "Progress"))
        if current_state.get(key)
    ]
    report = parsed_turn.get("report")
    handoff = str(report).strip() if report else "\n".join(summary)
    return handoff or "[State episode closed]"


def close_state_episode(
    *,
    events_path: Path,
    turns: list[dict[str, Any]],
    state_index: int,
    parsed_turn: dict[str, Any],
    preview: bool,
) -> str:
    """Align the authored exit and reuse its handoff under the journal lock."""
    from ..graph import journal_write_lock

    with nullcontext() if preview else journal_write_lock(events_path):
        events = read_log(str(events_path))
        alignment = reconcile_state_lineage(
            events=events,
            transcript_turns=turns,
            state_index=len(turns) - 1,
        )
        remaining = alignment.unmaterialized_turns
        parent = alignment.parent_id
        if not remaining and (existing := _find_existing_handoff(events, parent)) is not None:
            return existing

        handoff = _build_episode_handoff_text(
            events_path,
            events,
            alignment=alignment,
            state_index=state_index,
            parsed_turn=parsed_turn,
        )
        if preview:
            return handoff

        if parsed_turn["turn_type"] == "state":
            prefix_length = max(0, state_index + 1 - alignment.lcp)
            if prefix_length:
                prefix = materialize_state_turns(
                    events_path=events_path,
                    unmaterialized_turns=remaining[:prefix_length],
                    parent_id=parent,
                )
                parent = message_id = prefix[-1]["id"]
                remaining = remaining[prefix_length:]
            else:
                message_id = alignment.lineage[state_index]["id"]
            ensure_initial_state_snapshot(events_path, parsed_turn, message_id)

        materialize_state_turns(
            events_path=events_path,
            parent_id=parent,
            unmaterialized_turns=[
                *remaining,
                {
                    "role": "assistant",
                    "content": handoff,
                    "metadata": {"state_episode_handoff": True},
                },
            ],
        )
        return handoff


def find_lineage_state_snapshot(
    *,
    events_path: Path | str | None = None,
    events: list[dict[str, Any]] | None = None,
    lineage: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Find the state snapshot corresponding to the active lineage branch, falling back to latest."""
    all_events = (
        events if events is not None else (read_log(str(events_path)) if events_path else [])
    )
    records = (
        _state_step_records(str(events_path))
        if events_path and Path(events_path).exists()
        else [
            e
            for e in all_events
            if e.get("kind")
            in {
                "state_transition",
                "state_diff",
                "state_snapshot",
                "state_observation",
                "state_tool_request",
                "state_tool_result",
                "state_projection_selection",
                "state_key_designation",
            }
        ]
    )
    snapshots = [r for r in records if r.get("kind") == "state_snapshot"]
    if not snapshots:
        return None

    if lineage:
        lineage_msg_ids = [
            msg["id"]
            for msg in lineage
            if isinstance(msg, dict) and msg.get("role") in {"state", "state-diff"} and "id" in msg
        ]
        for msg_id in reversed(lineage_msg_ids):
            for snapshot in reversed(snapshots):
                if snapshot.get("message_id") == msg_id:
                    return snapshot

    return snapshots[-1]
