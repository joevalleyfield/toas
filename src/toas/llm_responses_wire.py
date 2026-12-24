"""Wire conversion and response normalization helpers for OpenAI /v1/responses."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

_IGNORED_EXTRA_BODY_KEYS = frozenset(
    {"chat_template_kwargs", "thinking", "id_slot", "cache_prompt"}
)
_TOP_LEVEL_SDK_KEYS = (
    "tools",
    "tool_choice",
    "store",
    "instructions",
    "temperature",
    "top_p",
    "parallel_tool_calls",
    "truncation",
    "user",
    "prompt_cache_key",
)
_TRANSIENT_ERROR_CODES = frozenset({"server_error", "rate_limit_exceeded"})


class ResponsesWireError(RuntimeError):
    """Error raised when parsing or validating an OpenAI Responses API payload."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass
class ResponsesStreamState:
    """Mutable accumulator for streaming and non-streaming Responses API normalization."""

    content_parts: list[str] = field(default_factory=list)
    reasoning_parts: list[str] = field(default_factory=list)
    tool_calls: dict[int, dict[str, Any]] = field(default_factory=dict)
    reasoning_items: dict[int, dict[str, Any]] = field(default_factory=dict)
    model: str | None = None
    usage: object = None
    status: str | None = None
    pending_content: str = ""
    overrun_detected: bool = False


@dataclass(frozen=True)
class ResponsesOutcome:
    """Normalized Responses API result ready for BackendResponse construction."""

    content: str
    reasoning_content: str | None
    model: str | None
    usage: object
    tool_calls: list[dict[str, Any]] | None
    reasoning_items: list[dict[str, Any]] | None
    content_origin: str = "answer"


def as_dict(value: object) -> dict[str, Any]:
    """Convert a SDK model or mapping into a plain dict excluding None fields."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return {k: v for k, v in value.items() if v is not None}
    if callable(model_dump := getattr(value, "model_dump", None)):
        try:
            dumped = model_dump(exclude_none=True)
            if isinstance(dumped, dict):
                return dumped
        except Exception:
            pass
    if hasattr(value, "__dict__"):
        return {k: v for k, v in vars(value).items() if not k.startswith("_") and v is not None}
    return {}


def _pop_max_output_tokens(extra: dict[str, Any], max_tokens: int | None) -> int | None:
    explicit = extra.pop("max_output_tokens", None)
    fallback_max = extra.pop("max_tokens", None)
    fallback_comp = extra.pop("max_completion_tokens", None)
    for candidate in (explicit, max_tokens, fallback_max, fallback_comp):
        if isinstance(candidate, int):
            return candidate
    return None


def _pop_reasoning_config(extra: dict[str, Any]) -> dict[str, Any] | None:
    effort = extra.pop("reasoning_effort", None)
    raw_reasoning = extra.pop("reasoning", None)
    reasoning = dict(raw_reasoning) if isinstance(raw_reasoning, dict) else {}
    if effort is not None and "effort" not in reasoning:
        reasoning["effort"] = effort
    return reasoning or None


def prepare_responses_request(
    messages: list[dict[str, Any]],
    *,
    model: str,
    extra_body: dict[str, Any] | None = None,
    max_tokens: int | None = None,
    stream: bool = False,
) -> dict[str, Any]:
    """Build kwargs for client.responses.create from TOAS messages and policy."""
    input_items = [
        {k: v for k, v in msg.items() if k != "reasoning_content"}
        if "role" in msg and "reasoning_content" in msg
        else msg
        for msg in messages
    ]
    kwargs: dict[str, Any] = {"model": model, "input": input_items}
    if stream:
        kwargs["stream"] = True

    extra = {k: v for k, v in (extra_body or {}).items() if k not in _IGNORED_EXTRA_BODY_KEYS}
    if (max_out := _pop_max_output_tokens(extra, max_tokens)) is not None:
        kwargs["max_output_tokens"] = max_out
    if reasoning := _pop_reasoning_config(extra):
        kwargs["reasoning"] = reasoning
    for key in _TOP_LEVEL_SDK_KEYS:
        if key in extra:
            kwargs[key] = extra.pop(key)

    include = list(extra.pop("include", None) or ())
    if kwargs.get("store") is not True and "reasoning.encrypted_content" not in include:
        include.append("reasoning.encrypted_content")
    if include:
        kwargs["include"] = include
    if extra:
        kwargs["extra_body"] = extra
    return kwargs


def normalize_reasoning_item(raw_item: object) -> dict[str, Any]:
    """Normalize an output reasoning item into an opaque roundtrippable dict."""
    item = as_dict(raw_item)
    item["type"] = "reasoning"
    item.setdefault("summary", [])
    return item


def extract_reasoning_item_text(item: dict[str, Any]) -> str:
    """Extract readable summary/content text from a reasoning output item."""
    parts: list[str] = []
    for key in ("summary", "content"):
        entries = item.get(key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            entry_dict = as_dict(entry)
            text = entry_dict.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
    return "\n\n".join(parts)


def extract_responses_function_call(raw_item: object) -> dict[str, Any]:
    """Convert a Responses function_call output item to TOAS's canonical call dict."""
    item = as_dict(raw_item)
    raw_call_id = item.get("call_id")
    raw_item_id = item.get("id")
    call_id = (
        raw_call_id
        if isinstance(raw_call_id, str) and raw_call_id
        else (raw_item_id if isinstance(raw_item_id, str) else "")
    )
    raw_args = item.get("arguments", "{}")
    args = raw_args if isinstance(raw_args, str) else json.dumps(raw_args)
    call: dict[str, Any] = {
        "id": call_id,
        "type": "function",
        "function": {"name": str(item.get("name") or ""), "arguments": args},
    }
    if (
        isinstance(raw_item_id, str)
        and raw_item_id
        and isinstance(raw_call_id, str)
        and raw_call_id
    ):
        call["item_id"] = raw_item_id
    if item.get("status") == "incomplete":
        call["_incomplete"] = True
    return call


def _extract_message_text(item: dict[str, Any]) -> str:
    texts: list[str] = []
    for part in item.get("content") or ():
        part_dict = as_dict(part)
        part_type = part_dict.get("type")
        if (
            part_type in {"output_text", "text"}
            and isinstance(text := part_dict.get("text"), str)
            and text
        ):
            texts.append(text)
        elif (
            part_type == "refusal"
            and isinstance(refusal := part_dict.get("refusal"), str)
            and refusal
        ):
            texts.append(refusal)
    return "".join(texts)


def _raise_if_failed_response(response: object) -> None:
    resp_err = as_dict(getattr(response, "error", None))
    status = getattr(response, "status", None)
    if not resp_err and status != "failed":
        return
    code = str(resp_err.get("code") or "")
    message = str(resp_err.get("message") or "OpenAI responses generation failed")
    detail = (
        f"OpenAI responses error ({code}): {message}"
        if code
        else f"OpenAI responses error: {message}"
    )
    raise ResponsesWireError(detail, transient=code in _TRANSIENT_ERROR_CODES)


def _apply_output_item(
    index: int,
    raw_item: object,
    state: ResponsesStreamState,
    *,
    allow_text: bool,
    allow_reasoning_text: bool,
) -> None:
    item = as_dict(raw_item)
    item_type = item.get("type")
    if item_type == "reasoning":
        normalized = normalize_reasoning_item(item)
        state.reasoning_items[index] = normalized
        if allow_reasoning_text and (text := extract_reasoning_item_text(normalized)):
            state.reasoning_parts.append(text)
    elif item_type == "function_call":
        state.tool_calls[index] = extract_responses_function_call(item)
    elif item_type == "message" and allow_text:
        if text := _extract_message_text(item):
            state.content_parts.append(text)


def _sync_response_envelope(response: object, state: ResponsesStreamState) -> None:
    if isinstance(model := getattr(response, "model", None), str) and model:
        state.model = model
    if (usage := getattr(response, "usage", None)) is not None:
        state.usage = usage
    if isinstance(status := getattr(response, "status", None), str) and status:
        state.status = status


def parse_responses_response(response: object) -> ResponsesOutcome:
    """Normalize a non-streaming OpenAI Responses API response."""
    _raise_if_failed_response(response)
    state = ResponsesStreamState()
    _sync_response_envelope(response, state)
    output = getattr(response, "output", None)
    if not isinstance(output, list):
        raise ResponsesWireError(
            "invalid responses API payload (missing output list)", transient=False
        )
    for index, raw_item in enumerate(output):
        _apply_output_item(index, raw_item, state, allow_text=True, allow_reasoning_text=True)
    return finalize_responses_outcome(state)


def _handle_output_item_done(
    event: object,
    state: ResponsesStreamState,
    *,
    on_delta: Callable[[str], None] | None,
    on_reasoning_delta: Callable[[str], None] | None,
    buffer_text_fn: Callable[[Any, str, Callable[[str], None] | None], bool] | None,
) -> None:
    raw_item = getattr(event, "item", None)
    item = as_dict(raw_item)
    index = getattr(event, "output_index", len(state.tool_calls))
    item_type = item.get("type")
    if item_type == "reasoning":
        normalized = normalize_reasoning_item(item)
        state.reasoning_items[index] = normalized
        if not state.reasoning_parts and (text := extract_reasoning_item_text(normalized)):
            state.reasoning_parts.append(text)
            if on_reasoning_delta is not None:
                on_reasoning_delta(text)
    elif item_type == "function_call":
        state.tool_calls[index] = extract_responses_function_call(item)
    elif item_type == "message" and not state.content_parts and not state.pending_content:
        if (text := _extract_message_text(item)) and buffer_text_fn is not None:
            if buffer_text_fn(state, text, on_delta):
                state.overrun_detected = True


@dataclass(frozen=True)
class ResponsesStreamHooks:
    """Callbacks and stream buffer controls for SSE event reduction."""

    on_delta: Callable[[str], None] | None = None
    on_reasoning_delta: Callable[[str], None] | None = None
    buffer_text_fn: Callable[[Any, str, Callable[[str], None] | None], bool] | None = None


def _on_stream_envelope(
    event: object, state: ResponsesStreamState, _hooks: ResponsesStreamHooks
) -> bool:
    _sync_response_envelope(getattr(event, "response", None), state)
    return False


def _on_stream_item_added(
    event: object, state: ResponsesStreamState, _hooks: ResponsesStreamHooks
) -> bool:
    item = as_dict(getattr(event, "item", None))
    if item.get("type") == "function_call":
        idx = getattr(event, "output_index", len(state.tool_calls))
        state.tool_calls[idx] = extract_responses_function_call(item)
    return False


def _on_stream_text_delta(
    event: object, state: ResponsesStreamState, hooks: ResponsesStreamHooks
) -> bool:
    delta = getattr(event, "delta", "")
    if isinstance(delta, str) and delta and hooks.buffer_text_fn is not None:
        return hooks.buffer_text_fn(state, delta, hooks.on_delta)
    return False


def _on_stream_reasoning_delta(
    event: object, state: ResponsesStreamState, hooks: ResponsesStreamHooks
) -> bool:
    delta = getattr(event, "delta", "")
    if isinstance(delta, str) and delta:
        state.reasoning_parts.append(delta)
        if hooks.on_reasoning_delta is not None:
            hooks.on_reasoning_delta(delta)
    return False


def _on_stream_args_delta(
    event: object, state: ResponsesStreamState, _hooks: ResponsesStreamHooks
) -> bool:
    idx = getattr(event, "output_index", 0)
    delta = getattr(event, "delta", "")
    if isinstance(delta, str) and delta:
        call = state.tool_calls.setdefault(
            idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        )
        call["function"]["arguments"] += delta
    return False


def _on_stream_args_done(
    event: object, state: ResponsesStreamState, _hooks: ResponsesStreamHooks
) -> bool:
    idx = getattr(event, "output_index", 0)
    call = state.tool_calls.setdefault(
        idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
    )
    if isinstance(args := getattr(event, "arguments", None), str):
        call["function"]["arguments"] = args
    if isinstance(name := getattr(event, "name", None), str) and name:
        call["function"]["name"] = name
    return False


def _on_stream_item_done(
    event: object, state: ResponsesStreamState, hooks: ResponsesStreamHooks
) -> bool:
    _handle_output_item_done(
        event,
        state,
        on_delta=hooks.on_delta,
        on_reasoning_delta=hooks.on_reasoning_delta,
        buffer_text_fn=hooks.buffer_text_fn,
    )
    return state.overrun_detected


def _on_stream_completed(
    event: object, state: ResponsesStreamState, _hooks: ResponsesStreamHooks
) -> bool:
    resp = getattr(event, "response", None)
    _sync_response_envelope(resp, state)
    allow_text = not state.content_parts and not state.pending_content
    allow_reasoning = not state.reasoning_parts
    for idx, raw_item in enumerate(getattr(resp, "output", None) or ()):
        _apply_output_item(
            idx, raw_item, state, allow_text=allow_text, allow_reasoning_text=allow_reasoning
        )
    return False


def _on_stream_failed(
    event: object, _state: ResponsesStreamState, _hooks: ResponsesStreamHooks
) -> bool:
    _raise_if_failed_response(getattr(event, "response", None))
    raise ResponsesWireError("OpenAI responses error: response.failed", transient=False)


def _on_stream_error(
    event: object, _state: ResponsesStreamState, _hooks: ResponsesStreamHooks
) -> bool:
    code = str(getattr(event, "code", "") or "")
    msg = str(getattr(event, "message", "") or "OpenAI responses stream error")
    raise ResponsesWireError(
        f"OpenAI responses error ({code}): {msg}" if code else msg,
        transient=code in _TRANSIENT_ERROR_CODES,
    )


_STREAM_EVENT_HANDLERS: dict[
    str, Callable[[object, ResponsesStreamState, ResponsesStreamHooks], bool]
] = {
    "response.created": _on_stream_envelope,
    "response.in_progress": _on_stream_envelope,
    "response.output_item.added": _on_stream_item_added,
    "response.output_text.delta": _on_stream_text_delta,
    "response.reasoning_summary_text.delta": _on_stream_reasoning_delta,
    "response.reasoning_text.delta": _on_stream_reasoning_delta,
    "response.function_call_arguments.delta": _on_stream_args_delta,
    "response.function_call_arguments.done": _on_stream_args_done,
    "response.output_item.done": _on_stream_item_done,
    "response.completed": _on_stream_completed,
    "response.incomplete": _on_stream_completed,
    "response.failed": _on_stream_failed,
    "error": _on_stream_error,
    "response.error": _on_stream_error,
}


def apply_responses_stream_event(
    event: object,
    state: ResponsesStreamState,
    *,
    on_delta: Callable[[str], None] | None = None,
    on_reasoning_delta: Callable[[str], None] | None = None,
    buffer_text_fn: Callable[[Any, str, Callable[[str], None] | None], bool] | None = None,
) -> bool:
    """Apply one Responses SSE event to state; returns True on turn overrun."""
    handler = _STREAM_EVENT_HANDLERS.get(getattr(event, "type", ""))
    if handler is None:
        return False
    hooks = ResponsesStreamHooks(
        on_delta=on_delta, on_reasoning_delta=on_reasoning_delta, buffer_text_fn=buffer_text_fn
    )
    return handler(event, state, hooks)


def execute_responses_call(
    client: Any,
    request_kwargs: dict[str, Any],
    *,
    stream: bool,
    **callbacks: Any,
) -> ResponsesOutcome:
    """Execute a non-streaming or streaming Responses API request via OpenAI client."""
    if not stream:
        return parse_responses_response(client.responses.create(**request_kwargs))
    state = ResponsesStreamState()
    stream_resp = client.responses.create(**request_kwargs)
    on_delta = callbacks.get("on_delta")
    on_stream_open = callbacks.get("on_stream_open")
    abort_fn = callbacks["abort_fn"]
    try:
        if on_stream_open is not None:
            on_stream_open(lambda: abort_fn(stream_resp))
        for event in stream_resp:
            if apply_responses_stream_event(
                event,
                state,
                on_delta=on_delta,
                on_reasoning_delta=callbacks.get("on_reasoning_delta"),
                buffer_text_fn=callbacks.get("buffer_text_fn"),
            ):
                break
    finally:
        callbacks["close_fn"](stream_resp)
    callbacks["flush_fn"](state, on_delta)
    return finalize_responses_outcome(state)


def finalize_responses_outcome(state: ResponsesStreamState) -> ResponsesOutcome:
    """Validate accumulated Responses state and return normalized outcome."""
    calls: list[dict[str, Any]] = []
    incomplete_call = state.status == "incomplete" and bool(state.tool_calls)
    for idx in sorted(state.tool_calls):
        call = dict(state.tool_calls[idx])
        if call.pop("_incomplete", False):
            incomplete_call = True
        calls.append(call)
    if incomplete_call:
        raise ResponsesWireError("incomplete native tool call response", transient=False)

    content = "".join(state.content_parts)
    reasoning_content = "".join(state.reasoning_parts) if state.reasoning_parts else None
    content_origin = "assistant_turn_overrun" if state.overrun_detected else "answer"
    if not content.strip() and not calls:
        if reasoning_content and reasoning_content.strip():
            content = reasoning_content
            content_origin = "reasoning_fallback"
        else:
            raise ResponsesWireError("empty responses completion content", transient=False)

    reasoning_items = [state.reasoning_items[idx] for idx in sorted(state.reasoning_items)] or None
    return ResponsesOutcome(
        content=content,
        reasoning_content=reasoning_content,
        model=state.model,
        usage=state.usage,
        tool_calls=calls or None,
        reasoning_items=reasoning_items,
        content_origin=content_origin,
    )
