"""Frontier dependency resolution, consequence routing, and policy-scoped execution."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from typing import Any

from ..shell_grants import normalize_shell_grants
from ..tools_cluster.rendering import active_spill_policy, active_tool_visibility
from .command_decision_evidence import active_command_decisions
from .delegated_skill_worker import delegation_runtime_context
from .delegation_guard import policy_gated_write_scope
from .environment_policy import (
    EnvironmentPolicy,
    active_environment_policy,
    current_environment_policy,
)
from .executable_grants import ExecutionSessionContext
from .frontier_intents import (
    FrontierAnalysis,
    FrontierIntents,
    analyze_frontier_intents,
    select_assistant_plan_candidates,
)
from .frontier_plan_execution import (
    FrontierRunEnv,
    PlanCallContext,
    action_plan_from_candidate,
    handle_assistant_non_plan_frontier,
    handle_plan_frontier,
    make_assistant_tool_error_node,
    should_project_assistant_single_shell,
)
from .frontier_user_execution import handle_user_or_control_frontier
from .policy_loader import resolve_executable_grant_policy, resolve_strict_executable_grant_policy
from .result_nodes import make_result_node
from .session_environment import resolve_effective_environment_policy
from .settled_claims import active_claim_branch
from .shell_runtime import active_shell_runtime


def resolve_execution_dependencies(
    env: FrontierRunEnv,
    *,
    session_context: ExecutionSessionContext | None = None,
    stream_stdout_enabled: bool | None = None,
) -> tuple[Any, Any]:
    """Resolve generation and plan-execution callables for the active branch."""
    generate_fn = env.generate or (lambda _: None)
    if env.execute is not None:
        return generate_fn, env.execute

    ws = env.workspace

    def execute_fn(_working, plan):
        policy_path: Path | None = None
        if ws.policy_gated:
            pinned_root = Path(ws.pinned_workdir or ws.command_cwd).resolve()
            try:
                policy_path, executable_policy = resolve_strict_executable_grant_policy(
                    pinned_root, config=env.config
                )
            except (FileNotFoundError, OSError, RuntimeError, TypeError) as exc:
                msg = f"policy-gated execution requires a valid policy module: {exc}"
                return [
                    env.step_mod._render_executed_result(
                        {
                            "tool_name": "exec",
                            "ok": False,
                            "summary": msg,
                            "error": msg,
                            "failure_kind": "authorization",
                            "outcome": "blocked",
                        },
                        origin_role="assistant",
                    )
                ]
            shell_allowed = tuple(sorted(normalize_shell_grants(env.config.shell.allowed_commands)))
            write_scope = policy_gated_write_scope(pinned_root, policy_path=policy_path)
        else:
            policy_root = (
                ws.command_cwd
                if (
                    not ws.workspace_roots
                    or any(
                        Path(ws.command_cwd).resolve() == Path(r).resolve()
                        for r in ws.workspace_roots
                    )
                )
                else ws.workspace_roots[0]
            )
            executable_policy = resolve_executable_grant_policy(
                workspace_root=policy_root, config=env.config
            )
            shell_allowed = env.step_mod.resolve_effective_shell_allowed(
                _working, env.config, env.events
            )
            write_scope = nullcontext()
        with write_scope:
            return env.step_mod._execute_plan(
                plan,
                origin_role=_working[-1]["role"] if _working else "assistant",
                command_cwd=ws.command_cwd,
                workspace_mode=ws.workspace_mode,
                workspace_roots=ws.workspace_roots,
                env_modifiers=(
                    {}
                    if ws.policy_gated
                    else env.step_mod.resolve_effective_env_modifiers(_working)
                ),
                shell_allowed_commands=shell_allowed,
                executable_grant_policy=executable_policy,
                session_context=session_context,
                assistant_timeout_s=env.config.shell.assistant_timeout_s,
                assistant_timeout_source=(env.config_sources or {}).get(
                    "shell.assistant_timeout_s", "default"
                ),
                stream_stdout_enabled=(
                    stream_stdout_enabled
                    if stream_stdout_enabled is not None
                    else env.step_mod.resolve_effective_shell_stream_stdout(
                        env.config,
                        {}
                        if ws.policy_gated
                        else env.step_mod.resolve_effective_env_modifiers(_working),
                    )
                ),
            )

    execute_fn.__dict__["_toas_default_executor"] = True
    return generate_fn, execute_fn


def _run_assistant_candidates(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    assistant_candidates: list[dict],
) -> None:
    plan_candidates = [c for c in assistant_candidates if c["kind"] != "unsupported_exec"]
    plan_index = 0
    for candidate in assistant_candidates:
        if candidate["kind"] == "unsupported_exec":
            language = candidate["value"].get("language") or "unknown"
            reason = candidate["value"].get("reason") or "unsupported executable fence"
            consequences.append(
                make_assistant_tool_error_node(
                    f"[ERROR] executable fence `{language} exec`: {reason}"
                )
            )
            continue
        if handle_plan_frontier(
            env,
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            plan_call=PlanCallContext(
                plan=candidate["value"],
                action_plan=action_plan_from_candidate(candidate=candidate, frontier=frontier),
                plan_index=plan_index,
                following_candidates=plan_candidates[plan_index + 1 :],
                candidate=candidate,
            ),
        ):
            break
        plan_index += 1


def route_frontier_consequence_path(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    preview: bool = False,
    assistant_candidates: list[dict] | None = None,
) -> bool:
    """Route a frontier turn to user/control execution, assistant plans, or fallback flip."""
    if preview and frontier["role"] not in {"user", "control"}:
        return False
    if should_project_assistant_single_shell(
        step_mod=env.step_mod,
        frontier=frontier,
        loose_command=intents.loose_command,
        plan=intents.plan,
    ):
        consequences.append(
            env.step_mod._assistant_loose_command_projection(
                intents.loose_command, recovered=intents.loose_command_recovered
            )
        )
        return False
    if frontier["role"] in {"user", "control"}:
        should_return_early = handle_user_or_control_frontier(
            env,
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            preview=preview,
        )
        return should_return_early if consequences else False
    resolved_assistant_candidates = (
        assistant_candidates
        if assistant_candidates is not None
        else (
            select_assistant_plan_candidates(
                content=frontier["content"],
                plan=intents.plan,
                yaml_position=env.config.extraction.yaml_position,
            )
            if frontier["role"] == "assistant" and not intents.turn_inert
            else []
        )
    )
    if resolved_assistant_candidates:
        _run_assistant_candidates(
            env,
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            assistant_candidates=resolved_assistant_candidates,
        )
        return False
    if intents.plan is not None:
        handle_plan_frontier(
            env,
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            plan_call=PlanCallContext(plan=intents.plan),
        )
        return False
    if frontier["role"] == "assistant":
        consequences.append(
            handle_assistant_non_plan_frontier(
                step_mod=env.step_mod,
                loose_command=intents.loose_command,
                loose_command_recovered=intents.loose_command_recovered,
            )
        )
    return False


def has_config_diagnostic(*, working: list[dict], consequences: list[dict], signature: str) -> bool:
    """Return True when config diagnostic notice is already present in working or consequences."""
    for node in consequences:
        content = str(node.get("content", ""))
        if "source=config.diagnostic" in content or signature in content:
            return True
    for node in working:
        content = str(node.get("content", ""))
        if "source=config.diagnostic" in content and signature in content:
            return True
    return False


def build_config_diagnostic_warning_node(diagnostic_notice: str, *, frontier: dict) -> dict:
    """Build a warning result node surfacing ignored-config diagnostics."""
    from ..tools_cluster.rendering import render_fenced_output

    body = (
        f"[!] Config Warning: {diagnostic_notice}\n"
        "File was ignored; using defaults. Run /config show for details."
    )
    content = render_fenced_output(
        content=body, kind="warning", source="config.diagnostic", potency="inert"
    )
    role = frontier.get("role") if isinstance(frontier, dict) else None
    return make_result_node(
        content,
        origin_role=role if role in {"user", "control"} else "user",
        origin_kind="slash_command",
    )


def execute_frontier_consequences(
    env: FrontierRunEnv,
    *,
    analysis: FrontierAnalysis | None = None,
    stream_stdout_enabled: bool | None = None,
    preview: bool = False,
) -> tuple[list[dict], bool]:
    """Execute frontier consequences under active runtime policies and emit diagnostics."""
    consequences: list[dict] = []
    should_return_early = False
    if not env.working:
        return consequences, should_return_early
    frontier = env.working[-1]
    resolved_analysis = analysis or analyze_frontier_intents(
        step_mod=env.step_mod,
        frontier=frontier,
        working=env.working,
        config=env.config,
        stream_stdout_enabled=stream_stdout_enabled,
    )
    env_policy = current_environment_policy()
    if env_policy is None and isinstance(
        getattr(getattr(env.config, "shell", None), "environment", None), EnvironmentPolicy
    ):
        env_policy = (
            env.config.shell.environment
            if env.workspace.policy_gated
            else resolve_effective_environment_policy(
                env.working, env.config.shell.environment, config_sources=env.config_sources
            )[0]
        )
    with (
        active_command_decisions(),
        active_environment_policy(env_policy),
        active_shell_runtime(env.config.runtime.shell_runtime),
        active_spill_policy(env.config.spill),
        active_tool_visibility(capability=env.config.capability_advertisement),
        delegation_runtime_context(
            operator_config=env.config,
            working=() if env.workspace.policy_gated else env.working,
            events=() if env.workspace.policy_gated else env.events,
        ),
        active_claim_branch(working=env.working, events=env.events),
    ):
        should_return_early = route_frontier_consequence_path(
            env,
            frontier=frontier,
            consequences=consequences,
            intents=resolved_analysis.intents,
            preview=preview,
            assistant_candidates=resolved_analysis.assistant_candidates,
        )
    diagnostic_notice = (env.config_sources or {}).get("__diagnostics__")
    if diagnostic_notice and not has_config_diagnostic(
        working=env.working, consequences=consequences, signature=diagnostic_notice
    ):
        consequences.append(
            build_config_diagnostic_warning_node(diagnostic_notice, frontier=frontier)
        )
    return consequences, should_return_early
