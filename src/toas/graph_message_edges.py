import re
from collections.abc import Iterable

from .transcript import STATE_DONE_DIRECTIVE_RE, transcript_directive_matches

POLICY_OVERLAY_START = "<!-- TOAS:POLICY -->"
POLICY_OVERLAY_END = "<!-- /TOAS:POLICY -->"
POLICY_OVERLAY_RE = re.compile(
    rf"^{re.escape(POLICY_OVERLAY_START)}\n.*?^{re.escape(POLICY_OVERLAY_END)}(?:\n|$)",
    re.MULTILINE | re.DOTALL,
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_STATE_ENTRY_TAIL_RE = re.compile(r"(?m)^/[ \t]*state(?:[ \t]+[^\r\n]*)?\s*\Z")
_SHORT_MSG_ID_MARKER_RE = re.compile(r"\b(m_[0-9a-z]+\*[0-9a-z]+)\b")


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


def lineage_or_message_events(
    events: list[dict],
    *,
    head_id: str | None,
    lineage_fn,
) -> list[dict]:
    events_only = message_events(events)
    if not events_only:
        return []
    if all("id" in event for event in events_only):
        return lineage_fn(events, head_id=head_id)
    return events_only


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


def message_view(events: list[dict], *, head_id: str | None, lineage_fn) -> list[dict]:
    messages = []
    for event in lineage_or_message_events(events, head_id=head_id, lineage_fn=lineage_fn):
        if "role" not in event or "content" not in event:
            continue
        messages.append({"role": event["role"], "content": event["content"]})
    return messages


def message_lineage(events: list[dict], *, head_id: str | None, lineage_fn) -> list[dict]:
    return [
        event
        for event in lineage_or_message_events(events, head_id=head_id, lineage_fn=lineage_fn)
        if "id" in event and "role" in event and "content" in event
    ]
