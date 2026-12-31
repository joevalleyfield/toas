from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable, Iterable
from typing import Any

from .transcript import STATE_DONE_DIRECTIVE_RE, transcript_directive_matches

_VIRTUAL_ROOT_SENTINEL_ID = "n0"

POLICY_OVERLAY_START = "<!-- TOAS:POLICY -->"
POLICY_OVERLAY_END = "<!-- /TOAS:POLICY -->"
POLICY_OVERLAY_RE = re.compile(
    rf"^{re.escape(POLICY_OVERLAY_START)}\n.*?^{re.escape(POLICY_OVERLAY_END)}(?:\n|$)",
    re.MULTILINE | re.DOTALL,
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_STATE_ENTRY_TAIL_RE = re.compile(r"(?m)^/[ \t]*state(?:[ \t]+[^\r\n]*)?\s*\Z")
_SHORT_MSG_ID_MARKER_RE = re.compile(r"\b(m_[0-9a-z]+\*[0-9a-z]+)\b")
_CROCKFORD_BASE32_TABLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz234567",
    "0123456789abcdefghjkmnpqrstvwxyz",
)


def format_short_message_id(
    target_id: str,
    known_ids: Iterable[str],
    *,
    width: int = 7,
) -> str:
    """Format a content-addressed ID as a 7-char prefix with '*' at the uniqueness boundary."""
    if not target_id.startswith("m_") or len(target_id) <= 2 + width:
        return target_id
    body = target_id[2:]
    other_bodies = [
        other[2:]
        for other in known_ids
        if other != target_id and other.startswith("m_") and len(other) > 2
    ]
    unique_len = 1
    while unique_len < len(body) and any(
        other.startswith(body[:unique_len]) for other in other_bodies
    ):
        unique_len += 1
    display_len = max(width, unique_len)
    shown = body[:display_len]
    return f"m_{shown[:unique_len]}*{shown[unique_len:]}"


def _format_model_turn_prefix(message: dict, seen_ids: list[str]) -> str | None:
    msg_id = message.get("id")
    if not isinstance(msg_id, str) or not msg_id.startswith("m_"):
        return None
    short_id: str | None = None
    metadata = message.get("metadata")
    marker = metadata.get("marker") if isinstance(metadata, dict) else None
    if isinstance(marker, str) and (match := _SHORT_MSG_ID_MARKER_RE.search(marker)):
        candidate = match.group(1)
        if msg_id.startswith(candidate.replace("*", "")):
            short_id = candidate
    if short_id is None:
        short_id = format_short_message_id(msg_id, seen_ids)
    turn_id = message.get("turn_id")
    if isinstance(turn_id, str) and turn_id.strip():
        return f"[{turn_id.strip()} {short_id}]"
    return f"[{short_id}]"


def strip_reasoning_blocks(content: str) -> str:
    return _THINK_BLOCK_RE.sub("", content)


def has_reasoning_blocks(content: str) -> bool:
    return bool(_THINK_BLOCK_RE.search(content))


def message_events(events: list[dict]) -> list[dict]:
    # "Message event" is the durable history boundary: records with role/content
    # participate in message lineage. This is separate from later projection
    # choices like omitting role=="control" from LLM input.
    return [event for event in events if "role" in event and "content" in event]


def message_channel(event: dict) -> str | None:
    metadata = event.get("metadata")
    channel = metadata.get("channel") if isinstance(metadata, dict) else None
    return channel if isinstance(channel, str) and channel else None


def message_event_map(events: list[dict]) -> dict[str, dict]:
    return {event["id"]: event for event in message_events(events) if "id" in event}


def message_id_for(
    *,
    parent: str | None,
    role: str,
    content: str,
    channel: str | None = None,
) -> str:
    """Return the deterministic SHA-256 Crockford Base32 ID for a message event."""
    normalized_parent = parent if parent is not None else _VIRTUAL_ROOT_SENTINEL_ID
    payload: dict[str, Any] = {
        "parent": normalized_parent,
        "role": role,
        "content": content,
    }
    if channel is not None:
        payload["channel"] = channel
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    b32 = base64.b32encode(hashlib.sha256(encoded).digest()).decode("ascii").rstrip("=").lower()
    return f"m_{b32.translate(_CROCKFORD_BASE32_TABLE)}"


def resolve_message_id_matches(events: list[dict], ref: str) -> list[str]:
    """Return matching message IDs in events for an exact ID or (optionally '*'-hinted) prefix."""
    event_map = message_event_map(events)
    clean = ref.replace("*", "")
    if not clean:
        return []
    if clean in event_map:
        return [clean]
    if clean.startswith("m_"):
        return [eid for eid in event_map if eid.startswith(clean)]
    return [eid for eid in event_map if eid.startswith(clean) or eid.startswith(f"m_{clean}")]


def _default_parent(events: list[dict]) -> str:
    return next(
        (
            event["id"]
            for event in reversed(message_events(events))
            if message_channel(event) is None
        ),
        _VIRTUAL_ROOT_SENTINEL_ID,
    )


def _resolve_head_by_turn_handle(
    events: list[dict], event_map: dict[str, dict], head_id: str
) -> dict | None:
    from .runtime import turn_telemetry as tt

    for ev in event_map.values():
        if message_channel(ev) is None and isinstance((meta := ev.get("metadata")), dict):
            stamp = tt.extract_turn_id(meta.get("marker"), meta.get("telemetry_comment"))
            if head_id in {meta.get("turn_id"), meta.get("handle"), stamp}:
                return ev
    actual_idx = 0
    for ev in message_events(events):
        if message_channel(ev) is not None or not tt.is_actual_turn(ev):
            continue
        if tt.allocate_turn_handle(actual_idx) == head_id:
            return ev
        actual_idx += 1
    return None


def _resolve_lineage_head(
    events: list[dict], event_map: dict[str, dict], head_id: str | None
) -> dict | None:
    if head_id is None:
        return next(
            (
                event
                for event in reversed(message_events(events))
                if "id" in event and message_channel(event) is None
            ),
            None,
        )
    if (head := event_map.get(head_id)) is not None:
        return head
    matches = resolve_message_id_matches(events, head_id)
    if len(matches) > 1:
        raise ValueError(f"ambiguous message id prefix: {head_id}")
    if len(matches) == 1:
        return event_map[matches[0]]
    return _resolve_head_by_turn_handle(events, event_map, head_id)


def _lineage(events: list[dict], head_id: str | None = None) -> list[dict]:
    event_map = message_event_map(events)
    if not event_map:
        return []
    head = _resolve_lineage_head(events, event_map, head_id)
    if head is None:
        return []
    lineage: list[dict] = []
    current: dict | None = head
    while current is not None:
        lineage.append(current)
        parent_id = current.get("parent")
        current = event_map.get(parent_id) if isinstance(parent_id, str) else None
    lineage.reverse()
    return lineage


def _lineage_position_map(events: list[dict], head_id: str | None = None) -> dict[str, int]:
    return {event["id"]: index for index, event in enumerate(_lineage(events, head_id=head_id))}


def _message_id_sort_key(message_id: str) -> tuple[int, int | str]:
    if len(message_id) > 1 and message_id[0] == "n" and message_id[1:].isdigit():
        return (0, int(message_id[1:]))
    return (1, message_id)


def list_heads(events: list[dict], *, channel: str | None = None) -> list[dict]:
    msgs = [
        event
        for event in message_events(events)
        if "id" in event and message_channel(event) == channel
    ]
    if not msgs:
        return []
    parent_ids = {event["parent"] for event in msgs if event.get("parent") is not None}
    heads = [event for event in msgs if event["id"] not in parent_ids]
    heads.sort(key=lambda event: _message_id_sort_key(event["id"]))
    return heads


def lineage_or_message_events(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_fn: Callable[..., list[dict]] | None = None,
) -> list[dict]:
    events_only = message_events(events)
    if not events_only:
        return []
    if all("id" in event for event in events_only):
        return (lineage_fn or _lineage)(events, head_id=head_id)
    return events_only


def bind_parent_id(
    events: list[dict], bind_index: int | None, head_id: str | None = None
) -> str | None:
    msgs = [event for event in lineage_or_message_events(events, head_id=head_id) if "id" in event]
    if not msgs or (bind_index is not None and bind_index - 1 >= len(msgs)):
        return None
    if bind_index is None:
        return msgs[-1]["id"]
    if bind_index <= 0:
        first_parent = msgs[0].get("parent")
        return first_parent if isinstance(first_parent, str) and first_parent else msgs[0]["id"]
    return msgs[bind_index - 1]["id"]


def closed_state_episode_ranges(messages: list[dict]) -> list[range]:
    """Find closed state episodes, excluding each closing assistant turn."""
    episodes: list[range] = []
    episode_start: int | None = None
    entry_index: int | None = None
    saw_done = False
    for idx, msg in enumerate(messages):
        role = msg.get("role")
        if role in {"state", "state-diff"}:
            if episode_start is None:
                episode_start = idx - 1 if entry_index == idx - 1 else idx
            saw_done = False
        elif role in {"user", "control"}:
            content = str(msg.get("content", ""))
            if episode_start is None and _STATE_ENTRY_TAIL_RE.search(content):
                entry_index = idx
            saw_done = (
                saw_done
                or next(transcript_directive_matches(content, STATE_DONE_DIRECTIVE_RE), None)
                is not None
            )
        elif role == "assistant" and episode_start is not None and saw_done:
            episodes.append(range(episode_start, idx))
            episode_start = None
            saw_done = False
    return episodes


def redact_command_args(command: str, args: list[str]) -> list[str]:
    if command == "config" and args[:3] == ["secret", "set", "llm_api_key"]:
        return [*args[:3], "[REDACTED]"]
    if command == "env" and args[:1] == ["set"] and len(args) >= 3:
        return [*args[:2], "[REDACTED]"]
    return args


def redact_environment_values(content: str) -> str:
    return re.sub(
        r"""(?m)^(/env[ \t]+set[ \t]+['"]?[A-Za-z_][A-Za-z0-9_]*['"]?[ \t]+).+$""",
        r"\1[REDACTED]",
        content,
    )


def _project_user_content(content: str) -> str:
    if POLICY_OVERLAY_START in content:
        content = POLICY_OVERLAY_RE.sub("", content).strip()
    return redact_environment_values(content)


def project_llm_input_from_messages(
    messages: list[dict],
    *,
    model_turn_ids: str = "off",
    reasoning_by_id: dict[str, str] | None = None,
) -> list[dict]:
    skip_indices = {index for episode in closed_state_episode_ranges(messages) for index in episode}
    projected: list[dict[str, object]] = []
    seen_ids: list[str] = []
    for idx, message in enumerate(messages):
        msg_id = message.get("id")
        if isinstance(msg_id, str) and msg_id.startswith("m_"):
            seen_ids.append(msg_id)
        if idx in skip_indices or message["role"] in {"control", "state", "state-diff"}:
            continue
        content = message["content"]
        if message["role"] == "user":
            content = _project_user_content(content)
            if not content:
                continue
        elif message["role"] == "assistant":
            content = strip_reasoning_blocks(content).strip()
            if not content:
                continue
        if model_turn_ids == "short":
            prefix = _format_model_turn_prefix(message, seen_ids)
            if prefix is not None:
                content = f"{prefix}\n{content}"
        if projected and projected[-1]["role"] == "user" and message["role"] == "user":
            projected[-1]["content"] = f"{projected[-1]['content']}\n\n{content}"
            continue
        entry: dict[str, object] = {"role": message["role"], "content": content}
        if (
            reasoning_by_id
            and message["role"] == "assistant"
            and isinstance(msg_id, str)
            and (reasoning := reasoning_by_id.get(msg_id))
        ):
            entry["reasoning_content"] = reasoning
        projected.append(entry)
    return projected


def message_view(
    events: list[dict],
    head_id: str | None = None,
    *,
    lineage_fn: Callable[..., list[dict]] | None = None,
) -> list[dict]:
    return [
        {"role": event["role"], "content": event["content"]}
        for event in lineage_or_message_events(events, head_id=head_id, lineage_fn=lineage_fn)
        if "role" in event and "content" in event
    ]


def message_lineage(
    events: list[dict],
    head_id: str | None = None,
    *,
    lineage_fn: Callable[..., list[dict]] | None = None,
) -> list[dict]:
    return [
        event
        for event in lineage_or_message_events(events, head_id=head_id, lineage_fn=lineage_fn)
        if "id" in event and "role" in event and "content" in event
    ]


def lineage_messages(events: list[dict], head_id: str | None = None) -> list[dict]:
    return [
        {"role": event["role"], "content": event["content"]}
        for event in _lineage(events, head_id=head_id)
    ]


def project_llm_input(events: list[dict], head_id: str | None = None) -> list[dict]:
    return project_llm_input_from_messages(lineage_messages(events, head_id=head_id))
