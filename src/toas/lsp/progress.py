"""Map TOAS runtime stream events onto LSP `$/progress` status updates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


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
        if ev_type == "llm_start":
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
