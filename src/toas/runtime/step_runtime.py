"""Single-pass step orchestration over transcript alignment, branch replay, and frontier execution."""

from __future__ import annotations

import importlib
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import OperatorConfig, config_from_discovered_paths
from ..prompts import PromptRenderOptions
from ..tools_cluster.registry import active_shell_sections_policy
from . import frontier_consequences
from .branch_declarations import (
    branch_command_context_from_direct_declarations,
    branch_config_from_direct_declarations,
    requires_execution_evidence,
)
from .environment_policy import EnvironmentPolicy, active_environment_policy, active_provenance_env
from .executable_grants import ExecutionSessionContext
from .frontier_intents import (
    FrontierAnalysis,
    FrontierIntents,
    analyze_frontier_intents,
    frontier_callable_near_miss_error,
    frontier_has_callable_intent,
)
from .frontier_plan_execution import (
    CommandWorkspaceState,
    FrontierRunEnv,
    PlanCallContext,
    make_assistant_tool_error_node,
)
from .model_targets import resolve_branch_native_lane
from .operator_command_workspace import reduce_workspace_scope
from .policy import session_shell_grant_edit
from .result_nodes import make_result_node
from .session_environment import (
    MissingEnvironment,
    active_session_environment,
    resolve_effective_environment_policy,
)
from .step_context_runtime import pin_active_run_health_timing
from .step_options import StepRuntimeOptions
from .step_telemetry import decorate_result_telemetry, decorate_user_telemetry
from .transcript_reconciliation import append_frontier_debug, build_run_step_frontier_context

__all__ = [
    "CommandWorkspaceState",
    "FrontierAnalysis",
    "FrontierIntents",
    "FrontierRunEnv",
    "PlanCallContext",
    "StepRuntimeOptions",
    "analyze_frontier_intents",
    "frontier_has_callable_intent",
    "run_step",
]


@dataclass(frozen=True)
class _BranchRuntimeState:
    config: OperatorConfig
    config_sources: dict[str, str] | None
    durable_events: list[dict]
    workspace: CommandWorkspaceState
    generate: Any
    execute: Any


def _provenance_env_for_working(
    working: list[dict],
    *,
    session_path: Path | None,
    events_path: Path | None = None,
) -> dict[str, str]:
    env: dict[str, str] = {}
    head = next(
        (node for node in reversed(working) if isinstance(node.get("id"), str) and node["id"]), None
    )
    if head is not None:
        env["TOAS_HEAD_MESSAGE_ID"] = head["id"]
        turn_id = head.get("turn_id")
        if isinstance(turn_id, str) and turn_id.strip():
            env["TOAS_TURN_ID"] = turn_id.strip()
    if session_path is not None:
        env["TOAS_SESSION_PATH"] = str(session_path.absolute())
    if events_path is not None:
        env["TOAS_EVENTS_PATH"] = str(events_path.absolute())
    return env


def _build_bootstrap_node(*, step_mod, config) -> dict:
    bootstrap_content = step_mod.load_prompt_ref(
        config.session.bootstrap_prompt_ref,
        mode=config.prompt.mode,
        constraints=list(config.prompt.constraints),
        options=PromptRenderOptions.from_config(
            config,
            policy=step_mod.generation_policy_from_config(config),
            shell_allowed_commands=step_mod.resolve_effective_shell_allowed([], config),
        ),
    )
    return {
        "role": "user",
        "content": bootstrap_content,
        "provenance": {"source": "bootstrap_seed"},
    }


def _bootstrap_seed_consequences(*, step_mod, config) -> tuple[list[dict], list[dict]]:
    bootstrap_node = _build_bootstrap_node(step_mod=step_mod, config=config)
    next_user_slot = {"role": "user", "content": "", "provenance": {"source": "bootstrap_seed"}}
    return [bootstrap_node], [bootstrap_node, next_user_slot]


def _filter_rewrite_events(
    durable_events: list[dict], working: list[dict], *, is_rewrite: bool
) -> list[dict]:
    if not is_rewrite:
        return durable_events
    branch_source_ids = {
        node["id"] for node in working[:-1] if requires_execution_evidence(node) and "id" in node
    }
    if not branch_source_ids:
        return durable_events
    return [
        event
        for event in durable_events
        if (
            event.get("kind") not in {"policy_override", "config_override", "shell_scope_grant"}
            or session_shell_grant_edit(event)
            or event.get("related_to") in branch_source_ids
        )
    ]


def _resolve_branch_workspace(
    *, working: list[dict], durable_events: list[dict], ws_opts, is_rewrite: bool
) -> CommandWorkspaceState:
    default_roots = ws_opts.workspace_roots or [str(Path.cwd().resolve())]
    workspace_mode, workspace_roots, _ = reduce_workspace_scope(
        working=working,
        baseline_mode="strict" if is_rewrite else ws_opts.workspace_mode,
        baseline_roots=[str(Path.cwd().resolve())] if is_rewrite else default_roots,
        events=durable_events,
    )
    command_cwd, previous_command_cwd, _ = branch_command_context_from_direct_declarations(
        working=working,
        command_cwd=str(Path.cwd().resolve()) if is_rewrite else ws_opts.command_cwd,
        previous_command_cwd=None if is_rewrite else ws_opts.previous_command_cwd,
        workspace_mode=workspace_mode,
        workspace_roots=workspace_roots,
        events=durable_events,
    )
    return CommandWorkspaceState(
        command_cwd=command_cwd,
        previous_command_cwd=previous_command_cwd,
        workspace_mode=workspace_mode,
        workspace_roots=workspace_roots,
    )


def _resolve_policy_gated_branch_state(
    *, handoff, opts: StepRuntimeOptions
) -> tuple[CommandWorkspaceState, OperatorConfig, dict[str, str] | None]:
    pinned_root = str(Path(opts.workspace.pinned_workdir or opts.workspace.command_cwd).resolve())
    baseline_config = opts.config_state.file_config or config_from_discovered_paths(
        workdir=Path(pinned_root)
    )
    workspace = CommandWorkspaceState(
        command_cwd=pinned_root,
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[pinned_root],
        policy_gated=True,
        pinned_workdir=pinned_root,
    )
    config, config_sources = resolve_branch_native_lane(
        baseline_config,
        working=handoff.working_for_frontier,
        events=[],
        settings_sources=opts.config_state.config_sources,
    )
    return workspace, config, config_sources


def _resolve_branch_runtime_state(
    *,
    step_mod,
    handoff,
    log: list[dict],
    opts: StepRuntimeOptions,
) -> _BranchRuntimeState:
    durable_events = list(opts.session.events if opts.session.events is not None else log)
    baseline_config = opts.config_state.file_config or config_from_discovered_paths(
        workdir=Path(opts.workspace.command_cwd).expanduser().resolve()
    )
    session_context = (
        ExecutionSessionContext(
            path=opts.session.session_path.absolute(),
            turns=tuple((turn["role"], turn["content"]) for turn in handoff.submitted_turns),
        )
        if opts.session.session_path is not None
        else None
    )
    if opts.workspace.policy_gated:
        workspace, config, config_sources = _resolve_policy_gated_branch_state(
            handoff=handoff, opts=opts
        )
    else:
        is_rewrite = handoff.lcp_index < len(log) - handoff.bind_index
        branch_config, branch_config_present = branch_config_from_direct_declarations(
            step_mod=step_mod,
            working=handoff.working_for_frontier,
            baseline_config=baseline_config,
            events=durable_events,
        )
        workspace = _resolve_branch_workspace(
            working=handoff.working_for_frontier,
            durable_events=durable_events,
            ws_opts=opts.workspace,
            is_rewrite=is_rewrite,
        )
        config, config_sources = resolve_branch_native_lane(
            branch_config
            if is_rewrite or branch_config_present
            else (opts.config_state.config or OperatorConfig()),
            working=handoff.working_for_frontier,
            events=durable_events,
            settings_sources=opts.config_state.config_sources,
        )
        # Keep command inspection and execution on the same reconstructed branch.
        durable_events = _filter_rewrite_events(
            durable_events, handoff.working_for_frontier, is_rewrite=is_rewrite
        )
    generate, execute = frontier_consequences.resolve_execution_dependencies(
        FrontierRunEnv(
            step_mod=step_mod,
            config=config,
            events=durable_events,
            execute=opts.execute,
            generate=opts.generate,
            config_sources=config_sources,
            workspace=workspace,
        ),
        session_context=session_context,
        stream_stdout_enabled=opts.stream_stdout_enabled,
    )
    return _BranchRuntimeState(
        config=config,
        config_sources=config_sources,
        durable_events=durable_events,
        workspace=workspace,
        generate=generate,
        execute=execute,
    )


def _emit_marker_decorations(handoff_new: list[dict], callback) -> None:
    if callback is None:
        return
    markers = [
        {"role": n["role"], "marker": n["marker"], "content": n.get("content", "")}
        for n in handoff_new
        if n.get("role") == "user" and isinstance(n.get("marker"), str)
    ]
    if markers:
        callback(markers)


def _raise_if_callable_unfulfilled(
    *, analysis: FrontierAnalysis, consequences: list[dict], handoff, log: list[dict], preview: bool
) -> None:
    if not (analysis.has_callable_intent and not consequences and not preview):
        return
    frontier = handoff.frontier
    append_frontier_debug(
        {
            "phase": "run_step_callable_guard",
            "error": "callable frontier produced no consequences",
            "frontier_role": frontier.get("role") if isinstance(frontier, dict) else None,
            "frontier_preview": (
                str(frontier.get("content", ""))[:160]
                if isinstance(frontier, dict) and frontier.get("content")
                else None
            ),
            "log_len": len(log),
            "working_len": len(handoff.working_for_frontier),
            "lcp_index": handoff.lcp_index,
        }
    )
    raise RuntimeError("callable frontier produced no consequences")


def _effective_step_env_policy(
    working: list[dict], state: _BranchRuntimeState
) -> EnvironmentPolicy:
    return resolve_effective_environment_policy(
        working, state.config.shell.environment, config_sources=state.config_sources
    )[0]


def _policy_gated_unaligned_assistant_consequences(
    handoff, *, policy_gated: bool
) -> list[dict] | None:
    if not (
        policy_gated
        and isinstance(handoff.frontier, dict)
        and handoff.frontier.get("role") == "assistant"
        and any(node is handoff.frontier for node in handoff.new_from_transcript)
    ):
        return None
    msg = "policy-gated execution cannot run unaligned or edited assistant plans"
    return [
        make_result_node(
            f"[ERROR] authorization: {msg}",
            origin_role="assistant",
            origin_kind="tool_call",
            payload={
                "ok": False,
                "failure_kind": "authorization",
                "outcome": "blocked",
                "error": msg,
            },
        )
    ]


def run_step(
    transcript: str,
    log: list[dict],
    *,
    options: StepRuntimeOptions | None = None,
    **kwargs: Any,
):
    """Reconcile transcript against durable log and execute one frontier step."""
    opts = StepRuntimeOptions.from_kwargs(kwargs, base=options)
    step_mod = importlib.import_module("toas.step")
    handoff = build_run_step_frontier_context(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        bind_index=opts.session.bind_index,
    )
    state = _resolve_branch_runtime_state(step_mod=step_mod, handoff=handoff, log=log, opts=opts)
    pin_active_run_health_timing(state.config)
    if not handoff.working_for_frontier and state.config.session.bootstrap_prompt_ref:
        return _bootstrap_seed_consequences(step_mod=step_mod, config=state.config)

    handoff_new = decorate_user_telemetry(
        new_from_transcript=handoff.new_from_transcript,
        working=handoff.working_for_frontier,
        events=state.durable_events,
        config=state.config,
    )
    if (
        blocked := _policy_gated_unaligned_assistant_consequences(
            handoff, policy_gated=opts.workspace.policy_gated
        )
    ) is not None:
        return handoff_new + blocked, blocked
    _emit_marker_decorations(handoff_new, opts.on_marker_decorations)
    with (
        nullcontext()
        if opts.workspace.policy_gated
        else active_session_environment(
            state.durable_events, opts.session.session_path, handoff_new
        )
    ):
        try:
            analysis = analyze_frontier_intents(
                step_mod=step_mod,
                frontier=handoff.frontier,
                working=handoff.working_for_frontier,
                config=state.config,
                stream_stdout_enabled=opts.stream_stdout_enabled,
            )
        except MissingEnvironment as exc:
            consequences = [
                make_assistant_tool_error_node(f"[ERROR] /env: {exc}", origin_role="user")
            ]
            return handoff_new + consequences, consequences
        near_miss_error = frontier_callable_near_miss_error(
            step_mod=step_mod, frontier=handoff.frontier, config=state.config
        )
        if near_miss_error and not analysis.has_callable_intent:
            consequences = decorate_result_telemetry(
                new_from_transcript=handoff_new,
                consequences=[
                    make_assistant_tool_error_node(
                        near_miss_error,
                        origin_role=handoff.frontier["role"]
                        if isinstance(handoff.frontier, dict)
                        else "user",
                    )
                ],
                frontier=handoff.frontier,
                working=handoff.working_for_frontier,
                events=state.durable_events,
                config=state.config,
            )
            return handoff_new + consequences, consequences

        with (
            active_provenance_env(
                _provenance_env_for_working(
                    log[handoff.bind_index : handoff.bind_index + handoff.lcp_index],
                    session_path=opts.session.session_path,
                    events_path=opts.session.events_path,
                )
            ),
            active_environment_policy(
                state.config.shell.environment
                if opts.workspace.policy_gated
                else _effective_step_env_policy(handoff.working_for_frontier, state)
            ),
            active_shell_sections_policy(
                state.config.shell.user_sections,
                state.config.shell.assistant_sections,
                show_silent=state.config.shell.show_silent,
            ),
        ):
            consequences, _should_return_early = (
                frontier_consequences.execute_frontier_consequences(
                    FrontierRunEnv(
                        step_mod=step_mod,
                        events=state.durable_events,
                        working=handoff.working_for_frontier,
                        transcript=transcript,
                        execute=state.execute,
                        generate=state.generate,
                        config=state.config,
                        config_sources=state.config_sources,
                        workspace=state.workspace,
                    ),
                    analysis=analysis,
                    stream_stdout_enabled=opts.stream_stdout_enabled,
                    preview=opts.preview,
                )
            )
    _raise_if_callable_unfulfilled(
        analysis=analysis, consequences=consequences, handoff=handoff, log=log, preview=opts.preview
    )
    consequences = decorate_result_telemetry(
        new_from_transcript=handoff_new,
        consequences=consequences,
        frontier=handoff.frontier,
        working=handoff.working_for_frontier,
        events=state.durable_events,
        config=state.config,
    )
    return handoff_new + consequences, consequences
