from __future__ import annotations

import json
import os
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Protocol, Unpack
from urllib import error, request

from . import llm_gemini_wire, llm_responses_wire
from .llm_call import (
    BackendResponse,
    CallKeywords,
    CallOptions,
    GenerationError,
    PermanentGenerationError,
    PromptProgress,
    Settings,
    TransientGenerationError,
    classify_generation_error,
)
from .llm_chat_deltas import _extract_usage_dict, _sdk_dump
from .llm_chat_stream import stream_backend_response
from .llm_request_controls import (
    current_request_timeout,
    urlopen_request,
)
from .llm_stream import (
    _buffer_stream_text_delta,
    _flush_pending_content,
    _truncate_assistant_turn_overrun,
)

if TYPE_CHECKING:
    from openai import DefaultHttpxClient, OpenAI
else:
    OpenAI = None
    DefaultHttpxClient = None

__all__ = [
    "BackendResponse",
    "CallOptions",
    "GeminiRESTDriver",
    "GenerationError",
    "LLMDriver",
    "NO_THINKING",
    "OpenAIDriver",
    "OpenAIResponsesDriver",
    "PermanentGenerationError",
    "PromptProgress",
    "Settings",
    "TransientGenerationError",
    "call_backend",
    "classify_generation_error",
    "complete_chat",
    "complete_chat_response",
    "generate_assistant_message",
    "get_client",
    "model_name",
]

NO_THINKING: dict[str, object] = {"chat_template_kwargs": {"enable_thinking": False}}

_client: OpenAI | None = None
_client_key: tuple[str, str, str] | None = None
_client_lock = threading.Lock()

_RESULT_MARKER_RE = re.compile(r"(?m)^#{2,3} RESULT(?:[ \t]+[^\r\n]*)?(?:\r?\n|$)")
_ASSISTANT_HEADER_PREFIXES = ("## TOAS:ASSISTANT", "## ASSISTANT")
_LEADING_ASSISTANT_HEADER_RE = re.compile(
    r"\A\s*(?:## TOAS:ASSISTANT(?:/[^\s]+)?(?:[ \t]+[^\r\n]*)?|## ASSISTANT[ \t]*)(?:\r?\n|\Z)"
)
_YAML_FENCE_RE = re.compile(r"(?ms)^```ya?ml[^\n]*\n(.*?)^```[ \t]*$")
_CALLABLE_YAML_KEY_RE = re.compile(r"(?m)^\s*(?:-\s*)?(?:tool_name|operation)\s*:")
_USER_SHELL_LINE_RE = re.compile(r"(?m)^[ \t]*\$[ \t]+.+$")


def _apply_debug_request_shape_probe(request_kwargs: dict[str, Any]) -> dict[str, Any]:
    mode = os.getenv("TOAS_DEBUG_BREAK_LLM_REQUEST_SHAPE", "").strip().lower()
    if not mode:
        return request_kwargs
    mutated = dict(request_kwargs)
    if mode == "max_tokens_null":
        mutated["max_tokens"] = None
        return mutated
    return mutated


def _raise_debug_forced_generation_error() -> None:
    raw = os.getenv("TOAS_DEBUG_FORCE_LLM_FAILURE", "").strip()
    if not raw:
        return
    raise PermanentGenerationError(raw)


def _request_headers(settings: Settings) -> dict[str, str]:
    return {
        **dict(settings.extra_headers),
        **({"User-Agent": settings.llm_user_agent} if settings.llm_user_agent else {}),
    }


def _apply_optional_openai_kwargs(
    request_kwargs: dict[str, Any], *, max_tokens: int | None, settings: Settings
) -> None:
    if max_tokens is not None:
        request_kwargs["max_tokens"] = max_tokens
    if (timeout_s := current_request_timeout()) is not None:
        request_kwargs["timeout"] = timeout_s
    if headers := _request_headers(settings):
        request_kwargs["extra_headers"] = headers


def _has_callable_yaml(content: str) -> bool:
    return any(
        _CALLABLE_YAML_KEY_RE.search(match.group(1)) for match in _YAML_FENCE_RE.finditer(content)
    )


def _strip_leading_assistant_header(content: str) -> str:
    match = _LEADING_ASSISTANT_HEADER_RE.match(content)
    return content[match.end() :].lstrip() if match else content


class _LeadingAssistantStream:
    """Hold the opening line until it can be distinguished from an echoed header."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        self._emit = emit
        self._prefix: str | None = ""
        self._strip_whitespace = False

    def feed(self, delta: str) -> None:
        if self._prefix is None:
            self._emit(delta)
            return
        self._prefix += delta
        if not self._strip_whitespace:
            candidate = self._prefix.lstrip()
            first_line, newline, _ = candidate.partition("\n")
            if not newline and any(
                marker.startswith(first_line)
                or first_line.startswith((marker + " ", marker + "\t", marker + "/", marker + "\r"))
                for marker in _ASSISTANT_HEADER_PREFIXES
            ):
                return
            body = _strip_leading_assistant_header(self._prefix)
            self._strip_whitespace = body != self._prefix
        else:
            body = self._prefix.lstrip()
        if self._strip_whitespace and not body:
            self._prefix = ""
            return
        self._prefix = None
        self._emit(body)

    def finish(self) -> None:
        if self._prefix:
            body = _strip_leading_assistant_header(self._prefix)
            if body:
                self._emit(body)


def _strip_user_execution_syntax(content: str) -> str:
    content = _YAML_FENCE_RE.sub(
        lambda match: "" if _CALLABLE_YAML_KEY_RE.search(match.group(1)) else match.group(0),
        content,
    )
    return _USER_SHELL_LINE_RE.sub("", content).strip()


def _render_single_user_blob_frontier(messages: list[dict]) -> str:
    active_start = 0
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if message.get("role") != "assistant":
            continue
        if _has_callable_yaml(str(message.get("content", ""))):
            continue
        active_start = index + 1
        break

    active = messages[active_start:]
    user_contents = [
        str(message.get("content", "")) for message in active if message.get("role") == "user"
    ]
    has_results = any(_RESULT_MARKER_RE.search(content) for content in user_contents)
    has_requested_results = has_results and any(
        message.get("role") == "assistant" and _has_callable_yaml(str(message.get("content", "")))
        for message in active
    )
    has_operator_results = has_results and any(
        _USER_SHELL_LINE_RE.search(content) or _has_callable_yaml(content)
        for content in user_contents
    )
    if has_results and not has_requested_results and not has_operator_results:
        has_requested_results = True

    literal_parts: list[str] = []
    for content in user_contents:
        result_match = _RESULT_MARKER_RE.search(content)
        before_results = content[: result_match.start()] if result_match is not None else content
        literal = _strip_user_execution_syntax(before_results)
        if literal:
            literal_parts.append(literal)

    parts: list[str] = []
    if has_requested_results:
        parts.append("[requested tool results]")
    if has_operator_results:
        parts.append("[operator run tool and results]")
    if literal_parts:
        if parts:
            parts.append("")
        parts.append("\n\n".join(literal_parts))
    return "\n".join(parts)


def _render_single_user_blob(messages: list[dict]) -> str:
    lines: list[str] = []
    for message in messages:
        role = str(message.get("role", "user")).upper()
        content = str(message.get("content", ""))
        lines.append(f"## {role}")
        lines.append("")
        lines.append(content)
        lines.append("")
    transcript = "\n".join(lines).strip()
    frontier = _render_single_user_blob_frontier(messages)
    tail_frame = (
        "## TASK\n\n"
        "You are the TOAS Assistant. Based on the complete transcript and context "
        "provided above, generate the next single assistant response to the final "
        "user prompt. Don't overthink it.\n\n"
        "**Final User Prompt:**\n\n"
        f"{frontier}\n\n"
        "**Constraints:**\n"
        "1. Generate **only** the `## TOAS:ASSISTANT` turn.\n"
        "2. Do **not** generate any `## TOAS:USER` or `### RESULT` turns.\n"
        "3. Follow all policies, formats, and tools established by the initial system prompt.\n"
        "4. Produce the response shape requested by that prompt."
    )
    return f"{transcript}\n\n{tail_frame}"


def get_client(settings: Settings | None = None) -> OpenAI:
    global _client, _client_key

    openai_cls = globals().get("OpenAI")
    default_httpx_client_cls = globals().get("DefaultHttpxClient")
    if openai_cls is None or default_httpx_client_cls is None:
        from openai import DefaultHttpxClient, OpenAI

        openai_cls = OpenAI
        default_httpx_client_cls = DefaultHttpxClient

    settings = settings or Settings.from_env()
    key = (settings.llm_base_url, settings.llm_api_key, settings.llm_ca_file)
    with _client_lock:
        if _client is None or _client_key != key:
            if _client is not None:
                _client.close()
            client_kwargs: dict[str, Any] = {
                "base_url": settings.llm_base_url,
                "api_key": settings.llm_api_key,
                # The generation runtime applies and audits retries.
                "max_retries": 0,
            }
            if settings.llm_ca_file:
                client_kwargs["http_client"] = default_httpx_client_cls(verify=settings.llm_ca_file)
            _client = openai_cls(**client_kwargs)
            _client_key = key
        return _client


def complete_chat_response(
    messages: list[dict],
    *,
    settings: Settings | None = None,
    **options: Unpack[CallKeywords],
) -> dict:
    on_delta = options.get("on_delta")
    stream = _LeadingAssistantStream(on_delta) if on_delta is not None else None
    if stream is not None:
        options["on_delta"] = stream.feed
    backend = call_backend(messages, settings=settings, **options)
    bounded_content, overrun_detected = _truncate_assistant_turn_overrun(backend.content)
    normalized_content = _strip_leading_assistant_header(bounded_content)
    if not normalized_content and bounded_content and not backend.tool_calls:
        raise PermanentGenerationError(
            "empty chat completion content after leading assistant header"
        )
    if stream is not None:
        stream.finish()
    if normalized_content != backend.content or (
        overrun_detected and backend.content_origin == "answer"
    ):
        backend = replace(
            backend,
            content=normalized_content,
            reasoning_content=(
                normalized_content
                if backend.content_origin == "reasoning_fallback" and not overrun_detected
                else backend.reasoning_content
            ),
            content_origin=(
                "assistant_turn_overrun" if overrun_detected else backend.content_origin
            ),
        )
    result = {
        "content": backend.content,
        "duration_ms": backend.duration_ms,
        "usage": backend.usage,
    }
    result.update(
        {
            key: getattr(backend, key)
            for key in ("model", "reasoning_content", "tool_calls", "recovery", "reasoning_items")
            if getattr(backend, key)
        }
    )
    if backend.content_origin != "answer":
        result["content_origin"] = backend.content_origin
    return result


def complete_chat(
    messages: list[dict],
    *,
    settings: Settings | None = None,
    **options: Unpack[CallKeywords],
) -> str:
    return complete_chat_response(messages, settings=settings, **options)["content"]


def generate_assistant_message(
    messages: list[dict],
    *,
    settings: Settings | None = None,
    **options: Unpack[CallKeywords],
) -> dict:
    response = complete_chat_response(messages, settings=settings, **options)
    return {"role": "assistant", "content": response["content"], "response": response}


def _response_diagnostic_summary(response: object, *, trace_mode: str) -> str:
    parts: list[str] = [f"type={type(response).__name__}"]
    model = getattr(response, "model", None)
    if isinstance(model, str) and model:
        parts.append(f"model={model}")
    choices = getattr(response, "choices", None)
    if isinstance(choices, list):
        parts.append(f"choices={len(choices)}")

    if trace_mode != "full":
        return ", ".join(parts)

    dumped = _sdk_dump(response)
    if len(dumped) > 500:
        dumped = dumped[:497] + "..."
    parts.append(f"response={dumped}")
    return ", ".join(parts)


def _prepare_request_messages(messages: list[dict], settings: Settings) -> list[dict]:
    if settings.llm_transport_mode == "single_user_blob":
        return [{"role": "user", "content": _render_single_user_blob(messages)}]
    return messages


def _sanitize_openai_chat_extra_body(extra_body: dict | None) -> dict | None:
    if (
        not extra_body
        or not isinstance((thinking := extra_body.get("thinking")), dict)
        or "budget_tokens" not in thinking
    ):
        return extra_body
    cleaned = {k: v for k, v in extra_body.items() if k != "thinking"}
    if remaining_thinking := {k: v for k, v in thinking.items() if k != "budget_tokens"}:
        cleaned["thinking"] = remaining_thinking
    return cleaned or None


class LLMDriver(Protocol):
    def call(
        self, messages: list[dict], *, settings: Settings, **options: Unpack[CallKeywords]
    ) -> BackendResponse: ...


class _BuiltinDriver(ABC):
    def call(
        self, messages: list[dict], *, settings: Settings, **options: Unpack[CallKeywords]
    ) -> BackendResponse:
        return self.invoke(messages, CallOptions(settings=settings, **options))

    @abstractmethod
    def invoke(self, messages: list[dict], options: CallOptions) -> BackendResponse: ...


class OpenAIDriver(_BuiltinDriver):
    def invoke(self, messages: list[dict], options: CallOptions) -> BackendResponse:
        settings = options.settings
        client = options.client or get_client(settings)
        request_kwargs: dict[str, Any] = {
            "model": settings.llm_model,
            "messages": _prepare_request_messages(messages, settings),
            "extra_body": _sanitize_openai_chat_extra_body(options.extra_body),
        }
        _apply_optional_openai_kwargs(
            request_kwargs, max_tokens=options.max_tokens, settings=settings
        )
        started = time.monotonic()
        if options.stream:
            return stream_backend_response(
                client.chat.completions.create,
                _apply_debug_request_shape_probe(request_kwargs),
                options,
                started,
            )

        try:
            response = client.chat.completions.create(
                **_apply_debug_request_shape_probe(request_kwargs)
            )
        except Exception as exc:
            raise classify_generation_error(exc) from exc
        return _normalize_chat_response(response, settings, started)


def _normalize_chat_response(response: Any, settings: Settings, started: float) -> BackendResponse:
    duration_ms = int((time.monotonic() - started) * 1000)
    try:
        message = response.choices[0].message
        raw_content = message.content
    except (AttributeError, IndexError, TypeError) as exc:
        summary = _response_diagnostic_summary(response, trace_mode=settings.llm_trace)
        raise PermanentGenerationError(f"invalid chat completion response ({summary})") from exc
    content = raw_content if isinstance(raw_content, str) else ""
    tool_calls = [
        call.model_dump(exclude_none=True) for call in (getattr(message, "tool_calls", None) or [])
    ]
    if tool_calls and response.choices[0].finish_reason not in {"stop", "tool_calls"}:
        raise PermanentGenerationError("incomplete native tool call response")
    if not content.strip() and not tool_calls:
        summary = _response_diagnostic_summary(response, trace_mode=settings.llm_trace)
        raise PermanentGenerationError(f"empty chat completion content ({summary})")
    model = response.model if isinstance(response.model, str) and response.model else None
    reasoning_content = getattr(message, "reasoning_content", None)
    if not isinstance(reasoning_content, str) or not reasoning_content:
        reasoning_content = None
    usage = _extract_usage_dict(getattr(response, "usage", None))
    return BackendResponse(
        content=content,
        reasoning_content=reasoning_content,
        model=model,
        usage=usage,
        duration_ms=duration_ms,
        tool_calls=tool_calls or None,
    )


class GeminiRESTDriver(_BuiltinDriver):
    _convert_openai_to_gemini = staticmethod(llm_gemini_wire.convert_openai_to_gemini)

    def invoke(self, messages: list[dict], options: CallOptions) -> BackendResponse:
        settings = options.settings
        spec = llm_gemini_wire.prepare_gemini_request(
            _prepare_request_messages(messages, settings),
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            max_tokens=options.max_tokens,
            extra_body=options.extra_body,
            stream=options.stream,
        )
        headers = {**_request_headers(settings), "Content-Type": "application/json"}
        if settings.llm_api_key and settings.llm_api_key != "not-needed":
            headers["x-goog-api-key"] = settings.llm_api_key
        req = request.Request(spec.url, data=spec.body, headers=headers, method="POST")
        started = time.monotonic()
        if spec.stream and options.on_stream_open:
            options.on_stream_open(lambda: None)  # no-op cancel since urlopen is synchronous
        try:
            with urlopen_request(req) as resp:
                state = self._read_response(resp, spec=spec, options=options)
        except error.HTTPError as exc:
            wire_err = llm_gemini_wire.parse_gemini_http_error(exc)
            raise self._map_wire_error(wire_err) from exc
        except error.URLError as exc:
            raise TransientGenerationError(f"Gemini connection error: {exc.reason}") from exc
        except llm_gemini_wire.GeminiWireError as exc:
            raise self._map_wire_error(exc) from exc
        except (BrokenPipeError, GenerationError):
            raise
        except Exception as exc:
            raise TransientGenerationError(str(exc)) from exc

        outcome = llm_gemini_wire.resolve_gemini_completion(
            state.content_parts,
            state.reasoning_parts,
            state.tool_calls,
            overrun_detected=state.overrun_detected,
            recovery=state.recovery,
        )
        if outcome is None:
            detail = llm_gemini_wire.format_empty_gemini_completion_detail(
                state.finish_reason, state.usage, stream=spec.stream
            )
            raise TransientGenerationError(detail)
        return BackendResponse(
            content=outcome.content,
            reasoning_content=outcome.reasoning_content,
            model=state.model or spec.model,
            usage=state.usage,
            duration_ms=int((time.monotonic() - started) * 1000),
            tool_calls=outcome.tool_calls,
            content_origin=outcome.content_origin,
            recovery=outcome.recovery,
        )

    def _read_response(
        self,
        resp: Any,
        *,
        spec: llm_gemini_wire.GeminiRequestSpec,
        options: CallOptions,
    ) -> llm_gemini_wire.GeminiResponseState:
        state = llm_gemini_wire.GeminiResponseState()
        if not spec.stream:
            llm_gemini_wire.apply_gemini_payload(
                json.loads(resp.read().decode("utf-8")),
                state,
                spec=spec,
                callbacks=llm_gemini_wire.GeminiCallbacks(),
            )
            return state

        callbacks = llm_gemini_wire.GeminiCallbacks(
            on_delta=options.on_delta, on_reasoning_delta=options.on_reasoning_delta
        )
        for data_content in llm_gemini_wire.iter_gemini_sse_data(resp):
            try:
                chunk_data = json.loads(data_content)
            except json.JSONDecodeError as exc:
                raise PermanentGenerationError(f"Invalid JSON chunk: {data_content}") from exc
            llm_gemini_wire.apply_gemini_payload(
                chunk_data,
                state,
                spec=spec,
                callbacks=callbacks,
                on_stream_text=lambda s, text: _buffer_stream_text_delta(s, text, options.on_delta),
            )
            if state.overrun_detected:
                break
        _flush_pending_content(state, options.on_delta)
        return state

    @staticmethod
    def _map_wire_error(exc: llm_gemini_wire.GeminiWireError) -> GenerationError:
        return (TransientGenerationError if exc.transient else PermanentGenerationError)(str(exc))


class OpenAIResponsesDriver(_BuiltinDriver):
    """Driver for OpenAI /v1/responses API (non-streaming and SSE streaming)."""

    def call(self, messages: list[dict], *, settings: Settings, **options: Any) -> BackendResponse:
        # Direct Responses callers historically supplied additional, ignored keywords.
        known = {
            key: value for key, value in options.items() if key in CallKeywords.__optional_keys__
        }
        return self.invoke(messages, CallOptions(settings=settings, **known))

    def invoke(self, messages: list[dict], options: CallOptions) -> BackendResponse:
        settings = options.settings
        client = options.client or get_client(settings)
        request_kwargs = llm_responses_wire.prepare_responses_request(
            _prepare_request_messages(messages, settings),
            model=settings.llm_model,
            extra_body=options.extra_body,
            max_tokens=options.max_tokens,
            stream=options.stream,
        )
        _apply_optional_openai_kwargs(request_kwargs, max_tokens=None, settings=settings)
        started = time.monotonic()
        try:
            outcome = llm_responses_wire.execute_responses_call(
                client,
                request_kwargs,
                options=options,
            )
        except BrokenPipeError:
            raise
        except llm_responses_wire.ResponsesWireError as exc:
            raise (TransientGenerationError if exc.transient else PermanentGenerationError)(
                str(exc)
            ) from exc
        except Exception as exc:
            raise classify_generation_error(exc) from exc
        return BackendResponse(
            content=outcome.content,
            reasoning_content=outcome.reasoning_content,
            model=outcome.model,
            usage=_extract_usage_dict(outcome.usage),
            duration_ms=int((time.monotonic() - started) * 1000),
            tool_calls=outcome.tool_calls,
            content_origin=outcome.content_origin,
            reasoning_items=outcome.reasoning_items,
        )


_BUILTIN_CALLS = (_BuiltinDriver.call, OpenAIResponsesDriver.call)
_DRIVER_REGISTRY: dict[str, type[LLMDriver]] = {
    "openai": OpenAIDriver,
    "openai-responses": OpenAIResponsesDriver,
    "gemini-rest": GeminiRESTDriver,
}


def call_backend(
    messages: list[dict],
    *,
    settings: Settings | None = None,
    **options: Unpack[CallKeywords],
) -> BackendResponse:
    call = CallOptions(settings=settings or Settings.from_env(), **options)
    _raise_debug_forced_generation_error()
    driver_cls = _DRIVER_REGISTRY.get(call.settings.llm_provider)
    if not driver_cls:
        raise PermanentGenerationError(f"unknown LLM provider: '{call.settings.llm_provider}'")
    driver = driver_cls()
    if isinstance(driver, _BuiltinDriver) and type(driver).call in _BUILTIN_CALLS:
        return driver.invoke(messages, call)
    # Registered extensions expect every flat keyword, including unset callbacks.
    return driver.call(messages, **vars(call))


def model_name(settings: Settings | None = None) -> str:
    settings = settings or Settings.from_env()
    return settings.llm_model
