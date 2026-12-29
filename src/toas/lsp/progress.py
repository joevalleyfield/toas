"""Map TOAS runtime stream events onto LSP `$/progress` status updates."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..runtime.stream_subscribe_runtime import PushCursor


def display_model(model: object) -> str:
    """Only display a model name, never a URL, query string, or credential."""
    if isinstance(model, str) and re.fullmatch(r"[\w./:+ -]{1,100}", model) and "://" not in model:
        return model.strip()
    return ""


def _sending_message(payload: dict[str, Any]) -> str:
    name = display_model(payload.get("model"))
    attempt = payload.get("attempt")
    limit = payload.get("max_attempts")
    suffix = ""
    if isinstance(attempt, int) and isinstance(limit, int) and 1 < attempt <= limit:
        suffix = f" (attempt {attempt}/{limit})"
    return f"sending to {name or 'model'}...{suffix}"


def _format_prompt_progress(payload: dict[str, Any]) -> tuple[str, int | None] | None:
    processed = payload.get("processed")
    total = payload.get("total")
    if not isinstance(processed, int) or not isinstance(total, int) or total <= 0:
        return None
    pct = min(100, max(0, int(processed * 100 / total)))
    cache = payload.get("cache")
    suffix = f" (cache {cache})" if isinstance(cache, int) and cache > 0 else ""
    return f"prompt {processed}/{total}{suffix}", pct


def _format_tool_event(ev_type: str, payload: dict[str, Any]) -> tuple[str, int | None]:
    op = str(payload.get("operation") or payload.get("name") or "").strip()
    if ev_type == "tool_start":
        return (f"tool: {op}..." if op else "running tool...", None)
    if ev_type == "tool_done":
        outcome = "ok" if payload.get("ok", True) else "error"
        return (f"tool: {op} {outcome}" if op else f"tool {outcome}", None)
    if payload.get("stage") == "result_block":
        return ("tool: collecting result...", None)
    return ("running tool...", None)


@dataclass
class ProgressTracker:
    """Tracks per-run phase progress and silent post-connect TTFT ticks."""

    reasoning_chars: int = 0
    awaiting_first_token_since: float | None = None
    last_ttft_sec: int = 0
    last_stage: str = ""

    def on_event(
        self,
        event: dict[str, Any],
        *,
        answer_chars: int,
        now: float,
    ) -> tuple[str, int | None] | None:
        """Return `(message, percentage)` for a stream event, or `None` if no report needed."""
        ev_type = str(event.get("type") or "")
        payload = event.get("payload") or {}
        result: tuple[str, int | None] | None = None
        if ev_type in {"waiting", "syncing", "llm_request_sending"}:
            self.awaiting_first_token_since = None
            self.reasoning_chars = 0
            if ev_type == "waiting":
                target = str(payload.get("session_path") or payload.get("op") or "host")
                message = f"waiting for {target}..."
            elif ev_type == "syncing":
                message = "syncing..."
            else:
                message = _sending_message(payload)
            result = (message, None)
        elif ev_type == "llm_start":
            self.awaiting_first_token_since = now
            self.last_ttft_sec = 0
            result = ("connected - awaiting first token", None)
        elif ev_type == "prompt_progress":
            self.awaiting_first_token_since = None
            result = _format_prompt_progress(payload)
        elif ev_type == "llm_reasoning":
            chunk = payload.get("text")
            if isinstance(chunk, str) and chunk:
                self.awaiting_first_token_since = None
                self.reasoning_chars += len(chunk)
                result = (f"thinking... {self.reasoning_chars} chars", None)
        elif ev_type == "llm_delta" and event.get("lane") == "llm_answer":
            self.awaiting_first_token_since = None
            result = (f"streaming... {answer_chars} chars", None)
        elif ev_type in {"tool_start", "tool_progress", "tool_done"}:
            self.awaiting_first_token_since = None
            result = _format_tool_event(ev_type, payload)
        return result

    def tick_ttft(self, now: float) -> tuple[str, int | None] | None:
        """Emit an elapsed-seconds update while connected and awaiting the first token."""
        if self.awaiting_first_token_since is None:
            return None
        elapsed = int(now - self.awaiting_first_token_since)
        if elapsed <= self.last_ttft_sec:
            return None
        self.last_ttft_sec = elapsed
        return (f"awaiting first token ({elapsed}s)", None)


@dataclass
class StreamBuffer:
    """Mutable stream accumulator for one active LSP run."""

    run_id: str
    uri: str
    answer: str = ""
    projected: str = ""
    dirty: bool = False
    last_flush_ts: float = 0.0
    cursor: PushCursor = field(default_factory=PushCursor)
    renewals: int = 0
    terminal: tuple[str, str] = ("unknown", "")
    damaged_markers: bool = False

    @property
    def token(self) -> str:
        return f"toas-{self.run_id}"


def format_final_block(buf: StreamBuffer) -> str:
    """Render the final transcript replacement block for a completed stream."""
    status, error = buf.terminal
    if buf.projected.strip():
        return buf.projected.lstrip("\n")
    body = buf.answer.strip()
    if status == "succeeded":
        return f"## TOAS:ASSISTANT\n\n{body}\n" if body else ""
    tag = f"[{status}]" if status == "cancelled" or not error else f"[error: {error}]"
    if body:
        return f"## TOAS:ASSISTANT\n\n{body}\n\n{tag}\n"
    return f"## TOAS:ASSISTANT\n\n{tag}\n"
