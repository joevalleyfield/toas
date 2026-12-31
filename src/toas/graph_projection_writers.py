from __future__ import annotations

from typing import TypedDict, Unpack

from .graph_io_edges import append_nodes
from .graph_message_edges import has_reasoning_blocks, message_lineage

_COORDINATION_CHECKS = {
    "in_progress": lambda _p: True,
    "reached_barrier": lambda p: bool(p.get("evidence_refs") or p.get("operator_attested")),
    "blocked": lambda p: bool((p.get("needs") or p.get("blocked_by")) and not p.get("cohort_key")),
    "off_track": lambda p: bool(p.get("exception_reason") and not p.get("cohort_key")),
}


def _is_valid_coordination_state(payload: object) -> bool:
    if not isinstance(payload, dict):
        return False
    required = ("id", "procedure_id", "step_id", "subject_surface_id", "status", "summary")
    if not all(isinstance(payload.get(key), str) and payload[key] for key in required):
        return False
    check = _COORDINATION_CHECKS.get(payload["status"])
    return bool(check and check(payload))


class LlmCallOptions(TypedDict, total=False):
    response_model: str | None
    response_content: str | None
    response_tool_calls: list[dict] | None
    native_tool_advertisement: dict | None
    reasoning_content: str | None
    reasoning_items: object
    content_origin: str | None
    error: str | None
    error_class: str | None
    duration_ms: int | None
    usage: dict | None
    attempt: int | None
    max_attempts: int | None
    reasoning_retention: str | None
    transport_mode: str | None
    effort: str | None
    target: str | None
    endpoint_id: str | None
    endpoint_base_url: str | None
    api_protocol: str | None
    message_id: str | None
    transition_id: str | None
    tool_acceptance: object
    continuation: object
    recovery: object


class ConceptGraphProjectionOptions(TypedDict, total=False):
    artifact_path: str | None
    content_digest: str | None


def _apply_llm_call_response(
    payload: dict, options: LlmCallOptions, *, effective_retention: str
) -> None:
    response_content = options.get("response_content")
    response_tool_calls = options.get("response_tool_calls")
    reasoning_content = options.get("reasoning_content")
    reasoning_items = options.get("reasoning_items")
    if response_content is not None:
        response_payload: dict[str, object] = {"content": response_content}
        if effective_retention == "full" and reasoning_content is not None:
            response_payload["reasoning_content"] = reasoning_content
        response_payload["has_reasoning_blocks"] = has_reasoning_blocks(response_content)
        payload["response"] = response_payload
    if response_tool_calls is not None:
        payload.setdefault("response", {})["tool_calls"] = response_tool_calls
    if isinstance(reasoning_items, list) and reasoning_items and effective_retention == "full":
        payload.setdefault("response", {})["reasoning_items"] = reasoning_items
    if (reasoning_content is not None or bool(reasoning_items)) and effective_retention != "none":
        payload["response_has_reasoning_content"] = True


def _build_llm_call_payload(
    request_messages: list[dict],
    requested_model: str,
    trace_mode: str,
    options: LlmCallOptions,
) -> dict:
    payload: dict = {
        "requested_model": requested_model,
        "trace_mode": trace_mode,
        "input_count": len(request_messages),
    }
    if trace_mode == "full":
        payload["messages"] = request_messages
    for key in (
        "tool_acceptance",
        "continuation",
        "recovery",
        "native_tool_advertisement",
        "response_model",
    ):
        if (val := options.get(key)) is not None:
            payload[key] = val

    reasoning_retention = options.get("reasoning_retention")
    effective_retention = (
        reasoning_retention
        if reasoning_retention is not None
        else ("full" if trace_mode == "full" else "presence")
    )
    _apply_llm_call_response(payload, options, effective_retention=effective_retention)

    content_origin = options.get("content_origin")
    if isinstance(content_origin, str) and content_origin and content_origin != "answer":
        payload["response_content_origin"] = content_origin
    for key in ("error", "error_class", "usage", "message_id", "transition_id"):
        if (val := options.get(key)) is not None:
            payload[key] = val
    for key in ("duration_ms", "attempt", "max_attempts"):
        if isinstance((val := options.get(key)), int):
            payload[key] = val
    for key in (
        "transport_mode",
        "effort",
        "target",
        "endpoint_id",
        "endpoint_base_url",
        "api_protocol",
    ):
        val = options.get(key)
        if isinstance(val, str) and val and not (key == "effort" and val == "unset"):
            payload[key] = val
    return payload


def write_llm_call_record(
    path: str,
    *,
    request_messages: list[dict],
    requested_model: str,
    trace_mode: str = "minimal",
    **options: Unpack[LlmCallOptions],
) -> dict:
    record = {
        "kind": "llm_call",
        "payload": _build_llm_call_payload(request_messages, requested_model, trace_mode, options),
    }
    append_nodes(path, [record])
    return record


def _base_projection_payload(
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
    return payload


def write_compaction_projection_record(
    path: str,
    *,
    projection_message_id: str,
    source_message_ids: list[str],
    source_head_id: str | None,
    prompt_ref: str,
) -> dict:
    record = {
        "kind": "compaction_projection",
        "payload": _base_projection_payload(
            projection_message_id, source_message_ids, source_head_id, prompt_ref
        ),
    }
    append_nodes(path, [record])
    return record


def write_concept_graph_projection_record(
    path: str,
    *,
    projection_message_id: str,
    source_message_ids: list[str],
    source_head_id: str | None,
    prompt_ref: str,
    **options: Unpack[ConceptGraphProjectionOptions],
) -> dict:
    payload = _base_projection_payload(
        projection_message_id, source_message_ids, source_head_id, prompt_ref
    )
    for key in ("artifact_path", "content_digest"):
        val = options.get(key)
        if isinstance(val, str) and val:
            payload[key] = val
    record = {"kind": "concept_graph_projection", "payload": payload}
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


def coordination_state_records(events: list[dict]) -> list[dict]:
    return [
        event
        for event in events
        if event.get("kind") == "coordination_state"
        and _is_valid_coordination_state(event.get("payload"))
    ]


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
