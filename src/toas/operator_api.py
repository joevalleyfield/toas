from __future__ import annotations

import functools
import json
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any

from .backend_policy import generation_policy_from_config
from .cli_usage import GRAPH_USAGE
from .config import apply_overrides, config_from_discovered_paths
from .decision_messages import DecisionMessage, DecisionTransport
from .graph import (
    active_config_overrides,
    active_surface_id,
    format_short_message_id,
    list_heads,
    message_lineage,
    project_llm_input,
    project_llm_input_from_messages,
    project_transcript,
    read_log,
    read_logical_history,
    rebuild_logical_index,
    resolve_message_id_matches,
    selected_history_sources,
    selected_scope_lcp_stitch,
    summarize_event,
    surface_bindings,
    write_surface_bind_record,
    write_surface_guardrail_record,
    write_surface_rebind_record,
    write_surface_select_record,
)
from .projection_selection import (
    ensure_graph_source_integrity as _ensure_graph_source_integrity,
)
from .projection_selection import (
    format_qualified_node_id as _format_qualified_node_id,
)
from .projection_selection import (
    projection_selection,
)
from .projection_selection import (
    qualified_message_events_for_selected_sources as _graph_message_events_for_selected_sources,
)
from .prompts import list_prompt_assets, load_prompt_ref
from .runtime.context_assembly import build_context_packet, shape_messages_for_packet
from .runtime.diff_ancestry_view_edges import build_ancestry_lines, build_diff_lines
from .runtime.executable_grants import ExecutableGrantDenial
from .runtime.history_view_edges import build_heads_row_input
from .runtime.model_invocation_contracts import GenerationCompletion, TerminalGenerationFailure
from .runtime.policy import PolicyResolver, transcript_shell_policy_events
from .runtime.presentation_edges import (
    format_heads_row,
    format_recent_event_row,
)
from .tools_cluster.event_graph import (
    ConsequenceProjection,
    Graph,
    Node,
    TemporalProjection,
    graph_from_message_events,
    render_event_graph,
)
from .transcript import TranscriptChannelError, parse_transcript_document, render_transcript

_GRAPH_FULL_RENDER_NODE_LIMIT = 5000

# kind -> (seed prompt ref, include main-thread subject)
_CHANNEL_PROFILES = {
    "help": ("channel/help-reference_v1", False),
    "meta": ("channel/meta-observer_v1", True),
}


@dataclass(frozen=True)
class StepOutcome:
    """Structured operator-API outcome for one step cycle."""
    completed: bool = True
    quiescent: bool = True
    has_executable_content: bool = False
    stop_reason: str | None = "quiescent"
    turns_executed: int = 1
    error: str | None = None
    rendered_text: str | None = None
    transcript: str | None = None
    grant_denial: ExecutableGrantDenial | None = None
    command_decision_id: str | None = None


def publish_command_decision(
    *, events_path: str | Path, decision_id: str, transport: DecisionTransport,
) -> DecisionMessage:
    """Publish or retry delivery of a recorded direct-shell block."""
    for record in read_logical_history(str(events_path)):
        if record.get("kind") != "tool_result":
            continue
        metadata = record.get("metadata", {})
        operation = metadata.get("command_decision")
        if metadata.get("execution_id") != decision_id or operation is None:
            continue
        cwd = record.get("payload", {}).get("grant_denial_cwd")
        context = f"\nWorking directory at denial: {json.dumps(cwd)}" if cwd is not None else ""
        message = DecisionMessage(
            id=decision_id,
            subject="Executable grant decision",
            what_happened=f"Assistant shell operation blocked by executable grant policy:\n{json.dumps(operation)}{context}",
            question="Should TOAS attempt this operation once?",
            choices=("allow", "deny"),
            source=f"{Path(events_path).resolve()}#{record['related_to']}/{decision_id}",
        )
        transport.publish(message)
        return message
    raise ValueError(f"no recorded command decision: {decision_id}")


def step_state_once(
    *,
    events_path: str | Path,
    state: dict,
    observation,
    generate: Callable[[dict], object],
    execute_call: Callable[[dict], object],
    instructions: str | None = None,
    protocol: dict[str, object] | str | None = None,
    session_text: str | None = None,
    on_delta: Callable[[str], None] | None = None,
    on_reasoning_delta: Callable[[str], None] | None = None,
    on_prompt_progress: Callable[[object], None] | None = None,
    continue_on_error: bool = False,
) -> dict:
    """Advance the independent, typed state-step runtime once."""
    from .runtime.state_step import step_state

    return step_state(
        events_path=events_path,
        state=state,
        observation=observation,
        instructions=instructions,
        protocol=protocol,
        session_text=session_text,
        generate=generate,
        execute_call=execute_call,
        on_delta=on_delta,
        on_reasoning_delta=on_reasoning_delta,
        on_prompt_progress=on_prompt_progress,
        continue_on_error=continue_on_error,
    )


@dataclass(frozen=True)
class QueryLines:
    lines: list[str]


@dataclass(frozen=True)
class TranscriptOutcome:
    text: str


@dataclass(frozen=True)
class LLMInputOutcome:
    messages: list[dict]


@dataclass(frozen=True)
class PromptOutcome:
    text: str


@dataclass(frozen=True)
class PromptListOutcome:
    lines: list[str]


@dataclass(frozen=True)
class GraphOutcome:
    text: str


@dataclass(frozen=True)
class SessionPathOutcome:
    path: str


@dataclass(frozen=True)
class DiffOutcome:
    lines: list[str]


@dataclass(frozen=True)
class AncestryOutcome:
    lines: list[str]


@dataclass(frozen=True)
class IndexRebuildOutcome:
    message: str


@dataclass(frozen=True)
class SurfaceLinesOutcome:
    lines: list[str]


@dataclass(frozen=True)
class SurfaceCommandOutcome:
    message: str


def step_once(
    *,
    offline: bool = False,
    generate: Callable[[list[dict]], dict] | None = None,
    preview: bool = False,
    preview_request_pretty: bool = False,
    preview_response: bool = False,
    stdin_mode: bool = False,
    control: str | None = None,
    session_path: str | None = None,
    session_text: str | None = None,
    max_turns: int | None = None,
    pause_on_grant_denial: bool = False,
    command_error_feedback: str | None = None,
    stream_stdout_enabled: bool | None = None,
    stream_thinking_enabled: bool | None = None,
    stream_prompt_progress_enabled: bool | None = None,
    llm_stream_mode: str | None = None,
    debug_prompt_progress_enabled: bool | None = None,
    debug_prompt_progress_file: str | None = None,
    on_llm_answer_delta: Callable[[str], None] | None = None,
    on_llm_reasoning_delta: Callable[[str], None] | None = None,
    on_llm_prompt_progress: Callable[[object], None] | None = None,
    on_llm_stream_open: Callable[[Callable[[], None]], None] | None = None,
    on_llm_completion: Callable[[GenerationCompletion], None] | None = None,
    on_projection_nodes: Callable[[list[dict]], None] | None = None,
    on_projection_delta: Callable[[str], None] | None = None,
    on_marker_decorations: Callable[[list[dict]], None] | None = None,
    infer_from: str | None = None,
    run_step_fn: Callable[..., Any] | None = None,
) -> StepOutcome:
    """Run one local operator step using CLI-equivalent semantics."""
    if run_step_fn is None:
        from .cli_session_commands import run_step as run_step_fn
    assert run_step_fn is not None

    kwargs: dict[str, Any] = {}
    if generate is not None:
        kwargs["generate_override"] = generate
    if preview:
        kwargs["preview"] = True
    if preview_request_pretty:
        kwargs["preview_request_pretty"] = True
    if preview_response:
        kwargs["preview_response"] = True
    if stdin_mode:
        kwargs["stdin_mode"] = True
    if control is not None:
        kwargs["control"] = control
    if session_path is not None:
        kwargs["session_path"] = session_path
    if session_text is not None:
        kwargs["session_text"] = session_text
    if max_turns is not None:
        kwargs["max_turns"] = max_turns
    if pause_on_grant_denial:
        kwargs["pause_on_grant_denial"] = True
    if offline:
        kwargs["offline"] = True
    if command_error_feedback is not None:
        kwargs["command_error_feedback"] = command_error_feedback
    if stream_stdout_enabled is not None:
        kwargs["stream_stdout_enabled"] = stream_stdout_enabled
    if stream_thinking_enabled is not None:
        kwargs["stream_thinking_enabled"] = stream_thinking_enabled
    if stream_prompt_progress_enabled is not None:
        kwargs["stream_prompt_progress_enabled"] = stream_prompt_progress_enabled
    if llm_stream_mode is not None:
        kwargs["llm_stream_mode"] = llm_stream_mode
    if debug_prompt_progress_enabled is not None:
        kwargs["debug_prompt_progress_enabled"] = debug_prompt_progress_enabled
    if debug_prompt_progress_file is not None:
        kwargs["debug_prompt_progress_file"] = debug_prompt_progress_file
    if on_llm_answer_delta is not None:
        kwargs["on_llm_answer_delta"] = on_llm_answer_delta
    if on_llm_reasoning_delta is not None:
        kwargs["on_llm_reasoning_delta"] = on_llm_reasoning_delta
    if on_llm_prompt_progress is not None:
        kwargs["on_llm_prompt_progress"] = on_llm_prompt_progress
    if on_llm_stream_open is not None:
        kwargs["on_llm_stream_open"] = on_llm_stream_open
    if on_llm_completion is not None:
        kwargs["on_llm_completion"] = on_llm_completion
    if on_projection_nodes is not None:
        kwargs["on_projection_nodes"] = on_projection_nodes
    if on_projection_delta is not None:
        kwargs["on_projection_delta"] = on_projection_delta
    if on_marker_decorations is not None:
        kwargs["on_marker_decorations"] = on_marker_decorations
    if infer_from is not None:
        kwargs["infer_from"] = infer_from

    try:
        result = run_step_fn(**kwargs)
    except TerminalGenerationFailure as exc:
        if not offline:
            raise
        return StepOutcome(completed=False, quiescent=False, stop_reason="generation_error", error=str(exc))
    if isinstance(result, StepOutcome):
        return result
    return StepOutcome(completed=True)


def step_bounded(
    *,
    offline: bool = False,
    max_turns: int | None = None,
    pause_on_grant_denial: bool = False,
    is_cancelled: Callable[[], bool] | None = None,
    generate: Callable[[list[dict]], dict] | None = None,
    preview: bool = False,
    preview_request_pretty: bool = False,
    preview_response: bool = False,
    stdin_mode: bool = False,
    control: str | None = None,
    session_path: str | None = None,
    session_text: str | None = None,
    stream_stdout_enabled: bool | None = None,
    stream_thinking_enabled: bool | None = None,
    stream_prompt_progress_enabled: bool | None = None,
    llm_stream_mode: str | None = None,
    debug_prompt_progress_enabled: bool | None = None,
    debug_prompt_progress_file: str | None = None,
    on_llm_answer_delta: Callable[[str], None] | None = None,
    on_llm_reasoning_delta: Callable[[str], None] | None = None,
    on_llm_prompt_progress: Callable[[object], None] | None = None,
    on_llm_stream_open: Callable[[Callable[[], None]], None] | None = None,
    on_llm_completion: Callable[[GenerationCompletion], None] | None = None,
    on_projection_nodes: Callable[[list[dict]], None] | None = None,
    on_projection_delta: Callable[[str], None] | None = None,
    on_marker_decorations: Callable[[list[dict]], None] | None = None,
    infer_from: str | None = None,
    run_step_fn: Callable[..., Any] | None = None,
) -> StepOutcome:
    """Advance up to max_turns steps, optionally pausing at an executable grant denial."""
    if max_turns is not None and max_turns <= 0:
        max_turns = 1

    turns_executed = 0
    last_outcome = StepOutcome(completed=True, quiescent=True, turns_executed=0)

    if (max_turns is None or max_turns == 1) and is_cancelled is None:
        return step_once(
            offline=offline,
            generate=generate,
            preview=preview,
            preview_request_pretty=preview_request_pretty,
            preview_response=preview_response,
            stdin_mode=stdin_mode,
            control=control,
            session_path=session_path,
            session_text=session_text,
            max_turns=max_turns,
            pause_on_grant_denial=pause_on_grant_denial,
            stream_stdout_enabled=stream_stdout_enabled,
            stream_thinking_enabled=stream_thinking_enabled,
            stream_prompt_progress_enabled=stream_prompt_progress_enabled,
            llm_stream_mode=llm_stream_mode,
            debug_prompt_progress_enabled=debug_prompt_progress_enabled,
            debug_prompt_progress_file=debug_prompt_progress_file,
            on_llm_answer_delta=on_llm_answer_delta,
            on_llm_reasoning_delta=on_llm_reasoning_delta,
            on_llm_prompt_progress=on_llm_prompt_progress,
            on_llm_stream_open=on_llm_stream_open,
            on_llm_completion=on_llm_completion,
            on_projection_nodes=on_projection_nodes,
            on_projection_delta=on_projection_delta,
            on_marker_decorations=on_marker_decorations,
            infer_from=infer_from,
            run_step_fn=run_step_fn,
        )

    current_session_text = session_text
    rendered_parts: list[str] = []

    effective_limit = max_turns if max_turns is not None else 1
    feedback_mode = "offline" if offline else "plain"
    while turns_executed < effective_limit:
        if is_cancelled is not None and is_cancelled():
            return StepOutcome(
                completed=False,
                quiescent=last_outcome.quiescent,
                has_executable_content=last_outcome.has_executable_content,
                stop_reason="interrupted",
                turns_executed=turns_executed,
                rendered_text="".join(rendered_parts),
                transcript=current_session_text,
            )

        current_control = control if turns_executed == 0 else None
        current_stdin = stdin_mode if turns_executed == 0 else False

        outcome = step_once(
            offline=offline,
            generate=generate,
            preview=preview,
            preview_request_pretty=preview_request_pretty,
            preview_response=preview_response,
            stdin_mode=current_stdin,
            control=current_control,
            session_path=session_path,
            session_text=current_session_text,
            max_turns=1,
            pause_on_grant_denial=pause_on_grant_denial,
            command_error_feedback=feedback_mode if turns_executed + 1 < effective_limit else None,
            stream_stdout_enabled=stream_stdout_enabled,
            stream_thinking_enabled=stream_thinking_enabled,
            stream_prompt_progress_enabled=stream_prompt_progress_enabled,
            llm_stream_mode=llm_stream_mode,
            debug_prompt_progress_enabled=debug_prompt_progress_enabled,
            debug_prompt_progress_file=debug_prompt_progress_file,
            on_llm_answer_delta=on_llm_answer_delta,
            on_llm_reasoning_delta=on_llm_reasoning_delta,
            on_llm_prompt_progress=on_llm_prompt_progress,
            on_llm_stream_open=on_llm_stream_open,
            on_llm_completion=on_llm_completion,
            on_projection_nodes=on_projection_nodes,
            on_projection_delta=on_projection_delta,
            on_marker_decorations=on_marker_decorations,
            infer_from=infer_from,
            run_step_fn=run_step_fn,
        )
        turns_executed += 1
        last_outcome = outcome
        if outcome.rendered_text:
            rendered_parts.append(outcome.rendered_text)
        if outcome.transcript:
            current_session_text = outcome.transcript

        if not outcome.completed or outcome.error is not None:
            return StepOutcome(
                completed=False,
                quiescent=outcome.quiescent,
                has_executable_content=outcome.has_executable_content,
                stop_reason=(
                    "blocked" if outcome.grant_denial is not None
                    else outcome.stop_reason if outcome.stop_reason == "generation_error"
                    else "error"
                ),
                turns_executed=turns_executed,
                error=outcome.error,
                rendered_text="".join(rendered_parts),
                transcript=current_session_text,
                grant_denial=outcome.grant_denial,
                command_decision_id=outcome.command_decision_id,
            )

        if outcome.quiescent:
            return StepOutcome(
                completed=True,
                quiescent=True,
                has_executable_content=False,
                stop_reason="quiescent",
                turns_executed=turns_executed,
                rendered_text="".join(rendered_parts),
                transcript=current_session_text,
            )

    return StepOutcome(
        completed=True,
        quiescent=last_outcome.quiescent,
        has_executable_content=last_outcome.has_executable_content,
        stop_reason="turn_limit",
        turns_executed=turns_executed,
        rendered_text="".join(rendered_parts),
        transcript=current_session_text,
    )


def heads_lines(*, events_path: Path, source_tokens: list[str] | None = None) -> QueryLines:
    if source_tokens is None:
        _ensure_graph_source_integrity(events_path, source_tokens)
        events = read_log(str(events_path))
    else:
        _ensure_graph_source_integrity(events_path, source_tokens)
        selected_sources = selected_history_sources(str(events_path), source_tokens)
        events = _graph_message_events_for_selected_sources(selected_sources)
    selected = None
    head_stats = _head_lineage_stats(events)
    heads = list_heads(events)
    lines: list[str] = [
        f"heads: selected history graph leaf set ({len(heads)} head(s))",
        _heads_scope_line(source_tokens),
    ]
    for head in heads:
        stats = head_stats.get(head["id"], _empty_lineage_stats())
        row = build_heads_row_input(
            head=head,
            selected_head_id=selected,
            depth=stats["depth"],
            turns=stats["turns"],
            provenance_summary=_prov_summary(stats["provenance"]),
        )
        lines.append(
            format_heads_row(
                marker=row["marker"],
                head_id=row["head_id"],
                role=row["role"],
                first_line=row["first_line"],
                depth=row["depth"],
                turns=row["turns"],
                provenance_summary=row["provenance_summary"],
            )
        )
    return QueryLines(lines=lines)


def _heads_scope_line(source_tokens: list[str] | None) -> str:
    if source_tokens is None:
        return "scope: compact branch-tip view across hot history; use `--sources` to select broader history"
    return f"scope: compact branch-tip view across selected sources: {' '.join(source_tokens)}"


def history_lines(
    *,
    events_path: Path,
    limit: int = 10,
    source_tokens: list[str] | None = None,
    head_id: str | None = None,
) -> QueryLines:
    events, selected_head_id = _projection_events_and_head(
        events_path,
        source_tokens=source_tokens,
        head_id=head_id,
    )
    lineage = message_lineage(events, head_id=selected_head_id)
    total = len(lineage)
    shown = lineage[-max(limit, 0) :] if limit > 0 else []
    omitted = total - len(shown)
    head_id = lineage[-1]["id"] if lineage else "-"
    lines = [f"history: root-to-head lineage ({head_id})"]
    if omitted > 0:
        lines.append(f"... {omitted} earlier lineage event(s) omitted")
    lines.extend(format_recent_event_row(summarize_event(event)) for event in shown)
    return QueryLines(lines=lines)


def _projection_events_and_head(
    events_path: Path,
    *,
    source_tokens: list[str] | None,
    head_id: str | None,
) -> tuple[list[dict], str | None]:
    selected = projection_selection(events_path, source_tokens=source_tokens, anchor_id=head_id)
    return selected.events, selected.head_id


def transcript_text(
    *,
    events_path: Path,
    head_id: str | None = None,
    source_tokens: list[str] | None = None,
    snapshots: str | None = None,
    diffs: str | None = None,
    projection: str | None = None,
    record: bool = False,
    attempt: str | None = None,
) -> TranscriptOutcome:
    if attempt is not None:
        from .runtime.state_batch_recovery import recover_state_batch_attempt

        if head_id is None:
            raise SystemExit("transcript --attempt requires an explicit state anchor")
        if record or any(value is not None for value in (snapshots, diffs, projection)):
            raise SystemExit("transcript --attempt cannot be combined with projection options or --record")
        return TranscriptOutcome(text=recover_state_batch_attempt(events_path, source_tokens, head_id, attempt))
    events, selected = _projection_events_and_head(
        events_path,
        source_tokens=source_tokens,
        head_id=head_id,
    )
    raw_text = project_transcript(events, head_id=selected)
    from .runtime.state_step import (
        is_state_turn_marker,
        project_state_transcript,
        write_state_projection_selection,
    )

    if any(is_state_turn_marker(line) for line in raw_text.splitlines()):
        if record:
            write_state_projection_selection(
                events_path,
                snapshots=snapshots,
                diffs=diffs,
                alias=projection,
            )
        projected_text = project_state_transcript(
            raw_text,
            snapshots=snapshots,
            diffs=diffs,
            alias=projection,
            events_path=events_path,
        )
        return TranscriptOutcome(text=projected_text)
    return TranscriptOutcome(text=raw_text)


def _active_channel_input_turns(events: list[dict]) -> list[dict] | None:
    try:
        text = _resolve_session_path(events).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None

    try:
        document = parse_transcript_document(text)
    except TranscriptChannelError:
        raise
    except ValueError:
        # Keep the historical view available while editing malformed main turns.
        return None
    channel = document.active_channel
    if channel is None:
        return None
    if "continue" in channel.attributes:
        raise TranscriptChannelError("working input inspection for continued channels is pending")
    working: list[dict] = []
    profile = _CHANNEL_PROFILES.get(channel.kind)
    if profile is not None:
        prompt_ref, include_main_subject = profile
        seed = load_prompt_ref(prompt_ref)
        if include_main_subject:
            # An open channel owns the frontier. Its parsed main turns end at
            # the opening and omit every closed channel.
            main_input = project_llm_input_from_messages(document.main_turns)
            subject = escape(render_transcript(main_input, spaced=True), quote=False)
            seed = f"{seed}\n\n<transcript>\n{subject}</transcript>"
        working.append({"role": "system", "content": seed})
    if channel.preamble:
        working.append({"role": "user", "content": channel.preamble})
    return [*working, *channel.turns]


def llm_input_messages(
    *,
    events_path: Path,
    head_id: str | None = None,
    source_tokens: list[str] | None = None,
    envelope: bool = False,
    inspect_active_channel: bool = False,
) -> LLMInputOutcome:
    events, selected = _projection_events_and_head(
        events_path,
        source_tokens=source_tokens,
        head_id=head_id,
    )
    if inspect_active_channel and head_id is None and source_tokens is None:
        channel_turns = _active_channel_input_turns(events)
        if channel_turns is not None:
            if not envelope:
                return LLMInputOutcome(messages=project_llm_input_from_messages(channel_turns))
            packet = build_context_packet(
                working=channel_turns, project_messages_fn=project_llm_input_from_messages,
            )
            return LLMInputOutcome(messages=shape_messages_for_packet(packet))
    if not envelope:
        return LLMInputOutcome(messages=project_llm_input(events, head_id=selected))
    # Envelope view mirrors live generation: the shared core projection plus the
    # one message-content layer above it (`shape_messages_for_packet`). Transport
    # re-rendering (e.g. single_user_blob) is not a message-content change and is
    # intentionally not reflected here.
    working = message_lineage(events, head_id=selected)
    file_config = config_from_discovered_paths(workdir=Path.cwd())
    config = apply_overrides(file_config, active_config_overrides(events, head_id=selected))
    project_fn = (
        functools.partial(project_llm_input_from_messages, model_turn_ids=config.session.model_turn_ids)
        if config.session.model_turn_ids != "off"
        else project_llm_input_from_messages
    )
    packet = build_context_packet(
        working=working,
        project_messages_fn=project_fn,
        events=events,
        config=config,
    )
    return LLMInputOutcome(messages=shape_messages_for_packet(packet))


def prompt_text(*, events_path: Path, ref: str, mode: str = "direct", constraints: list[str] | None = None) -> PromptOutcome:
    events = read_log(str(events_path))
    file_config = config_from_discovered_paths(workdir=Path.cwd())
    session_overrides = active_config_overrides(events)
    operator_config = apply_overrides(file_config, session_overrides)
    policy = generation_policy_from_config(operator_config)
    prompt_mode = mode or operator_config.prompt.mode
    prompt_constraints = constraints if constraints is not None else list(operator_config.prompt.constraints)
    working = message_lineage(events)
    head_id = working[-1]["id"] if working else None
    policy_events = transcript_shell_policy_events(working, events)
    shell_allowed_commands = PolicyResolver().resolve_shell_grants(
        operator_config, policy_events, head_id=head_id,
    ).effective
    return PromptOutcome(
        text=load_prompt_ref(
            ref,
            mode=prompt_mode,
            constraints=prompt_constraints,
            policy=policy,
            capability_profile=operator_config.capability_advertisement.profile,
            capability_hidden_tools=operator_config.capability_advertisement.hidden_tools,
            skill_advertisement=operator_config.capability_advertisement,
            prompt_ingress=operator_config.prompt.ingress,
            prompt_output_profile=operator_config.prompt.output_profile,
            shell_allowed_commands=shell_allowed_commands,
        )
    )


def prompt_list_lines(*, prefix: str | None = None) -> PromptListOutcome:
    lines: list[str] = []
    for asset in list_prompt_assets(prefix):
        name = asset.metadata.get("name", asset.ref.rsplit("/", 1)[-1])
        description = asset.metadata.get("description", "")
        category = asset.metadata.get("category")
        if category:
            lines.append(f"{asset.ref}\t[{category}] {name}\t{description}")
        else:
            lines.append(f"{asset.ref}\t{name}\t{description}")
    return PromptListOutcome(lines=lines)


@dataclass(frozen=True)
class SkillOutcome:
    name: str
    description: str
    scope: str
    path: str
    aliases: tuple[str, ...]
    scripts: tuple[str, ...]
    content: str
    text: str


@dataclass(frozen=True)
class SkillsListOutcome:
    skills: tuple[dict[str, Any], ...]
    lines: tuple[str, ...]


@dataclass(frozen=True)
class SkillSpecializeOutcome:
    skill_name: str
    target_dir: str
    script_path: str
    skill_md_path: str
    verified: bool
    text: str


def skill_specialize(*, name: str, workspace_root: Path | None = None) -> SkillSpecializeOutcome:
    from .skills import specialize_skill

    ws = workspace_root or Path.cwd().resolve()
    res = specialize_skill(name, workspace_root=ws)
    text = (
        f"Specialized skill: {res.skill_name}\n"
        f"Target directory: {res.target_dir}\n"
        f"SKILL.md: {res.skill_md_path}\n"
        f"Companion script: {res.script_path}\n"
        f"Verification status: {'PASSED' if res.verified else 'FAILED'}"
    )
    return SkillSpecializeOutcome(
        skill_name=res.skill_name,
        target_dir=str(res.target_dir),
        script_path=str(res.script_path),
        skill_md_path=str(res.skill_md_path),
        verified=res.verified,
        text=text,
    )


def skill_text(*, name: str, workspace_root: Path | None = None) -> SkillOutcome:
    from .skills import discover_skills

    ws = workspace_root or Path.cwd().resolve()
    catalog = discover_skills(workspace_root=ws)
    skill = catalog.get(name)
    if skill is None:
        raise RuntimeError(f"skill not found: {name}")

    header = f"Skill: {skill.name}"
    desc = f"Description: {skill.description}" if skill.description else "Description: (none)"
    scope = f"Scope: {skill.scope}"
    source = f"Source: {skill.path}"
    aliases = f"Aliases: {', '.join('/' + a for a in skill.aliases)}" if skill.aliases else "Aliases: (none)"
    scripts_lines = ["Scripts:"] + [f"- {p}" for p in skill.scripts] if skill.scripts else ["Scripts: (none)"]
    full_text = "\n".join([
        header,
        desc,
        scope,
        source,
        aliases,
        *scripts_lines,
        "",
        "--- Instructions ---",
        skill.content,
    ])
    return SkillOutcome(
        name=skill.name,
        description=skill.description,
        scope=skill.scope,
        path=str(skill.path),
        aliases=skill.aliases,
        scripts=tuple(str(p) for p in skill.scripts),
        content=skill.content,
        text=full_text,
    )


def skills_list_lines(
    *,
    filter_text: str | None = None,
    workspace_root: Path | None = None,
    catalog: Any | None = None,
) -> SkillsListOutcome:
    from .runtime.request_ops import resolve_events_path
    from .skills import discover_skills
    from .skills.runtime import SKILL_ADVERTISEMENT_LEGEND, advertised_skill_names

    ws = workspace_root or Path.cwd().resolve()
    if catalog is None:
        catalog = discover_skills(workspace_root=ws)
    records = catalog.records

    if filter_text and filter_text.strip():
        q = filter_text.strip().lower()
        records = [
            r
            for r in records
            if q in r.skill.name.lower()
            or q in r.skill.description.lower()
            or any(q in a.lower() for a in r.skill.aliases)
        ]

    lines: list[str] = []
    items: list[dict[str, Any]] = []

    if not records:
        msg = f"No skills matched filter: '{filter_text}'" if filter_text else "No skills discovered."
        return SkillsListOutcome(skills=(), lines=(msg,))

    file_config = config_from_discovered_paths(workdir=ws)
    overrides = active_config_overrides(read_log(str(resolve_events_path(ws))))
    policy = apply_overrides(file_config, overrides).capability_advertisement
    advertised = advertised_skill_names(catalog, policy)

    lines.append("Discovered Skills:")
    for rec in records:
        status_parts = []
        if rec.is_active:
            status_parts.append("active")
            if rec.shadows:
                status_parts.append(f"shadows: {len(rec.shadows)} lower-priority")
        else:
            status_parts.append(f"shadowed by {rec.shadowed_by}")
        if rec.alias_collisions:
            status_parts.append(f"alias collisions: {', '.join(rec.alias_collisions)}")
        status_str = "; ".join(status_parts)

        alias_str = ", ".join(f"/{a}" for a in rec.skill.aliases)
        is_advertised = rec.is_active and rec.skill.name in advertised
        marker = " *" if is_advertised else ""
        line1 = f"- {rec.skill.name}{marker} [{rec.skill.scope}] (aliases: {alias_str})"
        line2 = f"  source: {rec.skill.path}"
        line3 = f"  description: {rec.skill.description or '(none)'}"
        line4 = f"  status: {status_str}"
        lines.extend([line1, line2, line3, line4])

        items.append({
            "name": rec.skill.name,
            "scope": rec.skill.scope,
            "aliases": rec.skill.aliases,
            "source": str(rec.skill.path),
            "description": rec.skill.description,
            "status": status_str,
            "is_active": rec.is_active,
            "is_advertised": is_advertised,
        })

    lines.append(SKILL_ADVERTISEMENT_LEGEND)
    return SkillsListOutcome(skills=tuple(items), lines=tuple(lines))


def graph_text(
    *,
    events_path: Path,
    projection: str = "temporal",
    source_tokens: list[str] | None = None,
    stitch_diagnostics: bool = False,
    anchor_id: str | None = None,
    before: int | None = None,
    after: int | None = None,
) -> GraphOutcome:
    _ensure_graph_source_integrity(events_path, source_tokens)
    selected_sources = selected_history_sources(str(events_path), source_tokens)
    graph = graph_from_message_events(
        _graph_message_events_for_selected_sources(selected_sources)
    )
    neighborhood_lines: list[str] = []
    if anchor_id is not None:
        resolved_before = 1 if before is None else before
        resolved_after = 1 if after is None else after
        resolved_anchors = _graph_neighborhood_anchor_ids(
            selected_sources,
            anchor_id=anchor_id,
        )
        graph = _graph_neighborhood(
            graph,
            anchor_ids=resolved_anchors,
            before=resolved_before,
            after=resolved_after,
        )
        neighborhood_lines = [
            f"neighborhood: anchor {anchor_id} (-{resolved_before} +{resolved_after})"
        ]
        if len(resolved_anchors) > 1:
            neighborhood_lines.append(f"aliases: {' == '.join(resolved_anchors)}")
    if len(graph.ordered_nodes) > _GRAPH_FULL_RENDER_NODE_LIMIT:
        return GraphOutcome(
            text=(
                "graph render refused: "
                f"{len(graph.ordered_nodes)} message node(s) exceed full-render limit "
                f"of {_GRAPH_FULL_RENDER_NODE_LIMIT}. Use `toas heads` for branch tips or "
                "`toas history` for one bounded lineage through this graph."
            )
        )
    scope_line = _graph_scope_line(source_tokens)
    if projection == "temporal":
        rendered = render_event_graph(TemporalProjection(graph))
        return GraphOutcome(
            text=_render_graph_surface_text(
                "temporal",
                scope_line,
                [
                    *neighborhood_lines,
                    *_graph_stitch_diagnostic_lines(selected_sources, enabled=stitch_diagnostics),
                ],
                rendered,
            )
        )
    if projection == "consequence":
        rendered = render_event_graph(ConsequenceProjection(graph))
        return GraphOutcome(
            text=_render_graph_surface_text(
                "consequence",
                scope_line,
                [
                    *neighborhood_lines,
                    *_graph_stitch_diagnostic_lines(selected_sources, enabled=stitch_diagnostics),
                ],
                rendered,
            )
        )
    raise SystemExit(GRAPH_USAGE)


def _render_graph_surface_text(
    projection: str,
    scope_line: str,
    diagnostic_lines: list[str],
    rendered: str,
) -> str:
    lines = [
        f"graph: selected history graph ({projection} projection)",
        scope_line,
    ]
    lines.extend(diagnostic_lines)
    if rendered:
        lines.extend(["", rendered])
    else:
        lines.extend(["", "(empty)"])
    return "\n".join(lines)


def _graph_scope_line(source_tokens: list[str] | None) -> str:
    if source_tokens is None:
        return "scope: topology view across hot history; use `--sources` to select broader history"
    return f"scope: topology view across selected sources: {' '.join(source_tokens)}"


def _graph_neighborhood_anchor_ids(
    selected_sources: list[tuple[str, list[dict]]],
    *,
    anchor_id: str,
) -> list[str]:
    if len(selected_sources) < 2:
        return [anchor_id]
    stitch = selected_scope_lcp_stitch(selected_sources)
    if stitch.reason is not None:
        return [anchor_id]

    matches = []
    for node in stitch.nodes:
        formatted = [_format_qualified_node_id(pseudonym) for pseudonym in node.pseudonyms]
        local_ids = [local_id for _, local_id in node.pseudonyms]
        if anchor_id in formatted or anchor_id in local_ids:
            matches.append(formatted)

    if not matches:
        return [anchor_id]
    if len(matches) > 1:
        raise SystemExit(f"graph neighborhood anchor is ambiguous across stitched aliases: {anchor_id}")
    return matches[0]


def _graph_neighborhood(graph: Graph, *, anchor_ids: list[str], before: int, after: int) -> Graph:
    nodes_by_id = {node.id: node for node in graph.ordered_nodes}
    anchors = [nodes_by_id.get(anchor_id) for anchor_id in anchor_ids]
    missing = [anchor_id for anchor_id, anchor in zip(anchor_ids, anchors, strict=True) if anchor is None]
    if missing:
        raise SystemExit(f"graph neighborhood anchor not found: {', '.join(missing)}")
    resolved_anchors = [anchor for anchor in anchors if anchor is not None]

    selected: set[Node] = set()
    for anchor in resolved_anchors:
        selected.add(anchor)
        current = anchor
        for _ in range(before):
            parent = graph.parent(current)
            if parent is None:
                break
            selected.add(parent)
            current = parent

    frontier = [(anchor, 0) for anchor in resolved_anchors]
    while frontier:
        node, depth = frontier.pop(0)
        if depth >= after:
            continue
        for child in graph.children(node):
            selected.add(child)
            frontier.append((child, depth + 1))

    return _subgraph_from_nodes(graph, selected)


def _subgraph_from_nodes(graph: Graph, selected: set[Node]) -> Graph:
    subgraph = Graph()
    subgraph.ordered_nodes = [node for node in graph.ordered_nodes if node in selected]
    for node in subgraph.ordered_nodes:
        parent = graph.parent(node)
        if parent is None or parent not in selected:
            subgraph.roots.append(node)
            continue
        subgraph.edges[parent].append(node)
        subgraph.parent_of[node] = parent
    return subgraph


def _graph_stitch_diagnostic_lines(
    selected_sources: list[tuple[str, list[dict]]],
    *,
    enabled: bool,
) -> list[str]:
    if not enabled:
        return []
    stitch = selected_scope_lcp_stitch(selected_sources)
    if not stitch.required:
        return [f"stitch-diagnostics: not required ({stitch.reason})"]
    if stitch.reason is not None:
        return [f"stitch-diagnostics: unavailable ({stitch.reason})"]
    if not stitch.nodes:
        return ["stitch-diagnostics: no common prefix across selected sources"]
    lines = [f"stitch-diagnostics: common prefix {len(stitch.nodes)} node(s)"]
    lines.extend(
        "stitch-diagnostics: "
        + " == ".join(_format_qualified_node_id(item) for item in node.pseudonyms)
        for node in stitch.nodes
    )
    return lines


@dataclass(frozen=True)
class ReasoningOutcome:
    message_id: str
    short_id: str
    text: str
    reasoning_content: str | None
    has_reasoning: bool
    content_origin: str | None
    model: str | None


def reasoning_text(*, events_path: Path, message_ref: str | None = None) -> ReasoningOutcome:
    events = read_logical_history(str(events_path))
    calls_by_id: dict[str, dict] = {}
    for event in events:
        if event.get("kind") == "llm_call" and isinstance(payload := event.get("payload"), dict):
            mid = payload.get("message_id")
            if isinstance(mid, str) and mid:
                calls_by_id[mid] = payload
    if message_ref is not None:
        matches = resolve_message_id_matches(events, message_ref)
        if not matches:
            raise ValueError(f"no message matches {message_ref!r}")
        if len(matches) > 1:
            raise ValueError(f"ambiguous message reference {message_ref!r}: {', '.join(matches[:5])}")
        selected_id = matches[0]
    else:
        if not calls_by_id:
            raise ValueError("no assistant llm_call records found")
        selected_id = list(calls_by_id)[-1]
    payload = calls_by_id.get(selected_id)
    if payload is None:
        raise ValueError(f"no llm_call record found for message {selected_id}")
    known_ids = [eid for event in events if isinstance((eid := event.get("id")), str)]
    short_id = format_short_message_id(selected_id, known_ids)
    raw_response = payload.get("response")
    response = raw_response if isinstance(raw_response, dict) else {}
    raw_reasoning = response.get("reasoning_content")
    reasoning_content = raw_reasoning if isinstance(raw_reasoning, str) and raw_reasoning else None
    has_reasoning = bool(payload.get("response_has_reasoning_content")) or reasoning_content is not None
    raw_origin = payload.get("response_content_origin")
    content_origin = raw_origin if isinstance(raw_origin, str) and raw_origin else None
    raw_model = payload.get("response_model") or payload.get("requested_model")
    model = raw_model if isinstance(raw_model, str) and raw_model else None

    header_parts = [short_id]
    if model:
        header_parts.append(f"model={model}")
    if content_origin:
        header_parts.append(f"origin={content_origin}")
    header = f"# Reasoning [{' '.join(header_parts)}]"
    if reasoning_content is not None:
        body = reasoning_content
    elif has_reasoning:
        body = '(reasoning present on call, but text was not retained; set storage.reasoning_retention = "full")'
    else:
        body = "(no reasoning recorded for this turn)"
    return ReasoningOutcome(
        message_id=selected_id,
        short_id=short_id,
        text=f"{header}\n\n{body}",
        reasoning_content=reasoning_content,
        has_reasoning=has_reasoning,
        content_origin=content_origin,
        model=model,
    )


def session_path_text(*, events_path: Path) -> SessionPathOutcome:
    events = read_log(str(events_path))
    return SessionPathOutcome(path=_resolve_session_path(events).as_posix())


def surface_lines(*, events_path: Path) -> SurfaceLinesOutcome:
    events = read_log(str(events_path))
    selected = active_surface_id(events)
    bindings = surface_bindings(events)
    if not bindings:
        return SurfaceLinesOutcome(lines=["surfaces: (none)"])
    lines = ["surfaces:"]
    for surface_id in sorted(bindings):
        marker = "*" if surface_id == selected else " "
        lines.append(f"{marker} {surface_id}\t{bindings[surface_id]}")
    return SurfaceLinesOutcome(lines=lines)


def bind_surface(*, events_path: Path, surface_id: str, transcript_path: str, reason: str | None = None) -> SurfaceCommandOutcome:
    write_surface_bind_record(str(events_path), surface_id=surface_id, transcript_path=transcript_path, reason=reason)
    return SurfaceCommandOutcome(message=f"bound surface {surface_id} -> {transcript_path}")


def select_surface(*, events_path: Path, surface_id: str) -> SurfaceCommandOutcome:
    write_surface_select_record(str(events_path), surface_id=surface_id)
    return SurfaceCommandOutcome(message=f"selected surface {surface_id}")


def rebind_surface(
    *,
    events_path: Path,
    surface_id: str,
    from_head_id: str,
    to_head_id: str,
    reason: str,
) -> SurfaceCommandOutcome:
    write_surface_rebind_record(
        str(events_path),
        surface_id=surface_id,
        from_head_id=from_head_id,
        to_head_id=to_head_id,
        reason=reason,
    )
    write_surface_guardrail_record(
        str(events_path),
        surface_id=surface_id,
        candidate_parent_id=to_head_id,
        decision="allow_explicit_rebind",
        reason=reason,
        override=True,
    )
    return SurfaceCommandOutcome(message=f"rebound surface {surface_id} from {from_head_id} to {to_head_id}")


def diff_lines(*, events_path: Path, head_a: str, head_b: str, full: bool = False) -> DiffOutcome:
    events = read_log(str(events_path))
    lineage_a = message_lineage(events, head_id=head_a)
    lineage_b = message_lineage(events, head_id=head_b)
    if not lineage_a:
        raise SystemExit(f"no message found with id: {head_a}")
    if not lineage_b:
        raise SystemExit(f"no message found with id: {head_b}")
    lines = build_diff_lines(
        head_a=head_a,
        head_b=head_b,
        lineage_a=lineage_a,
        lineage_b=lineage_b,
        full=full,
        provenance_marker_fn=_provenance_marker,
        content_preview_fn=_format_content_preview,
    )
    return DiffOutcome(lines=lines)


def ancestry_lines(*, events_path: Path, message_id: str, depth: int | None = None, full: bool = False) -> AncestryOutcome:
    events = read_log(str(events_path))
    lineage = message_lineage(events, head_id=message_id)
    if not lineage:
        raise SystemExit(f"no message found with id: {message_id}")
    lines = build_ancestry_lines(
        lineage=lineage,
        depth=depth,
        full=full,
        provenance_marker_fn=_provenance_marker,
        content_preview_fn=_format_content_preview,
    )
    return AncestryOutcome(lines=lines)


def index_rebuild_message(*, events_path: Path) -> IndexRebuildOutcome:
    events = read_logical_history(str(events_path))
    message_count = sum(1 for e in events if "role" in e and "content" in e and "id" in e)
    index_paths = rebuild_logical_index(str(events_path))
    if len(index_paths) == 1:
        target = index_paths[0]
    else:
        target = f"{len(index_paths)} index files"
    return IndexRebuildOutcome(message=f"rebuilt {target} ({message_count} message event(s) indexed)")


def _empty_lineage_stats() -> dict:
    return {"depth": 0, "turns": 0, "provenance": {}}


def _message_events_by_id(events: list[dict]) -> dict[str, dict]:
    return {
        event["id"]: event
        for event in events
        if isinstance(event.get("id"), str)
        and isinstance(event.get("role"), str)
        and "content" in event
    }


def _head_lineage_stats(events: list[dict]) -> dict[str, dict]:
    events_by_id = _message_events_by_id(events)
    stats_by_id: dict[str, dict] = {}
    for event in events_by_id.values():
        _lineage_stats_for_event(event, events_by_id, stats_by_id)
    return stats_by_id


def _lineage_stats_for_event(
    event: dict, events_by_id: dict[str, dict], stats_by_id: dict[str, dict]
) -> dict:
    stack: list[dict] = []
    current: dict | None = event
    while current is not None:
        current_id = current["id"]
        if current_id in stats_by_id:
            break
        stack.append(current)
        parent_id = current.get("parent")
        current = events_by_id.get(parent_id) if isinstance(parent_id, str) else None

    parent_stats = stats_by_id[current["id"]] if current is not None else _empty_lineage_stats()
    while stack:
        node = stack.pop()
        parent_id = node.get("parent")
        parent_event = events_by_id.get(parent_id) if isinstance(parent_id, str) else None
        stats_by_id[node["id"]] = _extend_lineage_stats(parent_stats, node, parent_event)
        parent_stats = stats_by_id[node["id"]]
    return stats_by_id[event["id"]]


def _extend_lineage_stats(parent_stats: dict, event: dict, parent_event: dict | None) -> dict:
    depth = parent_stats["depth"] + 1
    turns = parent_stats["turns"]
    if isinstance(parent_event, dict) and event.get("role") != parent_event.get("role"):
        turns += 1
    counts = dict(parent_stats["provenance"])
    prov = event.get("provenance")
    source_value = prov.get("source") if isinstance(prov, dict) else "?"
    source = source_value if isinstance(source_value, str) else "?"
    counts[source] = counts.get(source, 0) + 1
    return {"depth": depth, "turns": turns, "provenance": counts}


def _lineage_stats(lineage: list[dict]) -> dict:
    depth = len(lineage)
    turns = sum(1 for i in range(1, len(lineage)) if lineage[i].get("role") != lineage[i - 1].get("role"))
    counts: dict[str, int] = {}
    for event in lineage:
        prov = event.get("provenance")
        source_value = prov.get("source") if isinstance(prov, dict) else "?"
        source = source_value if isinstance(source_value, str) else "?"
        counts[source] = counts.get(source, 0) + 1
    return {"depth": depth, "turns": turns, "provenance": counts}


_PROV_SHORT = {"llm_generated": "G", "user_authored": "U", "user_correction": "C", "adopted": "A", "?": "?"}


def _prov_summary(counts: dict[str, int]) -> str:
    parts = []
    for source in ("llm_generated", "user_authored", "user_correction", "adopted"):
        n = counts.get(source, 0)
        if n:
            parts.append(f"{_PROV_SHORT[source]}:{n}")
    unknown = counts.get("?", 0)
    if unknown:
        parts.append(f"?:{unknown}")
    return " ".join(parts) if parts else "?"


def _resolve_session_path(events: list[dict]) -> Path:
    file_config = config_from_discovered_paths(workdir=Path.cwd())
    operator_config = apply_overrides(file_config, active_config_overrides(events))
    selected_surface_id = active_surface_id(events)
    if isinstance(selected_surface_id, str) and selected_surface_id:
        bound_path = surface_bindings(events).get(selected_surface_id)
        if isinstance(bound_path, str) and bound_path.strip():
            return Path(bound_path.strip())
    transcript_path = operator_config.session.transcript_path.strip() or ".toas/session.md"
    return Path(transcript_path)


def _provenance_marker(event: dict) -> str:
    prov = event.get("provenance")
    source_value = prov.get("source") if isinstance(prov, dict) else None
    source = source_value if isinstance(source_value, str) else "?"
    if source == "user_correction" and isinstance(prov, dict):
        corrects = prov.get("corrects", "?")
        return f"[C→{corrects}]"
    return {
        "llm_generated": "[G]",
        "user_authored": "[U]",
        "adopted": "[A]",
    }.get(source, "[?]")


def _format_content_preview(content: str, *, full: bool) -> str:
    text = content.strip()
    if full:
        return text
    line = text.splitlines()[0] if text else ""
    return line[:80]
