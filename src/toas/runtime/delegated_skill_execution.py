"""In-flight model-call execution, cancellation propagation, and timeout abort for delegated skill workers."""
from __future__ import annotations

import contextvars
import json
import threading
from collections.abc import Callable
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..llm import BackendResponse
from ..llm_request_controls import active_request_timeout
from .async_activity_store_api import AsyncRun, clear_cancel_closer, register_cancel_closer

CANCEL_POLL_SLICE_S = 0.05
_TurnHooks = tuple[int | None, Callable[[Any], None], Callable[[Callable[[], None]], None]]
TURN_CALL_HOOKS: ContextVar[_TurnHooks | None] = ContextVar("toas_delegated_turn_hooks", default=None)


@dataclass(frozen=True)
class TraceWriter:
    run_id: str
    path: Path
    rel_path: str

    def append(self, kind: str, **fields: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        record = {"kind": kind, "run_id": self.run_id, "ts": ts, **fields}
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
            fh.flush()


def resolve_trace_writer(workspace_root: Path, run_id: str, persist_trace: bool | None) -> TraceWriter | None:
    enabled = (workspace_root / ".toas").is_dir() if persist_trace is None else persist_trace
    if not enabled:
        return None
    return TraceWriter(
        run_id=run_id,
        path=workspace_root / ".toas" / "delegations" / f"{run_id}.jsonl",
        rel_path=f".toas/delegations/{run_id}.jsonl",
    )


@dataclass
class WorkerControl:
    clock: Callable[[], float]
    deadline: float = 0.0
    is_cancelled: Callable[[], bool] | None = None
    active_run: AsyncRun | None = None

    def cancelled(self) -> bool:
        return bool(
            (self.is_cancelled and self.is_cancelled())
            or (self.active_run is not None and self.active_run.cancel_requested)
        )


@dataclass
class _TurnCallState:
    active_run: AsyncRun | None = None
    closer: Callable[[], None] | None = None
    aborted_reason: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def set_closer(self, closer: Callable[[], None]) -> None:
        with self.lock:
            if self.aborted_reason is None and self.active_run is not None and self.active_run.cancel_requested:
                self.aborted_reason = "cancelled"
            reason = self.aborted_reason
            self.closer = None if reason is not None else closer
        if self.active_run is not None:
            register_cancel_closer(self.active_run, self.abort_cancel)
        if reason is not None:
            with suppress(Exception):
                closer()
            raise BrokenPipeError(f"delegated worker {reason}")

    def abort_cancel(self) -> None:
        self.abort("cancelled")

    def abort_timeout(self) -> None:
        self.abort("timed_out")

    def abort(self, reason: str) -> None:
        with self.lock:
            if self.aborted_reason is None:
                self.aborted_reason = reason
            closer = self.closer
            self.closer = None
        if closer is not None:
            with suppress(Exception):
                closer()

    def clear(self) -> None:
        if self.active_run is not None:
            clear_cancel_closer(self.active_run, self.abort_cancel)


def _is_timeout_exception(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    cause = exc.__cause__
    return type(exc).__name__ == "APITimeoutError" or (
        cause is not None and (isinstance(cause, TimeoutError) or type(cause).__name__ == "APITimeoutError")
    )


def _capture_turn_context(
    *, remaining_s: float, max_tokens: int | None, state: _TurnCallState, control: WorkerControl,
) -> contextvars.Context:
    def _check_abort(_delta: Any = None) -> None:
        if control.cancelled():
            state.abort("cancelled")
        if state.aborted_reason is not None:
            raise BrokenPipeError(f"delegated worker {state.aborted_reason}")

    with active_request_timeout(remaining_s):
        hook_token = TURN_CALL_HOOKS.set((max_tokens, _check_abort, state.set_closer))
        try:
            return contextvars.copy_context()
        finally:
            TURN_CALL_HOOKS.reset(hook_token)


def invoke_worker_model(
    runner: Callable[[list[dict[str, str]]], BackendResponse | str],
    messages: list[dict[str, str]],
    *,
    control: WorkerControl,
    max_tokens: int | None,
    remaining_s: float,
) -> tuple[BackendResponse | str | None, str | None]:
    state = _TurnCallState(active_run=control.active_run)
    done = threading.Event()
    result_box: list[tuple[bool, Any]] = []

    def _runner_entry() -> None:
        try:
            result_box.append((True, runner(list(messages))))
        except BaseException as exc:
            result_box.append((False, exc))
        finally:
            done.set()

    timer = threading.Timer(remaining_s, state.abort_timeout)
    timer.daemon = True
    try:
        ctx = _capture_turn_context(remaining_s=remaining_s, max_tokens=max_tokens, state=state, control=control)
        timer.start()
        threading.Thread(target=ctx.run, args=(_runner_entry,), daemon=True).start()
        while not done.wait(timeout=min(remaining_s, CANCEL_POLL_SLICE_S)):
            if control.cancelled():
                state.abort("cancelled")
                break
            if state.aborted_reason is not None:
                break
    finally:
        timer.cancel()
        state.clear()
    if control.cancelled():
        state.abort("cancelled")
    if state.aborted_reason is not None:
        return None, state.aborted_reason
    ok, value = result_box[0]
    if ok:
        return value, None
    if _is_timeout_exception(value):
        return None, "timed_out"
    raise value
