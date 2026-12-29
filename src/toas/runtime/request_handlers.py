from collections.abc import Callable
from pathlib import Path

from .async_lifecycle_envelope_adapter import add_lifecycle_envelope, add_status_envelope
from .control_plane import build_control_plane_snapshot, build_observer_info
from .intention_outline import build_transcript_outline, parse_depth_value
from .request_ops import host_directory, normalize_workdir
from .run_recovery import find_recovery, recovery_state
from .shell_time_limit import adjust_async_step_time_limit
from .staged_call_views import flip_view_document


def handle_status(payload: dict) -> dict:
    _ = payload
    return add_status_envelope({"status": "ok", "capabilities": ["step_async.session_text"]})


def handle_control_plane_snapshot(payload: dict) -> dict:
    workdir = str(host_directory() / normalize_workdir(str(payload.get("workdir", "."))))
    observer = build_observer_info(scope="session_host", attached=True, endpoint="stdio")
    return add_status_envelope(build_control_plane_snapshot(workdir=workdir, observer=observer))


def handle_outline(payload: dict) -> dict:
    return build_transcript_outline(
        payload["text"],
        max_depth=parse_depth_value(payload.get("depth", "2")),
        turns_mode=payload.get("turns", False),
    )


def handle_recovery_state(payload: dict) -> dict:
    workdir = host_directory() / normalize_workdir(payload["workdir"])
    try:
        match = find_recovery(workdir, payload["session_path"], payload.get("run_id"))
    except KeyError as exc:
        raise ValueError(f"invalid run record: missing {exc}") from exc
    return recovery_state(match, payload["text"])


def handle_flip_view(payload: dict) -> dict:
    workdir = host_directory() / normalize_workdir(str(payload.get("workdir", ".")))
    events_raw = payload.get("events_path")
    events_path = Path(normalize_workdir(events_raw)) if isinstance(events_raw, str) else None
    return flip_view_document(
        str(payload["text"]),
        workdir=workdir,
        view=payload.get("view"),
        cursor_line=payload.get("line"),
        events_path=events_path,
    )


def handle_step_async(payload: dict, *, start_async_step_fn) -> dict:
    # Default async execution must remain promptly cancellable.
    return start_async_step_fn(payload)


def handle_step_async_cold(payload: dict, *, start_async_step_fn) -> dict:
    return start_async_step_fn(payload)


def handle_watch(payload: dict, *, watch_async_step_fn) -> dict:
    return watch_async_step_fn(payload)


def handle_stream_read(payload: dict, *, stream_read_async_step_fn) -> dict:
    return stream_read_async_step_fn(payload)


def handle_stream_subscribe(payload: dict, *, stream_read_async_step_fn) -> dict:
    return stream_read_async_step_fn(payload)


def handle_cancel(payload: dict, *, cancel_async_step_fn) -> dict:
    return cancel_async_step_fn(payload)


def handle_backend_status(payload: dict, *, managed_backend_status_fn) -> dict:
    mode = str(payload.get("mode", "external")).strip() or "external"
    workdir = str(host_directory() / normalize_workdir(str(payload.get("workdir", "."))))
    return add_status_envelope(managed_backend_status_fn(mode=mode, workdir=workdir))


def handle_backend_start(payload: dict, *, managed_backend_start_fn) -> dict:
    return add_lifecycle_envelope(managed_backend_start_fn(payload), kind="accepted")


def handle_backend_stop(payload: dict, *, managed_backend_stop_fn) -> dict:
    return add_lifecycle_envelope(managed_backend_stop_fn(payload), kind="cancelled")


def handle_backend_restart(payload: dict, *, managed_backend_restart_fn) -> dict:
    return add_lifecycle_envelope(managed_backend_restart_fn(payload), kind="accepted")


def build_op_handlers(
    *,
    handle_status_fn,
    handle_step_async_fn,
    handle_step_async_cold_fn,
    handle_watch_fn,
    handle_stream_read_fn,
    handle_stream_subscribe_fn,
    handle_cancel_fn,
    handle_backend_status_fn,
    handle_backend_start_fn,
    handle_backend_stop_fn,
    handle_backend_restart_fn,
) -> dict[str, Callable[..., dict]]:
    return {
        "status": handle_status_fn,
        "control_plane_snapshot": handle_control_plane_snapshot,
        "flip_view": handle_flip_view,
        "outline": handle_outline,
        "recovery_state": handle_recovery_state,
        "step_async": handle_step_async_fn,
        "step_async_cold": handle_step_async_cold_fn,
        "watch": handle_watch_fn,
        "stream_read": handle_stream_read_fn,
        "stream_subscribe": handle_stream_subscribe_fn,
        "cancel": handle_cancel_fn,
        "time_limit": adjust_async_step_time_limit,
        "backend_status": handle_backend_status_fn,
        "backend_start": handle_backend_start_fn,
        "backend_stop": handle_backend_stop_fn,
        "backend_restart": handle_backend_restart_fn,
    }
