"""Read-only parallel control-plane snapshot over live runs and hot events."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from ..config import config_from_discovered_paths
from ..graph import latest_coordination_states, read_log, surface_bindings
from . import async_activity_store_impl as _store
from .async_start_adapter import normalize_workdir
from .request_ops import resolve_events_path

_ACTIVE_RUN_STATUSES = {"running", "cancelling"}
_ATTENTION_RUN_STATUSES = {"failed", "cancelled"}
_ATTENTION_COORD_STATUSES = {"blocked", "off_track", "reached_barrier"}
_TIER_RANK = {"attention": 0, "active": 1, "ready": 2, "idle": 3}
_TIER_GLYPH = {"attention": "!", "active": "▸", "ready": " ", "idle": " "}
_SURFACE_REGISTER_LOCK = threading.Lock()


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
    session_path = (
        normalize_surface_path(options.workdir, options.requested_session_path)
        if options.requested_session_path is not None
        else default_surface_path(options.workdir)
    )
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


def snapshot_runs(*, workdir: str | None = None) -> list[dict[str, Any]]:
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
                    "started_at": run.started_at,
                    "updated_at": run.updated_at,
                    "phase": str(run.meta.get("phase") or ""),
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


def _run_sort_key(run: dict[str, Any]) -> tuple[int, float, float]:
    active = 1 if run["status"] in _ACTIVE_RUN_STATUSES else 0
    return (active, float(run["updated_at"]), float(run["started_at"]))


def _runs_by_surface(workdir: str) -> dict[str, dict[str, Any]]:
    chosen: dict[str, dict[str, Any]] = {}
    fallback_path: str | None = None
    for run in snapshot_runs(workdir=workdir):
        session_path = run.get("session_path")
        if not isinstance(session_path, str) or not session_path:
            if fallback_path is None:
                fallback_path = default_surface_path(workdir)
            session_path = fallback_path
        prev = chosen.get(session_path)
        if prev is None or _run_sort_key(run) >= _run_sort_key(prev):
            chosen[session_path] = run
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


def _row_detail(run: dict[str, Any] | None, coord: dict[str, Any] | None, *, now: float) -> str:
    if run is not None and run["status"] == "failed":
        error_text = str(run.get("error") or "").strip()
        return error_text.splitlines()[0] if error_text else "failed"
    if coord is not None and coord["status"] in _ATTENTION_COORD_STATUSES:
        return _coord_attention_detail(coord)
    if run is not None:
        status = run["status"]
        if status in _ACTIVE_RUN_STATUSES:
            return str(run.get("phase") or status)
        if status == "cancelled":
            return "cancelled"
        return f"updated {_format_duration(now - float(run['updated_at']))} ago"
    return str(coord["summary"]) if coord is not None else ""


def _build_run_view(run: dict[str, Any], *, now: float) -> dict[str, Any]:
    elapsed_ref = now if run["status"] in _ACTIVE_RUN_STATUSES else float(run["updated_at"])
    return {
        "run_id": run["run_id"],
        "status": run["status"],
        "started_at": run["started_at"],
        "updated_at": run["updated_at"],
        "elapsed_s": max(0.0, elapsed_ref - float(run["started_at"])),
        "phase": run.get("phase") or "",
        "error": run.get("error"),
    }


def _build_surface_row(
    session_path: str,
    *,
    surface_id: str | None,
    run: dict[str, Any] | None,
    coord: dict[str, Any] | None,
    now: float,
) -> dict[str, Any]:
    return {
        "session_path": session_path,
        "surface_id": surface_id,
        "tier": _classify_tier(run, coord),
        "run": _build_run_view(run, now=now) if run is not None else None,
        "coordination": coord,
        "detail": _row_detail(run, coord, now=now),
    }


def build_control_plane_snapshot(
    *, workdir: str | Path, now: float | None = None
) -> dict[str, Any]:
    """Build a read-only control-plane snapshot over live runs and hot events.jsonl."""
    resolved_workdir = str(Path(normalize_workdir(str(workdir))).resolve())
    ts = time.time() if now is None else float(now)
    events_path = resolve_events_path(Path(resolved_workdir))
    events = read_log(str(events_path)) if events_path.exists() else []

    aliases = _surface_aliases_by_path(resolved_workdir, events)
    coords = _coordination_by_surface(events)
    runs = _runs_by_surface(resolved_workdir)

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
    }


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


def render_control_plane_snapshot(snapshot: dict[str, Any]) -> str:
    """Render a control-plane snapshot into a compact plain-text board."""
    workspace_name = Path(str(snapshot.get("workdir") or ".")).name or "."
    counts = snapshot["counts"]
    header = (
        f"TOAS Control Plane ({workspace_name})  "
        f"[{counts['active']} active | {counts['attention']} attn | {counts['ready']} ready]"
    )
    surfaces = snapshot["surfaces"]
    if not surfaces:
        return f"{header}\n\n(no active or bound surfaces)"

    rendered_rows = [(_surface_label(row), _state_label(row), row) for row in surfaces]
    name_width = max(len(label) for label, _, _ in rendered_rows)
    state_width = max(len(state) for _, state, _ in rendered_rows)

    lines = [header, ""]
    for label, state, row in rendered_rows:
        coord = row.get("coordination")
        tag = f"[{coord['status']}] " if coord is not None else ""
        detail = f"{tag}{row['detail']}".strip() or "-"
        lines.append(
            f"{_TIER_GLYPH[row['tier']]} {label:<{name_width}}  {state:<{state_width}}  {detail}"
        )
    return "\n".join(lines)
