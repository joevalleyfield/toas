"""Typed option groups shared across step, state-step, and transport layers.

Parameters are grouped by concern and anticipated change frequency so call chains
pass cohesive, inspectable value objects rather than flat 20+ keyword bags.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .model_invocation_contracts import GenerationCompletion

_FEED_BACK_TOOL_ERRORS: ContextVar[bool] = ContextVar("toas_feed_back_tool_errors", default=False)


@contextmanager
def tool_error_feedback_scope(enabled: bool):
    """Enable model-recoverable tool error feedback and skip interactive retry staging."""
    token = _FEED_BACK_TOOL_ERRORS.set(enabled)
    try:
        yield
    finally:
        _FEED_BACK_TOOL_ERRORS.reset(token)


def feeds_back_tool_errors() -> bool:
    return _FEED_BACK_TOOL_ERRORS.get()


def bounded_turn_feedback(*, offline: bool, turns_executed: int, effective_limit: int) -> str | None:
    """Return command_error_feedback mode token for one bounded step turn."""
    mode = "offline" if offline else "plain"
    if turns_executed + 1 < effective_limit:
        return mode
    return f"{mode}:final" if (offline or effective_limit > 1) else None


def resolve_command_error_recovery_state(
    command_error_feedback: str | None,
    offline: bool,
    configured_mode: str,
) -> tuple[bool, bool]:
    """Return (recovery_policy_active, can_continue_on_error) for one step."""
    feedback_mode, _, feedback_final = (command_error_feedback or "").partition(":")
    feedback_candidate = feedback_mode or ("offline" if offline else "")
    policy_active = bool(feedback_candidate and configured_mode in {"enabled", feedback_candidate})
    can_continue = bool(policy_active and command_error_feedback is not None and not feedback_final)
    return policy_active, can_continue


@dataclass(frozen=True)
class StreamCallbacks:
    """Transport and UI streaming callbacks for a single step execution."""

    on_projection_nodes: Callable[[list[dict]], None] | None = None
    on_projection_delta: Callable[[str], None] | None = None
    on_llm_answer_delta: Callable[[str], None] | None = None
    on_llm_reasoning_delta: Callable[[str], None] | None = None
    on_llm_prompt_progress: Callable[[object], None] | None = None
    on_llm_stream_open: Callable[[Callable[[], None]], None] | None = None
    on_llm_completion: Callable[[GenerationCompletion], None] | None = None

    def apply_to_runner(self, runner: Any) -> None:
        runner.on_llm_answer_delta = self.on_llm_answer_delta
        runner.on_llm_reasoning_delta = self.on_llm_reasoning_delta
        runner.on_llm_prompt_progress = self.on_llm_prompt_progress
        runner.on_llm_stream_open = self.on_llm_stream_open
        runner.on_llm_completion = self.on_llm_completion


@dataclass(frozen=True)
class StreamOptions:
    """Per-run streaming and prompt-progress toggles."""

    stream_stdout_enabled: bool | None = None
    stream_thinking_enabled: bool | None = None
    stream_prompt_progress_enabled: bool | None = None
    llm_stream_mode: str | None = None
    debug_prompt_progress_enabled: bool | None = None
    debug_prompt_progress_file: str | None = None

    def apply_to_runner(self, runner: Any) -> None:
        for attr in (
            "stream_stdout_enabled",
            "stream_thinking_enabled",
            "stream_prompt_progress_enabled",
            "llm_stream_mode",
            "debug_prompt_progress_enabled",
            "debug_prompt_progress_file",
        ):
            value = getattr(self, attr)
            if value is not None:
                setattr(runner, attr, value)


@dataclass(frozen=True)
class PreviewOptions:
    """Preview and dry-run display controls."""

    preview: bool = False
    preview_request_pretty: bool = False
    preview_response: bool = False

    @property
    def active(self) -> bool:
        return self.preview or self.preview_response


@dataclass(frozen=True)
class StateSessionFiles:
    """File paths and normalized text for the active state transcript."""

    events_path: Path
    session_path: Path
    normalized_transcript: str
    session_newline: str


@dataclass(frozen=True)
class StateTurnHints:
    """Optional pre-parsed turn partition supplied by the caller."""

    turns: list[dict] | None = None
    state_index: int | None = None
    parsed_turn: dict | None = None


@dataclass(frozen=True)
class StateStepRequest:
    """Grouped parameters for one CLI state-step invocation."""

    deps: Any
    files: StateSessionFiles
    events: list[dict]
    preview: PreviewOptions = PreviewOptions()
    callbacks: StreamCallbacks = StreamCallbacks()
    stream: StreamOptions = StreamOptions()
    generate_override: Callable[..., Any] | None = None
    infer_from: str | None = None
