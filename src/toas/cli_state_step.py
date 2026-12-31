"""Typed, phase-decomposed CLI adapter for state-shaped stepping."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import cli_state_projection as proj
from .cli_state_input import (
    PendingShellApprovalRequest,
    approve_pending_shell_commands,
    close_state_episode_handoff,
    resolve_state_input_turns,
)
from .graph import read_log
from .operator_api import StepOutcome
from .runtime import state_step as state_step_mod
from .runtime import step_runtime as step_runtime_mod
from .runtime.delegated_skill_worker import delegation_runtime_context
from .runtime.executable_grants import ExecutableGrantPolicy, ExecutionSessionContext
from .runtime.model_targets import resolve_branch_native_lane
from .runtime.policy_edges import load_operator_config_for_workdir
from .runtime.policy_loader import resolve_executable_grant_policy
from .runtime.presentation_edges import preview_request_display
from .runtime.session_environment import active_config_environment
from .runtime.state_step import (
    ToolOutcomeError,
    _merge_patch,
    ensure_initial_state_snapshot,
    find_lineage_state_snapshot,
    find_state_turn_index_by_label,
    materialize_state_turns,
    observation_with_user_turns,
    parse_approve_directive,
    parse_done_directive,
    parse_infer_from_directive,
    parse_state_turn,
    parse_sync_directive,
    partition_state_transcript,
    pending_shell_commands,
    preview_state_request,
    reconcile_state_lineage,
    write_state_key_designations,
)
from .runtime.step_context_runtime import (
    build_runtime_context,
    pin_active_run_health_timing,
    resolve_runtime_generation_context,
)
from .runtime.step_options import (
    PreviewOptions,
    StateSessionFiles,
    StateStepRequest,
    StateTurnHints,
)
from .tools_cluster.registry import active_shell_sections_policy
from .tools_cluster.rendering import active_spill_policy, active_tool_visibility
from .transcript import parse_transcript

__all__ = ["StateSessionFiles", "StateStepRequest", "StateTurnHints", "run_state_step"]


@dataclass(frozen=True)
class _StatePartition:
    prefix_turns: list[dict]
    state_turn: dict
    suffix_turns: list[dict]
    turns: list[dict]
    state_index: int
    parsed_turn: dict


@dataclass(frozen=True)
class _ResolvedState:
    events: list[dict]
    reconciliation: Any
    state_message_id: str | None
    current_state: dict[str, Any]


@dataclass(frozen=True)
class _StateDirectives:
    cleaned_input_turns: list[dict]
    effective_infer_from: str | None
    approve_turn: dict | None
    directive_approve: bool


@dataclass(frozen=True)
class _StateRuntimeEnv:
    events: list[dict]
    runtime_ctx: dict[str, Any]
    state_lineage: list[dict]
    state_head_id: str | None
    state_lineage_ids: set[str]
    operator_config: Any
    session_context: ExecutionSessionContext | None = None
    approved: bool = False


@dataclass(frozen=True)
class _PreparedExecution:
    transcript: str
    cleaned_inputs: list[dict]
    cleaned_all: list[dict]
    observation: Any
    resolved: _ResolvedState
    preview_request: dict[str, Any] | None = None


def _partition_and_parse(transcript: str, hints: StateTurnHints) -> _StatePartition:
    if hints.turns is None or hints.state_index is None:
        prefix, state_turn, suffix = partition_state_transcript(transcript)
        turns = [*prefix, state_turn, *suffix]
        state_index = len(prefix)
    else:
        turns = hints.turns
        state_index = hints.state_index
        prefix = turns[:state_index]
        state_turn = turns[state_index]
        suffix = turns[state_index + 1 :]
    parsed = hints.parsed_turn if hints.parsed_turn is not None else parse_state_turn(state_turn)
    return _StatePartition(prefix, state_turn, suffix, turns, state_index, parsed)


def _reconcile_and_resolve_state(
    events_path: Path,
    events: list[dict],
    part: _StatePartition,
    preview: PreviewOptions,
    *,
    read_log_fn: Callable[[str], list[dict]],
) -> _ResolvedState:
    current_events = read_log_fn(str(events_path)) if events_path.exists() else events
    reconciliation = reconcile_state_lineage(
        events=current_events,
        transcript_turns=part.turns,
        state_index=part.state_index,
    )
    state_msg_id = reconciliation.state_message_id
    if not preview.active:
        events_path.parent.mkdir(parents=True, exist_ok=True)
        if not events_path.exists():
            events_path.touch()
        if reconciliation.unmaterialized_turns:
            materialized = materialize_state_turns(
                events_path=events_path,
                unmaterialized_turns=reconciliation.unmaterialized_turns,
                parent_id=reconciliation.parent_id,
            )
            if materialized:
                state_msg_id = materialized[-1]["id"]
                current_events = read_log_fn(str(events_path))
                events = current_events

    if part.parsed_turn["turn_type"] == "state":
        current_state = part.parsed_turn["state"]
        if not preview.active:
            ensure_initial_state_snapshot(events_path, part.parsed_turn, state_msg_id)
    else:
        snapshot_lineage = (
            (
                reconciliation.lineage
                if reconciliation.state_message_id is None
                else reconciliation.lineage[:-1]
            )
            if reconciliation.anchored_head_id is not None
            else reconciliation.lineage[: part.state_index]
        )
        snapshot = find_lineage_state_snapshot(
            events_path=events_path,
            events=current_events,
            lineage=snapshot_lineage,
        )
        if snapshot is None:
            raise ValueError("state-diff turn has no earlier accepted state snapshot")
        current_state = _merge_patch(snapshot["state"], part.parsed_turn["state_patch"])
    return _ResolvedState(events, reconciliation, state_msg_id, current_state)


def _parse_directives(
    part: _StatePartition, explicit_infer_from: str | None
) -> tuple[bool, _StateDirectives]:
    input_turns = [t for t in part.suffix_turns if t.get("role") in {"user", "control"}]
    directive_infer, cleaned = (
        parse_infer_from_directive(input_turns) if input_turns else (None, input_turns)
    )
    directive_sync, cleaned = parse_sync_directive(cleaned) if cleaned else (False, cleaned)
    approve_turn = next((t for t in input_turns if parse_approve_directive([t])[0]), None)
    directive_approve, cleaned = parse_approve_directive(cleaned) if cleaned else (False, cleaned)
    return directive_sync, _StateDirectives(
        cleaned, explicit_infer_from or directive_infer, approve_turn, directive_approve
    )


def _apply_sync_directive(events_path: Path, part: _StatePartition) -> None:
    all_state_turns = [
        t for t in [*part.prefix_turns, part.state_turn] if t.get("role") in {"state", "state-diff"}
    ]
    key_designations = {
        (parsed := parse_state_turn(st_turn))["handle"]: parsed["is_key"]
        for st_turn in all_state_turns
    }
    if all_state_turns:
        key_designations[parse_state_turn(all_state_turns[0])["handle"]] = True
    write_state_key_designations(events_path, key_designations)
    print(f"[OK] synchronized transcript state: {key_designations}")


def _preview_unresolved_intent(
    part: _StatePartition, cleaned_input_turns: list[dict], events: list[dict]
) -> StepOutcome | None:
    from . import step as step_mod

    if not cleaned_input_turns:
        return None
    head_id = part.prefix_turns[-1].get("id") if part.prefix_turns else None
    preview_config = load_operator_config_for_workdir(Path.cwd(), events=events, head_id=head_id)
    prefix_messages = [t for t in part.prefix_turns if t.get("role") not in {"state", "state-diff"}]
    if not step_runtime_mod.frontier_has_callable_intent(
        step_mod=step_mod,
        frontier=cleaned_input_turns[-1],
        working=[*prefix_messages, *cleaned_input_turns],
        config=preview_config,
    ):
        return None
    print(
        json.dumps(
            {
                "phase": "resolve_user_intent",
                "status": "input_turns_have_unresolved_executable_intent",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return StepOutcome(completed=False, quiescent=True, turns_executed=1)


def _run_preview_phase(
    req: StateStepRequest,
    part: _StatePartition,
    resolved: _ResolvedState,
    *,
    directives: _StateDirectives,
    observation: Any,
) -> tuple[dict[str, Any] | None, Any, bool]:
    unresolved = _preview_unresolved_intent(part, directives.cleaned_input_turns, resolved.events)
    if unresolved is not None:
        return None, unresolved, True
    cleaned_all = [*part.prefix_turns, part.state_turn, *(directives.cleaned_input_turns or [])]
    request = preview_state_request(
        events_path=req.files.events_path,
        state=resolved.current_state,
        observation=observation,
        instructions=part.parsed_turn.get("instructions"),
        protocol=part.parsed_turn.get("protocol"),
        session_text=req.files.normalized_transcript,
        infer_from=directives.effective_infer_from,
        transcript_turns=cleaned_all if directives.effective_infer_from else None,
        pending_tool_calls=[]
        if directives.cleaned_input_turns
        else part.parsed_turn.get("pending_tools"),
        state_message_id=resolved.state_message_id,
    )
    if request.get("phase") != "infer":
        print(preview_request_display(request, pretty=req.preview.preview_request_pretty))
        return request, None, True
    if req.preview.preview:
        print(preview_request_display(request, pretty=req.preview.preview_request_pretty))
    return request, None, not req.preview.preview_response


def _prepare_execution(
    req: StateStepRequest,
    part: _StatePartition,
    resolved: _ResolvedState,
    directives: _StateDirectives,
) -> tuple[_PreparedExecution | None, Any]:
    transcript = req.files.normalized_transcript
    cleaned_inputs = directives.cleaned_input_turns
    cleaned_all = [*part.prefix_turns, part.state_turn, *(cleaned_inputs or [])]
    if directives.effective_infer_from:
        find_state_turn_index_by_label(cleaned_all, directives.effective_infer_from)
    base_obs = part.parsed_turn.get("observation")
    observation = (
        observation_with_user_turns(base_obs, cleaned_inputs) if cleaned_inputs else base_obs
    )
    preview_request = None
    if req.preview.active:
        preview_request, early_outcome, done = _run_preview_phase(
            req,
            part,
            resolved,
            directives=directives,
            observation=observation,
        )
        if done:
            return None, early_outcome
    elif cleaned_inputs:
        transcript, cleaned_inputs, new_events, intent_resolved = resolve_state_input_turns(
            deps=req.deps,
            files=StateSessionFiles(
                req.files.events_path, req.files.session_path, transcript, req.files.session_newline
            ),
            prefix_turns=part.prefix_turns,
            state_turn=part.state_turn,
            input_turns=cleaned_inputs,
            callbacks=req.callbacks,
        )
        if intent_resolved:
            return None, None
        resolved = _ResolvedState(
            new_events, resolved.reconciliation, resolved.state_message_id, resolved.current_state
        )
        cleaned_all = [*part.prefix_turns, part.state_turn, *(cleaned_inputs or [])]
        observation = (
            observation_with_user_turns(base_obs, cleaned_inputs) if cleaned_inputs else base_obs
        )
    return _PreparedExecution(
        transcript, cleaned_inputs, cleaned_all, observation, resolved, preview_request
    ), None


def _build_runtime_env(
    req: StateStepRequest,
    part: _StatePartition,
    resolved: _ResolvedState,
    normalized_transcript: str,
) -> _StateRuntimeEnv:
    runtime_ctx = build_runtime_context(
        events=resolved.events,
        normalized_transcript=normalized_transcript,
        session_path=req.files.session_path,
        workdir=Path.cwd(),
    )
    state_lineage = (
        resolved.reconciliation.lineage[: part.state_index + 1]
        if resolved.reconciliation and resolved.reconciliation.lineage
        else (runtime_ctx.get("lineage") or [])
    )
    state_head_id = resolved.state_message_id or (
        state_lineage[-1].get("id") if state_lineage else None
    )
    state_lineage_ids = {eid for e in state_lineage if isinstance((eid := e.get("id")), str)}
    operator_config = load_operator_config_for_workdir(
        Path.cwd(), events=resolved.events, head_id=state_head_id, lineage_ids=state_lineage_ids
    )
    pin_active_run_health_timing(operator_config)
    session_context = ExecutionSessionContext(
        path=req.files.session_path.absolute(),
        turns=tuple((t["role"], t["content"]) for t in part.turns),
    )
    return _StateRuntimeEnv(
        events=resolved.events,
        runtime_ctx=runtime_ctx,
        state_lineage=state_lineage,
        state_head_id=state_head_id,
        state_lineage_ids=state_lineage_ids,
        operator_config=operator_config,
        session_context=session_context,
    )


def _make_generate_fn(req: StateStepRequest, env: _StateRuntimeEnv) -> Callable[..., dict]:
    generation_runner: Any = None

    def generate_state_packet(packet: dict, **kwargs: Any) -> dict:
        nonlocal generation_runner
        if req.generate_override is not None:
            try:
                return req.generate_override(packet, **kwargs)
            except TypeError:
                return req.generate_override(packet)
        if generation_runner is None:
            _, _, generation_runner, _ = resolve_runtime_generation_context(
                deps=req.deps,
                events_path=req.files.events_path,
                events=env.events,
                head_id=env.state_head_id,
                lineage_ids=env.state_lineage_ids,
            )
            req.callbacks.apply_to_runner(generation_runner)
            generation_runner.state_lineage = list(env.state_lineage)
            req.stream.apply_to_runner(generation_runner)
        try:
            return generation_runner.generate_state_packet(packet, **kwargs)
        except TypeError:
            return generation_runner.generate_state_packet(packet)

    return generate_state_packet


def _make_execute_call_fn(env: _StateRuntimeEnv) -> Callable[[dict], list[dict]]:
    from . import step as step_mod

    def execute_call(call: dict) -> list[dict]:
        executable_policy = (
            ExecutableGrantPolicy(default=True)
            if env.approved
            else resolve_executable_grant_policy(
                workspace_root=Path.cwd(), config=env.operator_config
            )
        )
        effective_config, _ = resolve_branch_native_lane(
            env.operator_config,
            working=env.state_lineage,
            events=env.events,
        )
        with (
            active_config_environment(env.operator_config.shell.environment),
            active_spill_policy(env.operator_config.spill),
            active_tool_visibility(capability=effective_config.capability_advertisement),
            active_shell_sections_policy(
                env.operator_config.shell.user_sections,
                env.operator_config.shell.assistant_sections,
                show_silent=env.operator_config.shell.show_silent,
            ),
            delegation_runtime_context(
                operator_config=env.operator_config, working=env.state_lineage, events=env.events
            ),
        ):
            results = step_mod._execute_plan(
                [call],
                origin_role="assistant",
                command_cwd=env.runtime_ctx["command_cwd"],
                workspace_mode=env.runtime_ctx["workspace_mode"],
                workspace_roots=env.runtime_ctx["workspace_roots"],
                env_modifiers=step_mod.resolve_effective_env_modifiers([]),
                shell_allowed_commands=step_mod.resolve_effective_shell_allowed(
                    env.state_lineage,
                    env.operator_config,
                    env.events,
                ),
                executable_grant_policy=executable_policy,
                session_context=env.session_context,
                assistant_timeout_s=env.operator_config.shell.assistant_timeout_s,
                assistant_timeout_source="default",
            )
        for result in results:
            payload = result.get("payload")
            if not isinstance(payload, dict):
                continue
            outcome = payload.get("outcome", payload.get("status"))
            if outcome in {"cancelled", "indeterminate"}:
                raise ToolOutcomeError(
                    str(outcome),
                    str(payload.get("summary", outcome)),
                    tool_name=payload.get("tool_name"),
                    traceback=payload.get("traceback"),
                )
            if payload.get("ok") is False:
                raise ToolOutcomeError(
                    "failed",
                    str(payload.get("summary", "tool call failed")),
                    tool_name=payload.get("tool_name"),
                    traceback=payload.get("traceback"),
                )
        return results

    return execute_call


def _persist_inferred_state(
    events_path: Path,
    part: _StatePartition,
    resolved: _ResolvedState,
    infer_payload: dict[str, Any],
) -> str:
    matched_through = max(resolved.reconciliation.lcp, part.state_index + 1)
    parent_id = (
        resolved.reconciliation.lineage[resolved.reconciliation.lcp - 1]["id"]
        if resolved.reconciliation.lcp > part.state_index + 1
        else resolved.state_message_id
    )
    generated_turns = parse_transcript(proj.render_inferred_state(part.parsed_turn, infer_payload))
    if prose := infer_payload.get("prose"):
        generated_turns.insert(0, {"role": "assistant", "content": prose})
    written = materialize_state_turns(
        events_path=events_path,
        unmaterialized_turns=[*part.turns[matched_through:], *generated_turns],
        parent_id=parent_id,
    )
    return written[-1]["id"]


def _maybe_approve_pending(
    req: StateStepRequest,
    part: _StatePartition,
    resolved: _ResolvedState,
    *,
    directives: _StateDirectives,
    env: _StateRuntimeEnv,
) -> tuple[_StateRuntimeEnv, Any]:
    from . import step as step_mod

    if not (
        directives.directive_approve
        and directives.approve_turn is not None
        and not directives.cleaned_input_turns
        and part.parsed_turn.get("pending_tools")
        and directives.effective_infer_from is None
        and not req.preview.active
    ):
        return env, None
    events, state_lineage, approval_grants = approve_pending_shell_commands(
        PendingShellApprovalRequest(
            req.files.events_path,
            env.events,
            directives.approve_turn,
            part.parsed_turn.get("pending_tools"),
            env.state_lineage,
            env.operator_config,
            resolved.state_message_id,
            step_mod.resolve_effective_shell_allowed,
            pending_shell_commands,
        )
    )
    return replace(env, events=events, state_lineage=state_lineage, approved=True), approval_grants


def run_state_step(req: StateStepRequest, hints: StateTurnHints | None = None) -> Any:
    """Adapt a typed state transcript to the independent state-step runtime."""
    part = _partition_and_parse(req.files.normalized_transcript, hints or StateTurnHints())
    if parse_done_directive(part.suffix_turns)[0]:
        return close_state_episode_handoff(
            req,
            turns=part.turns,
            state_index=part.state_index,
            parsed_turn=part.parsed_turn,
        )

    resolved = _reconcile_and_resolve_state(
        req.files.events_path,
        req.events,
        part,
        req.preview,
        read_log_fn=read_log,
    )
    directive_sync, directives = _parse_directives(part, req.infer_from)
    if directive_sync:
        _apply_sync_directive(req.files.events_path, part)
        return None

    prepared, early = _prepare_execution(req, part, resolved, directives)
    if prepared is None:
        return early

    env = _build_runtime_env(req, part, prepared.resolved, prepared.transcript)
    env, approval_grants = _maybe_approve_pending(
        req, part, prepared.resolved, directives=directives, env=env
    )
    generate_fn = _make_generate_fn(req, env)
    if req.preview.preview_response:
        assert prepared.preview_request is not None
        return proj.emit_preview_response(
            req.files.events_path, prepared.preview_request, req.callbacks, generate_fn
        )

    try:
        result = state_step_mod.step_state(
            events_path=req.files.events_path,
            state=prepared.resolved.current_state,
            observation=prepared.observation,
            instructions=part.parsed_turn.get("instructions"),
            protocol=part.parsed_turn.get("protocol"),
            session_text=prepared.transcript,
            pending_tool_calls=[]
            if prepared.cleaned_inputs
            else part.parsed_turn.get("pending_tools"),
            continue_on_error=bool(part.parsed_turn.get("continue_on_error", False)),
            reopen_terminal=bool(prepared.cleaned_inputs),
            generate=generate_fn,
            execute_call=_make_execute_call_fn(env),
            message_id=None,
            resolve_infer_message_id=lambda payload: _persist_inferred_state(
                req.files.events_path,
                part,
                prepared.resolved,
                payload,
            ),
            state_message_id=prepared.resolved.state_message_id,
            infer_from=directives.effective_infer_from,
            transcript_turns=prepared.cleaned_all if directives.effective_infer_from else None,
            on_delta=req.callbacks.on_llm_answer_delta,
            on_reasoning_delta=req.callbacks.on_llm_reasoning_delta,
            on_prompt_progress=req.callbacks.on_llm_prompt_progress,
        )
    except ValueError as exc:
        proj.emit_state_error(prepared.transcript, exc, req.callbacks)
        raise

    if result["phase"] == "infer":
        return proj.emit_inferred_state(
            prepared.transcript, part.parsed_turn, result, req.callbacks
        )
    return proj.emit_batch_or_terminal(prepared.transcript, result, approval_grants, req.callbacks)
