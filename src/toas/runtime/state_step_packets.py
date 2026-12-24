"""State-step packet projection, multi-state sequence packets, and request preview."""

from __future__ import annotations

import copy
import functools
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import read_log
from .state_step_artifacts import _apply_captured_artifacts_from_records
from .state_step_format import parse_state_turn, partition_state_transcript
from .state_step_lineage import reconcile_state_lineage
from .state_step_observations import (
    _compound_observation,
    _latest_pending,
    _sanitize_projected_tool_outcomes,
    _user_result_sections,
)
from .state_step_references import StateReferences, _expand_report_references
from .state_step_templates import (
    default_protocol,
    find_state_turn_index_by_label,
    resolve_state_turn_protocol,
)


def with_ephemeral_turns(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Run a packet or step function inside an active single-turn ephemeral context."""

    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
        from ..tools_cluster.rendering import active_single_turn_ephemeral

        with active_single_turn_ephemeral(True):
            return fn(*args, **kwargs)

    return _wrapped


def _scope_records_to_lineage(
    records: list[dict[str, Any]],
    *,
    state_message_id: str | None,
    turns: list[dict[str, Any]] | None,
    state_index: int | None,
    has_suffix_results: bool,
) -> list[dict[str, Any]]:
    resolved_head_id = state_message_id
    if resolved_head_id is None and turns is not None and state_index is not None:
        reconciliation = reconcile_state_lineage(
            events=records,
            transcript_turns=turns,
            state_index=state_index,
        )
        resolved_head_id = reconciliation.state_message_id or reconciliation.anchored_head_id
    if resolved_head_id is None:
        return records

    from ..graph import message_lineage

    lineage = message_lineage(records, head_id=resolved_head_id)
    lineage_msg_ids = {m["id"] for m in lineage if isinstance(m.get("id"), str)}
    if not lineage_msg_ids:
        return records
    allowed_anchor_ids = (
        lineage_msg_ids if has_suffix_results else (lineage_msg_ids - {resolved_head_id})
    )
    lineage_transition_ids = {
        r["transition_id"]
        for r in records
        if r.get("kind") == "state_transition"
        and r.get("message_id") in allowed_anchor_ids
        and isinstance(r.get("transition_id"), str)
    }
    return [
        r
        for r in records
        if ("role" in r and "content" in r and r.get("id") in lineage_msg_ids)
        or r.get("transition_id") in lineage_transition_ids
        or r.get("message_id") in allowed_anchor_ids
        or r.get("related_to") in allowed_anchor_ids
    ]


def _is_stale_pending(
    pending: dict[str, Any],
    records: list[dict[str, Any]],
    *,
    session_text: str | None = None,
    pending_tool_calls: list[dict[str, Any]] | None = None,
    infer_from: str | None = None,
) -> bool:
    """Return True if a pending transition is stale or overtaken by transcript state."""
    if infer_from is not None or pending_tool_calls == []:
        return True

    pending_id = pending.get("transition_id")
    pending_idx = next(
        (
            i
            for i, r in enumerate(records)
            if r.get("kind") == "state_transition" and r.get("transition_id") == pending_id
        ),
        -1,
    )
    if pending_idx >= 0 and any(
        r.get("kind") == "state_snapshot" and str(r.get("transition_id", "")).startswith("seed_")
        for r in records[pending_idx + 1 :]
    ):
        return True

    if session_text is not None:
        if pending_tool_calls is not None:
            return pending.get("tool_calls") != pending_tool_calls
        try:
            _prefix, active_turn, _suffix = partition_state_transcript(session_text)
            parsed = parse_state_turn(active_turn)
            return parsed.get("turn_type") == "state" and "pending_tools" not in parsed
        except Exception:
            return False

    return False


@dataclass(frozen=True)
class StatePacketRequest:
    events_path: str | Path
    state: dict[str, Any]
    observation: Any = None
    instructions: str | None = None
    protocol: dict[str, Any] | str | None = None
    session_text: str | None = None
    state_message_id: str | None = None


def _parse_session_packet_context(
    session_text: str | None,
    target_protocol: Any,
) -> tuple[list[dict[str, Any]] | None, int | None, bool, Any]:
    if not session_text:
        return None, None, True, target_protocol
    from ..transcript import parse_transcript

    try:
        turns = parse_transcript(session_text)
        prefix, state_turn, suffix_turns = partition_state_transcript(turns)
        state_index = len(prefix)
        has_suffix_results = bool(_user_result_sections(suffix_turns))
        parsed_state = parse_state_turn(state_turn)
        if target_protocol is None:
            if "protocol" in parsed_state:
                target_protocol = parsed_state["protocol"]
            elif "instructions" in parsed_state:
                target_protocol = {"instructions": parsed_state["instructions"]}
        return turns, state_index, has_suffix_results, target_protocol
    except Exception:
        return None, None, True, target_protocol


@with_ephemeral_turns
def build_state_step_packet_from_request(req: StatePacketRequest) -> dict[str, Any]:
    """Build the shared state-only packet used by preview and inference."""
    records = read_log(str(req.events_path))
    turns, state_index, has_suffix_results, target_protocol = _parse_session_packet_context(
        req.session_text,
        req.protocol,
    )
    scoped_records = _scope_records_to_lineage(
        records,
        state_message_id=req.state_message_id,
        turns=turns,
        state_index=state_index,
        has_suffix_results=has_suffix_results,
    )
    protocol_turns = (
        [
            *turns,
            *[
                {**r, "marker": r.get("marker") or (r.get("metadata") or {}).get("marker")}
                for r in scoped_records
                if "role" in r and "content" in r
            ],
        ]
        if turns is not None
        else None
    )
    resolved_protocol = resolve_state_turn_protocol(target_protocol, turns=protocol_turns)
    if req.instructions is not None:
        resolved_protocol = copy.deepcopy(resolved_protocol)
        resolved_protocol["instructions"] = req.instructions

    compound = _compound_observation(scoped_records, req.observation, session_text=req.session_text)
    state = _apply_captured_artifacts_from_records(scoped_records, req.state)
    references = StateReferences.from_sources(req.events_path, scoped_records, req.session_text)
    compound = references.expand(compound)
    state = references.expand(state)

    if isinstance(compound, dict) and "tool_outcomes" in compound:
        compound = dict(compound)
        compound["tool_outcomes"] = _sanitize_projected_tool_outcomes(compound["tool_outcomes"])

    return {
        "instructions": resolved_protocol["instructions"],
        "schema": resolved_protocol["schema"],
        "tools": resolved_protocol["tools"],
        "state": state,
        "observation": compound,
    }


@dataclass(frozen=True)
class MultiStateSequenceRequest:
    events_path: str | Path
    state: dict[str, Any]
    turns: list[dict[str, Any]]
    start_index: int
    instructions: str | None = None
    protocol: dict[str, Any] | str | None = None
    session_text: str | None = None


def _format_sequence_system_content(resolved_protocol: dict[str, Any]) -> str:
    system_instructions = resolved_protocol["instructions"]
    tool_defs = resolved_protocol.get("tools", {}).get("definitions", [])
    schema = resolved_protocol.get("schema", {})
    schema_block = (
        f"Return one JSON object matching schema:\n{json.dumps(schema, indent=2)}"
        if schema != default_protocol()["schema"]
        else (
            "Return one JSON object with these fields:\n"
            "- state_patch: an object containing changes to the current state. Use null to remove a key.\n"
            "- tool_calls: an array of batch tool calls, each with tool_name and args matching tool argument definitions and type signatures. Use empty array when no tools are needed.\n"
            "- outcome: optional; use continue or complete.\n"
            "- report: optional; user-facing summary or direct answer to the user's goal."
        )
    )
    tools_block = f"Available tools, argument definitions, and type signatures:\n{json.dumps(tool_defs, indent=2)}"
    return f"{system_instructions}\n\n{schema_block}\n\n{tools_block}"


def _project_sequence_messages(
    selected_turns: list[dict[str, Any]],
    system_content: str,
) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = [{"role": "system", "content": system_content}]
    for turn in selected_turns:
        role = turn.get("role")
        content = str(turn.get("content", "")).strip()
        if role in {"state", "state-diff"}:
            marker = turn.get("marker")
            if not marker:
                snum = parse_state_turn(turn).get("state_number", 1)
                srole = "STATE-DIFF" if role == "state-diff" else "STATE"
                marker = f"## TOAS:{srole}/{snum}"
            messages.append({"role": "assistant", "content": f"{marker}\n\n{content}".strip()})
        elif role in {"user", "control"}:
            user_content = content or "Advance state from the preceding context."
            if messages and messages[-1]["role"] == "user":
                messages[-1]["content"] += f"\n\n{user_content}"
            else:
                messages.append({"role": "user", "content": user_content})
    return messages


@with_ephemeral_turns
def build_multi_state_sequence_packet_from_request(
    req: MultiStateSequenceRequest,
) -> dict[str, Any]:
    """Build model-facing sequence projection from start_index through the transcript frontier."""
    state_index = next(
        (
            index
            for index in range(len(req.turns) - 1, -1, -1)
            if req.turns[index].get("role") in {"state", "state-diff"}
        ),
        None,
    )
    target_proto = (
        req.turns[state_index] if req.protocol is None and state_index is not None else req.protocol
    )
    resolved_protocol = resolve_state_turn_protocol(target_proto, turns=req.turns)
    if req.instructions is not None:
        resolved_protocol = copy.deepcopy(resolved_protocol)
        resolved_protocol["instructions"] = req.instructions

    system_content = _format_sequence_system_content(resolved_protocol)
    messages = _project_sequence_messages(req.turns[req.start_index :], system_content)

    records = read_log(str(req.events_path)) if Path(req.events_path).exists() else []
    # Explicit sequence inference may reference results from the selected state itself.
    records = _scope_records_to_lineage(
        records,
        state_message_id=None,
        turns=req.turns,
        state_index=state_index,
        has_suffix_results=True,
    )
    references = StateReferences.from_sources(req.events_path, records, req.session_text)
    return {
        "instructions": resolved_protocol["instructions"],
        "schema": resolved_protocol.get("schema", {}),
        "tools": resolved_protocol.get("tools", {}),
        "state": references.expand(req.state),
        "request_messages": references.expand(messages),
    }


@dataclass(frozen=True)
class StatePreviewRequest:
    events_path: str | Path
    state: dict[str, Any]
    observation: Any = None
    instructions: str | None = None
    protocol: dict[str, Any] | str | None = None
    session_text: str | None = None
    infer_from: str | None = None
    transcript_turns: list[dict[str, Any]] | None = None
    pending_tool_calls: list[dict[str, Any]] | None = None
    state_message_id: str | None = None


def _terminal_preview_result(
    records: list[dict[str, Any]],
    state: dict[str, Any],
    events_path: str | Path,
) -> dict[str, Any] | None:
    transitions = [record for record in records if record.get("kind") == "state_transition"]
    if not transitions:
        return None
    latest = transitions[-1]
    if not (
        latest.get("outcome") == "complete"
        and latest.get("status") == "completed"
        and state == latest.get("state_after")
    ):
        return None
    term_res: dict[str, Any] = {"phase": "terminal", "status": "completed"}
    if latest.get("report"):
        term_res["report"] = _expand_report_references(latest["report"], records, Path(events_path))
    return term_res


@with_ephemeral_turns
def preview_state_request_from_spec(req: StatePreviewRequest) -> dict[str, Any]:
    """Return the request messages step would send, without generation or writes."""
    records = read_log(str(req.events_path))
    if (terminal := _terminal_preview_result(records, req.state, req.events_path)) is not None:
        return terminal
    if req.infer_from is not None and req.transcript_turns:
        start_idx = find_state_turn_index_by_label(req.transcript_turns, req.infer_from)
        packet = build_multi_state_sequence_packet_from_request(
            MultiStateSequenceRequest(
                events_path=req.events_path,
                state=req.state,
                turns=req.transcript_turns,
                start_index=start_idx,
                instructions=req.instructions,
                protocol=req.protocol,
                session_text=req.session_text,
            )
        )
        return {"phase": "infer", "request_messages": packet["request_messages"]}
    pending = _latest_pending(records)
    if pending is not None and _is_stale_pending(
        pending,
        records,
        session_text=req.session_text,
        pending_tool_calls=req.pending_tool_calls,
        infer_from=req.infer_from,
    ):
        pending = None
    if pending is not None:
        return {
            "phase": "execute_batch",
            "status": pending.get("status"),
            "transition_id": pending.get("transition_id"),
        }
    if req.pending_tool_calls and req.infer_from is None:
        return {"phase": "execute_batch", "status": "pending", "transition_id": None}
    packet = build_state_step_packet_from_request(
        StatePacketRequest(
            events_path=req.events_path,
            state=req.state,
            observation=req.observation,
            instructions=req.instructions,
            protocol=req.protocol,
            session_text=req.session_text,
            state_message_id=req.state_message_id,
        )
    )
    return {
        "phase": "infer",
        "request_messages": [{"role": "user", "content": json.dumps(packet, ensure_ascii=False)}],
    }
