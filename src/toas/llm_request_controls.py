"""Transport request-timeout and stream-abort helpers for LLM drivers."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import Any
from urllib import request

_ACTIVE_REQUEST_TIMEOUT_S: ContextVar[float | None] = ContextVar(
    "toas_llm_request_timeout_s", default=None
)

_SOCKET_WRAPPER_ATTRS = (
    "_sock",
    "sock",
    "_network_stream",
    "_connection",
    "_stream",
    "_httpcore_stream",
    "stream",
    "response",
    "fp",
    "raw",
)


@contextmanager
def active_request_timeout(timeout_s: float | None) -> Iterator[None]:
    """Bind an explicit per-request HTTP timeout for LLM driver calls in this context."""
    token = _ACTIVE_REQUEST_TIMEOUT_S.set(timeout_s)
    try:
        yield
    finally:
        _ACTIVE_REQUEST_TIMEOUT_S.reset(token)


def current_request_timeout() -> float | None:
    return _ACTIVE_REQUEST_TIMEOUT_S.get()


def urlopen_request(req: request.Request) -> Any:
    timeout_s = _ACTIVE_REQUEST_TIMEOUT_S.get()
    return (
        request.urlopen(req, timeout=timeout_s) if timeout_s is not None else request.urlopen(req)
    )


def close_stream_safely(stream: object) -> None:
    close_fn = getattr(stream, "close", None)
    if callable(close_fn):
        with suppress(Exception):
            close_fn()


def _shutdown_stream_socket(stream: object) -> None:
    queue: list[object] = [stream]
    seen: set[int] = {id(stream)}
    while queue:
        obj = queue.pop(0)
        if isinstance(obj, socket.socket):
            with suppress(OSError):
                obj.shutdown(socket.SHUT_RDWR)
            return
        for attr in _SOCKET_WRAPPER_ATTRS:
            child = getattr(obj, attr, None)
            if child is not None and id(child) not in seen:
                seen.add(id(child))
                queue.append(child)


def abort_stream_safely(stream: object) -> None:
    """Force-abort an in-flight HTTP stream by shutting down its socket, then closing."""
    _shutdown_stream_socket(stream)
    close_stream_safely(stream)
