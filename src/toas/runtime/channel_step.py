from __future__ import annotations

import importlib
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from typing import Any

from ..graph import (
    _VIRTUAL_ROOT_SENTINEL_ID,
    _lineage,
    active_command_context,
    list_heads,
    message_id_for,
    message_lineage,
    project_llm_input_from_messages,
    read_log,
    read_logical_history,
    write_llm_call_record,
    write_message_events,
)
from ..graph_journal_lock_edges import journal_write_lock
from ..prompts import load_prompt_ref
from ..tools_cluster.rendering import active_spill_policy, active_tool_visibility
from ..transcript import (
    TranscriptChannel,
    TranscriptChannelError,
    TranscriptDocument,
    _lcp,
    render_transcript,
)
from .model_targets import resolve_branch_native_lane
from .shell_runtime import active_shell_runtime
from .step_context_runtime import resolve_runtime_generation_context, workspace_scope_for_transcript
from .step_generation_runtime import GenerationRunner, StepCliDeps
from .step_options import PreviewOptions, StreamCallbacks, StreamOptions

CHANNEL_PROFILES: dict[str, tuple[str, bool, tuple[str, ...]]] = {
    "help": ("channel/help-reference_v1", False, ("capability_help",)),
    "meta": ("channel/meta-observer_v1", True, ()),
}

_CHANNEL_YAML_HELP_AD = (
    "To inspect TOAS help directly, emit a YAML tool block:\n"
    "```yaml\n- operation: capability_help\n  arguments:\n    topic: config\n```"
)


@dataclass(frozen=True)
class ChannelProjection:
    channel_id: str
    kind: str
    authored_turns: list[dict[str, str]]
    request_turns: list[dict[str, str]]
    explicit_id: bool = False
    native_tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChannelStepRequest:
    deps: StepCliDeps
    events_path: Path
    events: list[dict]
    document: TranscriptDocument
    normalized_transcript: str
    preview: PreviewOptions = PreviewOptions()
    callbacks: StreamCallbacks = StreamCallbacks()
    stream: StreamOptions = StreamOptions()
    generate_override: Callable[[list[dict]], dict] | None = None
    preview_display_fn: Callable[..., str] | None = None


@dataclass(frozen=True)
class _ChannelRunContext:
    main_lineage: list[dict]
    generation_runner: GenerationRunner
    stream_state: dict[str, object]
    config_sources: dict[str, str] | None = None
    session_path: Path | None = None


def build_channel_projection(
    document: TranscriptDocument,
    channel: TranscriptChannel,
    *,
    tool_lane: str | None = None,
) -> ChannelProjection:
    if "continue" in channel.attributes:
        raise TranscriptChannelError("working input inspection for continued channels is pending")
    explicit_id_value = channel.attributes.get("id")
    channel_id = explicit_id_value or f"inline:{len(document.channels)}:{channel.kind}"
    system_turns: list[dict[str, str]] = []
    native_tools: tuple[str, ...] = ()
    profile = CHANNEL_PROFILES.get(channel.kind)
    if profile is not None:
        prompt_ref, include_main_subject, default_tools = profile
        seed = load_prompt_ref(prompt_ref)
        if include_main_subject:
            # An open channel owns the frontier. Its parsed main turns end at
            # the opening and omit every closed channel.
            main_input = project_llm_input_from_messages(document.main_turns)
            subject = escape(render_transcript(main_input, spaced=True), quote=False)
            seed = f"{seed}\n\n<transcript>\n{subject}</transcript>"
        if default_tools:
            if tool_lane == "native":
                native_tools = default_tools
            elif tool_lane != "none":
                seed = f"{seed}\n\n{_CHANNEL_YAML_HELP_AD}"
        system_turns.append({"role": "system", "content": seed})
    authored_turns: list[dict[str, str]] = []
    if channel.preamble:
        authored_turns.append({"role": "user", "content": channel.preamble})
    authored_turns.extend(channel.turns)
    return ChannelProjection(
        channel_id=channel_id,
        kind=channel.kind,
        authored_turns=authored_turns,
        request_turns=[*system_turns, *authored_turns],
        explicit_id=bool(explicit_id_value),
        native_tools=native_tools,
    )


def resolve_channel_append_parent(
    events: list[dict],
    *,
    channel_id: str,
    kind: str,
    authored_turns: list[dict[str, str]],
    events_path: Path | None = None,
    explicit_id: bool = False,
) -> tuple[int, str]:
    heads = list_heads(events, channel=channel_id)
    if not heads:
        if (
            explicit_id
            and events_path is not None
            and list_heads(read_logical_history(str(events_path)), channel=channel_id)
        ):
            raise ValueError(
                f"channel is sealed and cannot continue without rollover contract: {channel_id}"
            )
        return 0, _VIRTUAL_ROOT_SENTINEL_ID
    for head in heads:
        if head.get("metadata", {}).get("channel_kind") != kind:
            raise ValueError(f"channel kind does not match: {channel_id}")
    best_prefix = -1
    best_parents: set[str] = set()
    for head in heads:
        lineage = _lineage(events, head_id=head["id"])
        prefix = _lcp(authored_turns, lineage)
        parent_id = lineage[prefix - 1]["id"] if prefix else _VIRTUAL_ROOT_SENTINEL_ID
        if prefix > best_prefix:
            best_prefix = prefix
            best_parents = {parent_id}
        elif prefix == best_prefix:
            best_parents.add(parent_id)
    if len(best_parents) > 1:
        raise ValueError(f"ambiguous channel lineage: {channel_id}")
    return best_prefix, next(iter(best_parents))


def _persist_channel_turns_locked(
    events_path: Path,
    *,
    projection: ChannelProjection,
    generated_node: dict[str, Any] | None = None,
) -> tuple[list[dict], str]:
    events = read_log(str(events_path))
    prefix, parent_id = resolve_channel_append_parent(
        events,
        channel_id=projection.channel_id,
        kind=projection.kind,
        authored_turns=projection.authored_turns,
        events_path=events_path,
        explicit_id=projection.explicit_id,
    )
    base_meta = {"channel": projection.channel_id, "channel_kind": projection.kind}
    nodes_to_write: list[dict[str, Any]] = [
        {"role": turn["role"], "content": turn["content"], "metadata": dict(base_meta)}
        for turn in projection.authored_turns[prefix:]
    ]
    if generated_node is not None:
        merged_meta = {**dict(generated_node.get("metadata") or {}), **base_meta}
        nodes_to_write.append({**generated_node, "metadata": merged_meta})
    if not nodes_to_write:
        return [], parent_id
    nodes_to_write[0]["parent"] = parent_id
    materialized = write_message_events(str(events_path), nodes_to_write)
    if generated_node is not None:
        llm_call = generated_node.get("_llm_call")
        if llm_call is not None:
            write_llm_call_record(
                str(events_path),
                message_id=materialized[-1]["id"],
                **llm_call,
            )
    return materialized, materialized[-1]["id"]


def persist_channel_turns(
    events_path: Path,
    *,
    projection: ChannelProjection,
    generated_node: dict[str, Any] | None = None,
) -> list[dict]:
    with journal_write_lock(str(events_path)):
        materialized, _ = _persist_channel_turns_locked(
            events_path,
            projection=projection,
            generated_node=generated_node,
        )
        return materialized


def _emit_channel_nodes(
    *,
    request: ChannelStepRequest,
    nodes: list[dict],
    stream_state: dict[str, object],
) -> str:
    if request.callbacks.on_projection_nodes is not None:
        request.callbacks.on_projection_nodes(nodes)
    if stream_state.get("emitted"):
        if request.callbacks.on_projection_delta is not None:
            request.callbacks.on_projection_delta("\n")
        else:
            print()
    rendered = request.deps.render_output_with_newline_style(
        rendered=request.deps.render_blocks(nodes),
        newline="\n",
        apply_newline_style_fn=request.deps.apply_newline_style,
    )
    if request.callbacks.on_projection_delta is not None:
        if rendered:
            request.callbacks.on_projection_delta(rendered)
    else:
        request.deps.print_blocks_with_newline(nodes, "\n")
        sys.stdout.flush()
    return rendered


def _append_rendered_to_transcript(normalized_transcript: str, rendered: str) -> str:
    prefix = ""
    if normalized_transcript and not normalized_transcript.endswith(("\n", "\r")):
        prefix += "\n"
    if normalized_transcript and not (normalized_transcript + prefix).endswith("\n\n"):
        prefix += "\n"
    return normalized_transcript + prefix + rendered


def _normalize_inner_node(node: dict[str, Any]) -> dict[str, Any]:
    marker = str(node.get("marker") or "")
    if marker.startswith("## TOAS:"):
        return {**node, "marker": f"#{marker}"}
    role = node.get("role")
    if role == "result":
        lane = (
            "ASSISTANT"
            if node.get("projection_lane") == "assistant"
            or node.get("transcript_render") == "assistant_message"
            else "USER"
        )
        return {**node, "marker": f"### TOAS:{lane}"}
    if role == "user":
        return {**node, "marker": "### TOAS:USER"}
    return {**node, "role": "assistant", "marker": "### TOAS:ASSISTANT"}


def _preview_no_inference(request: ChannelStepRequest):
    from ..operator_api import StepOutcome

    assert request.preview_display_fn is not None
    print(
        request.preview_display_fn(
            {"phase": "no_inference", "status": "frontier_did_not_reach_model_inference"},
            pretty=request.preview.preview_request_pretty,
        )
    )
    return StepOutcome(completed=False, quiescent=True, turns_executed=0)


def _persist_channel_frontier_consequences(
    request: ChannelStepRequest,
    *,
    projection: ChannelProjection,
    consequences: list[dict],
    operator_config,
) -> None:
    result_nodes = [node for node in consequences if node.get("role") == "result"]
    with journal_write_lock(str(request.events_path)):
        _, tip_id = _persist_channel_turns_locked(
            request.events_path, projection=projection, generated_node=None
        )
        side_lineage = _lineage(read_log(str(request.events_path)), head_id=tip_id)
        frontier_record = {**projection.authored_turns[-1], "id": tip_id}
        request.deps.stitch_frontier_records(
            events_path=request.events_path,
            materialized=[frontier_record],
            operator_config=operator_config,
            result_nodes=result_nodes,
            head_id=tip_id,
            lineage=side_lineage,
            frontier=frontier_record,
        )
    request.deps.apply_result_side_effects(
        events_path=request.events_path,
        result_nodes=result_nodes,
        operator_config=operator_config,
        session_path=request.deps.resolve_session_path(request.events),
        session_newline="\n",
        source_message_id=tip_id,
    )


def _has_channel_frontier_candidates(
    step_runtime, frontier: dict[str, Any], intents: Any, config
) -> bool:
    if frontier["role"] == "user":
        return bool(
            intents.staged_plan
            or step_runtime._select_user_intent_candidates(
                content=frontier["content"],
                plan=intents.plan,
                shell_command=intents.shell_command,
                shell_argv=intents.shell_argv,
                yaml_position=config.extraction.yaml_position,
                include_plan_candidates=not intents.turn_inert,
                operator_commands=intents.operator_commands,
            )
        )
    return bool(
        step_runtime._select_assistant_plan_candidates(
            content=frontier["content"],
            plan=intents.plan,
            yaml_position=config.extraction.yaml_position,
        )
    )


def _try_channel_frontier_intents(
    request: ChannelStepRequest,
    *,
    projection: ChannelProjection,
    context: _ChannelRunContext,
):
    from ..operator_api import StepOutcome
    from . import step_runtime

    step_mod = importlib.import_module("toas.step")
    config, _ = resolve_branch_native_lane(
        context.generation_runner.operator_config,
        working=context.main_lineage,
        events=request.events,
    )
    frontier = dict(projection.authored_turns[-1])
    intents = step_runtime._collect_frontier_intents(
        step_mod=step_mod,
        frontier=frontier,
        working=projection.authored_turns,
        config=config,
        stream_stdout_enabled=request.stream.stream_stdout_enabled,
    )
    if not _has_channel_frontier_candidates(step_runtime, frontier, intents, config):
        return None
    if request.preview.active:
        return _preview_no_inference(request)

    head_id = context.main_lineage[-1].get("id") if context.main_lineage else None
    cmd_ctx = active_command_context(request.events, head_id=head_id)
    ws_ctx = workspace_scope_for_transcript(
        request.events,
        text=request.normalized_transcript,
        session_path=context.session_path,
        turns=request.document.main_turns,
    )
    _, execute_fn = step_runtime._resolve_execution_dependencies(
        step_mod=step_mod,
        command_cwd=cmd_ctx[0],
        workspace_mode=ws_ctx[0],
        workspace_roots=ws_ctx[1],
        config=config,
        generate=None,
        execute=None,
        events=request.events,
        config_sources=context.config_sources,
        stream_stdout_enabled=intents.stream_stdout_enabled,
    )
    config = (
        replace(
            config,
            capability_advertisement=replace(
                config.capability_advertisement,
                native_tools=projection.native_tools,
                hidden_tools=(),
            ),
        )
        if config.capability_advertisement.lane == "native"
        else config
    )
    consequences: list[dict] = []
    with (
        active_shell_runtime(config.runtime.shell_runtime),
        active_spill_policy(config.spill),
        active_tool_visibility(capability=config.capability_advertisement),
    ):
        step_runtime._route_frontier_consequence_path(
            step_runtime.FrontierRunEnv(
                step_mod=step_mod,
                events=request.events,
                working=projection.authored_turns,
                transcript=request.normalized_transcript,
                execute=execute_fn,
                generate=None,
                config=config,
                config_sources=context.config_sources,
                already_executed_indices=set(),
                workspace=step_runtime.CommandWorkspaceState(
                    command_cwd=cmd_ctx[0],
                    previous_command_cwd=cmd_ctx[1],
                    workspace_mode=ws_ctx[0],
                    workspace_roots=ws_ctx[1],
                ),
            ),
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            preview=False,
        )
    _persist_channel_frontier_consequences(
        request,
        projection=projection,
        consequences=consequences,
        operator_config=config,
    )
    rendered = _emit_channel_nodes(
        request=request,
        nodes=[_normalize_inner_node(n) for n in consequences],
        stream_state=context.stream_state,
    )
    return StepOutcome(
        completed=True,
        quiescent=False,
        turns_executed=1,
        rendered_text=rendered,
        transcript=_append_rendered_to_transcript(request.normalized_transcript, rendered),
    )


def _preview_channel_inference(
    request: ChannelStepRequest,
    *,
    projected_messages: list[dict],
    packet: dict[str, Any],
    generation_runner: GenerationRunner,
) -> None:
    plan = generation_runner.prepare_state_request(packet)
    request_payload = {
        "phase": "infer",
        "model": generation_runner.invocation_port.model_name(plan.selected_settings),
        "provider": plan.selected_settings.llm_provider,
        "base_url": plan.selected_settings.llm_base_url,
        "transport_mode": plan.selected_settings.llm_transport_mode,
        "messages": plan.messages,
    }
    if request.preview.preview:
        assert request.preview_display_fn is not None
        print(
            request.preview_display_fn(
                request_payload, pretty=request.preview.preview_request_pretty
            )
        )
    if request.preview.preview_response:
        response_node = (
            request.generate_override(projected_messages)
            if request.generate_override is not None
            else generation_runner.execute_with_retry(plan, record_failures=False).node
        )
        print(response_node.get("content", ""))


def _channel_telemetry_history(
    events: list[dict],
    *,
    projection: ChannelProjection,
    append_anchor: tuple[int, str],
) -> list[dict[str, Any]]:
    prefix, parent_id = append_anchor
    system_turns = [t for t in projection.request_turns if t.get("role") == "system"]
    side_lineage = (
        [] if parent_id == _VIRTUAL_ROOT_SENTINEL_ID else _lineage(events, head_id=parent_id)
    )
    running_parent, pending_turns = parent_id, []
    for turn in projection.authored_turns[prefix:]:
        turn_id = message_id_for(
            parent=running_parent,
            role=turn["role"],
            content=turn["content"],
            channel=projection.channel_id,
        )
        pending_turns.append({**turn, "id": turn_id, "parent": running_parent})
        running_parent = turn_id
    return [*system_turns, *side_lineage, *pending_turns]


def run_channel_step(
    request: ChannelStepRequest,
    *,
    context: _ChannelRunContext,
):
    from ..operator_api import StepOutcome

    channel = request.document.active_channel
    assert channel is not None
    effective_config, _ = resolve_branch_native_lane(
        context.generation_runner.operator_config,
        working=context.main_lineage,
        events=request.events,
    )
    projection = build_channel_projection(
        request.document, channel, tool_lane=effective_config.capability_advertisement.lane
    )
    append_anchor = resolve_channel_append_parent(
        request.events,
        channel_id=projection.channel_id,
        kind=projection.kind,
        authored_turns=projection.authored_turns,
        events_path=request.events_path,
        explicit_id=projection.explicit_id,
    )
    projected_messages = project_llm_input_from_messages(projection.request_turns)
    if projection.authored_turns:
        intent_outcome = _try_channel_frontier_intents(
            request,
            projection=projection,
            context=context,
        )
        if intent_outcome is not None:
            return intent_outcome
    if not (projection.authored_turns and projection.authored_turns[-1]["role"] == "user"):
        if request.preview.active:
            return _preview_no_inference(request)
        persist_channel_turns(request.events_path, projection=projection, generated_node=None)
        rendered = _emit_channel_nodes(
            request=request,
            nodes=[{"role": "user", "content": "", "marker": "### TOAS:USER"}],
            stream_state=context.stream_state,
        )
        return StepOutcome(
            completed=False,
            quiescent=True,
            turns_executed=0,
            rendered_text=rendered,
            transcript=_append_rendered_to_transcript(request.normalized_transcript, rendered),
        )
    packet: dict[str, Any] = {
        "request_messages": projected_messages,
        "history": context.main_lineage,
        "telemetry_scope": (
            _channel_telemetry_history(
                request.events, projection=projection, append_anchor=append_anchor
            ),
            projection.channel_id,
        ),
    }
    if projection.native_tools:
        packet["channel_native_tools"] = projection.native_tools
    if request.preview.active:
        _preview_channel_inference(
            request,
            projected_messages=projected_messages,
            packet=packet,
            generation_runner=context.generation_runner,
        )
        return StepOutcome(completed=False, quiescent=True, turns_executed=0)
    raw_node = (
        request.generate_override(projected_messages)
        if request.generate_override is not None
        else context.generation_runner.generate_state_packet(packet)
    )
    assistant_node = _normalize_inner_node(raw_node)
    persist_channel_turns(request.events_path, projection=projection, generated_node=assistant_node)
    rendered = _emit_channel_nodes(
        request=request, nodes=[assistant_node], stream_state=context.stream_state
    )
    return StepOutcome(
        completed=True,
        quiescent=True,
        turns_executed=1,
        rendered_text=rendered,
        transcript=_append_rendered_to_transcript(request.normalized_transcript, rendered),
    )


def run_active_channel_step(
    request: ChannelStepRequest, *, infer_from: str | None = None, session_path: Path | None = None
):
    if infer_from is not None:
        raise ValueError("--infer-from is only supported in state-oriented transcripts")
    main_lineage = message_lineage(request.events) if request.events else []
    step_head_id = main_lineage[-1].get("id") if main_lineage else None
    step_lineage_ids = {
        eid for event in main_lineage if isinstance(eid := event.get("id"), str) and eid
    }
    try:
        _, config_sources, generation_runner, stream_state = resolve_runtime_generation_context(
            deps=request.deps,
            events_path=request.events_path,
            events=request.events,
            head_id=step_head_id,
            lineage_ids=step_lineage_ids,
        )
    except RuntimeError as exc:
        raise SystemExit(f"failed to resolve llm api key: {exc}") from exc
    request.callbacks.apply_to_runner(generation_runner)
    request.stream.apply_to_runner(generation_runner)
    return run_channel_step(
        request,
        context=_ChannelRunContext(
            main_lineage, generation_runner, stream_state, config_sources, session_path
        ),
    )
