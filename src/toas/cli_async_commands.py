import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .rpc_client import RpcClientError, rpc_request
from .runtime.event_classification import (
    TERMINAL_RUN_STATUSES,
    event_policy,
    is_outer_terminal_event,
)
from .runtime.rendering_edges import (
    StreamDisplay,
)
from .runtime.rendering_edges import (
    stream_event_delta_text as _watch_event_text,  # noqa: F401
)
from .runtime.rpc_edges import require_rpc_enabled, rpc_request_or_exit
from .runtime.session_host_ipc import (
    endpoint_target,
    ensure_local_ipc_host_record,
    journal_cancel_response,
    journal_watch_response,
    probe_host_endpoint,
)
from .runtime.session_host_state import (
    SessionHostRecord,
    clear_session_host_record,
    read_session_host_record,
    record_is_stale,
)


@dataclass(frozen=True)
class AsyncCommandDeps:
    load_operator_config_for_cwd: Callable[[], Any]
    rpc_enabled_for_call: Callable[[], bool]
    rpc_request: Callable[[str, dict | None], dict]
    cwd_resolver: Callable[[], Path]
    print_fn: Callable[..., None]
    sleep_fn: Callable[[float], None]
    resolve_session_host_record: Callable[[Path], SessionHostRecord | None]
    clear_session_host_record: Callable[[Path], None]
    ensure_session_host_record: Callable[[Path], SessionHostRecord | None]
    owner_kind: str
    owner_id: str


def run_step_async(
    deps: AsyncCommandDeps,
    *,
    session_path: str | None = None,
    max_turns: int | None = None,
) -> None:
    operator_config = deps.load_operator_config_for_cwd()
    if operator_config.runtime.async_runs == "disabled":
        raise SystemExit("step --async disabled by runtime.async_runs policy")
    backend_mode = _async_backend_mode(operator_config)
    cwd = deps.cwd_resolver()
    payload: dict[str, object] = {"workdir": str(cwd)}
    if isinstance(session_path, str) and session_path.strip():
        payload["session_path"] = session_path.strip()
    if isinstance(max_turns, int) and max_turns > 0:
        payload["max_turns"] = max_turns
    if backend_mode == "local" and _strict_local_backend_guard_enabled():
        raise SystemExit("step --async local backend not implemented yet")
    host_record = _resolve_or_ensure_session_host_record(deps, cwd, backend_mode=backend_mode)
    if host_record is not None:
        payload["session_host_id"] = host_record.host_id
    if backend_mode == "local":
        target = endpoint_target(host_record) if host_record is not None else None
        if host_record is None or target is None:
            raise SystemExit(
                "step --async failed: local async host unavailable (no surviving owner process)"
            )
        response = rpc_request_or_exit(
            "step_async",
            payload,
            error_prefix="step --async failed",
            request=lambda op, pl: _host_rpc_request(target, op, pl),
        )
    else:
        require_rpc_enabled(
            enabled=deps.rpc_enabled_for_call(), message="step --async requires daemon rpc mode"
        )
        response = rpc_request_or_exit(
            "step_async", payload, error_prefix="step --async failed", request=deps.rpc_request
        )
    run_id = response.get("run_id")
    status = _lifecycle_status_from_response(response)
    if not isinstance(run_id, str) or not run_id:
        raise SystemExit("step --async failed: missing run_id")
    deps.print_fn(
        f"run_id={run_id} status={status} backend={backend_mode}{_host_diag_suffix(host_record)}"
    )


def run_watch(
    run_id: str, *, offset: int = 0, follow: bool = False, deps: AsyncCommandDeps
) -> None:
    operator_config = deps.load_operator_config_for_cwd()
    if operator_config.runtime.streaming_mode == "disabled":
        raise SystemExit("watch disabled by runtime.streaming_mode policy")
    backend_mode = _async_backend_mode(operator_config)
    cwd = deps.cwd_resolver()
    if backend_mode == "local":
        if _strict_local_backend_guard_enabled():
            raise SystemExit("watch local backend not implemented yet")
        watch_request = lambda req: _watch_local_run(deps, cwd, req)
    else:
        require_rpc_enabled(
            enabled=deps.rpc_enabled_for_call(), message="watch requires daemon rpc mode"
        )
        watch_request = lambda payload: rpc_request_or_exit(
            "watch", payload, error_prefix="watch failed", request=deps.rpc_request
        )
    payload = {
        "run_id": run_id,
        "offset": offset,
        "since_seq": 0,
        "workdir": str(cwd),
    }
    display = StreamDisplay()
    while True:
        response = watch_request(payload)
        terminal = _emit_watch_batch(response, display, print_fn=deps.print_fn, live=follow)
        payload["offset"] = int(response.get("next_offset", payload["offset"]))
        payload["since_seq"] = int(response.get("next_seq", payload["since_seq"]))
        status = str(response.get("status", "unknown"))
        if status in TERMINAL_RUN_STATUSES:
            if status != "succeeded":
                error = response.get("error")
                if isinstance(error, str) and error:
                    deps.print_fn(f"\n[run {status}] {error}")
                else:
                    deps.print_fn(f"\n[run {status}]")
            return
        if terminal:
            return
        if not follow:
            deps.print_fn(f"[run {status}] offset={payload['offset']} backend={backend_mode}")
            return
        deps.sleep_fn(0.1)


def _emit_watch_batch(
    response: dict, display: StreamDisplay, *, print_fn: Callable[..., None], live: bool
) -> bool:
    events = _iter_watch_events(response)
    for event in events:
        event_policy(str(event.get("type", "")))
    for text in display.render(events, live=live):
        print_fn(text, end="")
    return any(is_outer_terminal_event(event) for event in events)


def _iter_watch_events(response: dict) -> list[dict]:
    envelopes = response.get("envelopes", [])
    if isinstance(envelopes, list) and envelopes:
        out: list[dict] = []
        for envelope in envelopes:
            if not isinstance(envelope, dict):
                continue
            payload = envelope.get("payload")
            payload_dict = payload if isinstance(payload, dict) else {}
            item: dict[str, Any] = {
                "type": str(envelope.get("kind", "")),
                "payload": payload_dict,
            }
            if envelope.get("final") is True:
                item["final"] = True
            for key in ("lane", "phase"):
                val = envelope.get(key) or payload_dict.get(key)
                if isinstance(val, str) and val:
                    item[key] = val
            out.append(item)
        if out:
            return out
    events = response.get("events", [])
    if isinstance(events, list):
        return [event for event in events if isinstance(event, dict)]
    return []


def run_cancel(run_id: str, deps: AsyncCommandDeps) -> None:
    operator_config = deps.load_operator_config_for_cwd()
    if operator_config.runtime.cancellation_mode == "disabled":
        raise SystemExit("cancel disabled by runtime.cancellation_mode policy")
    backend_mode = _async_backend_mode(operator_config)
    cwd = deps.cwd_resolver()
    payload = {"run_id": run_id, "workdir": str(cwd)}
    host_record = _resolve_or_ensure_session_host_record(
        deps, cwd, backend_mode=backend_mode, allow_ensure=False
    )
    if host_record is not None:
        payload["session_host_id"] = host_record.host_id
    if backend_mode == "local":
        if _strict_local_backend_guard_enabled():
            raise SystemExit("cancel local backend not implemented yet")
        response, host_record = _cancel_local_run(
            deps, cwd, run_id, payload, host_record=host_record
        )
    else:
        require_rpc_enabled(
            enabled=deps.rpc_enabled_for_call(), message="cancel requires daemon rpc mode"
        )
        response = rpc_request_or_exit(
            "cancel", payload, error_prefix="cancel failed", request=deps.rpc_request
        )
    status = _lifecycle_status_from_response(response)
    deps.print_fn(
        f"run_id={run_id} status={status} backend={backend_mode}{_host_diag_suffix(host_record)}"
    )


def _resolve_active_session_host_record(
    deps: AsyncCommandDeps, cwd: Path
) -> SessionHostRecord | None:
    record = deps.resolve_session_host_record(cwd)
    if record is None:
        return None
    if record_is_stale(record):
        deps.clear_session_host_record(cwd)
        return None
    return record


def _resolve_or_ensure_session_host_record(
    deps: AsyncCommandDeps, cwd: Path, *, backend_mode: str, allow_ensure: bool = True
) -> SessionHostRecord | None:
    record = _resolve_active_session_host_record(deps, cwd)
    if record is not None:
        if deps.owner_kind == "shell" and record.owner_kind == "editor":
            raise SystemExit(
                f"async lifecycle host is editor-owned (host={record.host_id}, owner={record.owner_id or 'editor'}); "
                "shell attach is refused while editor owner is active"
            )
        if backend_mode != "local":
            return record
        target = endpoint_target(record)
        if target is not None and _probe_local_host(target):
            return record
        deps.clear_session_host_record(cwd)
    if backend_mode != "local" or not allow_ensure:
        return None
    try:
        ensured = deps.ensure_session_host_record(cwd)
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"step --async failed: {exc}") from exc
    if ensured is None:
        return None
    if record_is_stale(ensured):
        deps.clear_session_host_record(cwd)
        return None
    return ensured


def _host_diag_suffix(record: SessionHostRecord | None) -> str:
    if record is None:
        return ""
    return f" host={record.host_id}"


def _lifecycle_status_from_response(response: dict) -> str:
    envelope = response.get("envelope")
    if isinstance(envelope, dict):
        payload = envelope.get("payload")
        if isinstance(payload, dict):
            status = payload.get("status")
            if isinstance(status, str) and status:
                return status
    return str(response.get("status", "unknown"))


def _async_backend_mode(operator_config: Any) -> str:
    env_mode = os.environ.get("TOAS_ASYNC_BACKEND_MODE", "").strip().lower()
    if env_mode:
        return env_mode
    mode = str(getattr(operator_config.runtime, "async_backend_mode", "local")).strip().lower()
    return mode or "local"


def _strict_local_backend_guard_enabled() -> bool:
    raw = os.environ.get("TOAS_ASYNC_LOCAL_STRICT_GUARD", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _host_rpc_request(endpoint: str | Path, op: str, payload: dict) -> dict:
    return rpc_request(op, payload, endpoint=endpoint)


def _probe_local_host(endpoint: str | Path) -> bool:
    return probe_host_endpoint(endpoint)


def _watch_local_run(deps: AsyncCommandDeps, cwd: Path, payload: dict) -> dict:
    run_id = str(payload["run_id"])
    offset = int(payload.get("offset", 0))
    record = _resolve_active_session_host_record(deps, cwd)
    target = endpoint_target(record) if record is not None else None
    if record is not None and target is not None:
        try:
            return _host_rpc_request(target, "watch", payload)
        except RpcClientError as exc:
            if "unknown run_id" not in str(exc) and record_is_stale(record):
                deps.clear_session_host_record(cwd)
    return journal_watch_response(cwd, run_id, offset=offset)


def _cancel_local_run(
    deps: AsyncCommandDeps,
    cwd: Path,
    run_id: str,
    payload: dict,
    *,
    host_record: SessionHostRecord | None,
) -> tuple[dict, SessionHostRecord | None]:
    target = endpoint_target(host_record) if host_record is not None else None
    if host_record is not None and target is not None:
        try:
            return _host_rpc_request(target, "cancel", payload), host_record
        except RpcClientError as exc:
            if "unknown run_id" not in str(exc) and record_is_stale(host_record):
                deps.clear_session_host_record(cwd)
    return journal_cancel_response(cwd, run_id), None


def backend_payload_from_config(operator_config: Any, cwd: Path) -> dict:
    from .runtime.policy import PolicyResolver

    resolved = PolicyResolver().resolve_backend_startup(operator_config, cwd)
    payload: dict = {
        "workdir": str(cwd),
        "mode": resolved.mode,
        "command": list(resolved.command),
        "cwd": resolved.cwd,
        "env": resolved.env,
        "health_url": resolved.health_url,
        "health_timeout_s": resolved.health_timeout_s,
        "fingerprint": resolved.fingerprint,
    }
    return payload


def run_backend(action: str, deps: AsyncCommandDeps) -> None:
    action = action.strip().lower()
    if action not in {"start", "stop", "restart", "status"}:
        raise SystemExit("usage: toas backend [start|stop|restart|status]")
    operator_config = deps.load_operator_config_for_cwd()
    payload = backend_payload_from_config(operator_config, deps.cwd_resolver())
    if deps.rpc_enabled_for_call():
        op = {
            "start": "backend_start",
            "stop": "backend_stop",
            "restart": "backend_restart",
            "status": "backend_status",
        }[action]
        response = rpc_request_or_exit(
            op, payload, error_prefix=f"backend {action} failed", request=deps.rpc_request
        )
    else:
        response = _run_backend(action, payload)
    mode = response.get("mode", operator_config.backend.mode)
    status = _lifecycle_status_from_response(response)
    pid = response.get("pid")
    detail = _lifecycle_detail_from_response(response)
    if isinstance(pid, int):
        deps.print_fn(f"backend mode={mode} status={status} pid={pid}")
    else:
        deps.print_fn(f"backend mode={mode} status={status}")
    if isinstance(detail, str) and detail:
        deps.print_fn(f"detail: {detail}")


def _run_backend(action: str, payload: dict) -> dict:
    from .graph import write_backend_lifecycle_record
    from .runtime.async_activity_store_api import has_active_runs
    from .runtime.model_backend_lifecycle import (
        ModelBackendLifecycle,
        make_graph_event_writer,
        request_from_payload,
        result_to_dict,
    )

    lc = ModelBackendLifecycle(
        active_runs_fn=has_active_runs,
        event_writer_fn=make_graph_event_writer(write_backend_lifecycle_record),
    )
    req = request_from_payload(payload)
    op = {"start": lc.start, "stop": lc.stop, "restart": lc.restart, "status": lc.status}[action]
    return result_to_dict(op(req))


def _lifecycle_detail_from_response(response: dict) -> str | None:
    envelope = response.get("envelope")
    if isinstance(envelope, dict):
        payload = envelope.get("payload")
        if isinstance(payload, dict):
            detail = payload.get("detail")
            if isinstance(detail, str) and detail:
                return detail
    detail = response.get("detail")
    return detail if isinstance(detail, str) and detail else None


def build_deps(
    *,
    load_operator_config_for_cwd: Callable[[], Any],
    rpc_enabled_for_call: Callable[[], bool],
    rpc_request: Callable[[str, dict | None], dict],
    print_fn: Callable[..., None],
) -> AsyncCommandDeps:
    owner_kind = os.environ.get("TOAS_OWNER_KIND", "shell").strip().lower() or "shell"
    owner_id = os.environ.get("TOAS_OWNER_ID", "").strip()
    return AsyncCommandDeps(
        load_operator_config_for_cwd=load_operator_config_for_cwd,
        rpc_enabled_for_call=rpc_enabled_for_call,
        rpc_request=rpc_request,
        cwd_resolver=lambda: Path.cwd().resolve(),
        print_fn=print_fn,
        sleep_fn=time.sleep,
        resolve_session_host_record=lambda cwd: read_session_host_record(workdir=cwd),
        clear_session_host_record=lambda cwd: clear_session_host_record(workdir=cwd),
        ensure_session_host_record=lambda cwd: ensure_local_ipc_host_record(
            workdir=cwd,
            owner_kind=owner_kind,
            owner_id=owner_id,
        ),
        owner_kind=owner_kind,
        owner_id=owner_id,
    )
