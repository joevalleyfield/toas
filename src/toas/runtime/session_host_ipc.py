"""Local IPC session-host supervision for standalone CLI async runs."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..graph import read_logical_history
from ..rpc_protocol import make_request
from ..rpc_transport import (
    RpcTransportError,
    cleanup_stale_endpoint,
    make_server,
    send_request,
)
from .async_activity_store_api import has_active_runs
from .process_liveness import is_pid_running
from .request_ops import normalize_workdir, resolve_events_path
from .session_host_state import (
    SessionHostRecord,
    clear_session_host_record,
    read_session_host_record,
    record_is_stale,
    write_session_host_record,
)

_DEFAULT_IDLE_TIMEOUT_S = 60.0
_DEFAULT_SPAWN_TIMEOUT_S = 15.0 if os.name == "nt" else 5.0
_MAX_UNIX_SOCKET_BYTES = 96
_ACTIVE_JOURNAL_STATUSES = frozenset({"started", "running", "cancelling"})


def host_idle_timeout_s() -> float:
    raw = os.environ.get("TOAS_HOST_IDLE_TIMEOUT_S", "").strip()
    if not raw:
        return _DEFAULT_IDLE_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        return _DEFAULT_IDLE_TIMEOUT_S
    return value if value >= 0 else _DEFAULT_IDLE_TIMEOUT_S


def local_host_endpoint(workdir: Path, *, os_name: str | None = None) -> tuple[str, str]:
    resolved = workdir.resolve()
    digest = hashlib.sha1(str(resolved).encode("utf-8")).hexdigest()[:12]
    platform_name = os.name if os_name is None else os_name
    if platform_name == "nt":
        return ("pipe", rf"\\.\pipe\toas-host-{digest}")
    local_sock = resolved / ".toas" / "host.sock"
    if len(str(local_sock).encode("utf-8")) <= _MAX_UNIX_SOCKET_BYTES:
        return ("unix", str(local_sock))
    tmp_sock = Path(tempfile.gettempdir()) / f"toas-host-{digest}.sock"
    if len(str(tmp_sock).encode("utf-8")) <= _MAX_UNIX_SOCKET_BYTES:
        return ("unix", str(tmp_sock))
    return ("unix", str(Path("/tmp") / f"toas-host-{digest}.sock"))


def parse_host_endpoint(raw: str, *, os_name: str | None = None) -> str | Path:
    platform_name = os.name if os_name is None else os_name
    if raw.startswith("\\\\.\\pipe\\") or (platform_name == "nt" and not raw.startswith("/")):
        return raw
    return Path(raw)


def endpoint_target(record: SessionHostRecord) -> str | Path | None:
    if record.transport == "unix" and record.endpoint:
        return Path(record.endpoint)
    if record.transport == "pipe" and record.endpoint:
        return str(record.endpoint)
    return None


def _probe_host_status(endpoint: str | Path, *, timeout_s: float) -> dict[str, Any] | None:
    request = make_request(f"probe-{uuid.uuid4().hex[:8]}", "status", {})
    try:
        response = send_request(endpoint, request, timeout_s=timeout_s)
    except (RpcTransportError, OSError, ValueError):
        return None
    payload = response.get("payload")
    if response.get("ok") and isinstance(payload, dict) and payload.get("status") == "ok":
        return payload
    return None


def probe_host_endpoint(endpoint: str | Path, *, timeout_s: float = 0.5) -> bool:
    return _probe_host_status(endpoint, timeout_s=timeout_s) is not None


def _detached_popen_kwargs(
    workdir: Path, env: dict[str, str], *, os_name: str | None = None
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "cwd": str(workdir),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    platform_name = os.name if os_name is None else os_name
    if platform_name == "nt":
        flags = 0
        for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
            val = getattr(subprocess, name, 0)
            if isinstance(val, int):
                flags |= val
        if flags:
            kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True
    return kwargs


def _clear_self_host_record(workdir: Path, *, self_pid: int) -> None:
    current = read_session_host_record(workdir=workdir)
    if current is not None and current.pid == self_pid:
        clear_session_host_record(workdir=workdir)


def _serve_loop(server: Any, stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        try:
            server.serve_one()
        except (OSError, RuntimeError):
            return


def serve_session_host_ipc(
    *,
    endpoint: str | Path,
    request_handler: Callable[[dict[str, Any]], dict[str, Any]],
    workdir: Path | None = None,
    owner_pid: int | None = None,
    idle_timeout_s: float | None = None,
    sleep_s: float = 0.25,
) -> None:
    effective_idle = host_idle_timeout_s() if idle_timeout_s is None else float(idle_timeout_s)
    if isinstance(endpoint, Path):
        endpoint.parent.mkdir(parents=True, exist_ok=True)
    last_activity = [time.monotonic()]

    def _wrapped(request: dict[str, Any]) -> dict[str, Any]:
        last_activity[0] = time.monotonic()
        return request_handler(request)

    server = make_server(endpoint, _wrapped)
    server.start()
    stop_event = threading.Event()
    thread = threading.Thread(target=_serve_loop, args=(server, stop_event), daemon=True)
    thread.start()
    try:
        while True:
            time.sleep(sleep_s)
            if has_active_runs():
                last_activity[0] = time.monotonic()
                continue
            if owner_pid is not None and not is_pid_running(owner_pid):
                break
            if effective_idle > 0 and (time.monotonic() - last_activity[0]) >= effective_idle:
                break
    except KeyboardInterrupt:
        return
    finally:
        stop_event.set()
        server.close()
        thread.join(timeout=0.1)
        if workdir is not None:
            _clear_self_host_record(workdir, self_pid=os.getpid())


def spawn_detached_ipc_host(
    *,
    workdir: Path,
    endpoint: str,
    idle_timeout_s: float | None = None,
    timeout_s: float = _DEFAULT_SPAWN_TIMEOUT_S,
) -> int:
    target = parse_host_endpoint(endpoint)
    cleanup_stale_endpoint(target, healthy=False)
    cmd = [sys.executable, "-m", "toas", "host", "serve", "--endpoint", endpoint, "--detached"]
    if idle_timeout_s is not None:
        cmd.extend(["--idle-timeout", str(idle_timeout_s)])
    env = dict(os.environ)
    env["TOAS_RPC_MODE"] = "off"
    env.pop("TOAS_HOST_STDIO_JSON", None)
    proc = subprocess.Popen(cmd, **_detached_popen_kwargs(workdir, env))  # noqa: S603
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        status = _probe_host_status(target, timeout_s=0.25)
        if status is not None:
            # A Windows virtual environment may launch the serving interpreter as a child.
            host_pid = status.get("host_pid")
            if type(host_pid) is int and host_pid > 0:
                return host_pid
            return int(proc.pid)
        time.sleep(0.05)
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=1.0)
    cleanup_stale_endpoint(target, healthy=False)
    raise RuntimeError("failed to start surviving local session host")


def _can_reuse_existing(existing: SessionHostRecord, *, owner_kind: str, owner_id: str) -> bool:
    if owner_kind == "shell":
        return existing.owner_kind == "shell"
    return existing.owner_kind == owner_kind and existing.owner_id == owner_id


def ensure_local_ipc_host_record(
    *,
    workdir: Path,
    owner_kind: str = "shell",
    owner_id: str = "",
    timeout_s: float = _DEFAULT_SPAWN_TIMEOUT_S,
) -> SessionHostRecord:
    resolved = workdir.resolve()
    existing = read_session_host_record(workdir=resolved)
    if existing is not None and not record_is_stale(existing):
        if owner_kind == "shell" and existing.owner_kind == "editor":
            raise RuntimeError(
                f"async lifecycle host is editor-owned (host={existing.host_id}, "
                f"owner={existing.owner_id or 'editor'}); shell attach is refused while editor owner is active"
            )
        target = endpoint_target(existing)
        if (
            _can_reuse_existing(existing, owner_kind=owner_kind, owner_id=owner_id)
            and target is not None
            and probe_host_endpoint(target)
        ):
            return existing
    clear_session_host_record(workdir=resolved)
    transport, endpoint = local_host_endpoint(resolved)
    host_pid = spawn_detached_ipc_host(workdir=resolved, endpoint=endpoint, timeout_s=timeout_s)
    record = SessionHostRecord(
        host_id=f"h-{uuid.uuid4().hex[:12]}",
        pid=host_pid,
        owner_pid=host_pid,
        owner_kind=owner_kind,
        owner_id=owner_id,
        started_at=time.time(),
        transport=transport,
        endpoint=endpoint,
    )
    write_session_host_record(workdir=resolved, record=record)
    return record


def lookup_journal_run(workdir: Path, run_id: str) -> dict[str, Any] | None:
    resolved_wd = str(Path(normalize_workdir(str(workdir))).resolve())
    events = read_logical_history(str(resolve_events_path(Path(resolved_wd))))
    found: dict[str, Any] | None = None
    for record in events:
        if record.get("kind") != "run":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("run_id") != run_id:
            continue
        rec_wd = payload.get("workdir")
        if isinstance(rec_wd, str) and rec_wd:
            if str(Path(normalize_workdir(rec_wd)).resolve()) != resolved_wd:
                continue
        if found is None:
            found = {
                "run_id": run_id,
                "status": "",
                "host_pid": None,
                "detail": None,
                "recovery": None,
            }
        found["status"] = str(payload.get("status") or found["status"])
        host_pid = payload.get("host_pid")
        if isinstance(host_pid, int) and host_pid > 0:
            found["host_pid"] = host_pid
        detail = payload.get("detail")
        if isinstance(detail, str) and detail.strip():
            found["detail"] = detail.strip()
        recovery = payload.get("recovery")
        if isinstance(recovery, dict):
            found["recovery"] = recovery
    if found is None:
        return None
    pid = found["host_pid"]
    found["active"] = found["status"] in _ACTIVE_JOURNAL_STATUSES
    found["host_alive"] = bool(isinstance(pid, int) and pid > 0 and is_pid_running(pid))
    return found


def journal_watch_response(workdir: Path, run_id: str, *, offset: int) -> dict[str, Any]:
    entry = lookup_journal_run(workdir, run_id)
    if entry is None:
        raise SystemExit(
            f"watch failed: unknown run_id: {run_id} (check `toas board --local --json` for workspace runs)"
        )
    if entry["active"]:
        if not entry["host_alive"]:
            pid = entry["host_pid"]
            pid_note = f"host pid={pid} exited" if pid else "owner process exited"
            raise SystemExit(
                f"watch failed: run_id={run_id} is orphaned ({pid_note} before completion); "
                f"check `toas board --local --json`, inspect `toas recover {run_id}`, "
                "and verify effects before retrying"
            )
        raise SystemExit(
            f"watch failed: run_id={run_id} is active in host pid={entry['host_pid']} "
            "without a reachable local IPC endpoint; inspect `toas board --local --json` "
            "or attach to the owning host"
        )
    status = entry["status"]
    events: list[dict[str, Any]] = []
    if status == "succeeded" and offset == 0 and isinstance(entry["recovery"], dict):
        raw_text = entry["recovery"].get("suffix") or entry["recovery"].get("transcript") or ""
        if isinstance(raw_text, str):
            rendered = raw_text.lstrip("\n")
            if rendered and not rendered.endswith("\n"):
                rendered += "\n"
            if rendered:
                events.append(
                    {
                        "type": "projection_delta",
                        "lane": "projection",
                        "phase": "delta",
                        "payload": {"text": rendered},
                    }
                )
    events.append(
        {"type": "run_done", "lane": "run", "phase": "end", "payload": {"status": status}}
    )
    response: dict[str, Any] = {
        "status": status,
        "next_offset": offset,
        "next_seq": len(events),
        "events": events,
    }
    if status != "succeeded" and entry["detail"]:
        response["error"] = entry["detail"]
    return response


def journal_cancel_response(workdir: Path, run_id: str) -> dict[str, Any]:
    entry = lookup_journal_run(workdir, run_id)
    if entry is None:
        raise SystemExit(
            f"cancel failed: unknown run_id: {run_id} (check `toas board --local --json` for workspace runs)"
        )
    if entry["active"]:
        if not entry["host_alive"]:
            pid = entry["host_pid"]
            pid_note = f"host pid={pid} exited" if pid else "owner process exited"
            raise SystemExit(
                f"cancel failed: run_id={run_id} is orphaned ({pid_note}); "
                "check `toas board --local --json` and verify effects before retrying"
            )
        raise SystemExit(
            f"cancel failed: run_id={run_id} is active in host pid={entry['host_pid']} "
            "without a reachable local IPC endpoint"
        )
    return {"run_id": run_id, "status": entry["status"], "already_terminal": True}
