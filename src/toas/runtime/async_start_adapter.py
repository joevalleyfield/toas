from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

from ..graph_record_writers import RunRecordSpec, write_run_spec
from . import async_activity_store_impl as _store
from .async_step_runtime_worker import (
    start_async_step as start_async_step_impl,
)
from .async_step_runtime_worker import (
    stream_process_output as stream_process_output_impl,
)
from .async_step_runtime_worker import (
    wait_for_process as wait_for_process_impl,
)
from .policy_edges import stream_flags_for_workdir


def normalize_workdir(path: str | os.PathLike[str]) -> str:
    path = str(path)
    if sys.platform == "win32":
        if match := re.match(r"/([a-zA-Z])/(.*)", path):
            return f"{match.group(1)}:/{match.group(2)}"
    return path


def events_path_for_workdir(workdir: str) -> str:
    from .request_ops import resolve_events_path

    return str(resolve_events_path(Path(workdir)))


def write_run_event(
    workdir: str,
    run_id: str,
    status: str,
    detail: str | None = None,
    *,
    recovery: dict | None = None,
) -> None:
    try:
        session_path: str | None = None
        with _store._RUNS_LOCK:
            run = _store._RUNS.get(run_id)
        if run is not None:
            raw_path = run.meta.get("session_path")
            if isinstance(raw_path, str) and raw_path:
                session_path = raw_path
        if session_path is None and isinstance(recovery, dict):
            raw_rec = recovery.get("session_path")
            if isinstance(raw_rec, str) and raw_rec:
                session_path = raw_rec
        write_run_spec(
            events_path_for_workdir(workdir),
            RunRecordSpec(
                run_id=run_id,
                status=status,
                workdir=workdir,
                detail=detail,
                recovery=recovery if status == "succeeded" else None,
                turn_limit=run.meta.get("turn_limit") if run and status == "succeeded" else None,
                session_path=session_path,
                host_pid=os.getpid(),
                timestamp=time.time(),
            ),
        )
    except Exception:
        return


def thinking_stream_enabled(workdir: str) -> bool:
    thinking, _prompt_progress = stream_flags_for_workdir(workdir)
    return thinking


def prompt_progress_stream_enabled(workdir: str) -> bool:
    _thinking, prompt_progress = stream_flags_for_workdir(workdir)
    return prompt_progress


def start_async_step(payload: dict) -> dict:
    return start_async_step_impl(
        payload=payload,
        normalize_workdir_fn=normalize_workdir,
        thinking_stream_enabled_fn=thinking_stream_enabled,
        prompt_progress_stream_enabled_fn=prompt_progress_stream_enabled,
        stream_process_output_fn=stream_process_output_impl,
        wait_for_process_fn=wait_for_process_impl,
        write_run_event_fn=write_run_event,
    )
