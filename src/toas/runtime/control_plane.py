"""Read-only parallel control-plane snapshot over live runs and hot events."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

from ..config import config_from_discovered_paths
from ..graph import latest_coordination_states, read_log, surface_bindings
from . import async_activity_store_impl as _store
from .activity_health import build_activity_health
from .async_start_adapter import normalize_workdir
from .control_plane_journal import project_journal_runs, turn_limit_detail
from .request_ops import resolve_events_path

_ACTIVE_RUN_STATUSES = {"running", "cancelling"}
_ATTENTION_RUN_STATUSES = {
    "failed",
    "cancelled",
    "orphaned",
    "blocked",
    "turn_limit",
    "interrupted",
}
_ATTENTION_COORD_STATUSES = {"blocked", "off_track", "reached_barrier"}
_TIER_RANK = {"attention": 0, "active": 1, "ready": 2, "idle": 3}
_TIER_GLYPH = {"attention": "!", "active": "▸", "ready": " ", "idle": " "}
_SURFACE_REGISTER_LOCK = threading.Lock()
_OBSERVER_SPEC: dict[str, tuple[str, str, str]] = {
    "local_process": (
        "self_process",
        "local CLI + journal",
        "cross-process runs are projected from events.jsonl with PID liveness checks.",
    ),
    "daemon_rpc": (
        "daemon",
        "daemon RPC + journal",
        "live runs from this daemon plus cross-process runs from events.jsonl.",
    ),
    "session_host": (
        "session_host",
        "session host + journal",
        "live runs from this host plus cross-process runs from events.jsonl.",
    ),
}


def build_observer_info(
    *,
    scope: str = "local_process",
    pid: int | None = None,
    attached: bool = False,
    endpoint: str | None = None,
    rpc_fallback_reason: str | None = None,
) -> dict[str, Any]:
    """Build structured observer-scope metadata describing which live run table produced a snapshot."""
    source, label, limit = _OBSERVER_SPEC[scope]
    resolved_pid = int(pid) if pid is not None else os.getpid()
    if scope == "local_process" and rpc_fallback_reason:
        note = f"Daemon RPC unavailable ({rpc_fallback_reason}); showing {label} — {limit}"
    else:
        note = f"{label[0].upper()}{label[1:]}; {limit}"
    info: dict[str, Any] = {
        "scope": scope,
        "pid": resolved_pid,
        "attached": attached,
        "live_runs_source": source,
        "endpoint": endpoint,
        "cross_host_visible": True,
        "journal_runs_included": True,
        "note": note,
    }
    if rpc_fallback_reason:
        info["rpc_fallback_reason"] = rpc_fallback_reason
    return info


def normalize_surface_path(workdir: str | Path, raw_path: str | Path) -> str:
    """Normalize a transcript path to a workspace-relative POSIX path when inside workdir."""
    root = Path(normalize_workdir(str(workdir))).resolve()
    candidate = Path(normalize_workdir(str(raw_path).strip()))
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return resolved.as_posix()


def default_surface_path(workdir: str | Path) -> str:
    """Return the configured default transcript path for workdir without reading surface_select."""
    try:
        raw = config_from_discovered_paths(workdir=Path(workdir)).session.transcript_path.strip()
    except Exception:
        raw = ""
    return normalize_surface_path(workdir, raw or ".toas/session.md")


def create_and_register_surface_run(options: Any, *, create_run_fn: Any) -> _store.AsyncRun:
    """Enforce 1 active run per (workdir, session_path) and register the AsyncRun atomically."""
    session_path = normalize_surface_path(options.workdir, options.session_path)
    with _SURFACE_REGISTER_LOCK:
        with _store._RUNS_LOCK:
            existing_runs = list(_store._RUNS.values())
        for existing in existing_runs:
            with existing.lock:
                if (
                    existing.workdir == options.workdir
                    and existing.meta.get("session_path") == session_path
                    and existing.status in _ACTIVE_RUN_STATUSES
                ):
                    raise RuntimeError(
                        f"surface already has active run: {existing.run_id} ({session_path})"
                    )
        run = create_run_fn(
            run_id=options.run_id,
            workdir=options.workdir,
            stream_thinking_enabled=options.thinking_enabled,
            stream_prompt_progress_enabled=options.prompt_progress_enabled,
            run_mode=options.run_mode,
        )
        with run.lock:
            run.meta["session_path"] = session_path
    return run


def snapshot_runs(*, workdir: str | None = None, now: float | None = None) -> list[dict[str, Any]]:
    """Return a point-in-time snapshot of live runs in the activity store."""
    with _store._RUNS_LOCK:
        runs = list(_store._RUNS.values())
    rows: list[dict[str, Any]] = []
    for run in runs:
        with run.lock:
            if workdir is not None and run.workdir != workdir:
                continue
            rows.append(
                {
                    "run_id": run.run_id,
                    "workdir": run.workdir,
                    "session_path": run.meta.get("session_path"),
                    "status": run.status,
                    "turn_limit": run.meta.get("turn_limit"),
                    "started_at": run.started_at,
                    "updated_at": run.updated_at,
                    "phase": str(run.meta.get("phase") or ""),
                    "health": build_activity_health(
                        run, now=now, timing_profile=run.meta.get("health_timing")
                    ),
                    "error": run.error,
                    "cancel_requested": run.cancel_requested,
                }
            )
    return rows


def _format_duration(seconds: float) -> str:
    whole = max(0, int(seconds))
    if whole < 60:
        return f"{whole}s"
    if whole < 3600:
        return f"{whole // 60}m"
    return f"{whole // 3600}h"


def _surface_aliases_by_path(workdir: str, events: list[dict[str, Any]]) -> dict[str, str]:
    return {
        normalize_surface_path(workdir, transcript_path): surface_id
        for surface_id, transcript_path in surface_bindings(events).items()
    }


def _coordination_by_surface(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    chosen: dict[str, dict[str, Any]] = {}
    for record in latest_coordination_states(events):
        payload = record["payload"]
        surface_id = payload["subject_surface_id"]
        prev = chosen.get(surface_id)
        if prev is None or (
            payload["status"] in _ATTENTION_COORD_STATUSES
            or prev["status"] not in _ATTENTION_COORD_STATUSES
        ):
            chosen[surface_id] = {
                "id": payload["id"],
                "procedure_id": payload["procedure_id"],
                "step_id": payload["step_id"],
                "status": payload["status"],
                "summary": payload["summary"],
                "cohort_key": payload.get("cohort_key"),
                "needs": payload.get("needs"),
                "blocked_by": payload.get("blocked_by"),
                "exception_reason": payload.get("exception_reason"),
            }
    return chosen


def _run_sort_key(run: dict[str, Any]) -> tuple[int, float, int, int, float]:
    active = 1 if run["status"] in _ACTIVE_RUN_STATUSES else 0
    is_live = 1 if run.get("source", "live") == "live" else 0
    return (
        active,
        float(run["updated_at"]),
        int(run.get("order", 0)),
        is_live,
        float(run["started_at"]),
    )


def _runs_by_surface(
    workdir: str, events: list[dict[str, Any]], *, now: float
) -> dict[str, dict[str, Any]]:
    chosen: dict[str, dict[str, Any]] = {}
    fallback_path: str | None = None
    live_ids: set[str] = set()
    self_pid = os.getpid()
    for run in snapshot_runs(workdir=workdir, now=now):
        run["source"] = "live"
        run["host_pid"] = self_pid
        live_ids.add(run["run_id"])
        session_path = run.get("session_path")
        if not isinstance(session_path, str) or not session_path:
            if fallback_path is None:
                fallback_path = default_surface_path(workdir)
            session_path = fallback_path
        prev = chosen.get(session_path)
        if prev is None or _run_sort_key(run) >= _run_sort_key(prev):
            chosen[session_path] = run
    for projected in project_journal_runs(
        workdir, events, now=now, live_ids=live_ids, normalize_path_fn=normalize_surface_path
    ):
        session_path = projected["session_path"]
        prev = chosen.get(session_path)
        if prev is None or _run_sort_key(projected) >= _run_sort_key(prev):
            chosen[session_path] = projected
    return chosen


def _classify_tier(run: dict[str, Any] | None, coord: dict[str, Any] | None) -> str:
    run_status = run["status"] if run is not None else None
    coord_status = coord["status"] if coord is not None else None
    if run_status in _ATTENTION_RUN_STATUSES or coord_status in _ATTENTION_COORD_STATUSES:
        return "attention"
    if run_status in _ACTIVE_RUN_STATUSES:
        return "active"
    if run_status == "succeeded":
        return "ready"
    return "idle"


def _coord_attention_detail(coord: dict[str, Any]) -> str:
    for key, label in (("needs", "needs"), ("blocked_by", "blocked by")):
        values = coord.get(key)
        if isinstance(values, list) and values:
            return f"{label}: {values[0]}"
    reason = coord.get("exception_reason")
    if isinstance(reason, str) and reason.strip():
        return f"exception: {reason.strip()}"
    return str(coord["summary"])


def _active_run_detail(run: dict[str, Any]) -> str:
    health = run.get("health")
    stage = str(run.get("phase") or run["status"])
    if not isinstance(health, dict):
        return stage
    health_phase = str(health.get("phase") or "unknown")
    base_phase = health_phase if health_phase != "unknown" else stage
    state = health.get("state")
    if state == "progressing":
        return f"{base_phase} (progressing)"
    if state == "idle" and health.get("severity") == "warning":
        idle_s = max(0.0, float(health.get("idle_ms", 0)) / 1000.0)
        return f"{base_phase} (idle {_format_duration(idle_s)})"
    return base_phase


def _row_detail(run: dict[str, Any] | None, coord: dict[str, Any] | None, *, now: float) -> str:
    if run is not None and run["status"] in {"failed", "orphaned"}:
        error_text = str(run.get("error") or "").strip()
        return error_text.splitlines()[0] if error_text else str(run["status"])
    if coord is not None and coord["status"] in _ATTENTION_COORD_STATUSES:
        return _coord_attention_detail(coord)
    if run is None:
        return str(coord["summary"]) if coord is not None else ""
    status = run["status"]
    if status in _ACTIVE_RUN_STATUSES:
        return _active_run_detail(run)
    if status in {"blocked", "turn_limit", "interrupted"}:
        return str(run.get("phase") or status)
    return (
        "cancelled"
        if status == "cancelled"
        else f"updated {_format_duration(now - float(run['updated_at']))} ago"
    )


def _build_run_view(run: dict[str, Any], *, now: float) -> dict[str, Any]:
    elapsed_ref = now if run["status"] in _ACTIVE_RUN_STATUSES else float(run["updated_at"])
    view = {
        "run_id": run["run_id"],
        "status": run["status"],
        "started_at": run["started_at"],
        "updated_at": run["updated_at"],
        "elapsed_s": max(0.0, elapsed_ref - float(run["started_at"])),
        "phase": run.get("phase") or "",
        "error": run.get("error"),
        "source": run.get("source", "live"),
        "host_pid": run.get("host_pid"),
    }
    if isinstance(run.get("health"), dict):
        view["health"] = run["health"]
    return view


def _build_surface_row(
    session_path: str,
    *,
    surface_id: str | None,
    run: dict[str, Any] | None,
    coord: dict[str, Any] | None,
    now: float,
) -> dict[str, Any]:
    # The worker delivered the transcript successfully, but the operator must
    # decide whether to continue. Apply this to both live and journal rows.
    if run is not None and run["status"] == "succeeded" and run.get("turn_limit"):
        run = {**run, "status": "turn_limit", "phase": turn_limit_detail(run["turn_limit"])}
    return {
        "session_path": session_path,
        "surface_id": surface_id,
        "tier": _classify_tier(run, coord),
        "run": _build_run_view(run, now=now) if run is not None else None,
        "coordination": coord,
        "detail": _row_detail(run, coord, now=now),
    }


def build_control_plane_snapshot(
    *,
    workdir: str | Path,
    now: float | None = None,
    observer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a read-only control-plane snapshot over live runs and hot events.jsonl."""
    resolved_workdir = str(Path(normalize_workdir(str(workdir))).resolve())
    ts = time.time() if now is None else float(now)
    events_path = resolve_events_path(Path(resolved_workdir))
    events = read_log(str(events_path)) if events_path.exists() else []

    aliases = _surface_aliases_by_path(resolved_workdir, events)
    coords = _coordination_by_surface(events)
    runs = _runs_by_surface(resolved_workdir, events, now=ts)

    rows = [
        _build_surface_row(
            session_path,
            surface_id=aliases.get(session_path),
            run=runs.get(session_path),
            coord=coords.get(aliases[session_path]) if session_path in aliases else None,
            now=ts,
        )
        for session_path in (set(runs) | set(aliases))
    ]
    rows.sort(
        key=lambda row: (
            _TIER_RANK[row["tier"]],
            -(float(row["run"]["updated_at"]) if row["run"] is not None else 0.0),
            row["session_path"],
        )
    )
    counts = {tier: sum(1 for row in rows if row["tier"] == tier) for tier in _TIER_RANK}
    return {
        "workdir": resolved_workdir,
        "generated_at": ts,
        "counts": counts,
        "surfaces": rows,
        "observer": observer
        if observer is not None
        else build_observer_info(scope="local_process", attached=False),
    }


def _display_endpoint(workdir: object, endpoint: object) -> str:
    if not isinstance(endpoint, str) or not endpoint:
        return ""
    if workdir and not endpoint.startswith(r"\\"):
        try:
            return Path(endpoint).resolve().relative_to(Path(str(workdir)).resolve()).as_posix()
        except ValueError:
            pass
    return endpoint


def _render_observer_line(snapshot: dict[str, Any]) -> str | None:
    observer = snapshot.get("observer")
    if not isinstance(observer, dict):
        return None
    scope = str(observer.get("scope") or "local_process")
    pid = observer.get("pid")
    pid_part = f"pid={pid}" if isinstance(pid, int) else "pid=?"
    endpoint_part = _display_endpoint(snapshot.get("workdir"), observer.get("endpoint"))
    fallback = str(observer.get("rpc_fallback_reason") or "").strip()
    if scope == "daemon_rpc":
        target = f"{pid_part}, endpoint={endpoint_part}" if endpoint_part else pid_part
        return f"Scope: daemon RPC + journal ({target}) — {_OBSERVER_SPEC['daemon_rpc'][2]}"
    if scope == "session_host":
        return f"Scope: session host + journal ({pid_part}) — {_OBSERVER_SPEC['session_host'][2]}"
    extra = f"; daemon RPC failed: {fallback}" if fallback else ""
    return (
        f"Scope: local CLI + journal ({pid_part}, unattached{extra}) — "
        f"{_OBSERVER_SPEC['local_process'][2]}"
    )


def _state_label(row: dict[str, Any]) -> str:
    run = row["run"]
    if run is None:
        return "idle"
    status = "ready" if run["status"] == "succeeded" else str(run["status"])
    return f"{status} {_format_duration(float(run['elapsed_s']))}"


def _surface_label(row: dict[str, Any]) -> str:
    if row.get("surface_id"):
        return f"{row['session_path']} ({row['surface_id']})"
    return str(row["session_path"])


def _render_header_lines(snapshot: dict[str, Any]) -> list[str]:
    workspace_name = Path(str(snapshot.get("workdir") or ".")).name or "."
    counts = snapshot["counts"]
    lines = [
        f"TOAS Control Plane ({workspace_name})  "
        f"[{counts['active']} active | {counts['attention']} attn | {counts['ready']} ready]"
    ]
    scope_line = _render_observer_line(snapshot)
    if scope_line is not None:
        lines.append(scope_line)
    return lines


def render_control_plane_snapshot(snapshot: dict[str, Any]) -> str:
    """Render a control-plane snapshot into a compact plain-text board."""
    lines = _render_header_lines(snapshot)
    surfaces = snapshot["surfaces"]
    if not surfaces:
        return "\n".join([*lines, "", "(no active or bound surfaces)"])

    rendered_rows = [(_surface_label(row), _state_label(row), row) for row in surfaces]
    name_width = max(len(label) for label, _, _ in rendered_rows)
    state_width = max(len(state) for _, state, _ in rendered_rows)

    lines.append("")
    for label, state, row in rendered_rows:
        coord = row.get("coordination")
        tag = f"[{coord['status']}] " if coord is not None else ""
        detail = f"{tag}{row['detail']}".strip() or "-"
        lines.append(
            f"{_TIER_GLYPH[row['tier']]} {label:<{name_width}}  {state:<{state_width}}  {detail}"
        )
    return "\n".join(lines)
