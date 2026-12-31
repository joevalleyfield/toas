from __future__ import annotations

from pathlib import Path
from typing import TypedDict, Unpack

from .config_overrides import deep_delete as deep_delete
from .graph_io_edges import append_nodes
from .graph_message_edges import message_lineage
from .graph_policy_state_edges import (
    BRANCH_POLICY_KINDS,
    _iter_lineage_events,
    _policy_domain,
)
from .graph_policy_state_edges import (
    HISTORY_POLICY_SCOPES as HISTORY_POLICY_SCOPES,
)
from .graph_policy_state_edges import (
    POLICY_SCOPES as POLICY_SCOPES,
)
from .graph_policy_state_edges import (
    _resolve_lineage_ids as _resolve_lineage_ids,
)
from .graph_policy_state_edges import (
    active_config_overrides as active_config_overrides,
)
from .graph_policy_state_edges import (
    active_policy_state as active_policy_state,
)
from .graph_policy_state_edges import (
    active_shell_scope_grants as active_shell_scope_grants,
)
from .graph_policy_state_edges import (
    active_target_selection as active_target_selection,
)


def branch_policy_records(
    events: list[dict], *, head_id: str | None = None
) -> dict[str, list[dict]]:
    """Partition policy records into selected-lineage evidence and legacy fallback."""
    lineage_ids = {event.get("id") for event in message_lineage(events, head_id=head_id)}
    visible: list[dict] = []
    fallback: list[dict] = []
    for event in events:
        if event.get("kind") not in BRANCH_POLICY_KINDS:
            continue
        source_id = event.get("related_to")
        if isinstance(source_id, str):
            if source_id in lineage_ids:
                visible.append(event)
        else:
            fallback.append(event)
    return {"visible": visible, "legacy_fallback": fallback}


def branch_policy_provenance(
    events: list[dict], *, head_id: str | None = None
) -> dict[str, object]:
    """Present selected branch policy evidence by domain without reducing fallback."""
    records = branch_policy_records(events, head_id=head_id)
    domains: dict[str, list[dict]] = {}
    for event in records["visible"]:
        kind = event.get("kind")
        payload = event.get("payload")
        source_id = event.get("related_to")
        if (
            not isinstance(kind, str)
            or not isinstance(payload, dict)
            or not isinstance(source_id, str)
        ):
            continue
        domains.setdefault(_policy_domain(kind, payload), []).append(
            {"kind": kind, "source_message_id": source_id, "payload": payload}
        )
    return {
        "head_id": head_id,
        "domains": domains,
        "legacy_fallback": records["legacy_fallback"],
    }


def active_command_context(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> tuple[str, str | None]:
    cwd = str(Path.cwd().resolve())
    previous_cwd = None
    for event, _ in _iter_lineage_events(events, head_id=head_id, lineage_ids=lineage_ids):
        if event.get("kind") != "command_context":
            continue
        payload = event.get("payload", {})
        next_cwd = payload.get("cwd")
        if isinstance(next_cwd, str) and next_cwd:
            cwd = next_cwd
        prev = payload.get("previous_cwd")
        previous_cwd = prev if isinstance(prev, str) and prev else None
    return cwd, previous_cwd


def active_workspace_scope(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> tuple[str, list[str]]:
    mode = "strict"
    roots = [str(Path.cwd().resolve())]
    for event, _ in _iter_lineage_events(events, head_id=head_id, lineage_ids=lineage_ids):
        if event.get("kind") != "workspace_scope":
            continue
        payload = event.get("payload", {})
        next_mode = payload.get("mode")
        if isinstance(next_mode, str) and next_mode in {"strict", "unbounded"}:
            mode = next_mode
        next_roots = payload.get("roots")
        if isinstance(next_roots, list):
            normalized = list(
                dict.fromkeys(
                    str(Path(root).expanduser().resolve())
                    for root in next_roots
                    if isinstance(root, str) and root
                )
            )
            if normalized:
                roots = normalized
    return mode, roots


def surface_bindings(events: list[dict]) -> dict[str, str]:
    bindings: dict[str, str] = {}
    for event in events:
        if event.get("kind") != "surface_bind":
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        surface_id = payload.get("surface_id")
        transcript_path = payload.get("transcript_path")
        if (
            isinstance(surface_id, str)
            and surface_id
            and isinstance(transcript_path, str)
            and transcript_path
        ):
            bindings[surface_id] = transcript_path
    return bindings


def active_surface_id(events: list[dict]) -> str | None:
    selected: str | None = None
    for event in events:
        if event.get("kind") != "surface_select":
            continue
        payload = event.get("payload")
        if (
            isinstance(payload, dict)
            and isinstance(surface_id := payload.get("surface_id"), str)
            and surface_id
        ):
            selected = surface_id
    return selected


class SuccessorPolicy(TypedDict, total=False):
    historical_handoff: bool
    env_sources: dict[str, str]


def write_session_successor_record(
    path: str,
    *,
    predecessor_path: str,
    successor_path: str,
    continuation_parent_id: str | None,
    seed_prompt_ref: str,
    **policy: Unpack[SuccessorPolicy],
) -> dict:
    payload: dict = {
        "predecessor_path": predecessor_path,
        "successor_path": successor_path,
        "seed_prompt_ref": seed_prompt_ref,
    }
    if isinstance(continuation_parent_id, str) and continuation_parent_id:
        payload["continuation_parent_id"] = continuation_parent_id
    if policy.get("historical_handoff"):
        payload["historical_handoff"] = True
    if policy.get("env_sources"):
        payload["env_sources"] = policy["env_sources"]
    record = {"kind": "session_successor", "payload": payload}
    append_nodes(path, [record])
    return record
