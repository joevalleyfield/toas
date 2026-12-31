"""Project cross-process run records from hot events.jsonl with PID liveness checks."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..graph_record_writers import RunRecordSpec, write_run_spec
from .async_start_adapter import normalize_workdir
from .process_liveness import is_pid_running

_JOURNAL_ACTIVE_STATUSES = {"started", "running", "cancelling"}
_JOURNAL_FAILED_STATUSES = {"failed", "error", "generation_error"}
_JOURNAL_PHASE_STATUSES = {"blocked", "turn_limit", "interrupted"}
_JOURNAL_TERMINAL_STATUSES = {
    "succeeded",
    "cancelled",
    *_JOURNAL_FAILED_STATUSES,
    *_JOURNAL_PHASE_STATUSES,
}
_STATUS_FROM_STOP_REASON = {
    "turn_limit": "turn_limit",
    "interrupted": "interrupted",
    "cancelled": "cancelled",
}


def _record_session_path(
    workdir: str,
    payload: dict[str, Any],
    normalize_path_fn: Callable[[str | Path, str | Path], str],
) -> str | None:
    raw = payload.get("session_path")
    if not isinstance(raw, str) or not raw.strip():
        rec = payload.get("recovery")
        raw = rec.get("session_path") if isinstance(rec, dict) else None
    return normalize_path_fn(workdir, raw) if isinstance(raw, str) and raw.strip() else None


def _update_folded_entry(
    entry: dict[str, Any],
    payload: dict[str, Any],
    *,
    session_path: str | None,
    order: int,
) -> None:
    entry["status"] = payload["status"]
    entry["turn_limit"] = payload.get("turn_limit")
    entry["order"] = order
    if session_path is not None:
        entry["session_path"] = session_path
    host_pid = payload.get("host_pid")
    if isinstance(host_pid, int) and host_pid > 0:
        entry["host_pid"] = host_pid
    ts = payload.get("timestamp")
    if isinstance(ts, (int, float)):
        ts_f = float(ts)
        if not entry["started_at"]:
            entry["started_at"] = ts_f
        entry["updated_at"] = ts_f
    detail = payload.get("detail")
    entry["detail"] = detail.strip() if isinstance(detail, str) else ""
    if entry["resumed"] and entry["status"] in _JOURNAL_ACTIVE_STATUSES:
        entry["detail"] = ""


def fold_journal_runs(
    workdir: str,
    events: list[dict[str, Any]],
    normalize_path_fn: Callable[[str | Path, str | Path], str],
) -> dict[str, dict[str, Any]]:
    folded: dict[str, dict[str, Any]] = {}
    for idx, record in enumerate(events):
        kind = record.get("kind")
        if kind not in {"run", "block_resolution"}:
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        run_id, status = payload.get("run_id"), payload.get("status")
        if (
            not isinstance(run_id, str)
            or not run_id
            or (kind == "run" and not isinstance(status, str))
        ):
            continue
        if kind == "block_resolution":
            if run_id in folded:
                folded[run_id].update(resumed=True, detail="")
            continue
        rec_wd = payload.get("workdir")
        if isinstance(rec_wd, str) and rec_wd:
            if str(Path(normalize_workdir(rec_wd)).resolve()) != workdir:
                continue
        entry = folded.setdefault(
            run_id,
            {
                "run_id": run_id,
                "session_path": None,
                "host_pid": None,
                "started_at": 0.0,
                "updated_at": 0.0,
                "status": status,
                "resumed": False,
                "order": idx,
            },
        )
        _update_folded_entry(
            entry,
            payload,
            session_path=_record_session_path(workdir, payload, normalize_path_fn),
            order=idx,
        )
    return folded


def live_run_is_current(live: dict[str, Any], journal: dict[str, Any] | None) -> bool:
    """A blocked worker has finished. A continuation can reuse its run ID in another process."""
    return (
        live["status"] != "blocked"
        or journal is None
        or (journal["status"] == "blocked" and not journal["resumed"])
    )


def _project_entry(
    entry: dict[str, Any], *, now: float, pid_active_count: int = 1
) -> dict[str, Any] | None:
    status = entry["status"]
    pid = entry["host_pid"]
    started_at = entry["started_at"] or now
    updated_at = entry["updated_at"] or started_at
    if status in _JOURNAL_ACTIVE_STATUSES:
        if pid is not None and is_pid_running(pid):
            board_status = "running"
            default_phase = (
                f"pid={pid}, journal ({pid_active_count} serialized in host; attach host for live slot)"
                if pid_active_count > 1
                else f"running (pid={pid}, journal)"
            )
            phase = entry["detail"] or default_phase
            error = None
        else:
            board_status = "orphaned"
            phase = ""
            error = (
                f"orphaned (pid={pid} exited)" if pid is not None else "orphaned (process exited)"
            )
    elif status in _JOURNAL_TERMINAL_STATUSES:
        board_status = "failed" if status in _JOURNAL_FAILED_STATUSES else status
        phase = entry["detail"] if status in _JOURNAL_PHASE_STATUSES else ""
        error = (entry["detail"] or status) if status in _JOURNAL_FAILED_STATUSES else None
    else:
        return None
    return {
        "run_id": entry["run_id"],
        "session_path": entry["session_path"],
        "status": board_status,
        "turn_limit": entry["turn_limit"],
        "started_at": started_at,
        "updated_at": updated_at,
        "phase": phase,
        "error": error,
        "source": "journal",
        "host_pid": pid,
        "order": entry["order"],
    }


def _workdir_for_events(events_path: str | Path) -> str:
    resolved = Path(events_path).resolve()
    base = resolved.parent.parent if resolved.parent.name == ".toas" else resolved.parent
    return str(base.resolve())


def write_surface_run_record(
    events_path: str | Path,
    *,
    run_id: str,
    status: str,
    session_path: str | Path,
    detail: str | None = None,
) -> dict[str, Any]:
    """Append a run lifecycle record carrying normalized session_path, host_pid, and timestamp."""
    from .control_plane import normalize_surface_path

    workdir = _workdir_for_events(events_path)
    return write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id=run_id,
            status=status,
            workdir=workdir,
            detail=detail,
            session_path=normalize_surface_path(workdir, session_path),
            host_pid=os.getpid(),
            timestamp=time.time(),
        ),
    )


def _first_line(value: Any, fallback: str) -> str:
    text = str(value).strip() if value is not None else ""
    return text.splitlines()[0] if text else fallback


def turn_limit_detail(turns: Any) -> str:
    return f"turn_limit ({turns} turn(s))" if isinstance(turns, int) and turns > 0 else "turn_limit"


def _terminal_record_from_outcome(outcome: Any) -> tuple[str, str | None]:
    stop_reason = getattr(outcome, "stop_reason", None)
    err = getattr(outcome, "error", None)
    if stop_reason == "blocked" or getattr(outcome, "grant_denial", None) is not None:
        return "blocked", _first_line(err, "blocked")
    if stop_reason in _STATUS_FROM_STOP_REASON:
        status = _STATUS_FROM_STOP_REASON[stop_reason]
        if status == "turn_limit":
            return status, turn_limit_detail(getattr(outcome, "turns_executed", None))
        return status, (
            _first_line(err, status) if status == "interrupted" else (_first_line(err, "") or None)
        )
    if (
        err is not None
        or stop_reason in {"error", "generation_error"}
        or getattr(outcome, "completed", True) is False
    ):
        detail = str(err) if err is not None else (str(stop_reason) if stop_reason else "failed")
        return "failed", detail
    return "succeeded", None


def run_with_journal_record(
    events_path: str | Path,
    session_path: str | Path,
    *,
    record: bool,
    run_fn: Callable[[], Any],
) -> Any:
    """Wrap a synchronous multi-turn step with started/terminal run records when record is True."""
    if not record:
        return run_fn()
    from uuid import uuid4

    run_id = f"step_{uuid4().hex[:12]}"
    write_surface_run_record(
        events_path, run_id=run_id, status="started", session_path=session_path
    )
    try:
        outcome = run_fn()
    except KeyboardInterrupt:
        write_surface_run_record(
            events_path,
            run_id=run_id,
            status="interrupted",
            session_path=session_path,
            detail="interrupted",
        )
        raise
    except BaseException as exc:
        if isinstance(exc, SystemExit) and exc.code in (None, 0):
            status, detail = "succeeded", None
        else:
            status, detail = "failed", str(exc) or type(exc).__name__
        write_surface_run_record(
            events_path, run_id=run_id, status=status, session_path=session_path, detail=detail
        )
        raise
    status, detail = _terminal_record_from_outcome(outcome)
    write_surface_run_record(
        events_path, run_id=run_id, status=status, session_path=session_path, detail=detail
    )
    return outcome


def project_journal_runs(
    folded: dict[str, dict[str, Any]],
    *,
    now: float,
    live_ids: set[str],
) -> list[dict[str, Any]]:
    """Return projected cross-process run rows from hot events.jsonl excluding live_ids."""
    entries = [
        entry
        for run_id, entry in folded.items()
        if run_id not in live_ids and entry["session_path"]
    ]
    pid_counts: dict[int, int] = {}
    for entry in entries:
        pid = entry["host_pid"]
        if entry["status"] in _JOURNAL_ACTIVE_STATUSES and pid is not None and is_pid_running(pid):
            pid_counts[pid] = pid_counts.get(pid, 0) + 1
    projected: list[dict[str, Any]] = []
    for entry in entries:
        row = _project_entry(entry, now=now, pid_active_count=pid_counts.get(entry["host_pid"], 1))
        if row is not None:
            projected.append(row)
    return projected
