from __future__ import annotations

import inspect
import json
import sys  # noqa: F401
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .graph import (  # noqa: F401
    ensure_message_graph_integrity,
    list_heads,
    message_lineage,
    read_log,
    write_llm_call_record,
)
from .graph_message_edges import closed_state_episode_ranges
from .runtime.channel_step import ChannelStepRequest, run_active_channel_step
from .runtime.executable_grants import ExecutableGrantDenial, executable_grant_pause
from .runtime.model_invocation_contracts import GenerationCompletion
from .runtime.session_file_edges import (
    write_text_with_newline_style as _write_text_with_newline_style,
)
from .runtime.step_context_runtime import (
    build_runtime_context as _build_runtime_context,
)
from .runtime.step_context_runtime import (
    extract_frontier_step_directive as _extract_frontier_step_directive,
)
from .runtime.step_context_runtime import (
    prepare_session_transcript as _prepare_session_transcript,
)
from .runtime.step_context_runtime import (
    resolve_runtime_generation_context as _resolve_runtime_generation_context,
)
from .runtime.step_context_runtime import select_best_prefix_head_id
from .runtime.step_generation_runtime import StepCliDeps, build_step_cli_deps
from .runtime.step_options import (
    PreviewOptions,
    StateSessionFiles,
    StateStepRequest,
    StateTurnHints,
    StreamCallbacks,
    StreamOptions,
    resolve_command_error_recovery_state,
    tool_error_feedback_scope,
)
from .runtime.step_result_runtime import persist_step_outputs_runtime
from .tools_cluster.rendering import active_single_turn_ephemeral, collect_result_spill_telemetry
from .transcript import (
    extract_transcript_title,
    parse_transcript,
    parse_transcript_document,
    render_transcript,
)

write_text_with_newline_style = _write_text_with_newline_style
_build_step_cli_deps = build_step_cli_deps


def _derive_best_prefix_head_id(
    *, events: list[dict], normalized_transcript: str, session_path: str | Path | None = None, workdir: str | Path | None = None,
) -> str | None:
    if not normalized_transcript.strip():
        return None
    import toas.step as step_mod

    if not (nodes := step_mod.parse_transcript(normalized_transcript)):
        return None
    candidates: list[str | None] = [None]
    for head in list_heads(events):
        head_id = head.get("id")
        if isinstance(head_id, str) and head_id not in candidates:
            candidates.append(head_id)
    return select_best_prefix_head_id(
        events=events, turns=nodes, candidates=candidates, message_lineage_fn=message_lineage,
        session_path=session_path, workdir=workdir,
    )


def _build_step_kwargs(
    *,
    deps: StepCliDeps,
    runtime_ctx: dict,
    operator_config,
    config_sources,
    generation_fn,
    preview: bool = False,
    stream_stdout_enabled: bool | None = None,
    on_marker_decorations: Callable[[list[dict]], None] | None = None,
):
    step_kwargs = {
        "generate": generation_fn,
    }
    params = inspect.signature(deps.step_fn).parameters
    if on_marker_decorations is not None and "on_marker_decorations" in params:
        step_kwargs["on_marker_decorations"] = on_marker_decorations
    if preview and "preview" in params:
        step_kwargs["preview"] = True
    if "command_cwd" in params:
        step_kwargs["command_cwd"] = runtime_ctx["command_cwd"]
    if "previous_command_cwd" in params:
        step_kwargs["previous_command_cwd"] = runtime_ctx["previous_command_cwd"]
    if "workspace_mode" in params:
        step_kwargs["workspace_mode"] = runtime_ctx["workspace_mode"]
    if "workspace_roots" in params:
        step_kwargs["workspace_roots"] = runtime_ctx["workspace_roots"]
    if "config" in params:
        step_kwargs["config"] = operator_config
    if "file_config" in params:
        step_kwargs["file_config"] = runtime_ctx.get("file_config")
    if "config_sources" in params:
        step_kwargs["config_sources"] = config_sources
    if "events" in params:
        step_kwargs["events"] = runtime_ctx["events"]
    if "bind_index" in params:
        step_kwargs["bind_index"] = runtime_ctx["bind_index"]
    if "session_path" in params:
        step_kwargs["session_path"] = runtime_ctx.get("session_path")
    if "events_path" in params:
        step_kwargs["events_path"] = runtime_ctx.get("events_path") or deps.resolve_events_path()
    if stream_stdout_enabled is not None and "stream_stdout_enabled" in params:
        step_kwargs["stream_stdout_enabled"] = stream_stdout_enabled
    return step_kwargs


def _persist_step_outputs(
    *,
    deps: StepCliDeps,
    events_path: Path,
    session_path: Path,
    session_newline: str,
    normalized_transcript: str,
    materialized_head_id,
    materialized_lineage: list[dict],
    operator_config,
    append_set: list[dict],
    stdout_set: list[dict],
    stream_state: dict[str, object],
    on_projection_nodes: Callable[[list[dict]], None] | None = None,
    on_projection_delta: Callable[[str], None] | None = None,
    injected_control_command: str | None = None,
    writeback_transcript: str | None = None,
    bind_parent: str | None = None,
) -> str:
    persistence = persist_step_outputs_runtime(
        events_path=events_path,
        deps=deps,
        session_path=session_path,
        session_newline=session_newline,
        normalized_transcript=normalized_transcript,
        materialized_head_id=materialized_head_id,
        materialized_lineage=materialized_lineage,
        operator_config=operator_config,
        append_set=append_set,
        stdout_set=stdout_set,
        stream_state=stream_state,
        injected_control_command=injected_control_command,
        writeback_transcript=writeback_transcript,
        bind_parent=bind_parent,
    )
    if on_projection_nodes is not None:
        on_projection_nodes(persistence.projection_nodes)
    if persistence.needs_trailing_newline:
        if on_projection_delta is not None:
            on_projection_delta("\n")
        else:
            print()
    rendered = deps.render_output_with_newline_style(
        rendered=deps.render_blocks(persistence.projection_nodes),
        newline="\n",
        apply_newline_style_fn=deps.apply_newline_style,
    )
    if on_projection_delta is not None:
        if rendered:
            on_projection_delta(rendered)
    else:
        deps.print_blocks_with_newline(persistence.projection_nodes, "\n")
        sys.stdout.flush()
    return rendered


def run_step(
    *,
    generate_override: Callable[[list[dict]], dict] | None = None,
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
    offline: bool = False,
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
):
    deps = _build_step_cli_deps()
    events_path = deps.resolve_events_path()
    preview_mode = preview or preview_response
    if not preview_mode:
        deps.ensure_file(events_path)
    events = ensure_message_graph_integrity(read_log(str(events_path)), source=str(events_path))
    resolved_session_path, transcript, normalized_transcript, session_newline = _prepare_session_transcript(
        deps=deps,
        events=events,
        stdin_mode=stdin_mode,
        control=control,
        session_path=session_path,
        session_text=session_text,
    )
    extracted_count, normalized_transcript = _extract_frontier_step_directive(normalized_transcript)
    effective_max_turns = max_turns if max_turns is not None else (extracted_count or 1)
    if effective_max_turns > 1:
        from .operator_api import step_bounded

        return step_bounded(
            max_turns=effective_max_turns, offline=offline, pause_on_grant_denial=pause_on_grant_denial,
            generate=generate_override, preview=preview, preview_request_pretty=preview_request_pretty,
            preview_response=preview_response, stdin_mode=stdin_mode, control=control,
            session_path=session_path, session_text=normalized_transcript,
            stream_stdout_enabled=stream_stdout_enabled, stream_thinking_enabled=stream_thinking_enabled,
            stream_prompt_progress_enabled=stream_prompt_progress_enabled, llm_stream_mode=llm_stream_mode,
            debug_prompt_progress_enabled=debug_prompt_progress_enabled,
            debug_prompt_progress_file=debug_prompt_progress_file,
            on_llm_answer_delta=on_llm_answer_delta, on_llm_reasoning_delta=on_llm_reasoning_delta,
            on_llm_prompt_progress=on_llm_prompt_progress, on_llm_stream_open=on_llm_stream_open,
            on_llm_completion=on_llm_completion, on_projection_nodes=on_projection_nodes,
            on_projection_delta=on_projection_delta, infer_from=infer_from, run_step_fn=run_step,
        )

    document = parse_transcript_document(normalized_transcript)
    if document.active_channel is not None:
        return run_active_channel_step(
            ChannelStepRequest(
                deps, events_path, events, document, normalized_transcript,
                PreviewOptions(preview, preview_request_pretty, preview_response),
                StreamCallbacks(
                    on_projection_nodes, on_projection_delta, on_llm_answer_delta,
                    on_llm_reasoning_delta, on_llm_prompt_progress, on_llm_stream_open, on_llm_completion,
                ),
                StreamOptions(
                    stream_stdout_enabled, stream_thinking_enabled, stream_prompt_progress_enabled,
                    llm_stream_mode, debug_prompt_progress_enabled, debug_prompt_progress_file,
                ),
                generate_override, _preview_request_display,
            ),
            infer_from=infer_from,
        )

    turns = document.main_turns
    state_turn_indices = [
        index for index, turn in enumerate(turns)
        if turn.get("role") in {"state", "state-diff"}
    ]
    episode_closed = False
    if state_turn_indices:
        episode_closed = any(state_turn_indices[-1] in episode for episode in closed_state_episode_ranges(turns))
        if not episode_closed:
            if preview_mode:
                deps.ensure_file(events_path)
            if pause_on_grant_denial:
                raise ValueError("pausing on an executable grant denial requires a conventional transcript")
            return _run_state_step(
                deps=deps, events_path=events_path, session_path=resolved_session_path,
                normalized_transcript=normalized_transcript, session_newline=session_newline,
                events=events, turns=turns, state_index=state_turn_indices[-1],
                preview=preview, preview_request_pretty=preview_request_pretty, preview_response=preview_response,
                infer_from=infer_from, on_projection_nodes=on_projection_nodes,
                on_projection_delta=on_projection_delta, generate_override=generate_override,
                on_llm_answer_delta=on_llm_answer_delta, on_llm_reasoning_delta=on_llm_reasoning_delta,
                on_llm_prompt_progress=on_llm_prompt_progress, on_llm_stream_open=on_llm_stream_open,
                on_llm_completion=on_llm_completion, stream_stdout_enabled=stream_stdout_enabled,
                stream_thinking_enabled=stream_thinking_enabled,
                stream_prompt_progress_enabled=stream_prompt_progress_enabled, llm_stream_mode=llm_stream_mode,
                debug_prompt_progress_enabled=debug_prompt_progress_enabled,
                debug_prompt_progress_file=debug_prompt_progress_file,
            )
    if infer_from is not None:
        raise ValueError("--infer-from is only supported in state-oriented transcripts")
    runtime_ctx = _build_runtime_context(
        events=events,
        normalized_transcript=normalized_transcript,
        session_path=resolved_session_path,
        workdir=Path.cwd(),
        ordinary_turns=None if episode_closed else turns,
        selected_head=(
            _derive_best_prefix_head_id(events=events, normalized_transcript=normalized_transcript, session_path=resolved_session_path, workdir=Path.cwd())
            if episode_closed else None
        ),
    )
    runtime_ctx["events"] = events
    step_lineage = runtime_ctx.get("lineage") or []
    step_head_id = step_lineage[-1].get("id") if step_lineage else None
    step_lineage_ids = {e.get("id") for e in step_lineage if e.get("id")}

    try:
        operator_config, config_sources, generation_runner, stream_state = _resolve_runtime_generation_context(
            deps=deps,
            events_path=events_path,
            events=events,
            head_id=step_head_id,
            lineage_ids=step_lineage_ids,
        )
        StreamCallbacks(
            on_projection_nodes, on_projection_delta, on_llm_answer_delta,
            on_llm_reasoning_delta, on_llm_prompt_progress, on_llm_stream_open, on_llm_completion,
        ).apply_to_runner(generation_runner)
    except RuntimeError as exc:
        raise SystemExit(f"failed to resolve llm api key: {exc}") from exc

    StreamOptions(
        stream_stdout_enabled, stream_thinking_enabled, stream_prompt_progress_enabled,
        llm_stream_mode, debug_prompt_progress_enabled, debug_prompt_progress_file,
    ).apply_to_runner(generation_runner)

    runtime_ctx["file_config"] = getattr(generation_runner, "file_config", None)
    preview_captured = False
    def _preview_generation(working: list[dict]) -> dict:
        nonlocal preview_captured
        preview_captured = True
        plan = generation_runner.prepare_request(working)
        request_payload: dict[str, Any] = {
            "phase": "infer",
            "model": generation_runner.invocation_port.model_name(plan.selected_settings),
            "provider": plan.selected_settings.llm_provider,
            "base_url": plan.selected_settings.llm_base_url,
            "transport_mode": plan.selected_settings.llm_transport_mode,
            "messages": plan.messages,
            "effort_wire_outcome": getattr(plan.generation, "effort_outcome", "") or "suppressed (unset)",
            **({} if (adv := getattr(plan, "native_tool_advertisement", None)) is None else {"native_tool_advertisement": adv}),
            **({} if (cont := getattr(plan.generation, "continuation", None)) is None else {"continuation": cont.audit_dict()}),
        }
        if preview:
            print(_preview_request_display(request_payload, pretty=preview_request_pretty))
        if preview_response:
            if generate_override is not None:
                response_node = generate_override(working)
            else:
                response_node = generation_runner.execute_with_retry(plan, record_failures=False).node
            print(response_node.get("content", ""))
        return {"role": "assistant", "content": ""}

    build_kwargs = {
        "deps": deps,
        "runtime_ctx": runtime_ctx,
        "operator_config": operator_config,
        "config_sources": config_sources,
        "generation_fn": _preview_generation if preview_mode else (generate_override or generation_runner.generate),
    }
    if preview_mode:
        build_kwargs["preview"] = True
    if stream_stdout_enabled is not None:
        build_kwargs["stream_stdout_enabled"] = stream_stdout_enabled
    if on_marker_decorations is not None:
        build_kwargs["on_marker_decorations"] = on_marker_decorations
    step_kwargs = _build_step_kwargs(**build_kwargs)

    with (
        collect_result_spill_telemetry(),
        executable_grant_pause(pause_on_grant_denial),
        tool_error_feedback_scope(
            resolve_command_error_recovery_state(
                command_error_feedback,
                offline,
                getattr(getattr(operator_config, "runtime", None), "command_error_recovery", "offline"),
            )[0]
        ),
    ):
        append_set, stdout_set = deps.step_fn(normalized_transcript, runtime_ctx["log"], **step_kwargs)
    if preview_mode:
        if not preview_captured:
            print(
                _preview_request_display(
                    {"phase": "no_inference", "status": "frontier_did_not_reach_model_inference"},
                    pretty=preview_request_pretty,
                )
            )
        from .operator_api import StepOutcome

        return StepOutcome(completed=False, quiescent=True, turns_executed=0)
    rendered = _persist_step_outputs(
        deps=deps,
        events_path=events_path,
        session_path=resolved_session_path,
        session_newline=session_newline,
        normalized_transcript=normalized_transcript,
        materialized_head_id=runtime_ctx["head_id"],
        materialized_lineage=runtime_ctx["lineage"],
        operator_config=operator_config,
        append_set=append_set,
        stdout_set=stdout_set,
        stream_state=stream_state,
        on_projection_nodes=on_projection_nodes,
        on_projection_delta=on_projection_delta,
        injected_control_command=control,
        bind_parent=runtime_ctx["bind_parent"],
    )

    from . import step as step_mod
    from .runtime.step_runtime import _frontier_has_callable_intent

    has_executable = False
    quiescent = True
    step_error, grant_denial, command_decision_id = _classify_step_error(append_set, stdout_set)

    if append_set:
        last_node = append_set[-1]
        if last_node.get("role") == "assistant":
            has_callable = _frontier_has_callable_intent(
                step_mod=step_mod,
                frontier=last_node,
                working=[*runtime_ctx["log"], *append_set],
                config=operator_config,
            )
            has_executable = has_callable
            quiescent = not has_callable
        elif last_node.get("role") == "result":
            quiescent = False
            has_executable = False

    if (
        step_error is not None and step_error.recoverable
        and resolve_command_error_recovery_state(
            command_error_feedback,
            offline,
            getattr(getattr(operator_config, "runtime", None), "command_error_recovery", "offline"),
        )[1]
    ):
        step_error = None

    prefix = ""
    if normalized_transcript and not normalized_transcript.endswith(("\n", "\r")):
        prefix += "\n"
    if normalized_transcript and not (normalized_transcript + prefix).endswith("\n\n"):
        prefix += "\n"
    updated_transcript = normalized_transcript + prefix + rendered

    from .operator_api import StepOutcome

    return StepOutcome(
        completed=step_error is None, quiescent=quiescent, has_executable_content=has_executable,
        stop_reason="blocked" if grant_denial is not None else ("error" if step_error is not None else ("quiescent" if quiescent else None)),
        turns_executed=1, error=step_error, rendered_text=rendered, transcript=updated_transcript,
        grant_denial=grant_denial, command_decision_id=command_decision_id,
    )


def _classify_step_error(append_set: list[dict], stdout_set: list[dict]) -> tuple[Any, ExecutableGrantDenial | None, str | None]:
    from .operator_api import StepError

    for node in append_set:
        if isinstance(payload := node.get("payload"), dict) and "grant_denial" in payload:
            return StepError(payload["error"], kind="grant_denial"), payload["grant_denial"], node.get("_command_decision_id")
    appended_results = [node for node in append_set if node.get("role") == "result"]
    for node in (n for n in (*stdout_set, *appended_results) if n.get("role") == "result"):
        payload, content = node.get("payload"), node.get("content", "")
        if isinstance(payload, dict):
            if payload.get("ok") is False:
                message = content if isinstance(content, str) and content else str(payload.get("error") or "tool error")
                if payload.get("failure_kind") == "authorization":
                    return StepError(message, kind="authorization"), None, None
                recoverable = _can_feed_back_command_error(appended_results, stdout_set)
                return StepError(message, kind="command_error" if recoverable else "tool_error", recoverable=recoverable), None, None
            continue
        if isinstance(content, str) and content.startswith("[ERROR]"):
            recoverable = _can_feed_back_command_error(appended_results, stdout_set)
            return StepError(content, kind="command_error" if recoverable else "step_error", recoverable=recoverable), None, None
    return None, None, None


def _can_feed_back_command_error(results: list[dict], stdout_set: list[dict]) -> bool:
    return (
        bool(results)
        and bool(stdout_set)
        and stdout_set[-1] is results[-1]
        and results[-1].get("origin_role") == "assistant"
        and results[-1].get("_completed_command_failure") is True
        and all((result.get("payload") or {}).get("ok") is True for result in results[:-1])
    )


def _state_input_is_result_only(turn: dict) -> bool:
    content = turn.get("content", "").lstrip()
    if not content.startswith(("## RESULT", "### RESULT")):
        return False
    # RESULT is a heading within the USER turn. A final shell prompt is
    # still authored intent and goes through the ordinary frontier checks.
    tail = content.rstrip().rsplit("\n", 1)[-1]
    return turn.get("role") != "user" or not tail.startswith("$ ")


def _resolve_state_input_turns(
    *, deps, events_path: Path, session_path: Path, session_newline: str,
    normalized_transcript: str,
    prefix_turns: list[dict] | None = None,
    state_turn: dict | None = None,
    input_turns: list[dict] | None = None,
    parsed_turn: dict | None = None,
    on_projection_nodes: Callable[[list[dict]], None] | None = None,
    on_projection_delta: Callable[[str], None] | None = None,
) -> tuple[str, list[dict], list[dict], bool]:
    """Resolve appended USER/CONTROL turns through the ordinary step runtime."""
    from . import step as step_mod
    from .graph import read_log as read_current_log
    from .runtime.rendering_edges import render_transcript_blocks
    from .runtime.state_step import partition_state_transcript
    from .runtime.step_runtime import _frontier_has_callable_intent

    if prefix_turns is None or state_turn is None or input_turns is None:
        p_turns, s_turn, suf_turns = partition_state_transcript(normalized_transcript)
        prefix_turns = prefix_turns if prefix_turns is not None else p_turns
        state_turn = state_turn if state_turn is not None else s_turn
        input_turns = input_turns if input_turns is not None else [
            turn for turn in suf_turns if turn.get("role") in {"user", "control"}
        ]

    resolved_input_turns = [dict(turn) for turn in input_turns]
    if not resolved_input_turns:
        return normalized_transcript, resolved_input_turns, read_current_log(str(events_path)), False

    from .runtime.state_step import materialize_state_turns, reconcile_state_lineage

    if events_path.exists() and state_turn and "role" in state_turn:
        reconciliation = reconcile_state_lineage(
            events=read_current_log(str(events_path)),
            transcript_turns=[*prefix_turns, state_turn],
            state_index=len(prefix_turns),
        )
        if reconciliation.unmaterialized_turns:
            materialize_state_turns(
                events_path=events_path,
                unmaterialized_turns=reconciliation.unmaterialized_turns,
                parent_id=reconciliation.parent_id,
            )

    prefix_and_state = [*prefix_turns, state_turn] if state_turn and "role" in state_turn else list(prefix_turns)
    # Earlier USER and CONTROL turns provide context. Only the active turn
    # can select an ordinary command during this step.
    turn = resolved_input_turns[-1]
    step_input_turns = [
        t for t in resolved_input_turns[:-1] if not _state_input_is_result_only(t)
    ] + [turn]
    step_working = [*prefix_and_state, *step_input_turns]
    transcript_title = extract_transcript_title(normalized_transcript)
    ordinary_transcript = render_transcript(step_working, spaced=True, title=transcript_title)
    events = read_current_log(str(events_path))
    runtime_ctx = _build_runtime_context(
        events=events,
        normalized_transcript=ordinary_transcript,
        session_path=session_path,
        workdir=Path.cwd(),
    )
    runtime_ctx["events"] = events
    state_lineage = runtime_ctx.get("lineage") or []
    state_head_id = state_lineage[-1].get("id") if state_lineage else None
    state_lineage_ids: set[str] = {
        eid for event in state_lineage if isinstance((eid := event.get("id")), str)
    }
    operator_config, config_sources, generation_runner, stream_state = (
        _resolve_runtime_generation_context(
            deps=deps,
            events_path=events_path,
            events=events,
            head_id=state_head_id,
            lineage_ids=state_lineage_ids,
        )
    )
    if not _frontier_has_callable_intent(
        step_mod=step_mod,
        frontier=turn,
        working=step_working,
        config=operator_config,
    ):
        return normalized_transcript, resolved_input_turns, events, False

    if isinstance(stream_state, dict):
        stream_state.setdefault("enabled", False)
        stream_state.setdefault("emitted", False)
        stream_state.setdefault("ends_with_newline", True)
    runtime_ctx["file_config"] = getattr(generation_runner, "file_config", None)
    step_kwargs = _build_step_kwargs(
        deps=deps,
        runtime_ctx=runtime_ctx,
        operator_config=operator_config,
        config_sources=config_sources,
        generation_fn=getattr(generation_runner, "generate", None),
    )
    with collect_result_spill_telemetry():
        append_set, stdout_set = deps.step_fn(
            ordinary_transcript, runtime_ctx["log"], **step_kwargs
        )
    result_nodes = [node for node in append_set if node.get("role") == "result"]

    if append_set or stdout_set:
        _persist_step_outputs(
            deps=deps,
            events_path=events_path,
            session_path=session_path,
            session_newline=session_newline,
            normalized_transcript=ordinary_transcript,
            materialized_head_id=runtime_ctx["head_id"],
            materialized_lineage=runtime_ctx["lineage"],
            operator_config=operator_config,
            append_set=append_set,
            stdout_set=stdout_set,
            stream_state=stream_state,
            on_projection_nodes=on_projection_nodes,
            on_projection_delta=on_projection_delta,
            writeback_transcript=normalized_transcript,
        )

    if result_nodes:
        resolved_input_turns.extend(parse_transcript(render_transcript_blocks(result_nodes)))
        normalized_transcript = render_transcript(
            [*prefix_turns, state_turn, *resolved_input_turns],
            spaced=True,
            title=transcript_title,
        )

    return normalized_transcript, resolved_input_turns, read_current_log(str(events_path)), True


def _preview_request_display(request: Any, *, pretty: bool) -> str:
    if not pretty:
        return json.dumps(request, ensure_ascii=False, indent=2)

    def unpack_json_strings(value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped[:1] in {"[", "{"}:
                try:
                    return unpack_json_strings(json.loads(stripped))
                except (json.JSONDecodeError, ValueError):
                    return value
            return value
        if isinstance(value, list):
            return [unpack_json_strings(item) for item in value]
        if isinstance(value, dict):
            return {key: unpack_json_strings(item) for key, item in value.items()}
        return value

    return json.dumps(unpack_json_strings(request), ensure_ascii=False, indent=2)


def _approve_pending_shell_commands(
    *,
    events_path: Path,
    events: list[dict],
    approve_turn: dict,
    pending_tools: list[dict] | None,
    state_lineage: list[dict],
    operator_config: Any,
    current_state_message_id: str | None,
    resolve_allowed_fn: Callable[..., tuple[str, ...]],
    pending_cmds_fn: Callable[[list[dict] | None], tuple[str, ...]],
) -> tuple[list[dict], list[dict], tuple[str, ...]]:
    """Materialize /approve turn and attach session shell grants to that turn."""
    from .graph import write_message_events, write_policy_override_record

    requested = pending_cmds_fn(pending_tools)
    allowed = set(resolve_allowed_fn(state_lineage, operator_config, events))
    missing = tuple(cmd for cmd in requested if cmd not in allowed)
    if not missing:
        return events, state_lineage, missing
    materialized = write_message_events(
        str(events_path),
        [
            {
                "role": approve_turn.get("role", "control"),
                "content": str(approve_turn.get("content", "/approve")),
                "parent": current_state_message_id,
            }
        ],
    )
    approve_node = materialized[-1]
    write_policy_override_record(
        str(events_path),
        key="shell.allowed_commands",
        scope="session",
        action="add",
        value=missing,
        source_message_id=approve_node["id"],
    )
    return read_log(str(events_path)), [*state_lineage, approve_node], missing


def _close_state_episode_handoff(
    *,
    events_path: Path,
    normalized_transcript: str,
    turns: list[dict[str, Any]],
    state_index: int,
    parsed_turn: dict,
    preview: bool,
    on_projection_delta: Callable[[str], None] | None,
) -> Any:
    """Emit the state runtime's handoff through the step projection."""
    from .operator_api import StepOutcome
    from .runtime.state_step import close_state_episode

    handoff_body = close_state_episode(events_path=events_path, turns=turns, state_index=state_index, parsed_turn=parsed_turn, preview=preview)
    rendered_handoff = f"## TOAS:ASSISTANT\n\n{handoff_body}\n"
    prefix = "" if not normalized_transcript or normalized_transcript.endswith("\n\n") else "\n"
    output_chunk = prefix + rendered_handoff
    if on_projection_delta is not None:
        on_projection_delta(output_chunk)
    else:
        print(output_chunk, end="")
        sys.stdout.flush()
    return StepOutcome(
        completed=True, quiescent=True, has_executable_content=False, stop_reason="quiescent",
        turns_executed=1, rendered_text=output_chunk, transcript=normalized_transcript + prefix + rendered_handoff,
    )


def _run_state_step(*, deps, events_path: Path, session_path: Path, normalized_transcript: str,
                    session_newline: str, events: list[dict],
                    turns: list[dict] | None = None, state_index: int | None = None,
                    parsed_turn: dict | None = None,
                    preview: bool = False, preview_request_pretty: bool = False, preview_response: bool = False,
                    infer_from: str | None = None,
                    on_projection_nodes: Callable[[list[dict]], None] | None = None,
                    on_projection_delta: Callable[[str], None] | None = None,
                    generate_override: Callable[..., Any] | None = None,
                    on_llm_answer_delta: Callable[[str], None] | None = None,
                    on_llm_reasoning_delta: Callable[[str], None] | None = None,
                    on_llm_prompt_progress: Callable[[object], None] | None = None,
                    on_llm_stream_open: Callable[[Callable[[], None]], None] | None = None,
                    on_llm_completion: Callable[[GenerationCompletion], None] | None = None,
                    stream_stdout_enabled: bool | None = None,
                    stream_thinking_enabled: bool | None = None,
                    stream_prompt_progress_enabled: bool | None = None,
                    llm_stream_mode: str | None = None,
                    debug_prompt_progress_enabled: bool | None = None,
                    debug_prompt_progress_file: str | None = None) -> Any:
    """Adapt a typed state transcript to the independent state-step runtime."""
    from .cli_state_step import run_state_step

    with active_single_turn_ephemeral(True):
        return run_state_step(
            StateStepRequest(
                deps=deps,
                files=StateSessionFiles(events_path, session_path, normalized_transcript, session_newline),
                events=events,
                preview=PreviewOptions(preview, preview_request_pretty, preview_response),
                callbacks=StreamCallbacks(
                    on_projection_nodes, on_projection_delta, on_llm_answer_delta,
                    on_llm_reasoning_delta, on_llm_prompt_progress, on_llm_stream_open, on_llm_completion,
                ),
                stream=StreamOptions(
                    stream_stdout_enabled, stream_thinking_enabled, stream_prompt_progress_enabled,
                    llm_stream_mode, debug_prompt_progress_enabled, debug_prompt_progress_file,
                ),
                generate_override=generate_override,
                infer_from=infer_from,
            ),
            StateTurnHints(turns, state_index, parsed_turn),
        )
