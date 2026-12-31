"""Typed option groups shared across step, state-step, and transport layers.

Parameters are grouped by concern and anticipated change frequency so call chains
pass cohesive, inspectable value objects rather than flat 20+ keyword bags.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .model_invocation_contracts import GenerationCompletion
    from .session_file_edges import SavedTranscript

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


def bounded_turn_feedback(
    *, offline: bool, turns_executed: int, effective_limit: int
) -> str | None:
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
    on_marker_decorations: Callable[[list[dict]], None] | None = None
    on_llm_request_sending: Callable[[dict[str, Any]], None] | None = None
    on_submitted: Callable[[SavedTranscript], None] | None = None

    def apply_to_runner(self, runner: Any) -> None:
        runner.on_llm_answer_delta = self.on_llm_answer_delta
        runner.on_llm_reasoning_delta = self.on_llm_reasoning_delta
        runner.on_llm_prompt_progress = self.on_llm_prompt_progress
        runner.on_llm_stream_open = self.on_llm_stream_open
        runner.on_llm_completion = self.on_llm_completion
        runner.on_llm_request_sending = self.on_llm_request_sending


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
    allow_session_write: bool = True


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


@dataclass(frozen=True)
class StepTargetOptions:
    """Transcript target, input, and branch-inference controls."""

    stdin_mode: bool = False
    control: str | None = None
    session_path: str | None = None
    session_text: str | None = None
    infer_from: str | None = None
    persist_session_update: bool | None = None
    policy_gated: bool = False
    pinned_workdir: str | None = None


_STEP_OPTION_SPECS: tuple[tuple[str, str | None, str | None, str, Any], ...] = (
    ("stdin_mode", None, "target", "stdin_mode", False),
    ("control", None, "target", "control", None),
    ("session_path", None, "target", "session_path", None),
    ("session_text", None, "target", "session_text", None),
    ("infer_from", None, "target", "infer_from", None),
    ("persist_session_update", None, "target", "persist_session_update", None),
    ("policy_gated", None, "target", "policy_gated", False),
    ("pinned_workdir", None, "target", "pinned_workdir", None),
    ("preview", None, "preview", "preview", False),
    ("preview_request_pretty", None, "preview", "preview_request_pretty", False),
    ("preview_response", None, "preview", "preview_response", False),
    ("on_submitted", None, "callbacks", "on_submitted", None),
    ("on_projection_nodes", None, "callbacks", "on_projection_nodes", None),
    ("on_projection_delta", None, "callbacks", "on_projection_delta", None),
    ("on_llm_answer_delta", None, "callbacks", "on_llm_answer_delta", None),
    ("on_llm_reasoning_delta", None, "callbacks", "on_llm_reasoning_delta", None),
    ("on_llm_prompt_progress", None, "callbacks", "on_llm_prompt_progress", None),
    ("on_llm_stream_open", None, "callbacks", "on_llm_stream_open", None),
    ("on_llm_completion", None, "callbacks", "on_llm_completion", None),
    ("on_marker_decorations", None, "callbacks", "on_marker_decorations", None),
    ("on_llm_request_sending", None, "callbacks", "on_llm_request_sending", None),
    ("stream_stdout_enabled", None, "stream", "stream_stdout_enabled", None),
    ("stream_thinking_enabled", None, "stream", "stream_thinking_enabled", None),
    ("stream_prompt_progress_enabled", None, "stream", "stream_prompt_progress_enabled", None),
    ("llm_stream_mode", None, "stream", "llm_stream_mode", None),
    ("debug_prompt_progress_enabled", None, "stream", "debug_prompt_progress_enabled", None),
    ("debug_prompt_progress_file", None, "stream", "debug_prompt_progress_file", None),
    ("generate", "generate_override", None, "generate", None),
    ("offline", None, None, "offline", False),
    ("max_turns", None, None, "max_turns", None),
    ("pause_on_grant_denial", None, None, "pause_on_grant_denial", False),
    ("command_error_feedback", None, None, "command_error_feedback", None),
)

_API_OPTION_MAP: dict[str, tuple[str | None, str]] = {
    api_key: (group_attr, field_name)
    for api_key, _rs_key, group_attr, field_name, _default in _STEP_OPTION_SPECS
}
_RUN_STEP_OPTION_MAP: dict[str, tuple[str | None, str]] = {
    (rs_key or api_key): (group_attr, field_name)
    for api_key, rs_key, group_attr, field_name, _default in _STEP_OPTION_SPECS
}


def _apply_grouped_kwargs(
    base: Any,
    kwargs: dict[str, Any],
    allowed: dict[str, tuple[str | None, str]],
) -> Any:
    if not kwargs:
        return base
    grouped: dict[str | None, dict[str, Any]] = {}
    for key, value in kwargs.items():
        if key not in allowed:
            raise TypeError(f"got an unexpected keyword argument {key!r}")
        group_attr, field_name = allowed[key]
        grouped.setdefault(group_attr, {})[field_name] = value
    top_updates = dict(grouped.pop(None, {}))
    for group_attr, updates in grouped.items():
        assert group_attr is not None
        top_updates[group_attr] = replace(getattr(base, group_attr), **updates)
    return replace(base, **top_updates)


@dataclass(frozen=True)
class StepRunOptions:
    """Grouped invocation options shared across operator_api and CLI step entrypoints."""

    target: StepTargetOptions = StepTargetOptions()
    preview: PreviewOptions = PreviewOptions()
    callbacks: StreamCallbacks = StreamCallbacks()
    stream: StreamOptions = StreamOptions()
    generate: Callable[[list[dict]], dict] | None = None
    offline: bool = False
    max_turns: int | None = None
    pause_on_grant_denial: bool = False
    command_error_feedback: str | None = None

    @classmethod
    def from_kwargs(
        cls,
        kwargs: dict[str, Any],
        *,
        base: StepRunOptions | None = None,
        generate_key: str = "generate",
        allow_command_error_feedback: bool = True,
    ) -> StepRunOptions:
        opts = base or cls()
        allowed = _RUN_STEP_OPTION_MAP if generate_key == "generate_override" else _API_OPTION_MAP
        if not allow_command_error_feedback and "command_error_feedback" in kwargs:
            raise TypeError("got an unexpected keyword argument 'command_error_feedback'")
        return _apply_grouped_kwargs(opts, kwargs, allowed)

    def to_run_step_kwargs(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for api_key, rs_key, group_attr, field_name, default in _STEP_OPTION_SPECS:
            container = self if group_attr is None else getattr(self, group_attr)
            value = getattr(container, field_name)
            if value != default:
                out[rs_key or api_key] = value
        return out


@dataclass(frozen=True)
class StepWorkspaceOptions:
    """Workspace path and boundary controls for a single runtime step."""

    command_cwd: str = "."
    previous_command_cwd: str | None = None
    workspace_mode: str = "strict"
    workspace_roots: list[str] | None = None
    policy_gated: bool = False
    pinned_workdir: str | None = None


@dataclass(frozen=True)
class StepConfigOptions:
    """Configuration and source-attribution inputs for a single runtime step."""

    config: Any = None
    config_sources: dict[str, str] | None = None
    file_config: Any = None


@dataclass(frozen=True)
class StepSessionOptions:
    """Durable event/session bindings for a single runtime step."""

    events: list[dict] | None = None
    bind_index: int = 0
    session_path: Path | None = None
    events_path: Path | None = None


_STEP_RUNTIME_OPTION_MAP: dict[str, tuple[str | None, str]] = {
    "generate": (None, "generate"),
    "execute": (None, "execute"),
    "command_cwd": ("workspace", "command_cwd"),
    "previous_command_cwd": ("workspace", "previous_command_cwd"),
    "workspace_mode": ("workspace", "workspace_mode"),
    "workspace_roots": ("workspace", "workspace_roots"),
    "policy_gated": ("workspace", "policy_gated"),
    "pinned_workdir": ("workspace", "pinned_workdir"),
    "config": ("config_state", "config"),
    "config_sources": ("config_state", "config_sources"),
    "file_config": ("config_state", "file_config"),
    "events": ("session", "events"),
    "bind_index": ("session", "bind_index"),
    "session_path": ("session", "session_path"),
    "events_path": ("session", "events_path"),
    "stream_stdout_enabled": (None, "stream_stdout_enabled"),
    "preview": (None, "preview"),
    "on_marker_decorations": (None, "on_marker_decorations"),
}


@dataclass(frozen=True)
class StepRuntimeOptions:
    """Grouped runtime options for ``step_runtime.run_step`` and ``step.step``."""

    generate: Any = None
    execute: Any = None
    workspace: StepWorkspaceOptions = StepWorkspaceOptions()
    config_state: StepConfigOptions = StepConfigOptions()
    session: StepSessionOptions = StepSessionOptions()
    stream_stdout_enabled: bool | None = None
    preview: bool = False
    on_marker_decorations: Callable[[list[dict]], None] | None = None

    @classmethod
    def from_kwargs(
        cls,
        kwargs: dict[str, Any],
        *,
        base: StepRuntimeOptions | None = None,
    ) -> StepRuntimeOptions:
        return _apply_grouped_kwargs(base or cls(), kwargs, _STEP_RUNTIME_OPTION_MAP)

    @classmethod
    def from_runtime_context(
        cls,
        runtime_ctx: dict[str, Any],
        *,
        operator_config: Any,
        config_sources: Any,
        generation_fn: Any,
        options: StepRunOptions | None = None,
        events_path: Path | None = None,
    ) -> StepRuntimeOptions:
        """Assemble StepRuntimeOptions from runtime context and CLI StepRunOptions."""
        opts = options or StepRunOptions()
        return cls(
            generate=generation_fn,
            workspace=StepWorkspaceOptions(
                command_cwd=runtime_ctx.get("command_cwd") or ".",
                previous_command_cwd=runtime_ctx.get("previous_command_cwd"),
                workspace_mode=runtime_ctx.get("workspace_mode") or "strict",
                workspace_roots=runtime_ctx.get("workspace_roots"),
                policy_gated=opts.target.policy_gated,
                pinned_workdir=opts.target.pinned_workdir,
            ),
            config_state=StepConfigOptions(
                config=operator_config,
                config_sources=config_sources,
                file_config=runtime_ctx.get("file_config"),
            ),
            session=StepSessionOptions(
                events=runtime_ctx.get("events"),
                bind_index=runtime_ctx.get("bind_index") or 0,
                session_path=runtime_ctx.get("session_path"),
                events_path=events_path,
            ),
            stream_stdout_enabled=opts.stream.stream_stdout_enabled,
            preview=opts.preview.active,
            on_marker_decorations=opts.callbacks.on_marker_decorations,
        )


@dataclass(frozen=True)
class StepOutputs:
    """Consequence payloads and callbacks produced by a single step execution."""

    append_set: list[dict]
    stdout_set: list[dict]
    stream_state: dict[str, object]
    callbacks: StreamCallbacks = StreamCallbacks()


@dataclass(frozen=True)
class StepPersistRequest:
    """Grouped parameters for persisting and emitting step outputs."""

    deps: Any
    files: StateSessionFiles
    outputs: StepOutputs
    operator_config: Any
    materialized_head_id: Any = None
    materialized_lineage: list[dict] = field(default_factory=list)
    injected_control_command: str | None = None
    writeback_transcript: str | None = None
    bind_parent: str | None = None
