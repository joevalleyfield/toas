"""Branch-local config, load-resolution, and command-context declaration replay."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ..config import _nested_override, apply_overrides
from ..config_overrides import delete_config_override, merge_config_updates
from ..config_parsing import config_set_value, endpoint_config_field
from .operator_command_parse import split_operator_command
from .operator_config_endpoint_ops import endpoint_declaration_update


def requires_execution_evidence(node: dict) -> bool:
    """Return True when a node requires durable execution events for replay."""
    return node.get("metadata", {}).get("execution_requires_evidence") is True


def apply_live_config_update(*, config, baseline_config, overrides: dict, update: dict):
    """Apply one live config delta, unset, or restore against the branch baseline."""
    operation = update.get("__op__")
    if operation == "restore":
        return baseline_config, {}
    if operation == "unset":
        dotted_key = update.get("key")
        if not isinstance(dotted_key, str) or not dotted_key:
            return config, overrides
        remaining = delete_config_override(overrides, dotted_key)
        return apply_overrides(baseline_config, remaining), remaining
    merged = merge_config_updates(overrides, update)
    return apply_overrides(config, update), merged


def adjacent_config_load_resolution(
    *, source_message_id: str | None, events: list[dict]
) -> dict | None:
    """Return the immutable result written immediately after one load control."""
    if not source_message_id:
        return None
    idx = next((i for i, e in enumerate(events[:-1]) if e.get("id") == source_message_id), None)
    if idx is None:
        return None
    skipped = {"command_request", "command_result"}
    res = next((e for e in events[idx + 1 :] if e.get("kind") not in skipped), {})
    payload = res.get("payload")
    if (
        res.get("kind") != "config_load_resolution"
        or res.get("related_to") != source_message_id
        or not isinstance(payload, dict)
        or payload.get("reconstitution_eligible") is not True
    ):
        return None
    delta = payload.get("delta")
    return delta if isinstance(delta, dict) and delta else None


def _policy_override_update(payload: dict) -> dict | None:
    key, action = payload["key"], payload["action"]
    if key in {"shell.allowed", "shell.allowed_commands"} and (
        action in {"add", "remove", "reset"}
        or (action == "unset" and payload.get("value") is not None)
    ):
        return None
    return (
        _nested_override(key, payload["value"])
        if action == "set"
        else {"__op__": action, "key": key}
    )


def _evidence_config_updates(source_id: str | None, events: list[dict]) -> list[dict]:
    updates: list[dict] = []
    for event in events:
        if not source_id or event.get("related_to") != source_id:
            continue
        kind, payload = event.get("kind"), event.get("payload", {})
        if kind == "config_override":
            updates.append(payload)
        elif kind == "policy_override":
            update = _policy_override_update(payload)
            if update is not None:
                updates.append(update)
    return updates


def _is_valid_config_key(step_mod, key: str) -> bool:
    return key in step_mod.valid_config_keys() or endpoint_config_field(key) is not None


def _config_set_update(
    args: list[str], *, step_mod, config, node: dict, events: list[dict]
) -> dict | None:
    del node, events
    if len(args) != 4 or not _is_valid_config_key(step_mod, args[2]):
        return None
    try:
        updated = step_mod.apply_dotted_override(config, args[2], args[3])
    except ValueError:
        return None
    return _nested_override(
        args[2], config_set_value(args[2], args[3], step_mod.flatten_config(updated))
    )


def _config_unset_update(
    args: list[str], *, step_mod, config, node: dict, events: list[dict]
) -> dict | None:
    del config, node, events
    if len(args) != 3 or not _is_valid_config_key(step_mod, args[2]):
        return None
    return {"__op__": "unset", "key": args[2]}


def _config_restore_update(
    args: list[str], *, step_mod, config, node: dict, events: list[dict]
) -> dict | None:
    del step_mod, config, node, events
    return {"__op__": "restore"} if len(args) == 2 else None


def _config_endpoint_update(
    args: list[str], *, step_mod, config, node: dict, events: list[dict]
) -> dict | None:
    del step_mod, node, events
    if len(args) < 3 or args[2] not in {"add", "set", "remove"}:
        return None
    try:
        return endpoint_declaration_update(args[1:], config=config)
    except ValueError:
        return None


def _config_load_update(
    args: list[str], *, step_mod, config, node: dict, events: list[dict]
) -> dict | None:
    del step_mod, config
    if len(args) not in {2, 3}:
        return None
    provenance = node.get("provenance")
    original_id = provenance.get("restep_of") if isinstance(provenance, dict) else None
    return adjacent_config_load_resolution(
        source_message_id=original_id or node.get("id"),
        events=events,
    )


_CONFIG_LINE_HANDLERS = {
    "set": _config_set_update,
    "unset": _config_unset_update,
    "restore": _config_restore_update,
    "endpoint": _config_endpoint_update,
    "load": _config_load_update,
}


def _direct_config_line_update(
    line: str, *, step_mod, config, node: dict, events: list[dict]
) -> dict | None:
    if not line.startswith("/config "):
        return None
    try:
        args = split_operator_command(line[1:])
    except ValueError:
        return None
    handler = _CONFIG_LINE_HANDLERS.get(args[1]) if len(args) >= 2 else None
    if handler is None:
        return None
    return handler(args, step_mod=step_mod, config=config, node=node, events=events)


def _catalog_config_updates(source_id: str | None, events: list[dict]) -> list[dict]:
    if not source_id:
        return []
    updates: list[dict] = []
    for event in events:
        if event.get("kind") != "config_override" or event.get("related_to") != source_id:
            continue
        llm_update = event.get("payload", {}).get("llm", {})
        catalog_update = {
            key: llm_update[key] for key in ("endpoints", "targets") if key in llm_update
        }
        if catalog_update:
            updates.append({"llm": catalog_update})
    return updates


def _apply_update_batch(
    config,
    baseline_config,
    overrides: dict,
    *,
    updates: list[dict],
    applied: bool,
) -> tuple[Any, dict, bool]:
    for update in updates:
        config, overrides = apply_live_config_update(
            config=config,
            baseline_config=baseline_config,
            overrides=overrides,
            update=update,
        )
        applied = True
    return config, overrides, applied


def branch_config_from_direct_declarations(
    *, step_mod, working: list[dict], baseline_config, events: list[dict] | None = None
):
    """Reduce transcript-native config deltas and proven immutable load results."""
    config = baseline_config
    overrides: dict = {}
    applied = False
    durable_events = events or []
    for node in working[:-1]:
        source_id = node.get("id")
        if requires_execution_evidence(node):
            config, overrides, applied = _apply_update_batch(
                config,
                baseline_config,
                overrides,
                updates=_evidence_config_updates(source_id, durable_events),
                applied=applied,
            )
            continue
        content = node.get("content")
        if isinstance(content, str):
            for line in content.splitlines():
                update = _direct_config_line_update(
                    line, step_mod=step_mod, config=config, node=node, events=durable_events
                )
                if update is not None:
                    config, overrides, applied = _apply_update_batch(
                        config, baseline_config, overrides, updates=[update], applied=applied
                    )
        # Model discovery/capture is observational: retain the recorded catalog
        # on the selected durable message, without probing the endpoint again.
        config, overrides, applied = _apply_update_batch(
            config,
            baseline_config,
            overrides,
            updates=_catalog_config_updates(source_id, durable_events),
            applied=applied,
        )
    return config, applied


def _replay_command_context_events(
    node: dict, events: list[dict]
) -> tuple[str | None, str | None, bool]:
    node_id = node.get("id")
    cwd: str | None = None
    previous_cwd: str | None = None
    applied = False
    for event in events:
        if (
            node_id
            and event.get("kind") == "command_context"
            and event.get("related_to") == node_id
        ):
            cwd = event["payload"]["cwd"]
            previous_cwd = event["payload"].get("previous_cwd")
            applied = True
    return cwd, previous_cwd, applied


def _apply_cd_line(
    line: str,
    *,
    cwd: str,
    previous_cwd: str | None,
    workspace_mode: str,
    workspace_roots: list[str],
) -> tuple[str, str | None, bool]:
    from .operator_command_workspace import _guard_workspace_target, _resolve_cd_target

    if not line.startswith("/cd "):
        return cwd, previous_cwd, False
    try:
        args = split_operator_command(line[1:])
    except ValueError:
        return cwd, previous_cwd, False
    if len(args) != 2 or args[0] != "cd":
        return cwd, previous_cwd, False
    context = SimpleNamespace(
        command_cwd=cwd,
        previous_command_cwd=previous_cwd,
        workspace_mode=workspace_mode,
        workspace_roots=workspace_roots,
    )
    try:
        target = _resolve_cd_target(args[1], context=context)
        _guard_workspace_target(target, args[1], context=context)
    except ValueError:
        return cwd, previous_cwd, False
    return str(target), str(Path(cwd).expanduser().resolve()), True


def _apply_node_cd_lines(
    content: str,
    *,
    cwd: str,
    previous_cwd: str | None,
    workspace_mode: str,
    workspace_roots: list[str],
) -> tuple[str, str | None, bool]:
    applied = False
    for line in content.splitlines():
        cwd, previous_cwd, line_applied = _apply_cd_line(
            line,
            cwd=cwd,
            previous_cwd=previous_cwd,
            workspace_mode=workspace_mode,
            workspace_roots=workspace_roots,
        )
        applied = applied or line_applied
    return cwd, previous_cwd, applied


def branch_command_context_from_direct_declarations(
    *,
    working: list[dict],
    command_cwd: str,
    previous_command_cwd: str | None,
    workspace_mode: str,
    workspace_roots: list[str],
    events: list[dict] | None = None,
) -> tuple[str, str | None, bool]:
    """Reduce valid direct `/cd` declarations before the current frontier."""
    cwd, previous_cwd, applied = command_cwd, previous_command_cwd, False
    for node in working[:-1]:
        if requires_execution_evidence(node):
            ev_cwd, ev_prev, ev_applied = _replay_command_context_events(node, events or [])
            if ev_applied and ev_cwd is not None:
                cwd, previous_cwd, applied = ev_cwd, ev_prev, True
            continue
        if isinstance(node.get("content"), str):
            cwd, previous_cwd, block_applied = _apply_node_cd_lines(
                node["content"],
                cwd=cwd,
                previous_cwd=previous_cwd,
                workspace_mode=workspace_mode,
                workspace_roots=workspace_roots,
            )
            applied = applied or block_applied
    return cwd, previous_cwd, applied
