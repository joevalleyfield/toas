"""Single-pass frontier intent collection, classification, and near-miss diagnostics."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .environment_policy import EnvironmentPolicy
from .frontier_resolution import extract_staged_plan
from .intent_arbitration_edges import select_user_intent_candidates
from .session_environment import resolve_effective_environment_policy
from .xml_tool_call_lanes import diagnose_xml_fence_near_miss


@dataclass(frozen=True)
class FrontierIntents:
    """Extracted frontier directives and runtime execution flags."""

    turn_inert: bool = False
    plan: Any = None
    staged_plan: list[dict] = field(default_factory=list)
    operator_commands: list[tuple[str, list[str]]] = field(default_factory=list)
    shell_command: str | None = None
    shell_argv: list[str] | None = None
    loose_command: str | None = None
    loose_command_recovered: bool = False
    env_modifiers: dict[str, Any] = field(default_factory=dict)
    stream_stdout_enabled: bool = True


@dataclass(frozen=True)
class FrontierAnalysis:
    """Single-pass frontier intent extraction and callable classification."""

    intents: FrontierIntents
    has_callable_intent: bool
    assistant_candidates: list[dict] = field(default_factory=list)


def select_assistant_plan_candidates(*, content: str, plan, yaml_position: str) -> list[dict]:
    """Select executable candidates from an assistant frontier turn."""
    return select_user_intent_candidates(
        content=content,
        plan=plan,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position=yaml_position,
        include_plan_candidates=True,
        include_shell_candidates=False,
    )


def _extract_frontier_operator_commands(
    step_mod, content: str, config
) -> tuple[list[tuple[str, list[str]]], bool]:
    if not config.extraction.operator_command:
        return [], False
    operator_command = step_mod._extract_operator_command(content)
    extract_many = getattr(step_mod, "extract_operator_commands", None)
    commands = (
        extract_many(content)
        if callable(extract_many)
        else ([operator_command] if operator_command is not None else [])
    )
    return commands, operator_command is not None


def _extract_frontier_shell(
    step_mod, content: str, config, *, turn_inert: bool
) -> tuple[str | None, list[str] | None]:
    if turn_inert or not config.extraction.user_shell:
        return None, None
    extract_with_status = getattr(step_mod, "extract_user_tail_shell_command_with_status", None)
    if callable(extract_with_status):
        shell_command, shell_complete = extract_with_status(content)
    else:
        shell_command = step_mod._extract_user_shell_command(content)
        shell_complete = shell_command is not None
    shell_argv = (
        step_mod._extract_user_shell_argv(shell_command)
        if shell_command is not None and shell_complete
        else None
    )
    return shell_command, shell_argv


def _resolve_stream_stdout(
    step_mod, config, env_modifiers: dict[str, Any], stream_stdout_enabled: bool | None
) -> bool:
    if stream_stdout_enabled is not None:
        return stream_stdout_enabled
    resolve_stream = getattr(step_mod, "resolve_effective_shell_stream_stdout", None)
    if callable(resolve_stream):
        return resolve_stream(config, env_modifiers)
    return config.runtime.streaming_mode == "enabled"


def _validate_frontier_env_policy(working: list[dict], config: Any) -> None:
    raw_env_policy = getattr(getattr(config, "shell", None), "environment", None)
    if isinstance(raw_env_policy, EnvironmentPolicy):
        resolve_effective_environment_policy(working, raw_env_policy)


def _collect_intents_with_tail_operator(
    *,
    step_mod,
    frontier,
    working,
    config,
    stream_stdout_enabled: bool | None = None,
) -> tuple[FrontierIntents, bool]:
    content = frontier["content"]
    turn_inert = frontier.get("role") == "user" and step_mod._has_turn_header_inert_directive(
        content
    )
    plan = (
        None
        if turn_inert
        else step_mod.extract_plan_with_status(
            content, yaml_position=config.extraction.yaml_position
        )[0]
    )
    operator_commands, has_tail_operator = _extract_frontier_operator_commands(
        step_mod, content, config
    )
    shell_command, shell_argv = _extract_frontier_shell(
        step_mod, content, config, turn_inert=turn_inert
    )
    loose_command, loose_recovered = (
        step_mod._extract_loose_command(content)
        if not turn_inert and config.extraction.loose_command_fallback
        else (None, False)
    )
    env_modifiers = step_mod.resolve_effective_env_modifiers(working)
    _validate_frontier_env_policy(working, config)
    return (
        FrontierIntents(
            turn_inert=turn_inert,
            plan=plan,
            staged_plan=(
                extract_staged_plan(content)
                if frontier.get("role") == "user" and not turn_inert
                else []
            ),
            operator_commands=operator_commands,
            shell_command=shell_command,
            shell_argv=shell_argv,
            loose_command=loose_command,
            loose_command_recovered=loose_recovered,
            env_modifiers=env_modifiers,
            stream_stdout_enabled=_resolve_stream_stdout(
                step_mod, config, env_modifiers, stream_stdout_enabled
            ),
        ),
        has_tail_operator,
    )


def collect_frontier_intents(
    *,
    step_mod,
    frontier,
    working,
    config,
    stream_stdout_enabled: bool | None = None,
) -> FrontierIntents:
    """Collect frontier execution directives and environment modifiers once."""
    return _collect_intents_with_tail_operator(
        step_mod=step_mod,
        frontier=frontier,
        working=working,
        config=config,
        stream_stdout_enabled=stream_stdout_enabled,
    )[0]


def analyze_frontier_intents(
    *,
    step_mod,
    frontier: dict | None,
    working: list[dict],
    config,
    stream_stdout_enabled: bool | None = None,
) -> FrontierAnalysis:
    """Collect frontier intents and classify assistant/callable frontier readiness in one pass."""
    if not isinstance(frontier, dict):
        return FrontierAnalysis(intents=FrontierIntents(), has_callable_intent=False)
    intents, has_tail_operator = _collect_intents_with_tail_operator(
        step_mod=step_mod,
        frontier=frontier,
        working=working,
        config=config,
        stream_stdout_enabled=stream_stdout_enabled,
    )
    assistant_candidates = (
        select_assistant_plan_candidates(
            content=frontier["content"],
            plan=intents.plan,
            yaml_position=config.extraction.yaml_position,
        )
        if frontier.get("role") == "assistant" and not intents.turn_inert
        else []
    )
    has_callable = any(
        (
            intents.plan is not None,
            intents.staged_plan,
            has_tail_operator,
            intents.shell_command is not None,
            intents.shell_argv is not None,
            intents.loose_command is not None,
            bool(assistant_candidates),
        )
    )
    return FrontierAnalysis(
        intents=intents,
        has_callable_intent=has_callable,
        assistant_candidates=assistant_candidates,
    )


def frontier_has_callable_intent(
    *, step_mod, frontier: dict | None, working: list[dict], config
) -> bool:
    """Return True when the frontier turn carries any executable/callable intent."""
    return analyze_frontier_intents(
        step_mod=step_mod, frontier=frontier, working=working, config=config
    ).has_callable_intent


def has_channel_frontier_candidates(
    frontier: dict[str, Any], analysis: FrontierAnalysis, config
) -> bool:
    """Return True when a channel frontier carries staged/executable candidates."""
    intents = analysis.intents
    if frontier["role"] == "user":
        return bool(
            intents.staged_plan
            or select_user_intent_candidates(
                content=frontier["content"],
                plan=intents.plan,
                operator_command=None,
                shell_command=intents.shell_command,
                shell_argv=intents.shell_argv,
                yaml_position=config.extraction.yaml_position,
                include_plan_candidates=not intents.turn_inert,
                include_shell_candidates=(
                    intents.shell_command is not None and intents.shell_argv is not None
                ),
                operator_commands=intents.operator_commands,
            )
        )
    return bool(analysis.assistant_candidates)


def frontier_callable_near_miss_error(*, step_mod, frontier: dict | None, config) -> str | None:
    """Return a diagnostic message when an assistant turn has a near-miss callable fence."""
    if (
        not isinstance(frontier, dict)
        or frontier.get("role") != "assistant"
        or not (content := str(frontier.get("content", "")))
    ):
        return None
    if xml_error := diagnose_xml_fence_near_miss(content):
        return xml_error
    if not any(token in content for token in ("operation:", "tool_name:", "command:", "cmd:")):
        return None
    extractor = getattr(step_mod, "_extract_frontier_assistant_candidates", None)
    if not callable(extractor):
        return None
    candidates, skipped = extractor(
        content, projection_shape=getattr(config.extraction, "projection_shape", "auto")
    )
    if candidates or not skipped or "yaml parse error" not in skipped[0]:
        return None
    return (
        "[ERROR] callable-looking assistant block is not valid YAML for extraction\n" + skipped[0]
    )
