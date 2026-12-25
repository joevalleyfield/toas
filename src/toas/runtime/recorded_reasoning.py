"""Read-only reasoning inspection for CLI and editor surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..graph import format_short_message_id, read_logical_history, resolve_message_id_matches


@dataclass(frozen=True)
class ReasoningOutcome:
    message_id: str
    short_id: str
    text: str
    reasoning_content: str | None
    has_reasoning: bool
    content_origin: str | None
    model: str | None


@dataclass(frozen=True)
class RetainedReasoning:
    content: str | None
    present: bool
    body: str


def retained_reasoning(payload: dict) -> RetainedReasoning:
    raw_response = payload.get("response")
    response = raw_response if isinstance(raw_response, dict) else {}
    raw = response.get("reasoning_content")
    if isinstance(raw, str) and raw:
        return RetainedReasoning(raw, True, raw)
    present = bool(payload.get("response_has_reasoning_content"))
    if isinstance(response.get("reasoning_items"), list) and response["reasoning_items"]:
        body = "(opaque provider reasoning items retained; no plaintext reasoning summary returned)"
    elif present:
        body = '(reasoning present on call, but text was not retained; set storage.reasoning_retention = "full")'
    else:
        body = "(no reasoning recorded for this turn)"
    return RetainedReasoning(None, present, body)


def calls_by_message(events: list[dict]) -> dict[str, list[dict]]:
    calls: dict[str, list[dict]] = {}
    for event in events:
        payload = event.get("payload")
        if event.get("kind") == "llm_call" and isinstance(payload, dict):
            if isinstance(mid := payload.get("message_id"), str) and mid:
                calls.setdefault(mid, []).append(payload)
    return calls


def reasoning_text(*, events_path: Path, message_ref: str | None = None) -> ReasoningOutcome:
    events = read_logical_history(str(events_path))
    calls_by_id = calls_by_message(events)
    if message_ref is not None:
        matches = resolve_message_id_matches(events, message_ref)
        if not matches:
            raise ValueError(f"no message matches {message_ref!r}")
        if len(matches) > 1:
            raise ValueError(
                f"ambiguous message reference {message_ref!r}: {', '.join(matches[:5])}"
            )
        selected_id = matches[0]
    else:
        if not calls_by_id:
            raise ValueError("no assistant llm_call records found")
        selected_id = list(calls_by_id)[-1]
    calls = calls_by_id.get(selected_id)
    if not calls:
        raise ValueError(f"no llm_call record found for message {selected_id}")
    known_ids = [eid for event in events if isinstance((eid := event.get("id")), str)]
    return recorded_reasoning(selected_id, calls[-1], known_ids)


def recorded_model(payload: dict) -> str | None:
    model = payload.get("response_model") or payload.get("requested_model")
    return model if isinstance(model, str) and model else None


def recorded_reasoning(selected_id: str, payload: dict, known_ids: list[str]) -> ReasoningOutcome:
    """Project one exact call, exposing only retained plaintext and the retention state."""
    short_id = format_short_message_id(selected_id, known_ids)
    reasoning = retained_reasoning(payload)
    raw_origin = payload.get("response_content_origin")
    content_origin = raw_origin if isinstance(raw_origin, str) and raw_origin else None
    model = recorded_model(payload)

    header_parts = [
        short_id,
        *([f"model={model}"] if model else ()),
        *([f"origin={content_origin}"] if content_origin else ()),
    ]
    return ReasoningOutcome(
        message_id=selected_id,
        short_id=short_id,
        text=f"# Reasoning [{' '.join(header_parts)}]\n\n{reasoning.body}",
        reasoning_content=reasoning.content,
        has_reasoning=reasoning.present,
        content_origin=content_origin,
        model=model,
    )
