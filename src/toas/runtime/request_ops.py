import io
import logging
import os
import re
import sys
import threading
from collections.abc import Callable
from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass
from os import environ as _ENVIRON
from pathlib import Path
from typing import Any

from ..config import apply_overrides, config_from_discovered_paths
from ..graph import active_config_overrides, active_surface_id, read_log, surface_bindings
from .session_file_edges import SavedTranscript


def capture_stdout(fn, *args, **kwargs) -> str:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        fn(*args, **kwargs)
    return buffer.getvalue()


def _ensure_file(path: Path) -> None:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()


def normalize_workdir(path: str | os.PathLike[str]) -> str:
    path = str(path)
    if sys.platform == "win32":
        if match := re.match(r"/([a-zA-Z])/(.*)", path):
            return f"{match.group(1)}:/{match.group(2)}"
    return path


def resolve_events_path(workspace_root: Path | None = None) -> Path:
    root = workspace_root or Path(".")
    preferred = root / ".toas/events.jsonl"
    legacy = root / "events.jsonl"
    if preferred.exists():
        return preferred
    if legacy.exists():
        return legacy
    return preferred


def resolve_session_path(events: list[dict] | None = None, *, workdir: Path | None = None) -> Path:
    file_config = config_from_discovered_paths(workdir=workdir or Path.cwd())
    operator_config = file_config
    if events is not None:
        session_overrides = active_config_overrides(events)
        operator_config = apply_overrides(file_config, session_overrides)
        selected_surface_id = active_surface_id(events)
        if isinstance(selected_surface_id, str) and selected_surface_id:
            bound_path = surface_bindings(events).get(selected_surface_id)
            if isinstance(bound_path, str) and bound_path.strip():
                return Path(bound_path.strip())
    transcript_path = operator_config.session.transcript_path.strip() or ".toas/session.md"
    return Path(transcript_path)


def step_request_kwargs(
    payload: dict, *, normalize_path: Callable[[str], str], workdir: Path | None = None
) -> dict[str, Any]:
    """Keep sync kwargs sparse. Async admission supplies a workspace to pin an implicit path."""
    requested = (
        payload.get("session_path") or payload.get("session") or payload.get("host_session_path")
    )
    session_path = requested.strip() if isinstance(requested, str) else ""
    if not session_path and workdir is not None:
        events = read_log(str(resolve_events_path(workdir)))
        session_path = resolve_session_path(events, workdir=workdir).as_posix()
    kwargs: dict[str, Any] = {}
    if session_path:
        kwargs["session_path"] = normalize_path(session_path)
    if payload.get("max_turns") is not None:
        kwargs["max_turns"] = int(payload["max_turns"])
    return kwargs


logger = logging.getLogger(__name__)


def run_op_capture_stdout(op: str, payload: dict, *, cli_module: Any, capture_stdout: Any) -> str:
    if op == "step":
        return capture_stdout(
            cli_module.run_step, **step_request_kwargs(payload, normalize_path=normalize_workdir)
        )
    if op == "heads":
        if "source_tokens" not in payload:
            return capture_stdout(cli_module.run_heads)
        return capture_stdout(cli_module.run_heads, source_tokens=payload.get("source_tokens"))
    if op == "prompt":
        return capture_stdout(
            cli_module.run_prompt,
            str(payload["ref"]),
            str(payload.get("mode", "direct")),
            payload.get("constraints"),
        )
    if op == "prompts":
        return capture_stdout(cli_module.run_prompts, payload.get("prefix"))
    if op == "skill":
        return capture_stdout(cli_module.run_skill, str(payload["name"]))
    if op == "skills":
        return capture_stdout(cli_module.run_skills, payload.get("filter"))
    if op == "history":
        limit = int(payload.get("limit", 10))
        kwargs = {}
        if "source_tokens" in payload:
            kwargs["source_tokens"] = payload.get("source_tokens")
        if "anchor_id" in payload:
            kwargs["anchor_id"] = payload.get("anchor_id")
        return capture_stdout(cli_module.run_history, limit, **kwargs)
    if op in {"transcript", "transcript_attempt"}:
        transcript_kwargs: dict[str, object] = {}
        if "snapshots" in payload:
            transcript_kwargs["snapshots"] = payload.get("snapshots")
        if "diffs" in payload:
            transcript_kwargs["diffs"] = payload.get("diffs")
        if "projection" in payload:
            transcript_kwargs["projection"] = payload.get("projection")
        if op == "transcript_attempt":
            transcript_kwargs["attempt"] = str(payload["attempt"])
        if "record" in payload:
            transcript_kwargs["record"] = bool(payload.get("record", False))
        return capture_stdout(
            cli_module.run_transcript,
            payload.get("head_id"),
            source_tokens=payload.get("source_tokens"),
            **transcript_kwargs,
        )
    if op == "llm_input":
        return capture_stdout(
            cli_module.run_llm_input,
            payload.get("head_id"),
            source_tokens=payload.get("source_tokens"),
            envelope=bool(payload.get("envelope", False)),
        )
    if op == "session_continue":
        kwargs = {
            "predecessor_path": (
                SavedTranscript(payload["session"], payload["session_text"])
                if "session_text" in payload
                else payload.get("session")
            ),
            "accepted_name": payload.get("accepted_name"),
        }
        kwargs.update(
            {
                key: payload[key]
                for key in ("ignore_preceding_graph", "exclude_tail", "handoff_id")
                if payload.get(key)
            }
        )
        return capture_stdout(cli_module.run_session_continue, **kwargs)
    raise KeyError(op)


class ProcessBusyError(RuntimeError):
    """A synchronous mutation cannot safely wait beyond its client's deadline."""


@dataclass(frozen=True)
class ProcessSlotHolder:
    """Identifies the active holder of the process-wide execution scope."""

    run_id: str | None = None
    session_path: str | None = None
    workdir: str | None = None
    op: str | None = None

    def waiting_info(
        self, normalize_path: Callable[[str | Path, str | Path], str], fallback_workdir: str
    ) -> dict[str, str]:
        info = {
            k: v
            for k, v in (("run_id", self.run_id), ("op", self.op), ("workdir", self.workdir))
            if v
        }
        if self.session_path:
            info["session_path"] = normalize_path(
                self.workdir or fallback_workdir, self.session_path
            )
        return info


# Process cwd, RPC mode and redirected streams belong to one execution at a time.
# Admission and control traffic need the host directory even while cwd is borrowed.
_PROCESS_STATE = threading.Condition()
_host_directory: Path | None = None
_slot_holder: ProcessSlotHolder | None = None


def host_directory() -> Path:
    with _PROCESS_STATE:
        return _host_directory or Path.cwd().resolve()


def current_process_slot_holder() -> ProcessSlotHolder | None:
    """Return the active holder of the process-wide execution scope, if any."""
    with _PROCESS_STATE:
        return _slot_holder


def wake_process_waiters() -> None:
    with _PROCESS_STATE:
        _PROCESS_STATE.notify_all()


def _holder_from_payload(
    payload: dict, *, target: Path | None = None, op: str | None = None
) -> ProcessSlotHolder:
    raw_session = (
        payload.get("session_path") or payload.get("session") or payload.get("host_session_path")
    )
    session_path = (
        raw_session.strip() if isinstance(raw_session, str) and raw_session.strip() else None
    )
    raw_workdir = payload.get("workdir")
    workdir = (
        str(target)
        if target is not None
        else (raw_workdir.strip() if isinstance(raw_workdir, str) and raw_workdir.strip() else None)
    )
    return ProcessSlotHolder(session_path=session_path, workdir=workdir, op=op)


def _acquire_process_slot(
    payload: dict,
    *,
    check_cancel: Callable[[], None] | None,
    wait: bool,
    on_wait: Callable[[ProcessSlotHolder | None], None] | None,
    owner: ProcessSlotHolder | None,
) -> tuple[Path, str | None]:
    global _host_directory, _slot_holder
    raw_wd = payload.get("workdir")
    workdir = normalize_workdir(raw_wd if isinstance(raw_wd, str) and raw_wd else ".")
    with _PROCESS_STATE:
        last_holder: ProcessSlotHolder | None = None
        waited = False
        while True:
            if check_cancel is not None:
                check_cancel()
            if _host_directory is None:
                break
            if not wait:
                raise ProcessBusyError("another request is executing. Retry after it finishes")
            if on_wait is not None and (not waited or _slot_holder != last_holder):
                last_holder = _slot_holder
                waited = True
                on_wait(_slot_holder)
            _PROCESS_STATE.wait()
        original = Path.cwd().resolve()
        target = (original / Path(workdir).expanduser()).resolve()
        if not target.is_dir():
            raise RuntimeError(f"invalid workdir: {workdir}")
        previous_rpc_mode = _ENVIRON.get("TOAS_RPC_MODE")
        os.chdir(target)
        _host_directory = original
        _slot_holder = owner or _holder_from_payload(payload, target=target)
        _ENVIRON["TOAS_RPC_MODE"] = "off"
        return original, previous_rpc_mode


@contextmanager
def request_workdir(
    payload: dict,
    *,
    check_cancel: Callable[[], None] | None = None,
    wait: bool = True,
    on_wait: Callable[[ProcessSlotHolder | None], None] | None = None,
    owner: ProcessSlotHolder | None = None,
):
    global _host_directory, _slot_holder
    original, previous_rpc_mode = _acquire_process_slot(
        payload, check_cancel=check_cancel, wait=wait, on_wait=on_wait, owner=owner
    )
    try:
        yield
    finally:
        with _PROCESS_STATE:
            try:
                if previous_rpc_mode is None:
                    _ENVIRON.pop("TOAS_RPC_MODE", None)
                else:
                    _ENVIRON["TOAS_RPC_MODE"] = previous_rpc_mode
                os.chdir(original)
            finally:
                _host_directory = None
                _slot_holder = None
                _PROCESS_STATE.notify_all()


def handle_default_op(
    payload: dict,
    *,
    op: str,
    run_op_capture_stdout_fn: Any,
) -> dict:
    # A timed-out mutation could be retried locally while still queued here.
    mutation = op in {"step", "session_continue"} or (
        op in {"transcript", "transcript_attempt"} and payload.get("record")
    )
    with request_workdir(payload, wait=not mutation, owner=_holder_from_payload(payload, op=op)):
        stdout = run_op_capture_stdout_fn(op, payload)
    logger.debug("out op=%s stdout_len=%d", op, len(stdout))
    return {"stdout": stdout}
