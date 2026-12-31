from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .graph_message_edges import _lineage, _lineage_position_map
from .transcript import render_transcript


def _summarize_message_event(event: dict) -> str:
    first_line = event["content"].splitlines()[0] if event["content"] else ""
    annotations: list[str] = []
    metadata = event.get("metadata")
    if isinstance(metadata, dict):
        for meta_key, prefix in (("intent_execution", "intent"), ("queue_update", "queue")):
            entry = metadata.get(meta_key)
            if (
                isinstance(entry, dict)
                and isinstance((entry_id := entry.get("id")), str)
                and entry_id
            ):
                annotations.append(f"{prefix}:{entry_id}")
    suffix = f" [{' '.join(annotations)}]" if annotations else ""
    return f"{event['id']} {event['role']}: {first_line}{suffix}"


def _optional_title_suffix(payload: dict) -> str:
    title = payload.get("title")
    return f" title={title}" if isinstance(title, str) and title else ""


def _summarize_llm_call(_event: dict, payload: dict) -> str:
    status = "error" if "error" in payload else "ok"
    model = payload.get("response_model") or payload.get("requested_model") or payload.get("model")
    extras: list[str] = []
    if isinstance(duration := payload.get("duration_ms"), int):
        extras.append(f"duration_ms={duration}")
    usage = payload.get("usage")
    if isinstance(usage, dict) and isinstance(usage.get("total_tokens"), int):
        extras.append(f"tokens={usage['total_tokens']}")
    suffix = f" {' '.join(extras)}" if extras else ""
    return f"llm_call model={model} {status}{suffix}"


_EVENT_SUMMARIZERS: dict[str, Callable[[dict, dict], str]] = {
    "anchor": lambda _e, p: f"anchor node_id={p['node_id']} offset={p['offset']}",
    "command_context": lambda _e, p: (
        f"command_context cwd={p['cwd']} previous_cwd={p['previous_cwd']}"
        if p.get("previous_cwd")
        else f"command_context cwd={p['cwd']}"
    ),
    "workspace_scope": lambda _e, p: (
        f"workspace_scope mode={p.get('mode')} roots={len(p.get('roots', []))}"
    ),
    "command_request": lambda _e, p: f"command_request /{p.get('command')}",
    "command_result": lambda e, p: (
        f"command_result related_to={e.get('related_to', '-')} {'ok' if p.get('ok', True) else 'error'}"
    ),
    "execution_queue": lambda _e, p: (
        f"execution_queue id={p.get('id', '-')} status={p.get('status', 'unknown')}"
    ),
    "lens_artifact": lambda _e, p: (
        f"lens_artifact action={p.get('action', 'unknown')}{_optional_title_suffix(p)}"
    ),
    "intent": lambda _e, p: (
        f"intent id={p.get('intent_id', '-')} status={p.get('status', 'unknown')}{_optional_title_suffix(p)}"
    ),
    "coordination_state": lambda _e, p: (
        f"coordination_state id={p.get('id', '-')} "
        f"{p.get('procedure_id', '-')}/{p.get('step_id', '-')} "
        f"{p.get('subject_surface_id', '-')} [{p.get('status', 'unknown')}]"
    ),
    "tool_request": lambda e, _p: f"tool_request related_to={e['related_to']}",
    "tool_result": lambda e, p: (
        f"tool_result related_to={e['related_to']} {'ok' if p.get('ok', True) else 'error'}"
    ),
    "llm_call": _summarize_llm_call,
    "run": lambda _e, p: f"run id={p.get('run_id', '-')} status={p.get('status', 'unknown')}",
    "backend_lifecycle": lambda _e, p: (
        f"backend_lifecycle action={p.get('action', '?')} "
        f"status={p.get('status', 'unknown')} mode={p.get('mode', '?')}"
    ),
}


def summarize_event(event: dict) -> str:
    if "role" in event and "content" in event:
        return _summarize_message_event(event)
    kind = event.get("kind", "unknown")
    summarizer = _EVENT_SUMMARIZERS.get(kind)
    if summarizer is None:
        return kind
    return summarizer(event, event.get("payload", {}))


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
            if payload["offset"] == len(prefix) and transcript.startswith(prefix):
                return lineage_positions[node_id] + 1

    return 0


def _collect_transcript_overlays(
    events: list[dict],
) -> tuple[dict[str, list[dict]], dict[str, dict[str, str]]]:
    overlay_requests: dict[str, str] = {}
    overlay_results: dict[str, list[dict]] = {}
    staged_recoveries: dict[str, dict[str, str]] = {}
    for record in events:
        payload = record.get("payload", {})
        related_to = record.get("related_to")
        kind = record.get("kind")
        if kind == "command_request" and payload.get("policy_overlay") and related_to:
            overlay_requests[payload["id"]] = related_to
        elif kind == "command_result" and related_to in overlay_requests:
            overlay_results.setdefault(overlay_requests[related_to], []).append(
                {"role": "result", "marker": "### RESULT", "content": payload["content"]},
            )
        elif (
            kind == "staged_recovery" and isinstance(related_to, str) and isinstance(payload, dict)
        ):
            staged_recoveries[related_to] = {
                "role": str(payload.get("role", "user")),
                "content": str(payload.get("content", "")),
            }
    return overlay_results, staged_recoveries


def project_transcript(events: list[dict], head_id: str | None = None) -> str:
    overlay_results, staged_recoveries = _collect_transcript_overlays(events)
    lineage = _lineage(events, head_id=head_id)
    messages: list[dict[str, Any]] = []
    for event in lineage:
        msg: dict[str, Any] = {"role": event["role"], "content": event["content"]}
        metadata = event.get("metadata")
        if isinstance(metadata, dict):
            for key in ("marker", "telemetry_comment"):
                if key in metadata:
                    msg[key] = metadata[key]
        messages.append(msg)
        if isinstance(event_id := event.get("id"), str):
            messages.extend(overlay_results.get(event_id, []))
    if lineage and isinstance(tip_id := lineage[-1].get("id"), str) and tip_id in staged_recoveries:
        messages.append(staged_recoveries[tip_id])
    return render_transcript(messages, spaced=True)
