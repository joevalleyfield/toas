from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .config_overrides import delete_config_override, merge_config_updates
from .config_parsing import config_key_parts
from .graph_message_edges import message_events, message_lineage

HISTORY_POLICY_SCOPES = ("session", "transient")
POLICY_SCOPES = ("global", "user", "workspace", *HISTORY_POLICY_SCOPES)

_KEY_ALIASES: dict[str, str] = {"shell.allowed": "shell.allowed_commands"}
_POLICY_DOMAIN_BY_CANON_KEY: dict[str, str] = {
    "shell.allowed_commands": "shell_grants",
    "llm.target": "target",
}
_RECORD_DOMAIN_BY_KIND: dict[str, str] = {
    "config_override": "config",
    "config_load_resolution": "config",
    "shell_scope_grant": "shell_grants",
    "target_selection": "target",
    "command_context": "command_context",
    "workspace_scope": "workspace_scope",
}
BRANCH_POLICY_KINDS = frozenset({"policy_override", *_RECORD_DOMAIN_BY_KIND})


def _canonical_policy_key(key: str) -> str:
    return _KEY_ALIASES.get(key, key)


def _policy_domain(kind: str, payload: dict[str, Any]) -> str:
    if kind == "policy_override":
        canon_key = _canonical_policy_key(str(payload.get("key", "")))
        return _POLICY_DOMAIN_BY_CANON_KEY.get(canon_key, "config")
    return _RECORD_DOMAIN_BY_KIND[kind]


def _resolve_lineage_ids(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> set[str] | None:
    if lineage_ids is not None:
        return lineage_ids
    if head_id is not None or message_events(events):
        return {str(m["id"]) for m in message_lineage(events, head_id=head_id) if m.get("id")}
    return None


def _iter_lineage_events(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
    start_idx: int = 0,
) -> Iterator[tuple[dict, str | None]]:
    resolved_ids = _resolve_lineage_ids(events, head_id=head_id, lineage_ids=lineage_ids)
    for event in events[start_idx:]:
        source_id = event.get("related_to")
        if (
            resolved_ids is not None
            and isinstance(source_id, str)
            and source_id not in resolved_ids
        ):
            continue
        yield event, source_id if isinstance(source_id, str) else None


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


def _empty_scope_state() -> dict[str, Any]:
    return {
        "scalars": {},
        "sources": {},
        "config": {},
        "collections": {
            "shell.allowed_commands": {"added": set(), "removed": set(), "sources": {}}
        },
    }


def _apply_grant_edit(
    scope_state: dict[str, Any], action: str, value: object, source_id: str | None
) -> None:
    coll = scope_state["collections"]["shell.allowed_commands"]
    if action == "reset":
        coll["added"].clear()
        coll["removed"].clear()
        coll["sources"].clear()
        return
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
        if source_id is not None:
            coll["sources"][grant] = source_id


def _reset_scope_scalars(scope_state: dict[str, Any]) -> None:
    scope_state["scalars"].clear()
    scope_state["sources"].clear()
    scope_state["config"] = {}


def _unset_scope_scalar(scope_state: dict[str, Any], key: str, *, prefix_match: bool) -> None:
    if prefix_match:
        keys = [k for k in scope_state["scalars"] if k == key or k.startswith(f"{key}.")]
    else:
        keys = [key]
    for k in keys:
        scope_state["scalars"].pop(k, None)
        scope_state["sources"].pop(k, None)
    scope_state["config"] = delete_config_override(scope_state["config"], key)


def _set_scope_scalar(
    scope_state: dict[str, Any], key: str, value: object, source_id: str | None
) -> None:
    scope_state["scalars"][key] = value
    if source_id is not None:
        scope_state["sources"][key] = source_id
    nested: dict[str, Any] = {}
    parts = config_key_parts(key)
    cur = nested
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value
    scope_state["config"] = merge_config_updates(scope_state["config"], nested)


def _apply_policy_override(
    scopes: dict[str, dict[str, Any]], payload: dict[str, Any], source_id: str | None
) -> None:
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
        return
    canon_key = _canonical_policy_key(key)
    is_grant_edit = action in {"add", "remove", "reset"} or (
        action == "unset" and value is not None
    )
    if canon_key == "shell.allowed_commands" and is_grant_edit:
        _apply_grant_edit(scopes[scope], action, value, source_id)
    elif action == "restore":
        _reset_scope_scalars(scopes[scope])
    elif action == "unset":
        _unset_scope_scalar(scopes[scope], canon_key, prefix_match=True)
    elif action == "set":
        if canon_key == "llm.target":
            if isinstance(value, str) and value.strip():
                _set_scope_scalar(scopes[scope], canon_key, value.strip(), source_id)
        else:
            _set_scope_scalar(scopes[scope], canon_key, value, source_id)


def _apply_shell_scope_grant(
    scopes: dict[str, dict[str, Any]], payload: dict[str, Any], source_id: str | None
) -> None:
    scope = payload.get("scope", "session")
    if scope == "head":
        scope = "session"
    if scope not in HISTORY_POLICY_SCOPES:
        return
    action = payload.get("action")
    grant = payload.get("grant")
    if action == "reset":
        _apply_grant_edit(scopes[scope], "reset", None, source_id)
    elif action in {"add", "remove", "unset"} and isinstance(grant, str) and grant:
        _apply_grant_edit(
            scopes[scope], "remove" if action == "unset" else action, grant, source_id
        )


def _apply_target_selection(
    scopes: dict[str, dict[str, Any]], payload: dict[str, Any], source_id: str | None
) -> None:
    action = payload.get("action")
    target_id = payload.get("target_id")
    if action in {"unset", "clear"}:
        _unset_scope_scalar(scopes["session"], "llm.target", prefix_match=False)
    elif action == "set" and isinstance(target_id, str) and target_id.strip():
        _set_scope_scalar(scopes["session"], "llm.target", target_id.strip(), source_id)


def _apply_config_override(
    scopes: dict[str, dict[str, Any]], payload: dict[str, Any], source_id: str | None
) -> None:
    op = payload.get("__op__")
    if op == "restore":
        _reset_scope_scalars(scopes["session"])
    elif op == "unset":
        dotted = payload.get("key")
        if isinstance(dotted, str) and dotted:
            _unset_scope_scalar(scopes["session"], dotted, prefix_match=False)
    else:
        scopes["session"]["config"] = merge_config_updates(scopes["session"]["config"], payload)
        for k, v in _flatten_dict(payload).items():
            scopes["session"]["scalars"][k] = v
            if source_id is not None:
                scopes["session"]["sources"][k] = source_id


_POLICY_EVENT_HANDLERS = {
    "policy_override": _apply_policy_override,
    "shell_scope_grant": _apply_shell_scope_grant,
    "target_selection": _apply_target_selection,
    "config_override": _apply_config_override,
}


def _build_policy_state_result(scopes: dict[str, dict[str, Any]]) -> dict[str, Any]:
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
    if "shell.allowed_commands" in scalar_sources:
        scalar_sources.setdefault("shell.allowed", scalar_sources["shell.allowed_commands"])
    if "shell.allowed_commands" in effective_scalars:
        effective_scalars.setdefault("shell.allowed", effective_scalars["shell.allowed_commands"])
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
    return {
        "scopes": scopes,
        "effective": effective_scalars,
        "sources": scalar_sources,
        "shell_grants": shell_grants,
        "scalars": {scope: dict(scopes[scope]["scalars"]) for scope in POLICY_SCOPES},
        "config_overrides": config_overrides,
        "target": effective_scalars.get("llm.target"),
    }


def active_policy_state(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> dict[str, Any]:
    scopes = {scope: _empty_scope_state() for scope in POLICY_SCOPES}
    start_idx = _session_policy_start_index(events, head_id=head_id)
    for event, source_id in _iter_lineage_events(
        events, head_id=head_id, lineage_ids=lineage_ids, start_idx=start_idx
    ):
        handler = _POLICY_EVENT_HANDLERS.get(str(event.get("kind", "")))
        payload = event.get("payload")
        if handler is not None and isinstance(payload, dict):
            handler(scopes, payload, source_id)
    return _build_policy_state_result(scopes)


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
    """Return accumulated nested config overrides from all config_override records."""
    return active_policy_state(events, head_id=head_id, lineage_ids=lineage_ids)["config_overrides"]


def active_target_selection(
    events: list[dict],
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> str | None:
    return active_policy_state(events, head_id=head_id, lineage_ids=lineage_ids)["target"]
