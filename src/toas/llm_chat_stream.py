"""OpenAI Chat Completions stream reduction and bounded reasoning retry."""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from .llm_call import (
    BackendResponse,
    CallOptions,
    PermanentGenerationError,
    PromptProgress,
    classify_generation_error,
)
from .llm_chat_deltas import (
    _chunk_prompt_progress_debug_summary,
    _chunk_reasoning_debug_summary,
    _extract_prompt_progress_from_chunk,
    _extract_reasoning_deltas,
    _extract_usage_dict,
    _serialize_raw_stream_chunk,
)
from .llm_stream import _buffer_stream_text_delta, _flush_pending_content, managed_stream

logger = logging.getLogger("toas.llm")


@dataclass
class _StreamAccumulator:
    content_parts: list[str] = field(default_factory=list)
    reasoning_parts: list[str] = field(default_factory=list)
    model: str | None = None
    usage: dict | None = None
    debug_chunks_logged: int = 0
    debug_reasoning_chunks_logged: int = 0
    pending_content: str = ""
    overrun_detected: bool = False
    tool_calls: dict[int, dict] = field(default_factory=dict)
    finish_reason: str | None = None


def _with_stream_request_flags(
    extra_body: dict | None,
    *,
    request_progress: bool,
    request_reasoning: bool,
) -> dict | None:
    if not request_progress and not request_reasoning:
        return extra_body
    merged = dict(extra_body or {})
    if request_progress:
        merged.setdefault("return_progress", True)
    if request_reasoning:
        merged.setdefault("reasoning_format", "auto")
    return merged


def _is_stream_reasoning_parse_failure(exc: Exception) -> bool:
    msg = str(exc)
    if not msg:
        return False
    lowered = msg.lower()
    return ("failed to parse input at pos" in lowered) or ("<|channel>" in lowered)


def _extract_salvageable_stream_content(exc: Exception) -> str | None:
    msg = str(exc or "")
    if not msg:
        return None
    if "<channel|>" in msg:
        tail = msg.rsplit("<channel|>", 1)[-1].strip()
        if tail and len(tail) >= 8:
            return tail
    return None


def _stream_warning(message: str) -> None:
    try:
        print(f"[stream warning] {message}", file=sys.stderr, flush=True)
    except Exception:
        pass


def _handle_stream_progress(
    *,
    chunk: object,
    on_prompt_progress: Callable[[PromptProgress], None] | None,
    acc: _StreamAccumulator,
) -> None:
    if on_prompt_progress is None:
        return
    progress = _extract_prompt_progress_from_chunk(chunk)
    if progress is not None:
        on_prompt_progress(progress)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "[diag] prompt_progress_emit: processed=%s total=%s cache=%s time_ms=%s",
                progress.processed,
                progress.total,
                progress.cache,
                progress.time_ms,
            )
    if logger.isEnabledFor(logging.DEBUG) and acc.debug_chunks_logged < 8:
        logger.debug(
            "%s",
            _chunk_prompt_progress_debug_summary(
                chunk,
                index=acc.debug_chunks_logged,
                progress_seen=progress is not None,
            ),
        )
        acc.debug_chunks_logged += 1


def _process_stream_chunk(chunk: object, acc: _StreamAccumulator, options: CallOptions) -> bool:
    _handle_stream_progress(chunk=chunk, on_prompt_progress=options.on_prompt_progress, acc=acc)
    chunk_model = getattr(chunk, "model", None)
    if isinstance(chunk_model, str) and chunk_model:
        acc.model = chunk_model
    usage = _extract_usage_dict(getattr(chunk, "usage", None))
    if usage is not None:
        acc.usage = usage
    choices = getattr(chunk, "choices", None)
    if not isinstance(choices, list) or not choices:
        return False
    finish_reason = getattr(choices[0], "finish_reason", None)
    if finish_reason is not None:
        acc.finish_reason = finish_reason
    delta = getattr(choices[0], "delta", None)
    if delta is None:
        return False
    _collect_tool_calls(acc, delta)
    delta_content = getattr(delta, "content", None)
    if (
        isinstance(delta_content, str)
        and delta_content
        and _buffer_stream_text_delta(acc, delta_content, options.on_delta)
    ):
        return True
    _collect_reasoning(acc, delta, chunk, options.on_reasoning_delta)
    return False


def _collect_tool_calls(acc: _StreamAccumulator, delta: object) -> None:
    for fragment in getattr(delta, "tool_calls", None) or []:
        call = acc.tool_calls.setdefault(
            fragment.index,
            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
        )
        call["id"] += fragment.id or ""
        if fragment.type is not None:
            call["type"] = fragment.type
        if fragment.function is not None:
            for key in ("name", "arguments"):
                call["function"][key] += getattr(fragment.function, key) or ""


def _collect_reasoning(
    acc: _StreamAccumulator,
    delta: object,
    chunk: object,
    on_reasoning_delta: Callable[[str], None] | None,
) -> None:
    extracted_reasoning = _extract_reasoning_deltas(delta, chunk)
    if extracted_reasoning:
        acc.reasoning_parts.extend(extracted_reasoning)
        if on_reasoning_delta is not None:
            for text in extracted_reasoning:
                on_reasoning_delta(text)
    if logger.isEnabledFor(logging.DEBUG) and acc.debug_reasoning_chunks_logged < 8:
        logger.debug(
            "%s",
            _chunk_reasoning_debug_summary(
                chunk,
                index=acc.debug_reasoning_chunks_logged,
                found_count=len(extracted_reasoning),
            ),
        )
        acc.debug_reasoning_chunks_logged += 1


def _finalize(acc: _StreamAccumulator, options: CallOptions, started: float) -> BackendResponse:
    duration_ms = int((time.monotonic() - started) * 1000)
    _flush_pending_content(acc, options.on_delta)
    content = "".join(acc.content_parts)
    reasoning_content = "".join(acc.reasoning_parts) if acc.reasoning_parts else None
    content_origin = "assistant_turn_overrun" if acc.overrun_detected else "answer"
    if acc.tool_calls and acc.finish_reason not in {"stop", "tool_calls"}:
        raise PermanentGenerationError("incomplete native tool call stream")
    if not content.strip() and not acc.tool_calls:
        if reasoning_content and reasoning_content.strip():
            _stream_warning(
                "using reasoning-only streamed output as assistant content (no content delta received)"
            )
            content = reasoning_content
            content_origin = "reasoning_fallback"
        else:
            raise PermanentGenerationError("empty chat completion content (stream mode)")
    return BackendResponse(
        content=content,
        reasoning_content=reasoning_content,
        model=acc.model,
        usage=acc.usage,
        duration_ms=duration_ms,
        content_origin=content_origin,
        tool_calls=[acc.tool_calls[index] for index in sorted(acc.tool_calls)] or None,
    )


def _log_chunk(chunk: object, index: int, elapsed_ms: int) -> None:
    progress = _extract_prompt_progress_from_chunk(chunk)
    choices = getattr(chunk, "choices", None)
    delta = getattr(choices[0], "delta", None) if isinstance(choices, list) and choices else None
    content = getattr(delta, "content", None)
    logger.debug(
        "[edge] chunk=%s dt_ms=%s has_progress=%s progress_processed=%s progress_total=%s delta_content_len=%s",
        index,
        elapsed_ms,
        progress is not None,
        getattr(progress, "processed", None),
        getattr(progress, "total", None),
        len(content) if isinstance(content, str) else 0,
    )
    logger.debug("%s", _serialize_raw_stream_chunk(chunk, index=index))


def _consume_stream(
    stream: Any, acc: _StreamAccumulator, options: CallOptions, *, request_reasoning: bool
) -> None:
    debug = logger.isEnabledFor(logging.DEBUG)
    if debug:
        logger.debug(
            "[lifecycle] phase=start reasoning_enabled=%s request_progress=%s request_reasoning=%s",
            options.on_reasoning_delta is not None,
            options.on_prompt_progress is not None,
            request_reasoning,
        )
    count = 0
    started = last_chunk_at = time.monotonic()
    for count, chunk in enumerate(stream, 1):
        arrived = time.monotonic()
        if debug:
            _log_chunk(chunk, count - 1, int((arrived - last_chunk_at) * 1000))
        if _process_stream_chunk(chunk, acc, options):
            return
        last_chunk_at = arrived
    if debug:
        logger.debug(
            "[lifecycle] phase=end reason=iterator_exhausted chunks=%s stream_ms=%s idle_after_last_chunk_ms=%s content_parts=%s reasoning_parts=%s",
            count,
            int((time.monotonic() - started) * 1000),
            int((time.monotonic() - last_chunk_at) * 1000),
            len(acc.content_parts),
            len(acc.reasoning_parts),
        )


def _stream_request(
    request: dict[str, Any], options: CallOptions, *, request_reasoning: bool
) -> dict[str, Any]:
    progress = options.on_prompt_progress is not None
    extra_body = _with_stream_request_flags(
        request["extra_body"],
        request_progress=progress,
        request_reasoning=options.on_reasoning_delta is not None,
    )
    if logger.isEnabledFor(logging.DEBUG):
        settings = options.settings
        logger.debug(
            "[request] %s",
            {
                "base_url": settings.llm_base_url,
                "model": settings.llm_model,
                "transport_mode": settings.llm_transport_mode,
                "stream_mode": settings.llm_stream_mode,
                "request_progress_callback": progress,
                "request_reasoning_callback": request_reasoning,
                "extra_body": extra_body,
                "max_tokens": request.get("max_tokens"),
                "message_count": len(request["messages"]),
            },
        )
    return {**request, "extra_body": extra_body, "stream": True}


def _retry_without_reasoning(
    exc: Exception, acc: _StreamAccumulator, *, fallback: bool, request_reasoning: bool
) -> bool:
    """Resolve failure before finalizing. Native calls cannot be salvaged or replayed."""
    if acc.tool_calls:
        raise classify_generation_error(exc) from exc
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(
            "[lifecycle] phase=exception type=%s msg=%r content_parts=%s reasoning_parts=%s",
            type(exc).__name__,
            str(exc),
            len(acc.content_parts),
            len(acc.reasoning_parts),
        )
    label = "fallback " if fallback else ""
    if acc.content_parts:
        _stream_warning(f"returning partial streamed content after {label}stream error: {exc}")
        return False
    if salvaged := _extract_salvageable_stream_content(exc):
        _stream_warning(
            f"returning salvaged streamed content from {label}parse failure payload: {exc}"
        )
        acc.content_parts.append(salvaged)
        return False
    if (
        request_reasoning
        and not fallback
        and not acc.reasoning_parts
        and _is_stream_reasoning_parse_failure(exc)
    ):
        return True
    raise classify_generation_error(exc) from exc


def stream_backend_response(
    create: Callable[..., Any],
    request: dict[str, Any],
    options: CallOptions,
    started: float,
) -> BackendResponse:
    request_reasoning = options.on_reasoning_delta is not None
    fallback = False
    while True:
        acc = _StreamAccumulator()
        try:
            kwargs = _stream_request(request, options, request_reasoning=request_reasoning)
            with managed_stream(create(**kwargs), options.on_stream_open) as stream:
                _consume_stream(stream, acc, options, request_reasoning=request_reasoning)
        except BrokenPipeError:
            raise
        except Exception as exc:
            if _retry_without_reasoning(
                exc, acc, fallback=fallback, request_reasoning=request_reasoning
            ):
                options = replace(options, on_reasoning_delta=None)
                fallback = True
                continue
        return _finalize(acc, options, started)
