from __future__ import annotations

from ..config_llm import LLMPolicy
from ..llm import Settings, model_name


def _eligible_reasoning(
    payload: dict,
    *,
    destination: tuple[str, str, str],
    allow_cross_route: bool,
) -> str | None:
    if payload.get("error") is not None or payload.get("error_class") is not None:
        return None
    origin = payload.get("response_content_origin")
    if origin is not None and origin != "answer":
        return None
    rec_url = payload.get("endpoint_base_url")
    rec_protocol = payload.get("api_protocol")
    rec_model = payload.get("requested_model")
    if not (
        isinstance(rec_url, str) and isinstance(rec_protocol, str) and isinstance(rec_model, str)
    ):
        return None
    recorded_route = (rec_url.strip().rstrip("/"), rec_protocol.strip().lower(), rec_model.strip())
    if not all(recorded_route) or (recorded_route != destination and not allow_cross_route):
        return None
    response = payload.get("response")
    reasoning = response.get("reasoning_content") if isinstance(response, dict) else None
    return reasoning if isinstance(reasoning, str) and reasoning.strip() else None


def resolve_reasoning_by_message_id(
    *,
    working: list[dict],
    events: list[dict],
    settings: Settings,
    policy: LLMPolicy,
) -> dict[str, str]:
    """Return eligible structured reasoning_content keyed by canonical assistant message ID."""
    if policy.reasoning_roundtrip not in {"same_route", "cross_route"}:
        return {}
    norm_url = settings.llm_base_url.strip().rstrip("/")
    norm_model = model_name(settings).strip()
    # Only the chat-message transport of the OpenAI driver serializes reasoning_content.
    if (
        settings.llm_provider.strip().lower() != "openai"
        or settings.llm_transport_mode != "chat_messages"
        or not norm_url
        or not norm_model
    ):
        return {}
    allow_cross_route = policy.reasoning_roundtrip == "cross_route" and any(
        (entry.base_url, entry.model) == (norm_url, norm_model)
        for entry in policy.wire.reasoning_roundtrip_destinations
    )
    assistant_ids = {
        msg["id"]
        for msg in working
        if msg.get("role") == "assistant"
        and isinstance(msg.get("id"), str)
        and msg["id"].startswith("m_")
    }
    if not assistant_ids:
        return {}
    calls_by_id: dict[str, list[dict]] = {}
    for event in events:
        if event.get("kind") != "llm_call":
            continue
        payload = event.get("payload")
        if (
            isinstance(payload, dict)
            and isinstance(mid := payload.get("message_id"), str)
            and mid in assistant_ids
        ):
            calls_by_id.setdefault(mid, []).append(payload)
    out: dict[str, str] = {}
    for mid, payloads in calls_by_id.items():
        if len(payloads) != 1:
            continue
        reasoning = _eligible_reasoning(
            payloads[0],
            destination=(norm_url, "openai", norm_model),
            allow_cross_route=allow_cross_route,
        )
        if reasoning is not None:
            out[mid] = reasoning
    return out
