from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from ..projection_selection import exact_projection_anchor
from .rendering_edges import render_transcript_blocks
from .state_step import parse_state_turn, state_batch_operation_id, state_batch_result_nodes

_SETTLED = {"completed", "failed", "cancelled", "indeterminate"}


def recover_state_batch_attempt(
    events_path: Path,
    source_tokens: list[str] | None,
    anchor_id: str,
    attempt: str,
) -> str:
    if re.fullmatch(r"attempt[1-9][0-9]*", attempt) is None:
        raise SystemExit("transcript --attempt requires an ordinal such as attempt1")
    events, local_id = exact_projection_anchor(
        events_path, source_tokens=source_tokens, anchor_id=anchor_id
    )
    state = next(
        row for row in events if row.get("id") == local_id and "role" in row and "content" in row
    )
    if state["role"] not in {"state", "state-diff"}:
        raise SystemExit(f"transcript --attempt anchor is not a state: {anchor_id}")
    try:
        plan = parse_state_turn(state).get("pending_tools")
    except ValueError as exc:
        raise SystemExit(f"transcript --attempt cannot parse state {anchor_id}: {exc}") from exc
    if not plan:
        raise SystemExit(f"transcript --attempt anchor has no pending batch: {anchor_id}")

    by_handle: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    started: dict[str, int] = {}
    for position, row in enumerate(events):
        if row.get("kind") not in {"state_transition", "state_tool_result"}:
            continue
        handle = row.get("transition_id")
        if not isinstance(handle, str) or not handle:
            raise SystemExit("transcript --attempt encountered an invalid execution handle")
        by_handle[handle].append((position, row))
        if row["kind"] == "state_transition" and row.get("status") == "running":
            started.setdefault(handle, position)
    attempts = _matching_attempts(by_handle, started, local_id, plan)
    handle = next(
        (handle for number, handle in enumerate(attempts, 1) if f"attempt{number}" == attempt), None
    )
    if handle is None:
        raise SystemExit(f"transcript --attempt {attempt} is out of range at {anchor_id}")
    outcomes = _recorded_outcomes(by_handle[handle], started[handle], plan, attempt)
    nodes = state_batch_result_nodes(handle, outcomes)
    return render_transcript_blocks(nodes).strip() + "\n"


def _matching_attempts(
    by_handle: dict[str, list[tuple[int, dict]]],
    started: dict[str, int],
    anchor: str,
    plan: list[dict],
) -> list[str]:
    matching = set()
    for handle, entries in by_handle.items():
        transitions = [(pos, row) for pos, row in entries if row["kind"] == "state_transition"]
        running_anchors = {
            row["message_id"]
            for _, row in transitions
            if row.get("status") == "running" and "message_id" in row
        }
        proposals = [
            (pos, row)
            for pos, row in transitions
            if row.get("status") == "pending" and row.get("source") != "user"
        ]
        pending_anchor = any(row.get("message_id") == anchor for _, row in proposals)
        if anchor not in running_anchors and (running_anchors or not pending_anchor):
            continue
        start = started.get(handle)
        if start is None:
            # Cancellation can discard a proposal before any running record.
            if any(
                row["kind"] == "state_tool_result" or row.get("status") in _SETTLED - {"cancelled"}
                for _, row in entries
            ):
                raise SystemExit(f"transcript --attempt missing running record for {handle}")
            continue
        if (
            len(running_anchors) > 1
            or not proposals
            or any(pos >= start or row.get("tool_calls") != plan for pos, row in proposals)
        ):
            raise SystemExit(
                f"transcript --attempt conflicting or missing pending plan for {handle}"
            )
        matching.add(handle)
    return [handle for handle in started if handle in matching]


def _recorded_outcomes(
    entries: list[tuple[int, dict]],
    start: int,
    plan: list[dict],
    attempt: str,
) -> list[dict]:
    terminals = [
        (pos, row["status"])
        for pos, row in entries
        if row["kind"] == "state_transition" and row.get("status") in _SETTLED
    ]
    if not terminals:
        raise SystemExit(f"transcript --attempt {attempt} has no terminal record")
    first_terminal, status = terminals[0]
    if first_terminal <= start or any(other_status != status for _, other_status in terminals):
        raise SystemExit(f"transcript --attempt {attempt} has conflicting terminal records")

    outcomes: dict[int, dict] = {}
    for position, row in entries:
        if row["kind"] != "state_tool_result":
            continue
        index = row.get("index")
        if (
            type(index) is not int
            or not (0 <= index < len(plan))
            or index in outcomes
            or not (start < position < first_terminal)
            or row.get("status") not in _SETTLED
            or not isinstance(row.get("tool_name"), str)
        ):
            raise SystemExit(f"transcript --attempt {attempt} has conflicting recorded outcomes")
        if row.get("operation_id") != state_batch_operation_id(plan[index]):
            raise SystemExit(
                f"transcript --attempt {attempt} has missing or conflicting operation IDs"
            )
        outcomes[index] = row
    if not outcomes:
        raise SystemExit(f"transcript --attempt {attempt} has no recorded outcomes")
    return [outcomes[index] for index in sorted(outcomes)]
