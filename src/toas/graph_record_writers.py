def write_anchor_record(path: str, *, offset: int, node_id: str, append_nodes_fn) -> dict:
    record = {"kind": "anchor", "payload": {"offset": offset, "node_id": node_id}}
    append_nodes_fn(path, [record])
    return record


def write_command_context_record(
    path: str,
    *,
    cwd: str,
    previous_cwd: str | None = None,
    source_message_id: str | None = None,
    append_nodes_fn,
) -> dict:
    payload = {"cwd": cwd}
    if previous_cwd is not None:
        payload["previous_cwd"] = previous_cwd
    record = {"kind": "command_context", "payload": payload}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    append_nodes_fn(path, [record])
    return record


def write_workspace_scope_record(
    path: str,
    *,
    mode: str,
    roots: list[str],
    source_message_id: str | None = None,
    append_nodes_fn,
) -> dict:
    record = {"kind": "workspace_scope", "payload": {"mode": mode, "roots": roots}}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    append_nodes_fn(path, [record])
    return record


def write_config_override_record(
    path: str, nested: dict, *, source_message_id: str | None = None, append_nodes_fn
) -> dict:
    record = {"kind": "config_override", "payload": nested}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    append_nodes_fn(path, [record])
    return record


def write_config_load_resolution_record(
    path: str, payload: dict, *, source_message_id: str | None = None, append_nodes_fn
) -> dict:
    record = {"kind": "config_load_resolution", "payload": payload}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    append_nodes_fn(path, [record])
    return record


def write_policy_override_record(
    path: str,
    *,
    key: str,
    scope: str,
    action: str,
    value: object = None,
    source_message_id: str | None = None,
    append_nodes_fn,
) -> dict:
    payload: dict[str, object] = {
        "key": key,
        "scope": scope,
        "action": action,
    }
    if value is not None:
        payload["value"] = value
    record = {"kind": "policy_override", "payload": payload}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    append_nodes_fn(path, [record])
    return record


def write_surface_bind_record(
    path: str,
    *,
    surface_id: str,
    transcript_path: str,
    reason: str | None,
    append_nodes_fn,
) -> dict:
    payload: dict[str, str] = {
        "surface_id": surface_id,
        "transcript_path": transcript_path,
    }
    if isinstance(reason, str) and reason:
        payload["reason"] = reason
    record = {"kind": "surface_bind", "payload": payload}
    append_nodes_fn(path, [record])
    return record


def write_surface_select_record(path: str, *, surface_id: str, append_nodes_fn) -> dict:
    record = {"kind": "surface_select", "payload": {"surface_id": surface_id}}
    append_nodes_fn(path, [record])
    return record


def write_surface_rebind_record(
    path: str,
    *,
    surface_id: str,
    from_head_id: str,
    to_head_id: str,
    reason: str,
    append_nodes_fn,
) -> dict:
    record = {
        "kind": "surface_rebind",
        "payload": {
            "surface_id": surface_id,
            "from_head_id": from_head_id,
            "to_head_id": to_head_id,
            "reason": reason,
        },
    }
    append_nodes_fn(path, [record])
    return record


def write_surface_guardrail_record(
    path: str,
    *,
    surface_id: str,
    candidate_parent_id: str,
    decision: str,
    reason: str,
    override: bool,
    append_nodes_fn,
) -> dict:
    record = {
        "kind": "surface_guardrail",
        "payload": {
            "surface_id": surface_id,
            "candidate_parent_id": candidate_parent_id,
            "decision": decision,
            "reason": reason,
            "override": override,
        },
    }
    append_nodes_fn(path, [record])
    return record


def write_run_record(
    path: str,
    *,
    run_id: str,
    status: str,
    workdir: str | None = None,
    detail: str | None = None,
    recovery: dict | None = None,
) -> dict:
    from .graph import append_nodes

    payload: dict = {"run_id": run_id, "status": status}
    if recovery is not None:
        payload["recovery"] = recovery
    if isinstance(workdir, str) and workdir:
        payload["workdir"] = workdir
    if isinstance(detail, str) and detail:
        payload["detail"] = detail
    record = {"kind": "run", "payload": payload}
    append_nodes(path, [record])
    return record


def write_backend_lifecycle_record(
    path: str,
    *,
    action: str,
    status: str,
    mode: str,
    pid: int | None = None,
    detail: str | None = None,
) -> dict:
    from .graph import append_nodes

    payload: dict = {"action": action, "status": status, "mode": mode}
    if isinstance(pid, int) and pid > 0:
        payload["pid"] = pid
    if isinstance(detail, str) and detail:
        payload["detail"] = detail
    record = {"kind": "backend_lifecycle", "payload": payload}
    append_nodes(path, [record])
    return record
