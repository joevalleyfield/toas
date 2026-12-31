"""Assistant plan execution, recovery staging, and frontier /heal repair."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .action_plan import ActionPlan
from .disallow_frontier_views import build_compact_disallow_frontier
from .plan_recovery_projection import RecoveryRenderOptions, render_recovery
from .result_nodes import make_result_node, validate_result_node
from .step_options import feeds_back_tool_errors
from .step_result_runtime import (
    classify_plan_frontier_failures,
    plan_retry_indices,
    should_stop_following_candidates,
)


@dataclass(frozen=True)
class CommandWorkspaceState:
    """Current command working directory and workspace boundary state."""

    command_cwd: str = "."
    previous_command_cwd: str | None = None
    workspace_mode: str = "strict"
    workspace_roots: list[str] = field(default_factory=lambda: ["."])
    policy_gated: bool = False
    pinned_workdir: str | None = None

    def with_updates(
        self,
        *,
        context_update: dict[str, Any] | None = None,
        workspace_update: dict[str, Any] | None = None,
    ) -> CommandWorkspaceState:
        if self.policy_gated:
            return self
        return CommandWorkspaceState(
            command_cwd=context_update["cwd"] if context_update else self.command_cwd,
            previous_command_cwd=(
                context_update.get("previous_cwd") if context_update else self.previous_command_cwd
            ),
            workspace_mode=workspace_update["mode"] if workspace_update else self.workspace_mode,
            workspace_roots=(
                workspace_update["roots"] if workspace_update else self.workspace_roots
            ),
            policy_gated=self.policy_gated,
            pinned_workdir=self.pinned_workdir,
        )


@dataclass(frozen=True)
class FrontierRunEnv:
    """Shared runtime dependencies and branch state for frontier execution."""

    step_mod: Any
    config: Any
    events: list[dict] = field(default_factory=list)
    working: list[dict] = field(default_factory=list)
    transcript: str = ""
    execute: Any = None
    generate: Any = None
    config_sources: dict[str, str] | None = None
    workspace: CommandWorkspaceState = field(default_factory=CommandWorkspaceState)


@dataclass(frozen=True)
class PlanCallContext:
    """Per-plan execution metadata for assistant or staged plan blocks."""

    plan: Any
    action_plan: ActionPlan | None = None
    plan_index: int = 0
    following_candidates: list[dict] | None = None
    candidate: dict | None = None


def action_plan_from_candidate(*, candidate: dict, frontier: dict) -> ActionPlan:
    """Convert an extracted candidate dict into a typed ActionPlan."""
    return ActionPlan.from_normalized_plan(
        candidate["value"],
        origin=frontier["role"],
        ingress=candidate["kind"],
        source=str(candidate["position"]) if candidate.get("position") is not None else None,
        plan_position=candidate.get("order"),
        selection_id=candidate.get("intent_id"),
        toolset=candidate.get("toolset"),
        # Language-fence candidates have an explicit null toolset. A fallback
        # plan has no toolset field and keeps the generic callable contract.
        language_fence="toolset" in candidate and candidate["toolset"] is None,
    )


def append_candidate_nodes(
    consequences: list[dict],
    nodes: list[dict],
    *,
    candidate: dict,
    record_execution: bool,
) -> None:
    """Validate and append emitted candidate nodes with multi-intent execution metadata."""
    appended_nodes: list[dict] = []
    for node in nodes:
        if isinstance(node, dict) and node.get("role") == "result":
            validate_result_node(node)
        if isinstance(node, dict) and candidate["total"] > 1:
            node["intent_execution"] = {
                "id": candidate["intent_id"],
                "kind": candidate["kind"],
                "order": candidate["order"],
                "total": candidate["total"],
            }
        if (
            isinstance(node, dict)
            and node.get("role") == "result"
            and (candidate["total"] > 1 or record_execution)
        ):
            node["_executed_intent"] = candidate
        appended_nodes.append(node)
    consequences.extend(appended_nodes)


def make_assistant_tool_error_node(message: str, *, origin_role: str = "assistant") -> dict:
    """Construct a tool error result node marked for model feedback when active."""
    node = make_result_node(message, origin_role=origin_role, origin_kind="tool_call")
    if feeds_back_tool_errors() and origin_role == "assistant":
        node["_completed_command_failure"] = True
    return node


def should_project_assistant_single_shell(*, step_mod, frontier: dict, loose_command, plan) -> bool:
    """Return True when an assistant single-shell plan should project as a loose command."""
    return (
        frontier["role"] == "assistant"
        and loose_command is not None
        and plan is not None
        and step_mod._plan_is_single_shell(plan)
    )


def build_plan_recovery_consequence(
    *,
    plan: list[dict],
    results: list[dict],
    frontier_content: str,
    allow_failure_recovery: bool = True,
    plan_call: PlanCallContext | None = None,
    recovery: RecoveryRenderOptions | None = None,
) -> dict | None:
    """Build a recovery frontier node for failed/pending plan operations, if needed."""
    if not allow_failure_recovery:
        return None
    retry_indices = plan_retry_indices(plan, results)
    if not retry_indices:
        return None
    opts = recovery or RecoveryRenderOptions()
    return {
        "role": "user",
        "content": render_recovery(
            plan=plan,
            results=results,
            frontier_content=frontier_content,
            retry_indices=retry_indices,
            plan_call=plan_call,
            options=opts,
        ),
        "provenance": {"source": "adopted", **(opts.recovery_provenance or {})},
        "recovery_transition": "frontier",
    }


def repair_command_arg(*, result: dict, operation_index: int | None = None) -> str | None:
    """Extract a validated `/heal` repair argument from a tool result node."""
    suggestion = result.get("repair_suggestion")
    if not isinstance(suggestion, dict):
        payload = result.get("payload")
        suggestion = payload.get("repair_suggestion") if isinstance(payload, dict) else None
    if not isinstance(suggestion, dict) or suggestion.get("type") != "frontier_repair":
        return None
    tool_name = suggestion.get("tool_name")
    args_patch = suggestion.get("args_patch")
    if tool_name != "replace_block" or not isinstance(args_patch, dict):
        return None
    search_indent = args_patch.get("search_indent")
    if (
        set(args_patch) != {"search_indent"}
        or not isinstance(search_indent, int)
        or search_indent < 0
    ):
        return None
    prefix = f"{operation_index}:" if operation_index is not None else ""
    return f"{prefix}search_indent={search_indent}"


def build_repair_frontier(*, results: list[dict], plan_size: int | None = None) -> dict | None:
    """Build a `/heal` repair frontier node for one or more tool results."""
    indexed = (plan_size if plan_size is not None else len(results)) > 1
    command_args = [
        command_arg
        for index, result in enumerate(results, start=1)
        if (
            command_arg := repair_command_arg(
                result=result, operation_index=index if indexed else None
            )
        )
        is not None
    ]
    if not command_args:
        return None
    return {
        "role": "user",
        "content": f"/heal {' '.join(command_args)}",
        "provenance": {"source": "adopted"},
    }


def should_auto_stage_assistant_shell_block(
    *, step_mod, frontier_role: str, plan, results: list[dict], config
) -> bool:
    """Return True when a blocked assistant shell block should be auto-staged."""
    return (
        frontier_role == "assistant"
        and step_mod._plan_contains_shell(plan)
        and config.extraction.shell_staging == "auto"
        and step_mod._assistant_results_include_shell_block(results)
    )


def handle_assistant_non_plan_frontier(
    *, step_mod, loose_command, loose_command_recovered: bool
) -> dict:
    """Return projection node for an assistant turn without executable plans."""
    if loose_command is not None:
        return step_mod._assistant_loose_command_projection(
            loose_command, recovered=loose_command_recovered
        )
    return {
        "role": "user",
        "content": "",
        "metadata": {"transient_projection": "frontier_flip"},
    }


def build_assistant_auto_staged_plan(*, step_mod, plan, config) -> dict:
    """Build an auto-staged user turn from a blocked assistant shell plan."""
    staged_content = step_mod._render_plan_as_yaml_preview(
        plan,
        projection_shape=getattr(config.extraction, "projection_shape", "auto"),
    )
    staged_plan, _ = step_mod.extract_plan_with_status(
        staged_content,
        yaml_position=config.extraction.yaml_position,
    )
    if staged_plan is None and step_mod._extract_user_shell_command(staged_content) is None:
        staged_content = step_mod._render_plan_as_yaml_preview(plan, verbose=True)
    return {
        "role": "user",
        "content": staged_content,
        "provenance": {"source": "adopted"},
    }


def _stage_plan_recovery_node(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    results: list[dict],
    plan_call: PlanCallContext,
    authorization_denied: bool,
) -> bool:
    plan = plan_call.action_plan.as_normalized_plan() if plan_call.action_plan else plan_call.plan
    action_plan = plan_call.action_plan
    bash_denial = bool(
        authorization_denied
        and action_plan is not None
        and action_plan.language_fence
        # A compound write-and-run fence cannot retry one operation by replaying the fence.
        and len(plan) == 1
        and plan[0]["tool_name"] == "shell_script"
    )
    if (
        bash_denial
        and frontier["role"] == "assistant"
        and env.config.extraction.shell_staging == "auto"
    ):
        consequences.append(
            build_compact_disallow_frontier(
                plan_index=plan_call.plan_index,
                has_following=bool(plan_call.following_candidates),
            )
        )
        return True
    assistant_shell_auth = (
        frontier["role"] == "assistant"
        and len(plan) == 1
        and env.step_mod._plan_contains_shell(plan)
        and env.step_mod._assistant_results_include_shell_block(results)
    )
    if not (
        (bool(plan_call.following_candidates) and authorization_denied) or not assistant_shell_auth
    ):
        return False
    recovery_node = build_plan_recovery_consequence(
        plan=plan,
        results=results,
        frontier_content=frontier["content"],
        allow_failure_recovery=frontier["role"] != "user",
        plan_call=plan_call,
    )
    if recovery_node is None:
        return False
    consequences.append(recovery_node)
    return True


def handle_plan_frontier(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    intents,
    plan_call: PlanCallContext,
) -> bool:
    """Execute one normalized plan block and append recovery, repair, or auto-staged nodes."""
    authored_plan = plan_call.plan
    plan = plan_call.action_plan.as_normalized_plan() if plan_call.action_plan else authored_plan
    results = env.step_mod._execute_plan_for_frontier(
        env.working,
        plan,
        frontier_role=frontier["role"],
        execute=env.execute,
        command_cwd=env.workspace.command_cwd,
        workspace_mode=env.workspace.workspace_mode,
        workspace_roots=env.workspace.workspace_roots,
        env_modifiers=intents.env_modifiers,
        stream_stdout_enabled=intents.stream_stdout_enabled,
    )
    consequences.extend(results)
    for node in results:
        payload = node.get("payload")
        if isinstance(payload, dict) and "grant_denial" in payload:
            payload["grant_denial"]["plan_index"] = plan_call.plan_index
            return True
    failed_index, authorization_denied = classify_plan_frontier_failures(results)
    recovery_staged = _stage_plan_recovery_node(
        env,
        frontier=frontier,
        consequences=consequences,
        results=results,
        plan_call=plan_call,
        authorization_denied=authorization_denied,
    )
    if not recovery_staged and not (
        feeds_back_tool_errors() and failed_index is not None and not authorization_denied
    ):
        if repair_frontier := build_repair_frontier(results=results, plan_size=len(plan)):
            consequences.append(repair_frontier)
    if not recovery_staged and should_auto_stage_assistant_shell_block(
        step_mod=env.step_mod,
        frontier_role=frontier["role"],
        plan=plan,
        results=results,
        config=env.config,
    ):
        consequences.append(
            build_assistant_auto_staged_plan(step_mod=env.step_mod, plan=plan, config=env.config)
        )
    return should_stop_following_candidates(
        has_following_scope=plan_call.following_candidates is not None,
        results=results,
        authored_plan=authored_plan,
        authorization_denied=authorization_denied,
        recovery_staged=recovery_staged,
    )
