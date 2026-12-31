"""User and control frontier candidate execution and mixed-turn recovery."""

from __future__ import annotations

from dataclasses import replace

from ..graph_message_edges import POLICY_OVERLAY_RE
from ..tools_cluster.rendering import active_spill_policy, active_tool_visibility
from .delegation_guard import current_approved_policy_gated_decision
from .environment_policy import (
    EnvironmentPolicy,
    active_environment_policy,
    current_environment_policy,
)
from .frontier_intents import FrontierIntents
from .frontier_plan_execution import (
    FrontierRunEnv,
    PlanCallContext,
    append_candidate_nodes,
    build_plan_recovery_consequence,
)
from .intent_arbitration_edges import select_user_intent_candidates
from .model_targets import resolve_route_native_lane_for_config
from .operator_command_registry import get_default_operator_command_registry
from .plan_recovery_projection import pending_retry, render_mixed_turn_retry_content
from .result_nodes import make_result_node
from .session_environment import resolve_effective_environment_policy
from .source_reference_operations import run_materialized_reference
from .source_selection import materialized_reference
from .step_context_runtime import apply_emitted_config_updates
from .step_result_runtime import is_completed_shell_result, output_blocked


def _run_operator_candidate(
    env: FrontierRunEnv,
    *,
    candidate: dict,
    frontier: dict,
    record_execution: bool,
) -> tuple[list[dict], dict, bool]:
    frontier_content = frontier.get("content", "")
    position = candidate.get("position")
    if position is not None and any(
        overlay.start() < position < overlay.end()
        for overlay in POLICY_OVERLAY_RE.finditer(frontier_content)
    ):
        candidate = {**candidate, "policy_overlay": True}
        record_execution = True
    command, args = candidate["value"]
    try:
        nodes = env.step_mod._execute_operator_command(
            command,
            args,
            execute=env.execute,
            generate=env.generate,
            events=env.events,
            working=env.working,
            transcript=env.transcript,
            command_cwd=env.workspace.command_cwd,
            previous_command_cwd=env.workspace.previous_command_cwd,
            workspace_mode=env.workspace.workspace_mode,
            workspace_roots=env.workspace.workspace_roots,
            config=env.config,
            config_sources=env.config_sources,
        )
    except (RuntimeError, ValueError) as exc:
        nodes = [
            make_result_node(
                f"[ERROR] /{command}: {exc}",
                origin_role=frontier["role"],
                origin_kind="slash_command",
            )
        ]
    return nodes, candidate, record_execution


def _run_shell_candidate(
    env: FrontierRunEnv, *, candidate: dict, frontier: dict, intents: FrontierIntents
) -> list[dict]:
    try:
        return env.step_mod._execute_user_shell(
            candidate["value"],
            shell_script=True,
            origin_role=frontier["role"],
            base_cwd=env.workspace.command_cwd,
            env_modifiers=intents.env_modifiers,
            stream_stdout_enabled=intents.stream_stdout_enabled,
        )
    except RuntimeError as exc:
        detail = str(exc)
        return [
            make_result_node(
                f"[ERROR] exec: {detail}",
                origin_role=frontier["role"],
                origin_kind="user_shell",
                payload={"tool_name": "exec", "ok": False, "summary": detail, "error": detail},
            )
        ]


def run_user_intent_candidate(
    env: FrontierRunEnv,
    *,
    candidate: dict,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    record_execution: bool = False,
) -> None:
    """Execute one user/control frontier intent candidate and append validated nodes."""
    next_env_policy = current_environment_policy() or getattr(
        getattr(env.config, "shell", None), "environment", None
    )
    if "/env" in frontier["content"] and candidate.get("position") is not None:
        # The active turn uses only declarations preceding this candidate. Its
        # persisted copy will subsequently be limited by command evidence.
        prefix = {"role": frontier["role"], "content": frontier["content"][: candidate["position"]]}
        env = replace(env, working=[*env.working[:-1], prefix])
        raw_env_policy = getattr(getattr(env.config, "shell", None), "environment", None)
        if isinstance(raw_env_policy, EnvironmentPolicy):
            next_env_policy = resolve_effective_environment_policy(
                env.working, raw_env_policy, config_sources=env.config_sources
            )[0]
        intents = replace(
            intents, env_modifiers=env.step_mod.resolve_effective_env_modifiers(env.working)
        )
    with active_environment_policy(next_env_policy):
        _execute_user_intent_candidate(
            env,
            candidate=candidate,
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            record_execution=record_execution,
        )


def _execute_user_intent_candidate(
    env: FrontierRunEnv,
    *,
    candidate: dict,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    record_execution: bool = False,
) -> None:
    kind = candidate["kind"]
    if kind == "operator":
        nodes, candidate, record_execution = _run_operator_candidate(
            env, candidate=candidate, frontier=frontier, record_execution=record_execution
        )
    elif kind == "plan":
        nodes = env.step_mod._execute_plan_for_frontier(
            env.working,
            candidate["value"],
            frontier_role="user",
            execute=env.execute,
            command_cwd=env.workspace.command_cwd,
            workspace_mode=env.workspace.workspace_mode,
            workspace_roots=env.workspace.workspace_roots,
            env_modifiers=intents.env_modifiers,
            stream_stdout_enabled=intents.stream_stdout_enabled,
        )
    elif kind == "shell":
        nodes = _run_shell_candidate(env, candidate=candidate, frontier=frontier, intents=intents)
    elif kind == "unsupported_exec":
        language = candidate["value"].get("language") or "unknown"
        reason = candidate["value"].get("reason") or "unsupported executable fence"
        nodes = [
            make_result_node(
                f"[ERROR] executable fence `{language} exec`: {reason}",
                origin_role=frontier["role"],
                origin_kind="tool_call",
                payload={"ok": False, "error": reason},
            )
        ]
    else:
        raise RuntimeError(f"unknown user intent candidate kind: {kind}")
    append_candidate_nodes(
        consequences, nodes, candidate=candidate, record_execution=record_execution
    )


def is_failed_frontier_result(node: dict) -> bool:
    """Return True when an emitted consequence node represents a frontier failure."""
    return (
        isinstance(node.get("payload"), dict)
        and node["payload"].get("ok") is False
        or node.get("origin_kind") == "slash_command"
        and node["content"].startswith("[ERROR]")
    )


def allows_generation_preview(candidate: dict) -> bool:
    """Return True when a preview-mode operator candidate still permits generation preview."""
    if candidate["kind"] != "operator":
        return False
    command, _args = candidate["value"]
    descriptor = get_default_operator_command_registry().get(command)
    return descriptor is not None and descriptor.preview_generation


def recover_user_candidate(
    *, frontier: dict, candidate: dict, emitted: list[dict], preserve_staged: bool, recover: bool
) -> bool:
    """Stage mixed-turn retry recovery if a user/control candidate failed or paused."""
    if any(map(output_blocked, emitted)):
        return True
    recovery = next((n for n in emitted if n.get("recovery_transition") == "frontier"), None)
    if recovery is not None:
        if not recover:
            return True
        emitted.remove(recovery)
    failed_index = next((i for i, n in enumerate(emitted) if is_failed_frontier_result(n)), None)
    if failed_index is None and recovery is None:
        return False
    plan = candidate["value"] if candidate["kind"] == "plan" else []
    skip_restage = False
    if any(call.get("continue_on_error") for call in plan):
        recovery = build_plan_recovery_consequence(
            plan=plan,
            results=emitted,
            frontier_content=frontier["content"],
            plan_call=PlanCallContext(plan=plan, candidate=candidate),
        )
        skip_restage = recovery is None
    elif not recover:
        return False
    else:
        skip_restage = (
            recovery is None
            and candidate["kind"] == "operator"
            and candidate["value"][0] == "run"
            and all(is_completed_shell_result(n) for n in emitted if is_failed_frontier_result(n))
        )
    if not skip_restage:
        emitted.append(
            {
                "role": frontier["role"],
                "content": render_mixed_turn_retry_content(
                    content=frontier["content"],
                    candidate=candidate,
                    failed_index=failed_index or 0,
                    recovery_content=recovery["content"] if recovery else None,
                    preserve_staged=preserve_staged,
                ),
                "metadata": {"transient_projection": "mixed_turn_retry"},
                "provenance": {"source": "adopted", "mixed_turn_retry": True},
                "recovery_transition": "frontier",
            }
        )
    return True


def _apply_emitted_env_updates(env: FrontierRunEnv, emitted: list[dict]) -> FrontierRunEnv:
    for node in emitted:
        if node.get("context_update") or node.get("workspace_update"):
            env = replace(
                env,
                workspace=env.workspace.with_updates(
                    context_update=node.get("context_update"),
                    workspace_update=node.get("workspace_update"),
                ),
            )
        if (node.get("_executed_intent") or {}).get("policy_overlay"):
            env = replace(
                env,
                config=resolve_route_native_lane_for_config(
                    apply_emitted_config_updates(env.config, node), working=env.working
                )[0],
            )
    return env


def handle_user_generation_fallback(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    candidates: list[dict],
) -> bool:
    """Handle fallback to frontier flip or model generation when no user candidate matched."""
    if candidates:
        return False
    if frontier["role"] == "control":
        consequences.append(
            {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
        )
        return False
    guarded = env.step_mod._generation_guard_result(working=env.working, config=env.config)
    if guarded is not None:
        consequences.append(guarded)
        return True
    consequences.extend(env.step_mod._as_nodes(env.generate(env.working)))
    return False


def _run_materialized(env: FrontierRunEnv, frontier: dict, candidates: list[dict]) -> list[dict]:
    reference = materialized_reference(frontier["content"])
    assert reference is not None
    try:
        return run_materialized_reference(env, reference[0], candidates)
    except (RuntimeError, ValueError) as exc:
        return [
            make_result_node(
                f"[ERROR] /run: {exc}", origin_role=frontier["role"], origin_kind="slash_command"
            )
        ]


def _is_approved_policy_gated_decision(
    frontier: dict, candidates: list[dict], intents: FrontierIntents
) -> bool:
    decision_id = current_approved_policy_gated_decision()
    return bool(
        decision_id
        and frontier["role"] == "user"
        and not intents.staged_plan
        and not (not intents.turn_inert and materialized_reference(frontier["content"]))
        and len(candidates) == 1
        and candidates[0]["kind"] == "operator"
        and candidates[0]["value"] == ("decision", ["allow", decision_id])
    )


def _is_blocked_policy_gated_frontier(
    env: FrontierRunEnv, frontier: dict, candidates: list[dict], intents: FrontierIntents
) -> bool:
    if not env.workspace.policy_gated:
        return False
    if _is_approved_policy_gated_decision(frontier, candidates, intents):
        return False
    return bool(
        frontier["role"] == "control"
        or candidates
        or intents.staged_plan
        or (not intents.turn_inert and materialized_reference(frontier["content"]))
    )


def handle_user_or_control_frontier(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    preview: bool = False,
) -> bool:
    """Execute user/control frontier intent candidates or fall back to model generation."""
    candidates = select_user_intent_candidates(
        content=frontier["content"],
        plan=intents.plan,
        operator_command=None,
        shell_command=intents.shell_command,
        shell_argv=intents.shell_argv,
        yaml_position=env.config.extraction.yaml_position,
        include_plan_candidates=not intents.turn_inert,
        include_shell_candidates=intents.shell_command is not None
        and intents.shell_argv is not None,
        operator_commands=intents.operator_commands,
    )
    if preview and (
        intents.staged_plan
        or not all(allows_generation_preview(candidate) for candidate in candidates)
    ):
        return False
    if _is_blocked_policy_gated_frontier(env, frontier, candidates, intents):
        msg = "policy-gated caller cannot execute human frontier commands or plans"
        consequences.append(
            make_result_node(
                f"[ERROR] authorization: {msg}",
                origin_role=frontier["role"],
                origin_kind="slash_command",
                payload={
                    "ok": False,
                    "failure_kind": "authorization",
                    "outcome": "blocked",
                    "error": msg,
                },
            )
        )
        return True
    if not intents.turn_inert and materialized_reference(frontier["content"]):
        consequences.extend(_run_materialized(env, frontier, candidates))
        return False
    retry = (frontier.get("provenance") or {}).get("mixed_turn_retry")
    deferred = None if intents.turn_inert else pending_retry(frontier["content"])
    kinds = {c["kind"] for c in candidates}
    recover_on_failure = bool(
        retry
        or deferred
        or (len(candidates) > 1 and kinds != {"shell"})
        or (intents.staged_plan and "operator" in kinds)
    )
    if recover_on_failure and "id" not in frontier:
        frontier.setdefault("metadata", {})["execution_requires_evidence"] = True
    for candidate in candidates:
        consequence_start = len(consequences)
        with (
            active_spill_policy(env.config.spill),
            active_tool_visibility(capability=env.config.capability_advertisement),
        ):
            run_user_intent_candidate(
                env,
                candidate=candidate,
                frontier=frontier,
                consequences=consequences,
                intents=intents,
                record_execution=bool(retry),
            )
        emitted = consequences[consequence_start:]
        if recover_user_candidate(
            frontier=frontier,
            candidate=candidate,
            emitted=emitted,
            preserve_staged=bool(intents.staged_plan),
            recover=recover_on_failure,
        ):
            consequences[consequence_start:] = emitted
            break
        env = _apply_emitted_env_updates(env, emitted)
    else:
        if (deferred or intents.staged_plan) and not any(
            is_failed_frontier_result(node) for node in consequences
        ):
            from .frontier_resolution import render_promoted_staged_plan

            consequences.append(
                {
                    "role": "user",
                    "content": deferred
                    or render_promoted_staged_plan(frontier["content"], intents.staged_plan),
                    "provenance": {"source": "adopted"},
                }
            )
            return False
    return handle_user_generation_fallback(
        env, frontier=frontier, consequences=consequences, candidates=candidates
    )
