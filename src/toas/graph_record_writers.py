from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict, Unpack

from .graph_io_edges import append_nodes, read_log

AppendNodesFn = Callable[[str, list[dict]], Any]

_STATE_STEP_RECORD_KINDS = frozenset(
    {
        "state_transition",
        "state_diff",
        "state_snapshot",
        "state_observation",
        "state_tool_request",
        "state_tool_result",
        "state_projection_selection",
        "state_key_designation",
    }
)


class PolicyOverrideOptions(TypedDict, total=False):
    value: object
    source_message_id: str | None
    append_nodes_fn: AppendNodesFn | None


class SurfaceGuardrailOptions(TypedDict, total=False):
    append_nodes_fn: AppendNodesFn | None


class CommandResultOptions(TypedDict, total=False):
    context_update: dict | None
    workspace_update: dict | None
    spill_telemetry: list[dict] | None


def _emit_record(path: str, record: dict, append_nodes_fn: AppendNodesFn | None = None) -> dict:
    (append_nodes_fn or append_nodes)(path, [record])
    return record


def write_anchor_record(
    path: str,
    *,
    offset: int,
    node_id: str,
    append_nodes_fn: AppendNodesFn | None = None,
) -> dict:
    return _emit_record(
        path, {"kind": "anchor", "payload": {"offset": offset, "node_id": node_id}}, append_nodes_fn
    )


def ensure_anchor_record(path: str, *, offset: int, node_id: str) -> dict | None:
    for event in reversed(read_log(path)):
        if event.get("kind") != "anchor":
            continue
        payload = event["payload"]
        if payload["offset"] == offset and payload["node_id"] == node_id:
            return None
        break
    return write_anchor_record(path, offset=offset, node_id=node_id)


def write_command_context_record(
    path: str,
    *,
    cwd: str,
    previous_cwd: str | None = None,
    source_message_id: str | None = None,
    append_nodes_fn: AppendNodesFn | None = None,
) -> dict:
    payload = {"cwd": cwd}
    if previous_cwd is not None:
        payload["previous_cwd"] = previous_cwd
    record: dict[str, Any] = {"kind": "command_context", "payload": payload}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    return _emit_record(path, record, append_nodes_fn)


def write_workspace_scope_record(
    path: str,
    *,
    mode: str,
    roots: list[str],
    source_message_id: str | None = None,
    append_nodes_fn: AppendNodesFn | None = None,
) -> dict:
    record: dict[str, Any] = {"kind": "workspace_scope", "payload": {"mode": mode, "roots": roots}}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    return _emit_record(path, record, append_nodes_fn)


def write_config_override_record(
    path: str,
    nested: dict,
    *,
    source_message_id: str | None = None,
    append_nodes_fn: AppendNodesFn | None = None,
) -> dict:
    record: dict[str, Any] = {"kind": "config_override", "payload": nested}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    return _emit_record(path, record, append_nodes_fn)


def write_config_load_resolution_record(
    path: str,
    payload: dict,
    *,
    source_message_id: str | None = None,
    append_nodes_fn: AppendNodesFn | None = None,
) -> dict:
    record: dict[str, Any] = {"kind": "config_load_resolution", "payload": payload}
    if source_message_id is not None:
        record["related_to"] = source_message_id
    return _emit_record(path, record, append_nodes_fn)


def write_policy_override_record(
    path: str,
    *,
    key: str,
    scope: str,
    action: str,
    **options: Unpack[PolicyOverrideOptions],
) -> dict:
    payload: dict[str, object] = {"key": key, "scope": scope, "action": action}
    if (value := options.get("value")) is not None:
        payload["value"] = value
    record: dict[str, Any] = {"kind": "policy_override", "payload": payload}
    if (source_message_id := options.get("source_message_id")) is not None:
        record["related_to"] = source_message_id
    return _emit_record(path, record, options.get("append_nodes_fn"))


def write_surface_bind_record(
    path: str,
    *,
    surface_id: str,
    transcript_path: str,
    reason: str | None = None,
    append_nodes_fn: AppendNodesFn | None = None,
) -> dict:
    payload: dict[str, str] = {"surface_id": surface_id, "transcript_path": transcript_path}
    if isinstance(reason, str) and reason:
        payload["reason"] = reason
    return _emit_record(path, {"kind": "surface_bind", "payload": payload}, append_nodes_fn)


def write_surface_select_record(
    path: str, *, surface_id: str, append_nodes_fn: AppendNodesFn | None = None
) -> dict:
    return _emit_record(
        path, {"kind": "surface_select", "payload": {"surface_id": surface_id}}, append_nodes_fn
    )


def write_surface_rebind_record(
    path: str,
    *,
    surface_id: str,
    from_head_id: str,
    to_head_id: str,
    reason: str,
    append_nodes_fn: AppendNodesFn | None = None,
) -> dict:
    return _emit_record(
        path,
        {
            "kind": "surface_rebind",
            "payload": {
                "surface_id": surface_id,
                "from_head_id": from_head_id,
                "to_head_id": to_head_id,
                "reason": reason,
            },
        },
        append_nodes_fn,
    )


def write_surface_guardrail_record(
    path: str,
    *,
    surface_id: str,
    candidate_parent_id: str,
    decision: str,
    reason: str,
    override: bool,
    **options: Unpack[SurfaceGuardrailOptions],
) -> dict:
    return _emit_record(
        path,
        {
            "kind": "surface_guardrail",
            "payload": {
                "surface_id": surface_id,
                "candidate_parent_id": candidate_parent_id,
                "decision": decision,
                "reason": reason,
                "override": override,
            },
        },
        options.get("append_nodes_fn"),
    )


@dataclass(frozen=True)
class RunRecordSpec:
    run_id: str
    status: str
    workdir: str | None = None
    detail: str | None = None
    recovery: dict | None = None
    session_path: str | None = None
    host_pid: int | None = None
    timestamp: float | None = None
    turn_limit: int | None = None


def write_run_spec(path: str, spec: RunRecordSpec) -> dict:
    payload: dict[str, Any] = {"run_id": spec.run_id, "status": spec.status}
    for key, val in (
        ("recovery", spec.recovery),
        ("turn_limit", spec.turn_limit),
        ("workdir", spec.workdir if isinstance(spec.workdir, str) and spec.workdir else None),
        ("detail", spec.detail if isinstance(spec.detail, str) and spec.detail else None),
        (
            "session_path",
            spec.session_path if isinstance(spec.session_path, str) and spec.session_path else None,
        ),
        (
            "host_pid",
            spec.host_pid if isinstance(spec.host_pid, int) and spec.host_pid > 0 else None,
        ),
        ("timestamp", float(spec.timestamp) if spec.timestamp is not None else None),
    ):
        if val is not None:
            payload[key] = val
    return _emit_record(path, {"kind": "run", "payload": payload})


def write_run_record(
    path: str,
    *,
    run_id: str,
    status: str,
    workdir: str | None = None,
    detail: str | None = None,
    recovery: dict | None = None,
) -> dict:
    return write_run_spec(
        path,
        RunRecordSpec(
            run_id=run_id, status=status, workdir=workdir, detail=detail, recovery=recovery
        ),
    )


def write_backend_lifecycle_record(
    path: str,
    *,
    action: str,
    status: str,
    mode: str,
    pid: int | None = None,
    detail: str | None = None,
) -> dict:
    payload: dict = {"action": action, "status": status, "mode": mode}
    if isinstance(pid, int) and pid > 0:
        payload["pid"] = pid
    if isinstance(detail, str) and detail:
        payload["detail"] = detail
    return _emit_record(path, {"kind": "backend_lifecycle", "payload": payload})


def write_command_request_record(
    path: str,
    *,
    command: str,
    args: list[str],
    related_to: str | None = None,
    target_head_id: str | None = None,
    details: dict | None = None,
) -> dict:
    request_id = f"c{len(read_log(path))}"
    payload: dict = {"id": request_id, "command": command, "args": args}
    if target_head_id is not None:
        payload["target_head_id"] = target_head_id
    payload.update(details or {})
    record: dict[str, Any] = {"kind": "command_request", "payload": payload}
    if related_to is not None:
        record["related_to"] = related_to
    return _emit_record(path, record)


def write_command_result_record(
    path: str,
    *,
    request_id: str,
    ok: bool,
    content: str,
    **options: Unpack[CommandResultOptions],
) -> dict:
    payload: dict = {"ok": ok, "content": content}
    for key in ("context_update", "workspace_update"):
        if (val := options.get(key)) is not None:
            payload[key] = val
    record: dict[str, Any] = {
        "kind": "command_result",
        "payload": payload,
        "related_to": request_id,
    }
    if (spill := options.get("spill_telemetry")) is not None:
        record["spill_telemetry"] = spill
    return _emit_record(path, record)


def write_staged_recovery_record(
    path: str,
    *,
    related_to: str,
    role: str,
    content: str,
) -> dict:
    """Persist a non-authoritative staged recovery projection for rebuild."""
    return _emit_record(
        path,
        {
            "kind": "staged_recovery",
            "related_to": related_to,
            "payload": {"role": role, "content": content},
        },
    )


def write_lens_artifact_record(
    path: str,
    *,
    action: str,
    title: str | None = None,
    distillation: str | None = None,
    source_pointers: list[str] | None = None,
    use_when: str | None = None,
) -> dict:
    payload: dict[str, Any] = {"action": action}
    for key, val in (
        ("title", title),
        ("distillation", distillation),
        ("source_pointers", source_pointers),
        ("use_when", use_when),
    ):
        if val is not None:
            payload[key] = val
    return _emit_record(path, {"kind": "lens_artifact", "payload": payload})


def write_tool_request_record(
    path: str, *, message_id: str, plan: list[dict] | dict, metadata: dict | None = None
) -> dict:
    record: dict[str, Any] = {"kind": "tool_request", "related_to": message_id, "payload": plan}
    if metadata:
        record["metadata"] = metadata
    return _emit_record(path, record)


def write_tool_result_record(
    path: str,
    *,
    message_id: str,
    payload: dict,
    spill_telemetry: list[dict] | None = None,
    metadata: dict | None = None,
) -> dict:
    record: dict[str, Any] = {"kind": "tool_result", "related_to": message_id, "payload": payload}
    if spill_telemetry is not None:
        record["spill_telemetry"] = spill_telemetry
    if metadata:
        record["metadata"] = metadata
    return _emit_record(path, record)


def append_state_step_records(path: str, records: list[dict]) -> None:
    """Append typed state-step facts without allocating message-event IDs."""
    if any(record.get("kind") not in _STATE_STEP_RECORD_KINDS for record in records):
        raise ValueError("state-step record batch contains an unsupported record kind")
    append_nodes(path, records)


def state_step_records(path: str) -> list[dict]:
    """Return state-step facts in durable append order."""
    return [record for record in read_log(path) if record.get("kind") in _STATE_STEP_RECORD_KINDS]
