"""CLI helpers for state-episode input turns, approvals, and handoff closure."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .graph import read_log, write_message_events, write_policy_override_record
from .operator_api import StepOutcome
from .runtime.rendering_edges import render_transcript_blocks
from .runtime.state_step import (
    close_state_episode,
    materialize_state_turns,
    partition_state_transcript,
    reconcile_state_lineage,
)
from .runtime.step_context_runtime import build_runtime_context, resolve_runtime_generation_context
from .runtime.step_options import (
    StateSessionFiles,
    StateStepRequest,
    StepOutputs,
    StepPersistRequest,
    StreamCallbacks,
)
from .runtime.step_result_runtime import build_step_kwargs, persist_step_outputs
from .shell_grants import shell_command_allowed
from .tools_cluster.rendering import collect_result_spill_telemetry
from .transcript import extract_transcript_title, parse_transcript, render_transcript


@dataclass(frozen=True)
class PendingShellApprovalRequest:
    """Inputs needed to materialize a /approve turn and attach session shell grants."""

    events_path: Path
    events: list[dict]
    approve_turn: dict
    pending_tools: list[dict] | None
    state_lineage: list[dict]
    operator_config: Any
    current_state_message_id: str | None
    resolve_allowed_fn: Callable[..., tuple[str, ...]]
    pending_cmds_fn: Callable[[list[dict] | None], tuple[str, ...]]


@dataclass(frozen=True)
class _InputRuntimePlan:
    ordinary_transcript: str
    events: list[dict]
    runtime_ctx: dict[str, Any]
    operator_config: Any
    config_sources: Any
    generation_runner: Any
    stream_state: dict[str, object]


def state_input_is_result_only(turn: dict) -> bool:
    """Return True when a turn is a projected RESULT block without authored shell intent."""
    content = turn.get("content", "").lstrip()
    if not content.startswith(("## RESULT", "### RESULT")):
        return False
    # RESULT is a heading within the USER turn. A final shell prompt is
    # still authored intent and goes through the ordinary frontier checks.
    tail = content.rstrip().rsplit("\n", 1)[-1]
    return turn.get("role") != "user" or not tail.startswith("$ ")


def _reconcile_input_turns(
    files: StateSessionFiles,
    prefix_turns: list[dict] | None,
    state_turn: dict | None,
    input_turns: list[dict] | None,
) -> tuple[list[dict], dict, list[dict]]:
    if prefix_turns is None or state_turn is None or input_turns is None:
        p_turns, s_turn, suf_turns = partition_state_transcript(files.normalized_transcript)
        prefix_turns = prefix_turns if prefix_turns is not None else p_turns
        state_turn = state_turn if state_turn is not None else s_turn
        if input_turns is None:
            input_turns = [turn for turn in suf_turns if turn.get("role") in {"user", "control"}]
    resolved_inputs = [dict(turn) for turn in input_turns]
    if resolved_inputs and files.events_path.exists() and state_turn and "role" in state_turn:
        reconciliation = reconcile_state_lineage(
            events=read_log(str(files.events_path)),
            transcript_turns=[*prefix_turns, state_turn],
            state_index=len(prefix_turns),
        )
        if reconciliation.unmaterialized_turns:
            materialize_state_turns(
                events_path=files.events_path,
                unmaterialized_turns=reconciliation.unmaterialized_turns,
                parent_id=reconciliation.parent_id,
            )
    return prefix_turns, state_turn, resolved_inputs


def _prepare_input_runtime(
    deps: Any,
    files: StateSessionFiles,
    step_working: list[dict],
) -> _InputRuntimePlan:
    ordinary_transcript = render_transcript(
        step_working,
        spaced=True,
        title=extract_transcript_title(files.normalized_transcript),
    )
    events = read_log(str(files.events_path))
    runtime_ctx = build_runtime_context(
        events=events,
        normalized_transcript=ordinary_transcript,
        session_path=files.session_path,
        workdir=Path.cwd(),
    )
    runtime_ctx["events"] = events
    state_lineage = runtime_ctx.get("lineage") or []
    state_head_id = state_lineage[-1].get("id") if state_lineage else None
    state_lineage_ids = {
        eid for event in state_lineage if isinstance((eid := event.get("id")), str)
    }
    operator_config, config_sources, generation_runner, stream_state = (
        resolve_runtime_generation_context(
            deps=deps,
            events_path=files.events_path,
            events=events,
            head_id=state_head_id,
            lineage_ids=state_lineage_ids,
        )
    )
    runtime_ctx["file_config"] = getattr(generation_runner, "file_config", None)
    if isinstance(stream_state, dict):
        stream_state.setdefault("enabled", False)
        stream_state.setdefault("emitted", False)
        stream_state.setdefault("ends_with_newline", True)
    return _InputRuntimePlan(
        ordinary_transcript,
        events,
        runtime_ctx,
        operator_config,
        config_sources,
        generation_runner,
        stream_state,
    )


def _run_callable_state_input(
    deps: Any,
    files: StateSessionFiles,
    prefix_and_state: list[dict],
    resolved_inputs: list[dict],
    *,
    callbacks: StreamCallbacks,
) -> tuple[list[dict], list[dict], bool]:
    from . import step as step_mod
    from .runtime.step_runtime import _frontier_has_callable_intent

    # Earlier USER and CONTROL turns provide context. Only the active turn
    # can select an ordinary command during this step.
    step_working = [
        *prefix_and_state,
        *(t for t in resolved_inputs[:-1] if not state_input_is_result_only(t)),
        resolved_inputs[-1],
    ]
    plan = _prepare_input_runtime(deps, files, step_working)
    if not _frontier_has_callable_intent(
        step_mod=step_mod,
        frontier=resolved_inputs[-1],
        working=step_working,
        config=plan.operator_config,
    ):
        return [], plan.events, False

    step_kwargs = build_step_kwargs(
        deps=deps,
        runtime_ctx=plan.runtime_ctx,
        operator_config=plan.operator_config,
        config_sources=plan.config_sources,
        generation_fn=getattr(plan.generation_runner, "generate", None),
    )
    with collect_result_spill_telemetry():
        append_set, stdout_set = deps.step_fn(
            plan.ordinary_transcript, plan.runtime_ctx["log"], **step_kwargs
        )
    if append_set or stdout_set:
        persist_step_outputs(
            StepPersistRequest(
                deps=deps,
                files=StateSessionFiles(
                    files.events_path,
                    files.session_path,
                    plan.ordinary_transcript,
                    files.session_newline,
                ),
                outputs=StepOutputs(append_set, stdout_set, plan.stream_state, callbacks),
                operator_config=plan.operator_config,
                materialized_head_id=plan.runtime_ctx["head_id"],
                materialized_lineage=plan.runtime_ctx["lineage"],
                writeback_transcript=files.normalized_transcript,
            )
        )
    return [node for node in append_set if node.get("role") == "result"], plan.events, True


def resolve_state_input_turns(
    *,
    deps: Any,
    files: StateSessionFiles,
    prefix_turns: list[dict] | None = None,
    state_turn: dict | None = None,
    input_turns: list[dict] | None = None,
    callbacks: StreamCallbacks | None = None,
) -> tuple[str, list[dict], list[dict], bool]:
    """Resolve appended USER/CONTROL turns through the ordinary step runtime."""
    p_turns, s_turn, resolved_inputs = _reconcile_input_turns(
        files, prefix_turns, state_turn, input_turns
    )
    if not resolved_inputs:
        return files.normalized_transcript, resolved_inputs, read_log(str(files.events_path)), False

    prefix_and_state = [*p_turns, s_turn] if s_turn and "role" in s_turn else list(p_turns)
    result_nodes, events, resolved = _run_callable_state_input(
        deps,
        files,
        prefix_and_state,
        resolved_inputs,
        callbacks=callbacks or StreamCallbacks(),
    )
    if not resolved:
        return files.normalized_transcript, resolved_inputs, events, False

    normalized_transcript = files.normalized_transcript
    if result_nodes:
        resolved_inputs.extend(parse_transcript(render_transcript_blocks(result_nodes)))
        normalized_transcript = render_transcript(
            [*p_turns, s_turn, *resolved_inputs],
            spaced=True,
            title=extract_transcript_title(files.normalized_transcript),
        )
    return normalized_transcript, resolved_inputs, read_log(str(files.events_path)), True


def approve_pending_shell_commands(
    req: PendingShellApprovalRequest,
) -> tuple[list[dict], list[dict], tuple[str, ...]]:
    """Materialize /approve turn and attach session shell grants to that turn."""
    requested = req.pending_cmds_fn(req.pending_tools)
    allowed = set(req.resolve_allowed_fn(req.state_lineage, req.operator_config, req.events))
    missing = tuple(
        cmd
        for cmd in requested
        if cmd not in allowed
        and (cmd.startswith("glob:") or not shell_command_allowed(cmd, allowed))
    )
    if not missing:
        return req.events, req.state_lineage, missing
    materialized = write_message_events(
        str(req.events_path),
        [
            {
                "role": req.approve_turn.get("role", "control"),
                "content": str(req.approve_turn.get("content", "/approve")),
                "parent": req.current_state_message_id,
            }
        ],
    )
    approve_node = materialized[-1]
    write_policy_override_record(
        str(req.events_path),
        key="shell.allowed_commands",
        scope="session",
        action="add",
        value=missing,
        source_message_id=approve_node["id"],
    )
    return read_log(str(req.events_path)), [*req.state_lineage, approve_node], missing


def close_state_episode_handoff(
    req: StateStepRequest,
    *,
    turns: list[dict[str, Any]],
    state_index: int,
    parsed_turn: dict,
) -> StepOutcome:
    """Emit the state runtime's handoff through the step projection."""
    handoff_body = close_state_episode(
        events_path=req.files.events_path,
        turns=turns,
        state_index=state_index,
        parsed_turn=parsed_turn,
        preview=req.preview.active,
    )
    rendered_handoff = f"## TOAS:ASSISTANT\n\n{handoff_body}\n"
    prefix = (
        ""
        if not req.files.normalized_transcript or req.files.normalized_transcript.endswith("\n\n")
        else "\n"
    )
    output_chunk = prefix + rendered_handoff
    if req.callbacks.on_projection_delta is not None:
        req.callbacks.on_projection_delta(output_chunk)
    else:
        print(output_chunk, end="")
        sys.stdout.flush()
    return StepOutcome(
        completed=True,
        quiescent=True,
        has_executable_content=False,
        stop_reason="quiescent",
        turns_executed=1,
        rendered_text=output_chunk,
        transcript=req.files.normalized_transcript + prefix + rendered_handoff,
    )
