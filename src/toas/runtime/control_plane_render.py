"""Plain-text rendering and row-detail formatting for control-plane snapshots."""

from __future__ import annotations

from pathlib import Path
from typing import Any

ACTIVE_RUN_STATUSES = frozenset({"running", "cancelling"})
ATTENTION_COORD_STATUSES = frozenset({"blocked", "off_track", "reached_barrier"})
TIER_GLYPH = {"attention": "!", "active": "▸", "ready": " ", "idle": " "}
OBSERVER_SPEC: dict[str, tuple[str, str, str]] = {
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


def format_duration(seconds: float) -> str:
    whole = max(0, int(seconds))
    if whole < 60:
        return f"{whole}s"
    if whole < 3600:
        return f"{whole // 60}m"
    return f"{whole // 3600}h"


def coord_attention_detail(coord: dict[str, Any]) -> str:
    for key, label in (("needs", "needs"), ("blocked_by", "blocked by")):
        values = coord.get(key)
        if isinstance(values, list) and values:
            return f"{label}: {values[0]}"
    reason = coord.get("exception_reason")
    if isinstance(reason, str) and reason.strip():
        return f"exception: {reason.strip()}"
    return str(coord["summary"])


def waiting_target_label(
    waiting_on: dict[str, Any] | None, *, aliases: dict[str, str], workdir: str
) -> str:
    if not isinstance(waiting_on, dict) or not waiting_on:
        return "host execution slot"
    session_path = waiting_on.get("session_path")
    holder_wd = waiting_on.get("workdir")
    run_id = waiting_on.get("run_id")
    op = waiting_on.get("op")
    if isinstance(session_path, str) and session_path:
        if isinstance(holder_wd, str) and holder_wd and holder_wd != workdir:
            target = f"{Path(holder_wd).name}/{session_path}"
        elif session_path in aliases:
            target = f"{session_path} ({aliases[session_path]})"
        else:
            target = session_path
        if isinstance(run_id, str) and run_id:
            return f"{target} [{run_id}]"
        return f"{op} on {target}" if isinstance(op, str) and op else target
    if isinstance(op, str) and op:
        if isinstance(holder_wd, str) and holder_wd and holder_wd != workdir:
            return f"{op} in {Path(holder_wd).name}"
        return f"host ({op})"
    return f"run {run_id}" if isinstance(run_id, str) and run_id else "host execution slot"


def active_run_detail(run: dict[str, Any], *, aliases: dict[str, str], workdir: str) -> str:
    if run.get("phase") == "waiting" or isinstance(run.get("waiting_on"), dict):
        label = waiting_target_label(run.get("waiting_on"), aliases=aliases, workdir=workdir)
        return f"waiting for {label}"
    health = run.get("health")
    stage = str(run.get("phase") or run["status"])
    if not isinstance(health, dict):
        base = stage
    else:
        health_phase = str(health.get("phase") or "unknown")
        base = health_phase if health_phase != "unknown" else stage
        state = health.get("state")
        if state == "progressing":
            base = f"{base} (progressing)"
        elif state == "idle" and health.get("severity") == "warning":
            idle_s = max(0.0, float(health.get("idle_ms", 0)) / 1000.0)
            base = f"{base} (idle {format_duration(idle_s)})"
    return f"[host slot] {base}" if run.get("holding_host_slot") else base


def row_detail(
    run: dict[str, Any] | None,
    coord: dict[str, Any] | None,
    *,
    now: float,
    aliases: dict[str, str],
    workdir: str,
) -> str:
    if run is not None and run["status"] in {"failed", "orphaned"}:
        error_text = str(run.get("error") or "").strip()
        return error_text.splitlines()[0] if error_text else str(run["status"])
    if coord is not None and coord["status"] in ATTENTION_COORD_STATUSES:
        return coord_attention_detail(coord)
    if run is None:
        return str(coord["summary"]) if coord is not None else ""
    status = run["status"]
    if status in ACTIVE_RUN_STATUSES:
        return active_run_detail(run, aliases=aliases, workdir=workdir)
    if status in {"blocked", "turn_limit", "interrupted"}:
        return str(run.get("phase") or status)
    return (
        "cancelled"
        if status == "cancelled"
        else f"updated {format_duration(now - float(run['updated_at']))} ago"
    )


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
        return f"Scope: daemon RPC + journal ({target}) — {OBSERVER_SPEC['daemon_rpc'][2]}"
    if scope == "session_host":
        return f"Scope: session host + journal ({pid_part}) — {OBSERVER_SPEC['session_host'][2]}"
    extra = f"; daemon RPC failed: {fallback}" if fallback else ""
    return (
        f"Scope: local CLI + journal ({pid_part}, unattached{extra}) — "
        f"{OBSERVER_SPEC['local_process'][2]}"
    )


def _state_label(row: dict[str, Any]) -> str:
    run = row["run"]
    if run is None:
        return "idle"
    status = str(run["status"])
    if status == "succeeded":
        status = "ready"
    elif status == "running" and run.get("execution_state") == "waiting":
        status = "waiting"
    return f"{status} {format_duration(float(run['elapsed_s']))}"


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
            f"{TIER_GLYPH[row['tier']]} {label:<{name_width}}  {state:<{state_width}}  {detail}"
        )
    return "\n".join(lines)
