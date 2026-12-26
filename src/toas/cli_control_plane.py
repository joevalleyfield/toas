"""Thin CLI renderer for the parallel control-plane board."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .daemon.process_control import pid_path
from .rpc_client import RpcClientError, rpc_request
from .rpc_transport import default_endpoint, endpoint_exists, endpoint_label
from .runtime.async_start_adapter import normalize_workdir
from .runtime.control_plane import (
    build_control_plane_snapshot,
    build_observer_info,
    render_control_plane_snapshot,
)

_USAGE = "usage: toas board [--json] [--workdir <path>] [--local]"


def _rpc_mode() -> str:
    mode = os.environ.get("TOAS_RPC_MODE", "auto").strip().lower()
    return mode if mode in {"auto", "on", "off"} else "auto"


def _should_query_daemon(endpoint: str | Path, resolved_workdir: Path, *, mode: str) -> bool:
    if mode == "on":
        return True
    if isinstance(endpoint, Path):
        return endpoint_exists(endpoint)
    return pid_path(cwd=resolved_workdir).exists()


def _daemon_snapshot(resolved_workdir: Path, endpoint: str | Path) -> dict[str, Any]:
    payload = dict(
        rpc_request(
            "control_plane_snapshot",
            {"workdir": str(resolved_workdir)},
            endpoint=endpoint,
        )
    )
    payload.pop("envelope", None)
    raw_observer = payload.get("observer")
    raw_pid = raw_observer.get("pid") if isinstance(raw_observer, dict) else None
    payload["observer"] = build_observer_info(
        scope="daemon_rpc",
        pid=int(raw_pid) if isinstance(raw_pid, int) else None,
        attached=True,
        endpoint=endpoint_label(endpoint),
    )
    return payload


def _resolve_board_snapshot(*, workdir: str | Path, local_only: bool) -> dict[str, Any]:
    resolved_workdir = Path(normalize_workdir(str(workdir))).resolve()
    mode = _rpc_mode()
    if not local_only and mode != "off":
        endpoint = default_endpoint(resolved_workdir)
        if _should_query_daemon(endpoint, resolved_workdir, mode=mode):
            try:
                return _daemon_snapshot(resolved_workdir, endpoint)
            except RpcClientError as exc:
                observer = build_observer_info(
                    scope="local_process",
                    attached=False,
                    endpoint=endpoint_label(endpoint),
                    rpc_fallback_reason=str(exc),
                )
                return build_control_plane_snapshot(workdir=resolved_workdir, observer=observer)
    return build_control_plane_snapshot(workdir=resolved_workdir)


def run_board_cli(argv: list[str]) -> str:
    """Parse `toas board` arguments and render the workspace control-plane snapshot."""
    as_json = False
    local_only = False
    workdir: str | Path = Path.cwd().resolve()
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--json":
            as_json = True
            i += 1
        elif arg == "--local":
            local_only = True
            i += 1
        elif arg == "--workdir":
            if i + 1 >= len(argv) or not argv[i + 1].strip():
                raise ValueError(_USAGE)
            workdir = argv[i + 1].strip()
            i += 2
        else:
            raise ValueError(_USAGE)
    snapshot = _resolve_board_snapshot(workdir=workdir, local_only=local_only)
    if as_json:
        return json.dumps(snapshot, indent=2, sort_keys=True)
    return render_control_plane_snapshot(snapshot)
