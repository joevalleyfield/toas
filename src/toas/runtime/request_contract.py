from collections.abc import Callable


def validate_payload_object(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise RuntimeError("payload must be object")
    return payload


def _validate_optional_nonempty_str(payload: dict, key: str) -> None:
    if key not in payload:
        return
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"{key} must be non-empty string")


def _validate_nonempty_str(payload: dict, key: str) -> None:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"{key} must be non-empty string")


def _validate_optional_nonnegative_int(payload: dict, key: str) -> None:
    if key not in payload:
        return
    value = payload.get(key)
    if not isinstance(value, int) or value < 0:
        raise RuntimeError(f"{key} must be int >= 0")


def _validate_optional_positive_int(payload: dict, key: str) -> None:
    if key not in payload:
        return
    value = payload.get(key)
    if not isinstance(value, int) or value <= 0:
        raise RuntimeError(f"{key} must be int > 0")


def _validate_step_fields(payload: object) -> dict:
    out = validate_payload_object(payload)
    _validate_optional_nonempty_str(out, "workdir")
    _validate_optional_nonempty_str(out, "session_path")
    _validate_optional_nonempty_str(out, "session")
    _validate_optional_nonempty_str(out, "host_session_path")
    _validate_optional_positive_int(out, "max_turns")
    if "surface_id" in out:
        raise RuntimeError("surface_id is unsupported in step RPC. Supply session_path.")
    return out


def validate_step_payload(payload: object) -> dict:
    out = _validate_step_fields(payload)
    if "session_text" in out:
        raise RuntimeError("session_text requires step_async")
    return out


def validate_step_async_payload(payload: object) -> dict:
    out = _validate_step_fields(payload)
    if "session_text" in out and not isinstance(out["session_text"], str):
        raise RuntimeError("session_text must be string")
    return out


def validate_watch_payload(payload: object) -> dict:
    out = validate_payload_object(payload)
    _validate_nonempty_str(out, "run_id")
    _validate_optional_nonnegative_int(out, "offset")
    _validate_optional_nonnegative_int(out, "since_seq")
    if "mode" in out:
        mode = out.get("mode")
        if not isinstance(mode, str) or mode not in {"poll", "follow"}:
            raise RuntimeError("mode must be one of: poll, follow")
    _validate_optional_nonempty_str(out, "workdir")
    return out


def validate_stream_read_payload(payload: object) -> dict:
    return validate_watch_payload(payload)


def validate_cancel_payload(payload: object) -> dict:
    out = validate_payload_object(payload)
    _validate_nonempty_str(out, "run_id")
    _validate_optional_nonempty_str(out, "workdir")
    return out


def validate_time_limit_payload(payload: object) -> dict:
    out = validate_payload_object(payload)
    _validate_nonempty_str(out, "run_id")
    action = out.get("action")
    if not isinstance(action, str) or action not in {"double", "remove"}:
        raise RuntimeError("action must be one of: double, remove")
    _validate_optional_nonempty_str(out, "workdir")
    return out


def validate_backend_payload(payload: object) -> dict:
    out = validate_payload_object(payload)
    _validate_optional_nonempty_str(out, "mode")
    _validate_optional_nonempty_str(out, "workdir")
    _validate_optional_nonempty_str(out, "cwd")
    if "command" in out and not isinstance(out.get("command"), list):
        raise RuntimeError("command must be list")
    if "env" in out and not isinstance(out.get("env"), dict):
        raise RuntimeError("env must be object")
    if "health_url" in out and not isinstance(out.get("health_url"), str):
        raise RuntimeError("health_url must be string")
    if "health_timeout_s" in out and not isinstance(out.get("health_timeout_s"), (int, float)):
        raise RuntimeError("health_timeout_s must be number")
    if "fingerprint" in out and not isinstance(out.get("fingerprint"), str):
        raise RuntimeError("fingerprint must be string")
    return out


def validate_status_payload(payload: object) -> dict:
    return validate_payload_object(payload)


def validate_control_plane_snapshot_payload(payload: object) -> dict:
    out = validate_payload_object(payload)
    _validate_optional_nonempty_str(out, "workdir")
    return out


def _validate_editor_text(payload: object) -> dict:
    out = validate_payload_object(payload)
    if not isinstance(out.get("text"), str):
        raise RuntimeError("text must be string")
    _validate_optional_nonempty_str(out, "workdir")
    return out


def validate_outline_payload(payload: object) -> dict:
    out = _validate_editor_text(payload)
    _validate_optional_nonempty_str(out, "depth")
    if not isinstance(out.get("turns", False), bool):
        raise RuntimeError("turns must be bool")
    return out


def validate_recovery_payload(payload: object) -> dict:
    out = _validate_editor_text(payload)
    _validate_nonempty_str(out, "workdir")
    _validate_nonempty_str(out, "session_path")
    _validate_optional_nonempty_str(out, "run_id")
    return out


def validate_flip_view_payload(payload: object) -> dict:
    out = _validate_editor_text(payload)
    _validate_optional_nonempty_str(out, "view")
    _validate_optional_nonempty_str(out, "events_path")
    _validate_optional_positive_int(out, "line")
    return out


def validate_session_continue_payload(payload: object) -> dict:
    out = validate_payload_object(payload)
    _validate_optional_nonempty_str(out, "workdir")
    _validate_optional_nonempty_str(out, "session")
    _validate_optional_nonempty_str(out, "accepted_name")
    _validate_optional_nonempty_str(out, "handoff_id")
    if "session_text" in out:
        _validate_nonempty_str(out, "session")
        _validate_nonempty_str(out, "session_text")
        if "accepted_name" in out:
            _validate_nonempty_str(out, "handoff_id")
    for key in ("ignore_preceding_graph", "exclude_tail"):
        if key in out and not isinstance(out.get(key), bool):
            raise RuntimeError(f"{key} must be bool")
    return out


ASYNC_OPS_WITH_PAYLOAD_ERRORS = {"step_async", "step_async_cold"}


def payload_validators(
    *,
    validate_status: Callable[[object], dict] = validate_status_payload,
    validate_step_async: Callable[[object], dict] = validate_step_async_payload,
    validate_watch: Callable[[object], dict] = validate_watch_payload,
    validate_stream_read: Callable[[object], dict] = validate_stream_read_payload,
    validate_cancel: Callable[[object], dict] = validate_cancel_payload,
    validate_backend: Callable[[object], dict] = validate_backend_payload,
    validate_session_continue: Callable[[object], dict] = validate_session_continue_payload,
) -> dict[str, Callable[[object], dict]]:
    return {
        "status": validate_status,
        "control_plane_snapshot": validate_control_plane_snapshot_payload,
        "flip_view": validate_flip_view_payload,
        "outline": validate_outline_payload,
        "recovery_state": validate_recovery_payload,
        "step": validate_step_payload,
        "step_async": validate_step_async,
        "step_async_cold": validate_step_async,
        "watch": validate_watch,
        "stream_read": validate_stream_read,
        "stream_subscribe": validate_stream_read,
        "cancel": validate_cancel,
        "time_limit": validate_time_limit_payload,
        "backend_status": validate_backend,
        "backend_start": validate_backend,
        "backend_stop": validate_backend,
        "backend_restart": validate_backend,
        "session_continue": validate_session_continue,
    }
