"""Bound streamed assistant text at the same turn marker as complete replies."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Protocol

from .llm_request_controls import abort_stream_safely, close_stream_safely

_ASSISTANT_USER_TURN_RE = re.compile(r"(?m)^## USER$")


class _TextBufferState(Protocol):
    content_parts: list[str]
    pending_content: str
    overrun_detected: bool


def _emit_buffered_text(
    state: _TextBufferState,
    text: str,
    on_delta: Callable[[str], None] | None,
) -> None:
    if text:
        state.content_parts.append(text)
        if on_delta is not None:
            on_delta(text)


def _buffer_stream_text_delta(
    state: _TextBufferState,
    delta_content: str,
    on_delta: Callable[[str], None] | None,
) -> bool:
    state.pending_content += delta_content
    if (match := _ASSISTANT_USER_TURN_RE.search(state.pending_content)) is not None:
        safe_content = state.pending_content[: match.start()]
        state.pending_content = ""
        _emit_buffered_text(state, safe_content, on_delta)
        state.overrun_detected = True
        return True

    line_start = state.pending_content.rfind("\n") + 1
    current_line = state.pending_content[line_start:]
    if not current_line or not "## USER".startswith(current_line):
        safe_content = state.pending_content
        state.pending_content = ""
        _emit_buffered_text(state, safe_content, on_delta)
    return False


def _flush_pending_content(
    state: _TextBufferState,
    on_delta: Callable[[str], None] | None,
) -> None:
    if state.pending_content:
        _emit_buffered_text(state, state.pending_content, on_delta)
        state.pending_content = ""


def _truncate_assistant_turn_overrun(content: str) -> tuple[str, bool]:
    match = _ASSISTANT_USER_TURN_RE.search(content)
    if match is None:
        return content, False
    return content[: match.start()], True


@contextmanager
def managed_stream(
    stream: Any, on_stream_open: Callable[[Callable[[], None]], None] | None
) -> Iterator[Any]:
    """Register cancellation for this attempt and close even if the callback fails."""
    try:
        if on_stream_open is not None:
            on_stream_open(lambda: abort_stream_safely(stream))
        yield stream
    finally:
        close_stream_safely(stream)
