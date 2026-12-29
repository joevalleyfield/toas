"""Step-level user, assistant, and result turn telemetry decoration helpers."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone

from ..config import OperatorConfig, SessionPolicy
from ..graph import format_short_message_id, message_id_for
from .token_estimation import compute_cumulative_tokens
from .turn_telemetry import (
    allocate_turn_handle,
    apply_turn_stamp,
    compute_human_dwell_ms,
    count_actual_turns,
    decorate_result_node,
    decorate_user_turn_node,
    extract_turn_id,
    format_result_hierarchical_id,
    format_turn_telemetry,
    is_actual_turn,
    is_human_user_turn,
    resolve_node_handle,
)

_ACTIVE_TELEMETRY_STYLES = {"compact", "inline", "comment"}


@dataclass(frozen=True)
class _TelemetryContext:
    style: str
    estimator: str
    prior_working: list[dict]
    prior_events: list[dict]
    session: SessionPolicy


def turn_handles(working: list[dict], session: SessionPolicy) -> Iterator[tuple[int, str]]:
    """Map actual turns to their stamped or allocated handles in transcript order."""
    partitioned = session.turn_namespace_mode in {"role_partitioned", "role"}
    counts = {"user": 0, "assistant": 0}
    for index, node in enumerate(working):
        if not is_actual_turn(node):
            continue
        role = "user" if node["role"] == "user" else "assistant"
        namespace = (
            session.turn_user_namespace
            if partitioned and role == "user"
            else session.turn_assistant_namespace
        )
        position = counts[role] if partitioned else sum(counts.values())
        counts[role] += 1
        stamped = {**(node.get("metadata") or {}), **node}
        handle = (
            stamped.get("turn_id")
            or stamped.get("handle")
            or extract_turn_id(stamped.get("marker"), stamped.get("telemetry_comment"))
        )
        yield (
            index,
            str(handle)
            if handle
            else allocate_turn_handle(position, namespace=namespace, role=role),
        )


def _build_telemetry_context(
    *,
    new_from_transcript: list[dict],
    working: list[dict],
    events: list[dict],
    config: OperatorConfig,
    style: str,
) -> _TelemetryContext:
    session_policy = getattr(config, "session", None)
    estimator = getattr(session_policy, "telemetry_token_estimator", "adaptive")
    new_node_ids = {id(n) for n in new_from_transcript}
    prior_working = [n for n in working if id(n) not in new_node_ids]
    prior_ids = {n.get("id") for n in prior_working if isinstance(n, dict) and n.get("id")}
    if not prior_working:
        prior_events = []
    elif prior_ids:
        prior_events = [
            e for e in events if isinstance(e, dict) and e.get("id") in prior_ids
        ] or list(prior_working)
    else:
        prior_events = list(events)
    return _TelemetryContext(
        style=style,
        estimator=estimator,
        prior_working=prior_working,
        prior_events=prior_events,
        session=config.session,
    )


def _latest_parent_id(prior_events: list[dict]) -> str | None:
    return next(
        (
            item["id"]
            for item in reversed(prior_events)
            if isinstance(item, dict)
            and "role" in item
            and "content" in item
            and isinstance(item.get("id"), str)
        ),
        None,
    )


def _predict_node_id(
    node: dict, current_parent_id: str | None, *, channel: str | None = None
) -> str:
    return (
        node["id"]
        if isinstance(node.get("id"), str)
        else message_id_for(
            parent=current_parent_id,
            role=str(node.get("role", "user")),
            content=str(node.get("content", "")),
            channel=channel,
        )
    )


def _known_message_ids(items: Iterable[dict]) -> list[str]:
    seen: list[str] = []
    for item in items:
        if isinstance(item, dict) and isinstance((eid := item.get("id")), str) and eid not in seen:
            seen.append(eid)
    return seen


def _decorate_user_turn_sequence(
    new_from_transcript: list[dict],
    *,
    ctx: _TelemetryContext,
    events: list[dict],
) -> None:
    cum_items = list(ctx.prior_events)
    handles = dict(turn_handles([*ctx.prior_working, *new_from_transcript], ctx.session))
    dwell_ms = compute_human_dwell_ms(ctx.prior_events)
    known_ids = _known_message_ids(events)
    current_parent_id = _latest_parent_id(ctx.prior_events)
    for index, node in enumerate(new_from_transcript, start=len(ctx.prior_working)):
        cum_items.append(node)
        current_parent_id = _predict_node_id(node, current_parent_id)
        if current_parent_id not in known_ids:
            known_ids.append(current_parent_id)
        if is_human_user_turn(node):
            decorate_user_turn_node(
                node,
                style=ctx.style,
                turn_id=handles[index],
                duration_ms=dwell_ms,
                tokens=compute_cumulative_tokens(cum_items, heuristic=ctx.estimator),
                node_hint=format_short_message_id(current_parent_id, known_ids),
            )


def decorate_user_telemetry(
    *,
    new_from_transcript: list[dict],
    working: list[dict],
    events: list[dict],
    config: OperatorConfig,
) -> list[dict]:
    """Attach compact/inline/comment turn telemetry to newly authored human user turns."""
    telemetry_style = getattr(getattr(config, "session", None), "telemetry_decorations", "off")
    if telemetry_style not in _ACTIVE_TELEMETRY_STYLES:
        return new_from_transcript

    ctx = _build_telemetry_context(
        new_from_transcript=new_from_transcript,
        working=working,
        events=events,
        config=config,
        style=telemetry_style,
    )
    _decorate_user_turn_sequence(new_from_transcript, ctx=ctx, events=events)
    return new_from_transcript


def decorate_assistant_telemetry(
    node: dict,
    *,
    plan_history: list[dict] | None = None,
    telemetry_scope: tuple[list[dict], str | None] | None = None,
    model_call: dict | None = None,
    config: OperatorConfig,
) -> dict:
    """Attach compact/inline/comment turn telemetry to a generated assistant node."""
    session_policy = getattr(config, "session", None)
    style = getattr(session_policy, "telemetry_decorations", "off")
    if style not in _ACTIVE_TELEMETRY_STYLES:
        return node

    history_items = list(
        telemetry_scope[0] if telemetry_scope is not None else (plan_history or [])
    )
    assistant = {**node, "role": "assistant"}
    turn_id = dict(turn_handles([*history_items, assistant], config.session))[len(history_items)]
    call = model_call if isinstance(model_call, dict) else {}
    tokens_count = compute_cumulative_tokens(
        history_items,
        node,
        heuristic=getattr(session_policy, "telemetry_token_estimator", "adaptive"),
        current_usage=call.get("usage"),
    )
    known_ids = _known_message_ids([*(plan_history or ()), *history_items])
    predicted_id = _predict_node_id(
        node,
        _latest_parent_id(history_items),
        channel=telemetry_scope[1] if telemetry_scope is not None else None,
    )
    if predicted_id not in known_ids:
        known_ids.append(predicted_id)
    telemetry = format_turn_telemetry(
        turn_id=turn_id,
        target=call.get("response_model") or call.get("requested_model"),
        duration_ms=call.get("duration_ms"),
        timestamp=datetime.now(timezone.utc),
        tokens=tokens_count,
        node_hint=format_short_message_id(predicted_id, known_ids),
        style=style,
    )
    if telemetry:
        node["turn_id"] = turn_id
        node["tokens"] = tokens_count
        apply_turn_stamp(node, style, telemetry, marker_prefix="## TOAS:ASSISTANT")
    return node


def _resolve_frontier_handle(
    frontier: dict | None, working: list[dict], session: SessionPolicy
) -> str:
    index = next(
        (i for i in range(len(working) - 1, -1, -1) if working[i] == frontier), len(working)
    )
    frontier_prefix = working[: index + 1]
    if handle := dict(turn_handles(frontier_prefix, session)).get(index):
        return handle
    frontier_idx = count_actual_turns(frontier_prefix) - 1
    return resolve_node_handle(frontier, max(0, frontier_idx))


def decorate_result_telemetry(
    *,
    new_from_transcript: list[dict],
    consequences: list[dict],
    frontier: dict | None,
    working: list[dict],
    events: list[dict],
    config: OperatorConfig,
) -> list[dict]:
    """Attach hierarchical IDs and token telemetry to emitted result nodes."""
    telemetry_style = getattr(getattr(config, "session", None), "telemetry_decorations", "off")
    if telemetry_style not in _ACTIVE_TELEMETRY_STYLES:
        return consequences

    result_nodes = [node for node in consequences if node.get("role") == "result"]
    if not result_nodes:
        return consequences

    ctx = _build_telemetry_context(
        new_from_transcript=new_from_transcript,
        working=working,
        events=events,
        config=config,
        style=telemetry_style,
    )
    cum_items = [*ctx.prior_events, *new_from_transcript]
    parent_handle = _resolve_frontier_handle(frontier, working, config.session)
    for op_idx, node in enumerate(result_nodes, start=1):
        cum_items.append(node)
        decorate_result_node(
            node,
            style=telemetry_style,
            turn_id=node.get("_source_turn_id")
            or format_result_hierarchical_id(
                parent_handle, plan_index=node.get("plan_index", 1), op_index=op_idx
            ),
            tokens=compute_cumulative_tokens(cum_items, heuristic=ctx.estimator),
        )
    return consequences
