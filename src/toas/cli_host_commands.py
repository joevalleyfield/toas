from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from pathlib import Path

from . import cli_commands
from .graph import write_backend_lifecycle_record
from .runtime.async_activity_store_api import has_active_runs
from .runtime.model_backend_lifecycle import (
    ModelBackendLifecycle,
    make_graph_event_writer,
    request_from_payload,
    result_to_dict,
)
from .runtime.request_handler_assembly import build_request_handler_runtime
from .runtime.session_host_ipc import parse_host_endpoint, serve_session_host_ipc
from .runtime.session_host_process import ignore_owner_check, serve_session_host, stop_session_host
from .runtime.session_host_state import clear_session_host_record, read_session_host_record

_HOST_BACKEND_LIFECYCLE = ModelBackendLifecycle(
    active_runs_fn=has_active_runs,
    event_writer_fn=make_graph_event_writer(write_backend_lifecycle_record),
)

_HOST_REQUEST_RUNTIME = None
_HOST_DEFAULT_SESSION_PATH: str | None = None


def _with_host_session_default(request: dict) -> dict:
    if not isinstance(request, dict):
        return request
    payload = request.get("payload")
    if not isinstance(payload, dict):
        return request
    if payload.get("session_path") or payload.get("session") or payload.get("host_session_path"):
        return request
    if not _HOST_DEFAULT_SESSION_PATH:
        return request
    enriched_payload = dict(payload)
    enriched_payload["host_session_path"] = _HOST_DEFAULT_SESSION_PATH
    return {**request, "payload": enriched_payload}


def _host_request_handler(request: dict) -> dict:
    global _HOST_REQUEST_RUNTIME
    if _HOST_REQUEST_RUNTIME is None:
        _HOST_REQUEST_RUNTIME = build_request_handler_runtime(
            cli_module=cli_commands,
            managed_backend_status_fn=lambda payload: result_to_dict(
                _HOST_BACKEND_LIFECYCLE.status(request_from_payload(payload))
            ),
            managed_backend_start_fn=lambda payload: result_to_dict(
                _HOST_BACKEND_LIFECYCLE.start(request_from_payload(payload))
            ),
            managed_backend_stop_fn=lambda payload: result_to_dict(
                _HOST_BACKEND_LIFECYCLE.stop(request_from_payload(payload))
            ),
            managed_backend_restart_fn=lambda payload: result_to_dict(
                _HOST_BACKEND_LIFECYCLE.restart(request_from_payload(payload))
            ),
        )
    return _HOST_REQUEST_RUNTIME.handle_request(_with_host_session_default(request))


@dataclass(frozen=True)
class HostIpcServeOpts:
    endpoint: str | None = None
    detached: bool = False
    idle_timeout_s: float | None = None


def _prewarm_openai() -> None:
    # Pre-warm LLM client / openai imports in serve process to prevent request event blocking
    try:
        importlib.import_module("openai")
    except ImportError:
        pass


def _extract_ipc_serve_opts(args: list[str]) -> tuple[HostIpcServeOpts, list[str]]:
    endpoint: str | None = None
    detached = False
    idle_timeout_s: float | None = None
    rest: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--endpoint":
            if i + 1 >= len(args) or not args[i + 1].strip():
                raise SystemExit("usage: toas host serve --endpoint <endpoint>")
            endpoint = args[i + 1].strip()
            i += 2
        elif arg == "--detached":
            detached = True
            i += 1
        elif arg == "--idle-timeout":
            if i + 1 >= len(args):
                raise SystemExit("usage: toas host serve --idle-timeout <seconds>")
            try:
                idle_timeout_s = float(args[i + 1])
            except ValueError as exc:
                raise SystemExit("idle timeout must be >= 0") from exc
            if idle_timeout_s < 0:
                raise SystemExit("idle timeout must be >= 0")
            i += 2
        else:
            rest.append(arg)
            i += 1
    return HostIpcServeOpts(
        endpoint=endpoint, detached=detached, idle_timeout_s=idle_timeout_s
    ), rest


def _serve_ipc_host(ipc_opts: HostIpcServeOpts, base_args: list[str]) -> None:
    global _HOST_DEFAULT_SESSION_PATH
    parse_args = (
        ["--owner-pid", str(os.getpid()), *base_args]
        if ipc_opts.detached and "--owner-pid" not in base_args
        else base_args
    )
    owner_pid, stdio_json, session_path = _parse_serve_opts(parse_args)
    if stdio_json:
        raise SystemExit("toas host serve cannot combine --stdio-json and --endpoint")
    _HOST_DEFAULT_SESSION_PATH = session_path
    _prewarm_openai()
    prev_rpc_mode = os.environ.get("TOAS_RPC_MODE")
    prev_stdio = os.environ.pop("TOAS_HOST_STDIO_JSON", None)
    os.environ["TOAS_RPC_MODE"] = "off"
    try:
        serve_session_host_ipc(
            endpoint=parse_host_endpoint(str(ipc_opts.endpoint)),
            request_handler=_host_request_handler,
            workdir=Path.cwd().resolve(),
            owner_pid=None if ipc_opts.detached else owner_pid,
            idle_timeout_s=ipc_opts.idle_timeout_s,
        )
    finally:
        if prev_rpc_mode is None:
            os.environ.pop("TOAS_RPC_MODE", None)
        else:
            os.environ["TOAS_RPC_MODE"] = prev_rpc_mode
        if prev_stdio is not None:
            os.environ["TOAS_HOST_STDIO_JSON"] = prev_stdio


def run_host(argv: list[str]) -> None:
    if not argv:
        raise SystemExit("usage: toas host [serve|stop] [--owner-pid <pid>]")
    if argv[0] == "serve":
        global _HOST_DEFAULT_SESSION_PATH
        ipc_opts, args = _extract_ipc_serve_opts(argv[1:])
        if ipc_opts.endpoint is not None:
            _serve_ipc_host(ipc_opts, args)
            return
        if ipc_opts.detached or ipc_opts.idle_timeout_s is not None:
            raise SystemExit("toas host serve --detached and --idle-timeout require --endpoint")
        owner_pid, stdio_json, session_path = _parse_serve_opts(args)
        if (
            os.name != "nt"
            and owner_pid == 1
            and "--owner-pid" not in args
            and not ignore_owner_check()
        ):
            return
        if stdio_json:
            os.environ["TOAS_HOST_STDIO_JSON"] = "1"
        _HOST_DEFAULT_SESSION_PATH = session_path
        _prewarm_openai()
        serve_session_host(owner_pid=owner_pid, request_handler=_host_request_handler)
        return
    if argv[0] == "stop":
        opts = _parse_stop_opts(argv[1:])
        _stop_host_recorded_for_workdir(
            opts.workdir, owner_kind=opts.owner_kind, owner_id=opts.owner_id
        )
        return
    else:
        raise SystemExit(f"unknown host command: {argv[0]}")


def _parse_serve_opts(args: list[str]) -> tuple[int, bool, str | None]:
    owner_pid = None
    stdio_json = False
    session_path: str | None = None
    i = 0
    while i < len(args):
        if args[i] == "--owner-pid":
            if i + 1 >= len(args):
                raise SystemExit("usage: toas host serve --owner-pid <pid>")
            owner_pid = int(args[i + 1])
            i += 2
            continue
        if args[i] == "--stdio-json":
            stdio_json = True
            i += 1
            continue
        if args[i] == "--session":
            if i + 1 >= len(args):
                raise SystemExit("usage: toas host serve --session <transcript_path>")
            session_path = args[i + 1].strip() or None
            i += 2
            continue
        raise SystemExit(f"unknown option: {args[i]}")
    if owner_pid is None:
        owner_pid = os.getppid()
    if owner_pid <= 0:
        raise SystemExit("owner pid must be > 0")
    return owner_pid, stdio_json, session_path


@dataclass(frozen=True)
class HostStopOpts:
    workdir: Path
    owner_kind: str
    owner_id: str


def _parse_stop_opts(args: list[str]) -> HostStopOpts:
    workdir = Path.cwd().resolve()
    owner_kind = os.environ.get("TOAS_OWNER_KIND", "").strip().lower()
    owner_id = os.environ.get("TOAS_OWNER_ID", "").strip()
    i = 0
    while i < len(args):
        if args[i] == "--workdir":
            if i + 1 >= len(args):
                raise SystemExit("usage: toas host stop [--workdir <path>]")
            workdir = Path(args[i + 1]).expanduser().resolve()
            i += 2
            continue
        if args[i] == "--owner-kind":
            if i + 1 >= len(args):
                raise SystemExit("usage: toas host stop [--owner-kind <editor|shell>]")
            owner_kind = args[i + 1].strip().lower()
            i += 2
            continue
        if args[i] == "--owner-id":
            if i + 1 >= len(args):
                raise SystemExit("usage: toas host stop [--owner-id <id>]")
            owner_id = args[i + 1].strip()
            i += 2
            continue
        raise SystemExit(f"unknown option: {args[i]}")
    return HostStopOpts(workdir=workdir, owner_kind=owner_kind, owner_id=owner_id)


def _stop_host_recorded_for_workdir(
    workdir: Path, *, owner_kind: str = "", owner_id: str = ""
) -> None:
    rec = read_session_host_record(workdir=workdir)
    if rec is None:
        return
    if owner_kind and rec.owner_kind != owner_kind:
        return
    if owner_id and rec.owner_id != owner_id:
        return
    try:
        stop_session_host(pid=rec.pid)
    except OSError:
        pass
    clear_session_host_record(workdir=workdir)
