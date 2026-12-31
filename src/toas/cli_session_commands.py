from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .cli_state_step import run_state_step
from .graph import ensure_message_graph_integrity, message_lineage, read_log
from .graph_message_edges import closed_state_episode_ranges
from .runtime.channel_step import ChannelStepRequest, run_active_channel_step
from .runtime.control_plane_journal import run_with_journal_record
from .runtime.executable_grants import executable_grant_pause
from .runtime.presentation_edges import preview_request_display
from .runtime.rendering_edges import resolve_step_transcript
from .runtime.session_file_edges import SavedTranscript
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
from .runtime.step_context_runtime import (
    select_best_prefix_head_id,
)
from .runtime.step_generation_runtime import StepCliDeps, build_step_cli_deps
from .runtime.step_options import (
    StateSessionFiles,
    StateStepRequest,
    StateTurnHints,
    StepOutputs,
    StepPersistRequest,
    StepRunOptions,
    resolve_command_error_recovery_state,
    tool_error_feedback_scope,
)
from .runtime.step_result_runtime import (
    build_step_kwargs,
    classify_step_error,
    persist_step_outputs,
)
from .tools_cluster.rendering import active_single_turn_ephemeral, collect_result_spill_telemetry
from .transcript import parse_transcript_document

if TYPE_CHECKING:
    from .operator_api import StepOutcome

write_text_with_newline_style = _write_text_with_newline_style
_build_step_cli_deps = build_step_cli_deps


@dataclass(frozen=True)
class _ConventionalEnv:
    runtime_ctx: dict[str, Any]
    operator_config: Any
    config_sources: Any
    generation_runner: Any
    stream_state: dict[str, object]


def _derive_best_prefix_head_id(
    *,
    events: list[dict],
    normalized_transcript: str,
    session_path: str | Path | None = None,
    workdir: str | Path | None = None,
) -> str | None:
    if not normalized_transcript.strip():
        return None
    import toas.step as step_mod

    if not (nodes := step_mod.parse_transcript(normalized_transcript)):
        return None
    return select_best_prefix_head_id(
        events=events,
        turns=nodes,
        message_lineage_fn=message_lineage,
        session_path=session_path,
        workdir=workdir,
    )


def _make_preview_generation_fn(
    *,
    generation_runner: Any,
    opts: StepRunOptions,
    preview_state: dict[str, bool],
) -> Callable[[list[dict]], dict]:
    def _preview_generation(working: list[dict]) -> dict:
        preview_state["captured"] = True
        plan = generation_runner.prepare_request(working)
        request_payload: dict[str, Any] = {
            "phase": "infer",
            "model": generation_runner.invocation_port.model_name(plan.selected_settings),
            "provider": plan.selected_settings.llm_provider,
            "base_url": plan.selected_settings.llm_base_url,
            "transport_mode": plan.selected_settings.llm_transport_mode,
            "messages": plan.messages,
            "tool_acceptance": getattr(getattr(plan, "tool_policy", None), "acceptance", None),
            "effort_wire_outcome": getattr(plan.generation, "effort_outcome", "")
            or "suppressed (unset)",
            **(
                {}
                if (adv := getattr(plan, "native_tool_advertisement", None)) is None
                else {"native_tool_advertisement": adv}
            ),
            **(
                {}
                if (cont := getattr(plan.generation, "continuation", None)) is None
                else {"continuation": cont.audit_dict()}
            ),
        }
        if opts.preview.preview:
            print(
                preview_request_display(request_payload, pretty=opts.preview.preview_request_pretty)
            )
        if opts.preview.preview_response:
            response_node = (
                opts.generate(working)
                if opts.generate is not None
                else generation_runner.build_artifacts(
                    plan, generation_runner.execute_with_retry(plan, record_failures=False)
                )
            )
            projected = response_node.get("content", "")
            if (audit := response_node.get("_llm_call")) and projected != audit["response_content"]:
                print(
                    preview_request_display(
                        {
                            "response": {
                                "content": audit["response_content"],
                                "tool_calls": audit.get("response_tool_calls", []),
                            },
                            "projected_content": projected,
                        },
                        pretty=False,
                    )
                )
            else:
                print(projected)
        return {"role": "assistant", "content": ""}

    return _preview_generation


def _classify_ordinary_quiescence(
    append_set: list[dict],
    operator_config: Any,
) -> tuple[bool, bool]:
    from . import step as step_mod
    from .runtime.step_runtime import frontier_has_callable_intent

    if not append_set:
        return False, True
    last_node = append_set[-1]
    if last_node.get("role") == "assistant":
        has_callable = frontier_has_callable_intent(
            step_mod=step_mod,
            frontier=last_node,
            # Readiness depends on this assistant turn, not on the environment
            # of a previous or sibling run in the comparison log.
            working=[last_node],
            config=operator_config,
        )
        return has_callable, not has_callable
    if last_node.get("role") == "result":
        return False, False
    return False, True


def _build_ordinary_step_outcome(
    *,
    transcripts: tuple[str, str],
    results: tuple[list[dict], list[dict]],
    operator_config: Any,
    opts: StepRunOptions,
) -> StepOutcome:
    from .operator_api import StepOutcome

    step_error, grant_denial, command_decision_id = classify_step_error(results[0], results[1])
    has_executable, quiescent = _classify_ordinary_quiescence(results[0], operator_config)
    if (
        step_error is not None
        and step_error.recoverable
        and resolve_command_error_recovery_state(
            opts.command_error_feedback,
            opts.offline,
            getattr(getattr(operator_config, "runtime", None), "command_error_recovery", "offline"),
        )[1]
    ):
        step_error = None

    return StepOutcome(
        completed=step_error is None,
        quiescent=quiescent,
        has_executable_content=has_executable,
        stop_reason="blocked"
        if grant_denial is not None
        else ("error" if step_error is not None else ("quiescent" if quiescent else None)),
        turns_executed=1,
        error=step_error,
        rendered_text=transcripts[1],
        transcript=resolve_step_transcript(transcripts[0], results[0], transcripts[1]),
        grant_denial=grant_denial,
        command_decision_id=command_decision_id,
    )


def _prepare_conventional_env(
    deps: StepCliDeps,
    files: StateSessionFiles,
    events: list[dict],
    turns: list[dict],
    *,
    episode_closed: bool,
    opts: StepRunOptions,
) -> _ConventionalEnv:
    workdir = (
        Path(opts.target.pinned_workdir).resolve()
        if opts.target.policy_gated and opts.target.pinned_workdir
        else Path.cwd()
    )
    runtime_ctx = _build_runtime_context(
        events=events,
        normalized_transcript=files.normalized_transcript,
        session_path=files.session_path,
        workdir=workdir,
        ordinary_turns=None if episode_closed else turns,
        selected_head=(
            _derive_best_prefix_head_id(
                events=events,
                normalized_transcript=files.normalized_transcript,
                session_path=files.session_path,
                workdir=workdir,
            )
            if episode_closed
            else None
        ),
    )
    runtime_ctx["events"] = events
    step_lineage = runtime_ctx.get("lineage") or []
    try:
        operator_config, config_sources, generation_runner, stream_state = (
            _resolve_runtime_generation_context(
                deps=deps,
                events_path=files.events_path,
                events=[] if opts.target.policy_gated else events,
                head_id=None
                if opts.target.policy_gated
                else (step_lineage[-1].get("id") if step_lineage else None),
                lineage_ids=set()
                if opts.target.policy_gated
                else {e.get("id") for e in step_lineage if e.get("id")},
            )
        )
        opts.callbacks.apply_to_runner(generation_runner)
    except RuntimeError as exc:
        raise SystemExit(f"failed to resolve llm api key: {exc}") from exc

    opts.stream.apply_to_runner(generation_runner)
    runtime_ctx["file_config"] = getattr(generation_runner, "file_config", None)
    return _ConventionalEnv(
        runtime_ctx, operator_config, config_sources, generation_runner, stream_state
    )


def _run_conventional_step(
    deps: StepCliDeps,
    files: StateSessionFiles,
    events: list[dict],
    turns: list[dict],
    *,
    episode_closed: bool,
    opts: StepRunOptions,
) -> StepOutcome:
    env = _prepare_conventional_env(
        deps, files, events, turns, episode_closed=episode_closed, opts=opts
    )
    preview_state = {"captured": False}
    generation_fn = (
        _make_preview_generation_fn(
            generation_runner=env.generation_runner, opts=opts, preview_state=preview_state
        )
        if opts.preview.active
        else (opts.generate or env.generation_runner.generate)
    )
    step_kwargs = build_step_kwargs(
        deps=deps,
        runtime_ctx=env.runtime_ctx,
        operator_config=env.operator_config,
        config_sources=env.config_sources,
        generation_fn=generation_fn,
        options=opts,
    )
    recovery_active = resolve_command_error_recovery_state(
        opts.command_error_feedback,
        opts.offline,
        getattr(getattr(env.operator_config, "runtime", None), "command_error_recovery", "offline"),
    )[0]
    with (
        collect_result_spill_telemetry(),
        executable_grant_pause(opts.pause_on_grant_denial),
        tool_error_feedback_scope(recovery_active),
    ):
        append_set, stdout_set = deps.step_fn(
            files.normalized_transcript, env.runtime_ctx["log"], **step_kwargs
        )
    if opts.preview.active:
        if not preview_state["captured"]:
            print(
                preview_request_display(
                    {"phase": "no_inference", "status": "frontier_did_not_reach_model_inference"},
                    pretty=opts.preview.preview_request_pretty,
                )
            )
        from .operator_api import StepOutcome

        return StepOutcome(completed=False, quiescent=True, turns_executed=0)

    rendered = persist_step_outputs(
        StepPersistRequest(
            deps=deps,
            files=files,
            outputs=StepOutputs(append_set, stdout_set, env.stream_state, opts.callbacks),
            operator_config=env.operator_config,
            materialized_head_id=env.runtime_ctx["head_id"],
            materialized_lineage=env.runtime_ctx["lineage"],
            injected_control_command=opts.target.control,
            bind_parent=env.runtime_ctx["bind_parent"],
        )
    )
    return _build_ordinary_step_outcome(
        transcripts=(files.normalized_transcript, rendered),
        results=(append_set, stdout_set),
        operator_config=env.operator_config,
        opts=opts,
    )


def _run_main_transcript_step(
    deps: StepCliDeps,
    files: StateSessionFiles,
    events: list[dict],
    turns: list[dict],
    *,
    opts: StepRunOptions,
) -> Any:
    state_turn_indices = [
        index for index, turn in enumerate(turns) if turn.get("role") in {"state", "state-diff"}
    ]
    episode_closed = False
    if state_turn_indices:
        episode_closed = any(
            state_turn_indices[-1] in episode for episode in closed_state_episode_ranges(turns)
        )
        if not episode_closed:
            if opts.target.policy_gated:
                from .operator_api import StepError, StepOutcome

                msg = "policy-gated execution cannot run /state transcripts"
                return StepOutcome(
                    completed=False,
                    quiescent=True,
                    stop_reason="blocked",
                    error=StepError(msg, kind="authorization"),
                )
            if opts.preview.active:
                deps.ensure_file(files.events_path)
            if opts.pause_on_grant_denial:
                raise ValueError(
                    "pausing on an executable grant denial requires a conventional transcript"
                )
            with active_single_turn_ephemeral(True):
                return run_state_step(
                    StateStepRequest(
                        deps=deps,
                        files=files,
                        events=events,
                        preview=opts.preview,
                        callbacks=opts.callbacks,
                        stream=opts.stream,
                        generate_override=opts.generate,
                        infer_from=opts.target.infer_from,
                    ),
                    StateTurnHints(turns, state_turn_indices[-1]),
                )
    if opts.target.infer_from is not None:
        raise ValueError("--infer-from is only supported in state-oriented transcripts")
    return _run_conventional_step(
        deps, files, events, turns, episode_closed=episode_closed, opts=opts
    )


def _should_persist_session_update(opts: StepRunOptions) -> bool:
    if opts.target.persist_session_update is not None:
        return opts.target.persist_session_update
    return opts.target.session_text is None


def run_step(*, options: StepRunOptions | None = None, **kwargs: Any):
    """Run one CLI session step from grouped options or flat keyword arguments."""
    opts = StepRunOptions.from_kwargs(
        kwargs,
        base=options,
        generate_key="generate_override",
        allow_command_error_feedback=True,
    )
    deps = _build_step_cli_deps()
    events_path = deps.resolve_events_path()
    if not opts.preview.active:
        deps.ensure_file(events_path)
    events = ensure_message_graph_integrity(read_log(str(events_path)), source=str(events_path))
    resolved_session_path, submitted, normalized_transcript, session_newline = (
        _prepare_session_transcript(
            deps=deps,
            events=events,
            stdin_mode=opts.target.stdin_mode,
            control=opts.target.control,
            session_path=opts.target.session_path,
            session_text=opts.target.session_text,
        )
    )
    if opts.callbacks.on_submitted is not None:
        opts.callbacks.on_submitted(
            SavedTranscript(str(resolved_session_path.resolve()), submitted)
        )
    extracted_count, normalized_transcript = (
        (None, normalized_transcript)
        if opts.target.policy_gated
        else _extract_frontier_step_directive(normalized_transcript)
    )
    effective_max_turns = opts.max_turns if opts.max_turns is not None else (extracted_count or 1)
    if effective_max_turns > 1:
        from .operator_api import step_bounded

        return run_with_journal_record(
            events_path,
            resolved_session_path,
            record=not opts.preview.active,
            run_fn=lambda: step_bounded(
                options=replace(
                    opts,
                    max_turns=effective_max_turns,
                    command_error_feedback=None,
                    target=replace(
                        opts.target,
                        stdin_mode=False,
                        control=None,
                        session_path=str(resolved_session_path),
                        session_text=normalized_transcript,
                        persist_session_update=_should_persist_session_update(opts),
                    ),
                    callbacks=replace(opts.callbacks, on_submitted=None),
                ),
                run_step_fn=run_step,
            ),
        )

    files = StateSessionFiles(
        events_path,
        resolved_session_path,
        normalized_transcript,
        session_newline,
        allow_session_write=_should_persist_session_update(opts),
    )
    document = parse_transcript_document(normalized_transcript)
    if document.active_channel is not None:
        return run_active_channel_step(
            ChannelStepRequest(
                deps,
                files,
                events,
                document,
                opts.preview,
                opts.callbacks,
                opts.stream,
                opts.generate,
                preview_request_display,
            ),
            infer_from=opts.target.infer_from,
        )
    return _run_main_transcript_step(deps, files, events, document.main_turns, opts=opts)
