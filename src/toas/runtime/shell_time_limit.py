from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from .async_activity_store_api import _RUNS, AsyncRun
from .async_activity_store_impl import _RUNS_LOCK
from .event_classification import TERMINAL_RUN_STATUSES

_ACTIVE_SHELL_RUN: ContextVar[AsyncRun | None] = ContextVar("TOAS_ACTIVE_SHELL_RUN", default=None)
_ACTIVE_EXECUTION_LIMIT: ContextVar[
    tuple[Callable[[], float | None], Callable[[], bool]] | None
] = ContextVar("TOAS_ACTIVE_EXECUTION_LIMIT", default=None)
_WAIT_POLL_SLICE_S = 0.05


class ShellRunCancelled(BaseException):
    """Unwind an active shell subprocess immediately when the operator cancels the run."""


class LiveShellTimeLimit:
    """Thread-safe adjustable deadline for the currently executing shell subprocess."""

    def __init__(
        self,
        *,
        timeout_s: int | float | None,
        is_cancelled_fn: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._is_cancelled_fn = is_cancelled_fn
        self._lock = threading.Lock()
        self._started_at = clock()
        self._initial_timeout_s = timeout_s
        self._deadline: float | None = (
            None if timeout_s is None else self._started_at + float(timeout_s)
        )
        self._adjusted = False
        self._timed_out = False
        self._finished = False

    def is_cancelled(self) -> bool:
        return bool(self._is_cancelled_fn and self._is_cancelled_fn())

    def remaining_s(self) -> float | None:
        with self._lock:
            if self._deadline is None:
                return None
            return self._deadline - self._clock()

    def mark_timed_out(self) -> bool:
        with self._lock:
            if self._finished or self._deadline is None:
                return False
            if self._clock() < self._deadline:
                return False
            self._timed_out = True
            self._finished = True
            return True

    def mark_finished(self) -> None:
        with self._lock:
            self._finished = True

    def timeout_label(self) -> int | float | None:
        with self._lock:
            if not self._adjusted:
                return self._initial_timeout_s
            return round(max(0.0, self._clock() - self._started_at), 1)

    def adjust(self, action: str) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            if self._timed_out or (
                not self._finished and self._deadline is not None and now >= self._deadline
            ):
                return {"outcome": "already_timed_out", "unlimited": False, "remaining_s": 0.0}
            if self._finished:
                return {
                    "outcome": "already_finished",
                    "unlimited": self._deadline is None,
                    "remaining_s": None,
                }
            if action == "double":
                if self._deadline is None:
                    return {"outcome": "no_time_limit", "unlimited": True, "remaining_s": None}
                new_remaining = (self._deadline - now) * 2.0
                self._deadline = now + new_remaining
                self._adjusted = True
                return {
                    "outcome": "doubled",
                    "unlimited": False,
                    "remaining_s": round(new_remaining, 2),
                }
            already_unlimited = self._deadline is None
            self._deadline = None
            self._adjusted = True
            return {
                "outcome": "no_time_limit" if already_unlimited else "removed",
                "unlimited": True,
                "remaining_s": None,
            }


@contextmanager
def active_shell_run(run: AsyncRun | None) -> Iterator[None]:
    token = _ACTIVE_SHELL_RUN.set(run)
    try:
        yield
    finally:
        _ACTIVE_SHELL_RUN.reset(token)


@contextmanager
def active_execution_limit(
    *,
    remaining_s_fn: Callable[[], float | None],
    is_cancelled_fn: Callable[[], bool],
) -> Iterator[None]:
    token = _ACTIVE_EXECUTION_LIMIT.set((remaining_s_fn, is_cancelled_fn))
    try:
        yield
    finally:
        _ACTIVE_EXECUTION_LIMIT.reset(token)


def current_active_run() -> AsyncRun | None:
    return _ACTIVE_SHELL_RUN.get()


def is_active_run_cancelled() -> bool:
    run = _ACTIVE_SHELL_RUN.get()
    return bool(run is not None and run.cancel_requested)


def has_active_shell_run() -> bool:
    return _ACTIVE_SHELL_RUN.get() is not None or _ACTIVE_EXECUTION_LIMIT.get() is not None


def register_live_shell_time_limit(timeout_s: int | float | None) -> LiveShellTimeLimit | None:
    run = _ACTIVE_SHELL_RUN.get()
    limit = _ACTIVE_EXECUTION_LIMIT.get()
    if run is None and limit is None:
        return None
    effective_timeout: int | float | None = timeout_s
    cancel_fns: list[Callable[[], bool]] = []
    if run is not None:
        cancel_fns.append(lambda: run.cancel_requested)
    if limit is not None:
        remaining_fn, limit_cancelled = limit
        if (rem := remaining_fn()) is not None:
            effective_timeout = (
                rem if effective_timeout is None else min(float(effective_timeout), max(0.0, rem))
            )
        cancel_fns.append(limit_cancelled)
    controller = LiveShellTimeLimit(
        timeout_s=effective_timeout,
        is_cancelled_fn=lambda: any(fn() for fn in cancel_fns),
    )
    if run is not None:
        with run.lock:
            run.meta["shell_time_limit"] = controller
    return controller


def wait_for_process_with_time_limit(
    *,
    proc: subprocess.Popen,
    timeout_s: int | None,
    error_message_fn: Callable[[int | float | None], str],
    controller: LiveShellTimeLimit | None = None,
) -> int:
    active = controller if controller is not None else register_live_shell_time_limit(timeout_s)
    if active is None:
        try:
            return proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.wait()
            raise RuntimeError(error_message_fn(timeout_s)) from exc

    while True:
        if active.is_cancelled():
            active.mark_finished()
            proc.kill()
            proc.wait()
            raise ShellRunCancelled("run cancelled by user")
        remaining = active.remaining_s()
        if remaining is not None and remaining <= 0:
            if active.mark_timed_out():
                proc.kill()
                proc.wait()
                raise RuntimeError(error_message_fn(active.timeout_label()))
            continue
        wait_slice = _WAIT_POLL_SLICE_S if remaining is None else min(remaining, _WAIT_POLL_SLICE_S)
        try:
            code = proc.wait(timeout=wait_slice)
        except subprocess.TimeoutExpired:
            continue
        active.mark_finished()
        return code


def adjust_async_step_time_limit(payload: dict[str, Any]) -> dict[str, Any]:
    run_id = str(payload.get("run_id", "")).strip()
    action = str(payload.get("action", "")).strip()
    with _RUNS_LOCK:
        run = _RUNS.get(run_id)
    if run is None:
        raise RuntimeError(f"unknown run_id: {run_id}")
    with run.lock:
        status = run.status
        controller = run.meta.get("shell_time_limit")
    if isinstance(controller, LiveShellTimeLimit):
        result = controller.adjust(action)
        if result["outcome"] == "already_timed_out":
            return {"run_id": run_id, "action": action, "status": status, **result}
        if status not in TERMINAL_RUN_STATUSES and result["outcome"] != "already_finished":
            return {"run_id": run_id, "action": action, "status": status, **result}
    outcome = "already_finished" if status in TERMINAL_RUN_STATUSES else "no_active_shell"
    return {
        "run_id": run_id,
        "action": action,
        "status": status,
        "outcome": outcome,
        "unlimited": False,
        "remaining_s": None,
    }
