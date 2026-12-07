import re

from .transcript import STATE_DONE_DIRECTIVE_RE, transcript_directive_matches

POLICY_OVERLAY_START = "<!-- TOAS:POLICY -->"
POLICY_OVERLAY_END = "<!-- /TOAS:POLICY -->"
POLICY_OVERLAY_RE = re.compile(
    rf"^{re.escape(POLICY_OVERLAY_START)}\n.*?^{re.escape(POLICY_OVERLAY_END)}(?:\n|$)",
    re.MULTILINE | re.DOTALL,
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_STATE_ENTRY_TAIL_RE = re.compile(r"(?m)^/[ \t]*state(?:[ \t]+[^\r\n]*)?\s*\Z")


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


def _closed_state_episode_skip_indices(messages: list[dict]) -> set[int]:
    """Return indices of closed [/state ... state/state-diff ... /done] episodes."""
    skip_indices: set[int] = set()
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
            saw_done = saw_done or next(transcript_directive_matches(content, STATE_DONE_DIRECTIVE_RE), None) is not None
        else:
            if role == "assistant" and episode_start is not None and saw_done:
                skip_indices.update(range(episode_start, idx))
            episode_start = None
            saw_done = False
    return skip_indices


def project_llm_input_from_messages(messages: list[dict]) -> list[dict]:
    skip_indices = _closed_state_episode_skip_indices(messages)
    projected: list[dict[str, str]] = []
    for idx, message in enumerate(messages):
        if idx in skip_indices or message["role"] in {"control", "state", "state-diff"}:
            continue
        content = message["content"]
        if message["role"] == "user" and POLICY_OVERLAY_START in content:
            content = POLICY_OVERLAY_RE.sub("", content).strip()
            if not content:
                continue
        if message["role"] == "assistant":
            content = strip_reasoning_blocks(content).strip()
            if not content:
                continue
        if projected and projected[-1]["role"] == "user" and message["role"] == "user":
            projected[-1]["content"] += f"\n\n{content}"
            continue
        projected.append({"role": message["role"], "content": content})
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
