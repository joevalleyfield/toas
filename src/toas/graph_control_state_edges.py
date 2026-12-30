from pathlib import Path
from typing import Any, TypedDict, Unpack

from .config_overrides import deep_delete, delete_config_override, merge_config_updates
from .config_parsing import config_key_parts

HISTORY_POLICY_SCOPES = ("session", "transient")
POLICY_SCOPES = ("global", "user", "workspace", *HISTORY_POLICY_SCOPES)


def _resolve_lineage_ids(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> set[str] | None:
    if lineage_ids is not None:
        return lineage_ids
    if head_id is not None:
        from .graph import message_lineage

        return {str(m["id"]) for m in message_lineage(events, head_id=head_id) if m.get("id")}
    from .graph_message_edges import message_events

    msgs = message_events(events)
    if msgs:
        from .graph import message_lineage

        return {str(m["id"]) for m in message_lineage(events, head_id=None) if m.get("id")}
    return None


def active_command_context(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> tuple[str, str | None]:
    cwd = str(Path.cwd().resolve())
    previous_cwd = None
    resolved_ids = _resolve_lineage_ids(events, head_id=head_id, lineage_ids=lineage_ids)
    for event in events:
        if event.get("kind") != "command_context":
            continue
        source_id = event.get("related_to")
        if (
            resolved_ids is not None
            and isinstance(source_id, str)
            and source_id not in resolved_ids
        ):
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
    resolved_ids = _resolve_lineage_ids(events, head_id=head_id, lineage_ids=lineage_ids)
    for event in events:
        if event.get("kind") != "workspace_scope":
            continue
        source_id = event.get("related_to")
        if (
            resolved_ids is not None
            and isinstance(source_id, str)
            and source_id not in resolved_ids
        ):
            continue
        payload = event.get("payload", {})
        next_mode = payload.get("mode")
        if isinstance(next_mode, str) and next_mode in {"strict", "unbounded"}:
            mode = next_mode
        next_roots = payload.get("roots")
        if isinstance(next_roots, list):
            normalized = []
            for root in next_roots:
                if isinstance(root, str) and root:
                    candidate = str(Path(root).expanduser().resolve())
                    if candidate not in normalized:
                        normalized.append(candidate)
            if normalized:
                roots = normalized
    return mode, roots


def _flatten_dict(d: dict, prefix: str = "") -> dict[str, Any]:
    items: dict[str, Any] = {}
    for k, v in d.items():
        p = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            items.update(_flatten_dict(v, p))
        else:
            items[p] = v
    return items


def _session_policy_start_index(events: list[dict], *, head_id: str | None) -> int:
    successor_idx = -1
    for idx, event in enumerate(events):
        if event.get("kind") == "session_successor":
            payload = event.get("payload")
            if isinstance(payload, dict) and payload.get("historical_handoff") is True:
                if payload.get("continuation_parent_id") == head_id:
                    return 0
                continue
            successor_idx = idx
    if successor_idx < 0:
        return 0
    if isinstance(head_id, str) and head_id:
        for idx, event in enumerate(events):
            if event.get("kind", "message") == "message" and event.get("id") == head_id:
                if idx < successor_idx:
                    return 0
                break
    return successor_idx + 1


def active_policy_state(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> dict[str, Any]:
    scopes: dict[str, dict[str, Any]] = {
        scope: {
            "scalars": {},
            "sources": {},
            "config": {},
            "collections": {
                "shell.allowed_commands": {"added": set(), "removed": set(), "sources": {}}
            },
        }
        for scope in POLICY_SCOPES
    }

    resolved_ids = _resolve_lineage_ids(events, head_id=head_id, lineage_ids=lineage_ids)
    start_idx = _session_policy_start_index(events, head_id=head_id)
    for event in events[start_idx:]:
        kind = event.get("kind")
        source_id = event.get("related_to")
        if (
            resolved_ids is not None
            and isinstance(source_id, str)
            and source_id not in resolved_ids
        ):
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue

        if kind == "policy_override":
            key = payload.get("key")
            scope = payload.get("scope")
            action = payload.get("action")
            value = payload.get("value")
            if (
                not isinstance(key, str)
                or not key
                or scope not in HISTORY_POLICY_SCOPES
                or not isinstance(action, str)
            ):
                continue
            canon_key = (
                "shell.allowed_commands"
                if key in {"shell.allowed", "shell.allowed_commands"}
                else key
            )

            grant_edit = (
                action in {"add", "remove", "reset"} or action == "unset" and value is not None
            )
            if canon_key == "shell.allowed_commands" and grant_edit:
                coll = scopes[scope]["collections"]["shell.allowed_commands"]
                if action == "reset":
                    coll["added"].clear()
                    coll["removed"].clear()
                    coll["sources"].clear()
                else:
                    values = (
                        [value]
                        if isinstance(value, str)
                        else value
                        if isinstance(value, (list, tuple, set))
                        else ()
                    )
                    for grant in values:
                        if not isinstance(grant, str) or not grant:
                            continue
                        coll["added"].discard(grant)
                        coll["removed"].discard(grant)
                        if action == "unset":
                            coll["sources"].pop(grant, None)
                            continue
                        coll["added" if action == "add" else "removed"].add(grant)
                        if isinstance(source_id, str):
                            coll["sources"][grant] = source_id
            else:
                if action == "restore":
                    scopes[scope]["scalars"].clear()
                    scopes[scope]["sources"].clear()
                    scopes[scope]["config"] = {}
                elif action == "unset":
                    to_remove = [
                        k
                        for k in scopes[scope]["scalars"]
                        if k == canon_key or k.startswith(canon_key + ".")
                    ]
                    for k in to_remove:
                        scopes[scope]["scalars"].pop(k, None)
                        scopes[scope]["sources"].pop(k, None)
                    scopes[scope]["config"] = delete_config_override(
                        scopes[scope]["config"], canon_key
                    )
                elif action == "set":
                    if canon_key == "llm.target":
                        if isinstance(value, str) and value.strip():
                            scopes[scope]["scalars"][canon_key] = value.strip()
                            if isinstance(source_id, str):
                                scopes[scope]["sources"][canon_key] = source_id
                            scopes[scope]["config"] = merge_config_updates(
                                scopes[scope]["config"], {"llm": {"target": value.strip()}}
                            )
                    else:
                        scopes[scope]["scalars"][canon_key] = value
                        if isinstance(source_id, str):
                            scopes[scope]["sources"][canon_key] = source_id
                        nested: dict[str, Any] = {}
                        parts = config_key_parts(canon_key)
                        cur = nested
                        for p in parts[:-1]:
                            cur = cur.setdefault(p, {})
                        cur[parts[-1]] = value
                        scopes[scope]["config"] = merge_config_updates(
                            scopes[scope]["config"], nested
                        )

        elif kind == "shell_scope_grant":
            scope = payload.get("scope", "session")
            if scope == "head":
                scope = "session"
            if scope not in HISTORY_POLICY_SCOPES:
                continue
            action = payload.get("action")
            grant = payload.get("grant")
            coll = scopes[scope]["collections"]["shell.allowed_commands"]
            if action == "reset":
                coll["added"].clear()
                coll["removed"].clear()
                coll["sources"].clear()
            elif action == "add" and isinstance(grant, str) and grant:
                coll["added"].add(grant)
                coll["removed"].discard(grant)
                if isinstance(source_id, str):
                    coll["sources"][grant] = source_id
            elif action in {"remove", "unset"} and isinstance(grant, str) and grant:
                coll["removed"].add(grant)
                coll["added"].discard(grant)
                if isinstance(source_id, str):
                    coll["sources"][grant] = source_id

        elif kind == "target_selection":
            action = payload.get("action")
            target_id = payload.get("target_id")
            if action in {"unset", "clear"}:
                scopes["session"]["scalars"].pop("llm.target", None)
                scopes["session"]["sources"].pop("llm.target", None)
                scopes["session"]["config"] = deep_delete(scopes["session"]["config"], "llm.target")
            elif action == "set" and isinstance(target_id, str) and target_id.strip():
                scopes["session"]["scalars"]["llm.target"] = target_id.strip()
                if isinstance(source_id, str):
                    scopes["session"]["sources"]["llm.target"] = source_id
                scopes["session"]["config"] = merge_config_updates(
                    scopes["session"]["config"],
                    {"llm": {"target": target_id.strip()}},
                )

        elif kind == "config_override":
            op = payload.get("__op__")
            if op == "restore":
                scopes["session"]["scalars"].clear()
                scopes["session"]["sources"].clear()
                scopes["session"]["config"] = {}
            elif op == "unset":
                dotted = payload.get("key")
                if isinstance(dotted, str) and dotted:
                    scopes["session"]["scalars"].pop(dotted, None)
                    scopes["session"]["sources"].pop(dotted, None)
                    scopes["session"]["config"] = delete_config_override(
                        scopes["session"]["config"], dotted
                    )
            else:
                scopes["session"]["config"] = merge_config_updates(
                    scopes["session"]["config"], payload
                )
                for k, v in _flatten_dict(payload).items():
                    scopes["session"]["scalars"][k] = v
                    if isinstance(source_id, str):
                        scopes["session"]["sources"][k] = source_id

    effective_scalars: dict[str, Any] = {}
    scalar_sources: dict[str, dict[str, Any]] = {}
    for scope in reversed(POLICY_SCOPES):
        for k, v in scopes[scope]["scalars"].items():
            if k not in effective_scalars:
                effective_scalars[k] = v
                scalar_sources[k] = {
                    "scope": scope,
                    "source_id": scopes[scope]["sources"].get(k),
                }

    if "shell.allowed_commands" in scalar_sources and "shell.allowed" not in scalar_sources:
        scalar_sources["shell.allowed"] = scalar_sources["shell.allowed_commands"]
    if "shell.allowed_commands" in effective_scalars and "shell.allowed" not in effective_scalars:
        effective_scalars["shell.allowed"] = effective_scalars["shell.allowed_commands"]

    config_overrides: dict[str, Any] = {}
    for scope in POLICY_SCOPES:
        config_overrides = merge_config_updates(config_overrides, scopes[scope]["config"])

    shell_grants = {
        scope: {
            "added": set(scopes[scope]["collections"]["shell.allowed_commands"]["added"]),
            "removed": set(scopes[scope]["collections"]["shell.allowed_commands"]["removed"]),
        }
        for scope in POLICY_SCOPES
    }
    scalars = {scope: dict(scopes[scope]["scalars"]) for scope in POLICY_SCOPES}

    return {
        "scopes": scopes,
        "effective": effective_scalars,
        "sources": scalar_sources,
        "shell_grants": shell_grants,
        "scalars": scalars,
        "config_overrides": config_overrides,
        "target": effective_scalars.get("llm.target"),
    }


def active_shell_scope_grants(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> dict[str, dict[str, set[str]]]:
    return active_policy_state(events, head_id=head_id, lineage_ids=lineage_ids)["shell_grants"]


def active_config_overrides(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> dict:
    return active_policy_state(events, head_id=head_id, lineage_ids=lineage_ids)["config_overrides"]


def active_target_selection(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> str | None:
    return active_policy_state(events, head_id=head_id, lineage_ids=lineage_ids)["target"]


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
        if not isinstance(surface_id, str) or not surface_id:
            continue
        if not isinstance(transcript_path, str) or not transcript_path:
            continue
        bindings[surface_id] = transcript_path
    return bindings


def active_surface_id(events: list[dict]) -> str | None:
    selected: str | None = None
    for event in events:
        if event.get("kind") != "surface_select":
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        surface_id = payload.get("surface_id")
        if not isinstance(surface_id, str) or not surface_id:
            continue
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
    from .graph import append_nodes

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
