"""Runtime-owned bounded MCP dispatch, observation, cancellation, and teardown."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import config_from_discovered_paths
from ..graph import read_logical_history
from ..transcript import parse_transcript_document
from .async_activity_store_api import AsyncRun, clear_cancel_closer, register_cancel_closer
from .async_activity_store_impl import _RUNS, _RUNS_LOCK
from .control_plane import create_and_register_surface_run, normalize_surface_path
from .control_plane_journal import fold_journal_runs, live_run_is_current, write_surface_run_record
from .event_classification import TERMINAL_RUN_STATUSES
from .mcp_dispatch_admission import (
    MAX_MCP_DISPATCH_TURNS,
    append_user_task,
    record_policy_unavailable_block,
    resolve_session_target,
    validate_max_turns,
    validate_task_text,
)
from .offline_runner import (
    OfflineRunOptions,
    OfflineRunOutcome,
    list_pending_blocks,
    run_offline,
)
from .policy_loader import resolve_strict_executable_grant_policy
from .request_ops import ProcessSlotHolder, request_workdir, wake_process_waiters
from .session_file_edges import read_text_preserve_newlines
from .shell_time_limit import ShellRunCancelled, active_shell_run
from .step_options import StreamCallbacks
from .workspace_inspection import inspection_journal

_OUTCOME_TO_RUN_STATUS = {
    "quiescent": "succeeded",
    "blocked": "blocked",
    "turn_limit": "turn_limit",
    "interrupted": "cancelled",
    "error": "failed",
    "generation_error": "failed",
}

_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "toas_offline_run",
        "description": (
            "Submit a bounded, policy-gated local model task in the pinned workspace. "
            "Requires a valid workspace executable policy and never exercises human-only "
            "shell or approval authority."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "minLength": 1},
                "session_path": {"type": "string"},
                "max_turns": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_MCP_DISPATCH_TURNS,
                },
            },
            "required": ["task"],
            "additionalProperties": False,
        },
    },
    {
        "name": "toas_run_status",
        "description": "Observe live or durable status and any human-review block for a run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string", "minLength": 1}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "toas_cancel",
        "description": "Request cancellation of an active MCP-dispatched run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string", "minLength": 1}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
    },
)


def list_mcp_tools() -> list[dict[str, Any]]:
    """Return MCP tool descriptors for the bounded dispatch surface."""
    return [dict(item) for item in _TOOLS]


def _latest_assistant_excerpt(session_file: Path) -> str | None:
    if not session_file.exists():
        return None
    try:
        doc = parse_transcript_document(read_text_preserve_newlines(session_file))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    for turn in reversed(doc.main_turns):
        if turn.get("role") == "assistant":
            text = str(turn.get("content", "")).strip()
            return text[:800] if text else None
    return None


def _journal_status(entry: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    status = entry["status"]
    result = {
        "ok": status not in {"failed", "error", "generation_error"},
        "run_id": entry["run_id"],
        "status": status,
        "session_path": entry["session_path"],
    }
    if entry["detail"]:
        result["detail"] = entry["detail"]
    if status == "blocked":
        for packet in list_pending_blocks(events):
            if packet.run_id == entry["run_id"]:
                result["block"] = packet.notification_payload()
    return result


def _raise_if_cancelled(run: AsyncRun) -> None:
    with run.lock:
        if run.is_cancel_requested():
            raise ShellRunCancelled("run cancelled by MCP client")


def _build_start_options(run_id: str, root: Path, rel_path: str) -> Any:
    @dataclass(frozen=True)
    class _Opts:
        run_id: str
        workdir: str
        session_path: str
        thinking_enabled: bool = False
        prompt_progress_enabled: bool = False
        run_mode: str = "mcp_offline"

    return _Opts(run_id=run_id, workdir=str(root), session_path=rel_path)


class McpDispatchManager:
    """Manages bounded, policy-gated MCP runs for a single pinned workspace."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._lock = threading.Lock()
        self._owned_runs: set[str] = set()
        self._threads: dict[str, threading.Thread] = {}

    def submit_offline_run(
        self,
        *,
        task: Any,
        session_path: Any = None,
        max_turns: Any = None,
    ) -> dict[str, Any]:
        """Validate policy/session and launch one bounded offline run."""
        validated_task = validate_task_text(task)
        bounded_turns = validate_max_turns(max_turns)
        events_path = inspection_journal(self.root)
        run_id = f"mcp_{uuid4().hex[:12]}"
        session_file, rel_path = resolve_session_target(
            self.root, session_path, run_id=run_id, events_path=events_path
        )
        file_config = config_from_discovered_paths(workdir=self.root)
        try:
            resolve_strict_executable_grant_policy(self.root, config=file_config)
        except (FileNotFoundError, OSError, RuntimeError, TypeError) as exc:
            return record_policy_unavailable_block(
                events_path=events_path,
                session_file=session_file,
                root=self.root,
                run_id=run_id,
                task=validated_task,
                reason=str(exc),
            )

        append_user_task(session_file, validated_task)
        run = create_and_register_surface_run(
            _build_start_options(run_id, self.root, rel_path),
            create_run_fn=lambda **kw: self._create_run(**kw),
        )
        with self._lock:
            self._owned_runs.add(run_id)
        worker = threading.Thread(
            target=self._run_worker,
            args=(run,),
            kwargs={
                "session_file": session_file,
                "events_path": events_path,
                "max_turns": bounded_turns,
                "rel_path": rel_path,
            },
            daemon=True,
        )
        with self._lock:
            self._threads[run_id] = worker
        worker.start()
        return {
            "ok": True,
            "run_id": run_id,
            "status": "running",
            "session_path": rel_path,
            "max_turns": bounded_turns,
        }

    @staticmethod
    def _create_run(
        *,
        run_id: str,
        workdir: str,
        stream_thinking_enabled: bool,
        stream_prompt_progress_enabled: bool,
        run_mode: str,
    ) -> AsyncRun:
        run = AsyncRun(
            run_id=run_id,
            workdir=workdir,
            process=None,
            stream_thinking_enabled=stream_thinking_enabled,
            stream_prompt_progress_enabled=stream_prompt_progress_enabled,
            run_mode=run_mode,
        )
        with _RUNS_LOCK:
            _RUNS[run_id] = run
        return run

    def _run_worker(
        self,
        run: AsyncRun,
        *,
        session_file: Path,
        events_path: Path,
        max_turns: int,
        rel_path: str,
    ) -> None:
        holder = ProcessSlotHolder(run.run_id, rel_path, str(self.root), "mcp_offline_run")
        callbacks = StreamCallbacks(
            on_llm_answer_delta=lambda _delta: _raise_if_cancelled(run),
            on_llm_stream_open=lambda closer: register_cancel_closer(run, closer),
        )
        opts = OfflineRunOptions(
            max_turns=max_turns,
            emit_stdout=False,
            run_id=run.run_id,
            is_cancelled=run.is_cancel_requested,
        )
        try:
            with (
                request_workdir(
                    {"workdir": str(self.root), "session_path": rel_path},
                    check_cancel=lambda: _raise_if_cancelled(run),
                    owner=holder,
                ),
                active_shell_run(run),
            ):
                outcome = run_offline(
                    session_path=session_file,
                    events_path=events_path,
                    options=opts,
                    policy_gated=True,
                    pinned_workdir=self.root,
                    callbacks=callbacks,
                )
            self._record_worker_outcome(run, outcome, session_file, events_path)
        except ShellRunCancelled:
            self._finish_worker_error(
                run,
                session_file,
                events_path,
                status="cancelled",
                detail=run.error or "cancelled by MCP client",
            )
        except BaseException as exc:
            self._finish_worker_error(
                run,
                session_file,
                events_path,
                status="failed",
                detail=str(exc) or type(exc).__name__,
            )
        finally:
            clear_cancel_closer(run)

    @staticmethod
    def _finish_worker_error(
        run: AsyncRun, session_file: Path, events_path: Path, *, status: str, detail: str
    ) -> None:
        write_surface_run_record(
            events_path, run_id=run.run_id, status=status, session_path=session_file, detail=detail
        )
        with run.lock:
            run.status = status
            run.updated_at = time.time()
            run.error = detail
            run.terminal_event_emitted = True
            run.terminal_record_written = True

    @staticmethod
    def _record_worker_outcome(
        run: AsyncRun,
        outcome: OfflineRunOutcome,
        session_file: Path,
        events_path: Path,
    ) -> None:
        final_status = (
            "cancelled" if run.is_cancel_requested() else _OUTCOME_TO_RUN_STATUS[outcome.status]
        )
        if final_status == "cancelled":
            write_surface_run_record(
                events_path,
                run_id=run.run_id,
                status="cancelled",
                session_path=session_file,
                detail=run.error or "cancelled by MCP client",
            )
        with run.lock:
            run.status = final_status
            run.updated_at = time.time()
            run.meta["turns_executed"] = outcome.turns_executed
            run.meta["stop_reason"] = outcome.step_outcome.stop_reason
            if outcome.block is not None:
                run.meta["block"] = outcome.block.notification_payload()
            if outcome.step_outcome.error is not None:
                run.error = str(outcome.step_outcome.error)
            run.terminal_event_emitted = True
            run.terminal_record_written = True

    def _live_status(self, target_id: str) -> dict[str, Any] | None:
        with _RUNS_LOCK:
            live = _RUNS.get(target_id)
        if live is None or live.workdir != str(self.root):
            return None
        with live.lock:
            payload: dict[str, Any] = {
                "ok": live.status != "failed",
                "run_id": live.run_id,
                "status": live.status,
                "session_path": live.meta.get("session_path"),
                "turns_executed": live.meta.get("turns_executed"),
                "stop_reason": live.meta.get("stop_reason"),
                "cancel_requested": live.cancel_requested,
            }
            if "block" in live.meta:
                payload["block"] = dict(live.meta["block"])
            if live.error:
                payload["error"] = live.error
        return payload

    def run_status(self, *, run_id: Any) -> dict[str, Any]:
        """Return live and durable status for a dispatched run in the pinned workspace."""
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        target_id = run_id.strip()
        result = self._live_status(target_id)
        if result is None or result["status"] == "blocked":
            events_path = inspection_journal(self.root)
            events = read_logical_history(str(events_path))
            entry = fold_journal_runs(str(self.root), events, normalize_surface_path).get(target_id)
            if result is None or not live_run_is_current(result, entry):
                if entry is None:
                    raise ValueError(f"unknown run_id: {target_id}")
                result = _journal_status(entry, events)
        rel = result["session_path"]
        if isinstance(rel, str) and result["status"] in TERMINAL_RUN_STATUSES | {
            "blocked",
            "turn_limit",
            "interrupted",
            "error",
            "generation_error",
        }:
            if excerpt := _latest_assistant_excerpt(self.root / rel):
                result["assistant_summary"] = excerpt
        return result

    def cancel_run(self, *, run_id: Any) -> dict[str, Any]:
        """Cancel an owned MCP run, aborting active LLM streams and child processes."""
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        target_id = run_id.strip()
        with self._lock:
            owned = target_id in self._owned_runs
        if not owned:
            raise ValueError(f"unknown or unowned run_id: {target_id}")
        with _RUNS_LOCK:
            run = _RUNS.get(target_id)
        if run is None:
            raise ValueError(f"unknown run_id: {target_id}")
        with run.lock:
            if run.status in TERMINAL_RUN_STATUSES | {"blocked", "turn_limit"}:
                return {
                    "ok": True,
                    "run_id": target_id,
                    "status": run.status,
                    "already_terminal": True,
                }
            run.cancel_requested = True
            run.cancel_requested_at = time.time()
            run.status = "cancelling"
            run.updated_at = run.cancel_requested_at
            run.error = run.error or "cancelled by MCP client"
            closer = run.meta.get("cancel_closer")
        wake_process_waiters()
        if callable(closer):
            try:
                closer()
            except Exception:
                pass
        return {
            "ok": True,
            "run_id": target_id,
            "status": "cancelling",
            "cancel_requested": True,
        }

    def shutdown(self, *, timeout_s: float = 5.0) -> None:
        """Cancel all active MCP-owned runs and wait briefly for clean teardown."""
        with self._lock:
            run_ids = list(self._owned_runs)
            threads = [self._threads[rid] for rid in run_ids if rid in self._threads]
        for rid in run_ids:
            try:
                self.cancel_run(run_id=rid)
            except ValueError:
                pass
        deadline = time.monotonic() + timeout_s
        for thread in threads:
            remaining = deadline - time.monotonic()
            if remaining > 0 and thread.is_alive():
                thread.join(timeout=remaining)
