"""Shared contract for model invocation and provider outcomes."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

if TYPE_CHECKING:
    from openai import OpenAI


class GenerationError(RuntimeError):
    pass


class TransientGenerationError(GenerationError):
    pass


class PermanentGenerationError(GenerationError):
    pass


@dataclass(frozen=True)
class BackendResponse:
    content: str
    reasoning_content: str | None
    model: str | None
    usage: dict | None
    duration_ms: int
    tool_calls: list[dict] | None = None
    content_origin: str = "answer"
    recovery: dict[str, Any] | None = None
    reasoning_items: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class PromptProgress:
    total: int
    processed: int
    cache: int | None = None
    time_ms: int | None = None


@dataclass(frozen=True)
class Settings:
    llm_base_url: str = "http://localhost:8080/v1"
    llm_api_key: str = "not-needed"
    llm_model: str = "qwen3.5-35b-a3b"
    llm_trace: str = "minimal"
    llm_transport_mode: str = "chat_messages"
    llm_stream_mode: str = "disabled"
    llm_provider: str = "openai"
    llm_ca_file: str = ""
    extra_headers: tuple[tuple[str, str], ...] = ()
    llm_user_agent: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        trace_mode = os.getenv("TOAS_LLM_TRACE", cls.llm_trace).strip().lower()
        if trace_mode not in {"minimal", "full"}:
            trace_mode = cls.llm_trace
        transport_mode = (
            os.getenv("TOAS_LLM_TRANSPORT_MODE", cls.llm_transport_mode).strip().lower()
        )
        if transport_mode not in {"chat_messages", "single_user_blob"}:
            transport_mode = cls.llm_transport_mode
        stream_mode = os.getenv("TOAS_LLM_STREAM_MODE", cls.llm_stream_mode).strip().lower()
        if stream_mode not in {"enabled", "disabled"}:
            stream_mode = cls.llm_stream_mode
        provider = os.getenv("TOAS_LLM_PROVIDER", cls.llm_provider).strip().lower()
        return cls(
            llm_base_url=os.getenv("TOAS_LLM_BASE_URL", cls.llm_base_url),
            llm_api_key=os.getenv("TOAS_LLM_API_KEY", cls.llm_api_key),
            llm_model=os.getenv("TOAS_LLM_MODEL", cls.llm_model),
            llm_trace=trace_mode,
            llm_transport_mode=transport_mode,
            llm_stream_mode=stream_mode,
            llm_provider=provider,
            llm_ca_file=os.getenv("TOAS_LLM_CA_FILE", "").strip(),
            llm_user_agent=os.getenv("TOAS_LLM_USER_AGENT", "").strip(),
        )


class CallKeywords(TypedDict, total=False):
    """Flat public keywords. CallOptions supplies their defaults at dispatch."""

    extra_body: dict | None
    max_tokens: int | None
    client: OpenAI | None
    on_delta: Callable[[str], None] | None
    on_reasoning_delta: Callable[[str], None] | None
    on_prompt_progress: Callable[[PromptProgress], None] | None
    on_stream_open: Callable[[Callable[[], None]], None] | None


@dataclass(frozen=True, kw_only=True)
class CallOptions:
    settings: Settings
    extra_body: dict | None = None
    max_tokens: int | None = None
    client: OpenAI | None = None
    on_delta: Callable[[str], None] | None = None
    on_reasoning_delta: Callable[[str], None] | None = None
    on_prompt_progress: Callable[[PromptProgress], None] | None = None
    on_stream_open: Callable[[Callable[[], None]], None] | None = None

    @property
    def stream(self) -> bool:
        return self.settings.llm_stream_mode == "enabled"


def _format_exception_detail(exc: Exception) -> str:
    parts = [str(exc) or exc.__class__.__name__]
    cause = exc.__cause__
    if cause is not None:
        parts.append(f"cause={cause.__class__.__name__}: {cause}")
    context = exc.__context__
    if context is not None and context is not cause:
        parts.append(f"context={context.__class__.__name__}: {context}")
    return " | ".join(parts)


def classify_generation_error(exc: Exception) -> GenerationError:
    if isinstance(exc, GenerationError):
        return exc
    name = exc.__class__.__name__
    detail = _format_exception_detail(exc)
    transient_names = {
        "APIConnectionError",
        "RateLimitError",
        "InternalServerError",
    }
    permanent_names = {
        "APITimeoutError",
        "AuthenticationError",
        "PermissionDeniedError",
        "NotFoundError",
        "BadRequestError",
        "UnprocessableEntityError",
    }
    if name in transient_names:
        return TransientGenerationError(detail)
    if name in permanent_names:
        return PermanentGenerationError(detail)
    return TransientGenerationError(detail)
