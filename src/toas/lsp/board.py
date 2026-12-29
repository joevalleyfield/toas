"""Thin LSP helpers aggregating host `control_plane_snapshot` payloads for UIs and Helix."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..runtime.control_plane import render_control_plane_snapshot
from .framing import uri_to_path
from .host_bridge import HostBridge, resolve_workdir_for_session

_TIER_ORDER = {"attention": 0, "active": 1, "ready": 2, "idle": 3}


def resolve_snapshot_workdirs(
    params: Any,
    *,
    doc_uris: Iterable[str],
    active_uris: Iterable[str],
    workspace_folders: Iterable[Path],
    known_workdirs: Iterable[Path],
) -> list[Path]:
    """Resolve explicit `workdir`/`uri` target or all active/open workspace roots."""
    if isinstance(params, dict):
        raw_workdir = params.get("workdir")
        if isinstance(raw_workdir, str) and raw_workdir.strip():
            return [Path(raw_workdir.strip()).expanduser().resolve()]
        raw_uri = params.get("uri")
        if isinstance(raw_uri, str) and raw_uri.strip():
            return [resolve_workdir_for_session(uri_to_path(raw_uri.strip()))]

    ordered: dict[Path, None] = {}
    for uri in (*doc_uris, *active_uris):
        ordered.setdefault(resolve_workdir_for_session(uri_to_path(uri)), None)
    for workdir in (*workspace_folders, *known_workdirs):
        ordered.setdefault(workdir.expanduser().resolve(), None)
    return list(ordered)


def _surface_row_uri(workdir: str, session_path: str) -> str:
    candidate = Path(session_path)
    if not candidate.is_absolute():
        candidate = Path(workdir) / candidate
    return candidate.resolve().as_uri()


def _annotate_row(row: dict[str, Any], workdir: str) -> dict[str, Any]:
    session_path = str(row.get("session_path") or "")
    annotated = dict(row)
    annotated["workdir"] = workdir
    if session_path:
        annotated["uri"] = _surface_row_uri(workdir, session_path)
    return annotated


def _active_sort_rank(row: dict[str, Any]) -> int:
    run = row.get("run")
    if not isinstance(run, dict) or row.get("tier") != "active":
        return 0
    if run.get("holding_host_slot"):
        return 0
    return 2 if run.get("execution_state") == "waiting" else 1


def _row_sort_key(row: dict[str, Any]) -> tuple[int, int, float, str, str]:
    tier = str(row.get("tier") or "idle")
    run = row.get("run")
    updated_at = float(run.get("updated_at") or 0.0) if isinstance(run, dict) else 0.0
    return (
        _TIER_ORDER.get(tier, 3),
        _active_sort_rank(row),
        -updated_at,
        str(row.get("workdir") or ""),
        str(row.get("session_path") or ""),
    )


async def fetch_control_plane_snapshots(
    host: HostBridge, workdirs: list[Path]
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None]:
    """Query `control_plane_snapshot` from workspace hosts and return `(aggregated, per_workspace, error)`."""
    workspaces: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    counts = dict.fromkeys(_TIER_ORDER, 0)

    for workdir in workdirs:
        resp = await host.control_plane_snapshot(workdir=workdir)
        if not resp.get("ok"):
            return (
                {"workdir": None, "counts": counts, "surfaces": [], "workspaces": []},
                [],
                resp,
            )
        payload = resp.get("payload") or {}
        snap_workdir = str(payload.get("workdir") or workdir)
        workspaces.append(payload)
        snap_counts = payload.get("counts") or {}
        for tier in counts:
            counts[tier] += int(snap_counts.get(tier) or 0)
        for row in payload.get("surfaces") or ():
            rows.append(_annotate_row(row, snap_workdir))

    rows.sort(key=_row_sort_key)
    aggregated: dict[str, Any] = {
        "workdir": workspaces[0].get("workdir") if len(workspaces) == 1 else None,
        "counts": counts,
        "surfaces": rows,
        "workspaces": workspaces,
    }
    if len(workspaces) == 1 and isinstance(workspaces[0].get("observer"), dict):
        aggregated["observer"] = workspaces[0]["observer"]
    return aggregated, workspaces, None


def format_board_snapshots(workspaces: list[dict[str, Any]]) -> str:
    """Format one or more host snapshots using the shared runtime plain-text renderer."""
    if not workspaces:
        return "TOAS Control Plane\n\n(no active or open workspaces)"
    return "\n\n".join(render_control_plane_snapshot(snap) for snap in workspaces)
