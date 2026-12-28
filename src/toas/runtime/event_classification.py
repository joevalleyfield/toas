from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EventPolicy:
    kind: str
    durable: bool
    projected: bool
    ephemeral: bool
    terminal: bool


_EVENT_POLICIES: dict[str, EventPolicy] = {
    "request": EventPolicy(
        "request", durable=True, projected=False, ephemeral=False, terminal=False
    ),
    "accepted": EventPolicy(
        "accepted", durable=False, projected=False, ephemeral=True, terminal=False
    ),
    "progress": EventPolicy(
        "progress", durable=False, projected=False, ephemeral=True, terminal=False
    ),
    "stdout": EventPolicy("stdout", durable=False, projected=True, ephemeral=False, terminal=False),
    "stderr": EventPolicy("stderr", durable=False, projected=True, ephemeral=False, terminal=False),
    "telemetry": EventPolicy(
        "telemetry", durable=False, projected=False, ephemeral=True, terminal=False
    ),
    "warning": EventPolicy(
        "warning", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "status": EventPolicy("status", durable=False, projected=False, ephemeral=True, terminal=False),
    "result": EventPolicy("result", durable=True, projected=True, ephemeral=False, terminal=True),
    "error": EventPolicy("error", durable=True, projected=True, ephemeral=False, terminal=True),
    "cancel": EventPolicy("cancel", durable=True, projected=False, ephemeral=False, terminal=False),
    "cancelled": EventPolicy(
        "cancelled", durable=True, projected=True, ephemeral=False, terminal=True
    ),
    "heartbeat": EventPolicy(
        "heartbeat", durable=False, projected=False, ephemeral=True, terminal=False
    ),
    "capability": EventPolicy(
        "capability", durable=False, projected=False, ephemeral=True, terminal=False
    ),
    # Shared runtime streaming event kinds.
    "syncing": EventPolicy(
        "syncing", durable=False, projected=False, ephemeral=True, terminal=False
    ),
    "llm_request_sending": EventPolicy(
        "llm_request_sending", durable=False, projected=False, ephemeral=True, terminal=False
    ),
    "llm_start": EventPolicy(
        "llm_start", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "llm_delta": EventPolicy(
        "llm_delta", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "llm_reasoning": EventPolicy(
        "llm_reasoning", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "prompt_progress": EventPolicy(
        "prompt_progress", durable=False, projected=False, ephemeral=True, terminal=False
    ),
    "tool_start": EventPolicy(
        "tool_start", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "tool_progress": EventPolicy(
        "tool_progress", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "tool_done": EventPolicy(
        "tool_done", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "projection_delta": EventPolicy(
        "projection_delta", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "projection_done": EventPolicy(
        "projection_done", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "marker_decorations": EventPolicy(
        "marker_decorations", durable=False, projected=True, ephemeral=False, terminal=False
    ),
    "run_done": EventPolicy(
        "run_done", durable=True, projected=True, ephemeral=False, terminal=True
    ),
    # Child-lane terminal answer marker (also accepted by legacy consumers when outer status is
    # absent); whole-run completion belongs to run_done.
    "llm_done": EventPolicy(
        "llm_done", durable=True, projected=True, ephemeral=False, terminal=True
    ),
}


def event_policy(kind: str) -> EventPolicy:
    normalized = str(kind).strip().lower()
    policy = _EVENT_POLICIES.get(normalized)
    if policy is None:
        raise ValueError(f"unknown event kind: {kind}")
    return policy


EVENT_META_FLAGS: dict[str, tuple[str, ...]] = {
    "llm_start": ("llm_activity_seen", "llm_start_seen"),
    "llm_delta": ("llm_activity_seen", "llm_token_seen"),
    "llm_reasoning": ("llm_activity_seen", "llm_token_seen"),
    "prompt_progress": ("llm_activity_seen", "llm_token_seen"),
    "projection_delta": ("projection_activity_seen", "llm_token_seen"),
    "projection_done": ("projection_done_seen",),
}

LOGGED_STREAM_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "syncing",
        "llm_request_sending",
        "prompt_progress",
        "llm_start",
        "llm_delta",
        "llm_done",
        "run_done",
        "error",
        "tool_start",
        "tool_done",
        "tool_progress",
        "projection_delta",
        "projection_done",
    }
)


def should_persist_event(kind: str) -> bool:
    return event_policy(kind).durable


def should_project_event(kind: str) -> bool:
    return event_policy(kind).projected


def is_ephemeral_event(kind: str) -> bool:
    return event_policy(kind).ephemeral


def is_terminal_event(kind: str, *, final_flag: bool = False) -> bool:
    return final_flag or event_policy(kind).terminal


def is_outer_terminal_event(
    kind: str,
    *,
    lane: str = "",
    phase: str = "",
    outer_status: object = None,
    final_flag: bool = False,
) -> bool:
    """Return True when an event closes the outer run rather than only a child lane."""
    norm_kind = str(kind).strip().lower()
    norm_lane = str(lane).strip().lower()
    norm_phase = str(phase).strip().lower()
    norm_status = str(outer_status).strip().lower() if isinstance(outer_status, str) else ""
    outer_status_absent = norm_status in {"", "unknown"}
    if (norm_lane == "run" and norm_phase == "end") or norm_kind in {"run_done", "cancelled"}:
        return True
    if norm_kind == "llm_done" or (norm_lane == "llm_answer" and norm_phase == "end"):
        return outer_status_absent
    if norm_lane:
        return norm_lane == "run" and is_terminal_event(norm_kind, final_flag=final_flag)
    return is_terminal_event(norm_kind, final_flag=final_flag)
