from __future__ import annotations

import importlib
import json
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ..config import (
    OperatorConfig,
    _nested_override,
    apply_overrides,
    config_from_discovered_paths,
)
from ..config_overrides import delete_config_override, merge_config_updates
from ..config_parsing import config_set_value, endpoint_config_field
from ..graph_message_edges import POLICY_OVERLAY_RE
from ..prompts import PromptRenderOptions
from ..tools_cluster.registry import active_shell_sections_policy
from ..tools_cluster.rendering import active_spill_policy, active_tool_visibility
from ..transcript import _lcp, _normalize_anchor_index, _normalize_bind_index
from .action_plan import ActionPlan
from .delegated_skill_worker import delegation_runtime_context
from .disallow_frontier_views import build_compact_disallow_frontier
from .environment_policy import active_provenance_env
from .executable_grants import ExecutionSessionContext
from .frontier_resolution import (
    extract_staged_plan,
    render_plan_recovery,
    render_promoted_staged_plan,
)
from .intent_arbitration_edges import select_user_intent_candidates
from .model_targets import resolve_branch_native_lane, resolve_route_native_lane_for_config
from .operator_command_parse import split_operator_command
from .operator_command_registry import get_default_operator_command_registry
from .operator_command_workspace import reduce_workspace_scope
from .operator_config_endpoint_ops import endpoint_declaration_update
from .plan_recovery_projection import (
    RecoveryRenderOptions,
    render_mixed_turn_retry_content,
    resolve_recovery_plan_parts,
)
from .policy import session_shell_grant_edit
from .policy_loader import resolve_executable_grant_policy
from .reconciliation_handoff import ReconciliationDiagnostics, ReconciliationHandoff
from .result_nodes import make_result_node, validate_result_node
from .settled_claims import active_claim_branch
from .step_context_runtime import apply_emitted_config_updates
from .step_options import feeds_back_tool_errors
from .step_result_runtime import (
    classify_plan_frontier_failures,
    mark_or_select_plan_failure,
    should_stop_following_candidates,
)
from .xml_tool_call_lanes import diagnose_xml_fence_near_miss

logger = logging.getLogger(__name__)

_VIRTUAL_ROOT_SENTINEL_ID = "n0"


@dataclass(frozen=True)
class FrontierIntents:
    """Extracted frontier directives and runtime execution flags."""

    turn_inert: bool = False
    plan: Any = None
    staged_plan: list[dict] = field(default_factory=list)
    operator_commands: list[tuple[str, list[str]]] = field(default_factory=list)
    shell_command: str | None = None
    shell_argv: list[str] | None = None
    loose_command: str | None = None
    loose_command_recovered: bool = False
    env_modifiers: dict[str, Any] = field(default_factory=dict)
    stream_stdout_enabled: bool = True


@dataclass(frozen=True)
class CommandWorkspaceState:
    """Current command working directory and workspace boundary state."""

    command_cwd: str = "."
    previous_command_cwd: str | None = None
    workspace_mode: str = "strict"
    workspace_roots: list[str] = field(default_factory=lambda: ["."])

    def with_updates(
        self,
        *,
        context_update: dict[str, Any] | None = None,
        workspace_update: dict[str, Any] | None = None,
    ) -> CommandWorkspaceState:
        return CommandWorkspaceState(
            command_cwd=context_update["cwd"] if context_update else self.command_cwd,
            previous_command_cwd=context_update.get("previous_cwd")
            if context_update
            else self.previous_command_cwd,
            workspace_mode=workspace_update["mode"] if workspace_update else self.workspace_mode,
            workspace_roots=workspace_update["roots"] if workspace_update else self.workspace_roots,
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
    already_executed_indices: Any = None
    workspace: CommandWorkspaceState = field(default_factory=CommandWorkspaceState)


@dataclass(frozen=True)
class PlanCallContext:
    """Per-plan execution metadata for assistant or staged plan blocks."""

    plan: Any
    action_plan: ActionPlan | None = None
    plan_index: int = 0
    following_candidates: list[dict] | None = None
    candidate: dict | None = None


def _append_frontier_debug(record: dict) -> None:
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug("%s", json.dumps(record, ensure_ascii=True))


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


def _resolve_execution_dependencies(
    *,
    step_mod,
    command_cwd,
    workspace_mode,
    workspace_roots,
    config,
    generate,
    execute,
    events,
    session_context: ExecutionSessionContext | None = None,
    config_sources: dict[str, str] | None = None,
    stream_stdout_enabled: bool | None = None,
):
    generate_fn = generate or (lambda _: None)
    if execute is not None:
        return generate_fn, execute

    def execute_fn(_working, plan):
        policy_root = (
            command_cwd
            if (
                not workspace_roots
                or any(Path(command_cwd).resolve() == Path(r).resolve() for r in workspace_roots)
            )
            else workspace_roots[0]
        )
        executable_policy = resolve_executable_grant_policy(
            workspace_root=policy_root, config=config
        )
        return step_mod._execute_plan(
            plan,
            origin_role=_working[-1]["role"] if _working else "assistant",
            command_cwd=command_cwd,
            workspace_mode=workspace_mode,
            workspace_roots=workspace_roots,
            env_modifiers=step_mod.resolve_effective_env_modifiers(_working),
            shell_allowed_commands=step_mod.resolve_effective_shell_allowed(
                _working, config, events
            ),
            executable_grant_policy=executable_policy,
            session_context=session_context,
            assistant_timeout_s=config.shell.assistant_timeout_s,
            assistant_timeout_source=(config_sources or {}).get(
                "shell.assistant_timeout_s", "default"
            ),
            stream_stdout_enabled=(
                stream_stdout_enabled
                if stream_stdout_enabled is not None
                else step_mod.resolve_effective_shell_stream_stdout(
                    config,
                    step_mod.resolve_effective_env_modifiers(_working),
                )
            ),
        )

    execute_fn.__dict__["_toas_default_executor"] = True
    return generate_fn, execute_fn


def _apply_live_config_update(*, config, baseline_config, overrides: dict, update: dict):
    operation = update.get("__op__")
    if operation == "restore":
        return baseline_config, {}
    if operation == "unset":
        dotted_key = update.get("key")
        if not isinstance(dotted_key, str) or not dotted_key:
            return config, overrides
        remaining = delete_config_override(overrides, dotted_key)
        return apply_overrides(baseline_config, remaining), remaining
    merged = merge_config_updates(overrides, update)
    return apply_overrides(config, update), merged


def _collect_frontier_intents(
    *,
    step_mod,
    frontier,
    working,
    config,
    stream_stdout_enabled: bool | None = None,
) -> FrontierIntents:
    turn_inert = frontier.get("role") == "user" and step_mod._has_turn_header_inert_directive(
        frontier["content"]
    )
    plan, _ = step_mod.extract_plan_with_status(
        frontier["content"],
        yaml_position=config.extraction.yaml_position,
    )
    if turn_inert:
        plan = None
    operator_command = (
        step_mod._extract_operator_command(frontier["content"])
        if config.extraction.operator_command
        else None
    )
    extract_operator_commands = getattr(step_mod, "extract_operator_commands", None)
    operator_commands = (
        extract_operator_commands(frontier["content"])
        if config.extraction.operator_command and callable(extract_operator_commands)
        else ([operator_command] if operator_command is not None else [])
    )
    shell_complete = False
    if config.extraction.user_shell:
        extract_with_status = getattr(step_mod, "extract_user_tail_shell_command_with_status", None)
        if callable(extract_with_status):
            shell_command, shell_complete = extract_with_status(frontier["content"])
        else:
            shell_command = step_mod._extract_user_shell_command(frontier["content"])
            shell_complete = shell_command is not None
    else:
        shell_command = None
    if turn_inert:
        shell_command = None
        shell_complete = False
    shell_argv = (
        step_mod._extract_user_shell_argv(shell_command)
        if shell_command is not None and shell_complete
        else None
    )
    loose_command, loose_command_recovered = (
        step_mod._extract_loose_command(frontier["content"])
        if config.extraction.loose_command_fallback
        else (None, False)
    )
    if turn_inert:
        loose_command, loose_command_recovered = (None, False)
    env_modifiers = step_mod.resolve_effective_env_modifiers(working)
    resolve_stream = getattr(step_mod, "resolve_effective_shell_stream_stdout", None)
    if stream_stdout_enabled is not None:
        resolved_stream_stdout_enabled = stream_stdout_enabled
    elif callable(resolve_stream):
        resolved_stream_stdout_enabled = resolve_stream(config, env_modifiers)
    else:
        resolved_stream_stdout_enabled = config.runtime.streaming_mode == "enabled"
    return FrontierIntents(
        turn_inert=turn_inert,
        plan=plan,
        staged_plan=extract_staged_plan(frontier["content"])
        if frontier.get("role") == "user" and not turn_inert
        else [],
        operator_commands=operator_commands,
        shell_command=shell_command,
        shell_argv=shell_argv,
        loose_command=loose_command,
        loose_command_recovered=loose_command_recovered,
        env_modifiers=env_modifiers,
        stream_stdout_enabled=resolved_stream_stdout_enabled,
    )


def _select_user_intent_candidates(
    *,
    content: str,
    plan,
    shell_command,
    shell_argv,
    yaml_position: str,
    include_plan_candidates: bool = True,
    operator_commands: list[tuple[str, list[str]]] | None = None,
) -> list[dict]:
    return select_user_intent_candidates(
        content=content,
        plan=plan,
        operator_command=None,
        shell_command=shell_command,
        shell_argv=shell_argv,
        yaml_position=yaml_position,
        include_plan_candidates=include_plan_candidates,
        include_shell_candidates=shell_command is not None and shell_argv is not None,
        operator_commands=operator_commands,
    )


def _select_assistant_plan_candidates(*, content: str, plan, yaml_position: str) -> list[dict]:
    return select_user_intent_candidates(
        content=content,
        plan=plan,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position=yaml_position,
        include_plan_candidates=True,
        include_shell_candidates=False,
    )


def _action_plan_from_candidate(*, candidate: dict, frontier: dict) -> ActionPlan:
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


def _append_candidate_nodes(
    consequences: list[dict],
    nodes: list[dict],
    *,
    candidate: dict,
    record_execution: bool,
) -> None:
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


def _run_user_intent_candidate(
    env: FrontierRunEnv,
    *,
    candidate: dict,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    record_execution: bool = False,
) -> None:
    kind = candidate["kind"]
    frontier_role = frontier["role"]
    frontier_content = frontier.get("content", "")
    if kind == "operator":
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
                already_executed_indices=env.already_executed_indices,
            )
        except (RuntimeError, ValueError) as exc:
            nodes = [
                make_result_node(
                    f"[ERROR] /{command}: {exc}",
                    origin_role=frontier_role,
                    origin_kind="slash_command",
                )
            ]
        _append_candidate_nodes(
            consequences, nodes, candidate=candidate, record_execution=record_execution
        )
        return
    if kind == "plan":
        plan = candidate["value"]
        results = env.step_mod._execute_plan_for_frontier(
            env.working,
            plan,
            frontier_role="user",
            execute=env.execute,
            command_cwd=env.workspace.command_cwd,
            workspace_mode=env.workspace.workspace_mode,
            workspace_roots=env.workspace.workspace_roots,
            env_modifiers=intents.env_modifiers,
            stream_stdout_enabled=intents.stream_stdout_enabled,
        )
        _append_candidate_nodes(
            consequences, results, candidate=candidate, record_execution=record_execution
        )
        return
    if kind == "shell":
        try:
            nodes = env.step_mod._execute_user_shell(
                candidate["value"],
                shell_script=True,
                origin_role=frontier_role,
                base_cwd=env.workspace.command_cwd,
                env_modifiers=intents.env_modifiers,
                stream_stdout_enabled=intents.stream_stdout_enabled,
            )
        except RuntimeError as exc:
            detail = str(exc)
            nodes = [
                make_result_node(
                    f"[ERROR] exec: {detail}",
                    origin_role=frontier_role,
                    origin_kind="user_shell",
                    payload={
                        "tool_name": "exec",
                        "ok": False,
                        "summary": detail,
                        "error": detail,
                    },
                )
            ]
        _append_candidate_nodes(
            consequences, nodes, candidate=candidate, record_execution=record_execution
        )
        return
    if kind == "unsupported_exec":
        language = candidate["value"].get("language") or "unknown"
        reason = candidate["value"].get("reason") or "unsupported executable fence"
        nodes = [
            make_result_node(
                f"[ERROR] executable fence `{language} exec`: {reason}",
                origin_role=frontier_role,
                origin_kind="tool_call",
                payload={"ok": False, "error": reason},
            )
        ]
        _append_candidate_nodes(
            consequences, nodes, candidate=candidate, record_execution=record_execution
        )
        return
    raise RuntimeError(f"unknown user intent candidate kind: {kind}")


def _build_new_transcript_nodes(
    *,
    step_mod,
    transcript: str,
    log: list[dict],
    lineage: list[dict] | None = None,
    bind_index,
    anchor_index,
    bind_parent,
    storage_tip_parent,
):
    nodes = step_mod.parse_transcript(transcript)
    # Step reconstruction is transcript/LCP authoritative.
    bind_index = _normalize_bind_index(bind_index, log)
    bound_log = log[bind_index:]
    anchor_index = _normalize_anchor_index(None, nodes, bound_log)
    i = anchor_index + _lcp(nodes[anchor_index:], bound_log[anchor_index:])
    i = _stabilize_lcp_for_assistant_tail_replay(nodes=nodes, bound_log=bound_log, lcp_index=i)
    new_from_transcript = nodes[i:]

    corrections: dict[int, str] = {}
    uncertain: set[int] = set()
    for j, node in enumerate(new_from_transcript):
        old = bound_log[i + j] if i + j < len(bound_log) else None
        if old is None or node.get("role") != "user":
            continue
        old_prov = old.get("provenance")
        if isinstance(old_prov, dict) and old_prov.get("source") == "llm_generated" and "id" in old:
            corrections[j] = old["id"]
        elif old_prov is None and old.get("role") != "user":
            uncertain.add(j)

    divergence_parent = None
    bound_lineage = (lineage or [])[bind_index:] if lineage else []
    if i == 0 and bound_lineage:
        root_id = bound_lineage[0].get("id")
        if isinstance(root_id, str) and root_id:
            divergence_parent = _VIRTUAL_ROOT_SENTINEL_ID
    elif i > 0:
        boundary_idx = _map_lcp_index_to_lineage_boundary_index(
            lcp_index=i,
            bound_log=bound_log,
            bound_lineage=bound_lineage,
        )
        if boundary_idx is None or boundary_idx < 0 or boundary_idx >= len(bound_lineage):
            boundary_id = None
        else:
            boundary_id = bound_lineage[boundary_idx].get("id")
        if isinstance(boundary_id, str) and boundary_id:
            divergence_parent = boundary_id

    new_from_transcript = step_mod._annotate_branch_parent(
        new_from_transcript,
        continuation_parent=divergence_parent,
        storage_tip_parent=None,
    )
    replayed_assistant_ids = {
        index: old["id"]
        for index, node in enumerate(new_from_transcript)
        for old in bound_log[i:]
        if node.get("role") == "assistant"
        and node.get("content") == old.get("content")
        and old.get("role") == "assistant"
        and isinstance(old.get("id"), str)
    }
    replayed_control_ids = {
        index: old["id"]
        for index, node in enumerate(new_from_transcript)
        for old in [bound_log[i + index] if i + index < len(bound_log) else None]
        if node.get("role") == "control"
        and isinstance(old, dict)
        and old.get("role") == "control"
        and node.get("content") == old.get("content")
        and isinstance(old.get("id"), str)
    }
    annotated = []
    for j, node in enumerate(new_from_transcript):
        if j in corrections:
            annotated.append(
                {**node, "provenance": {"source": "user_correction", "corrects": corrections[j]}}
            )
        elif node.get("role") == "user" and "provenance" not in node and j not in uncertain:
            annotated.append({**node, "provenance": {"source": "user_authored"}})
        elif j in replayed_assistant_ids:
            annotated.append(
                {
                    **node,
                    "provenance": {
                        "source": "assistant_restep",
                        "restep_of": replayed_assistant_ids[j],
                    },
                }
            )
        elif j in replayed_control_ids:
            annotated.append(
                {
                    **node,
                    "provenance": {
                        "source": "control_restep",
                        "restep_of": replayed_control_ids[j],
                    },
                }
            )
        else:
            annotated.append(node)
    _append_frontier_debug(
        {
            "phase": "build_new_transcript_nodes",
            "bind_index": bind_index,
            "anchor_index": anchor_index,
            "lcp_index": i,
            "parsed_nodes_len": len(nodes),
            "bound_log_len": len(bound_log),
            "new_from_transcript_len": len(annotated),
            "divergence_parent": divergence_parent,
            "bind_parent": None,
            "storage_tip_parent": None,
        }
    )
    diagnostics = ReconciliationDiagnostics(
        corrections=corrections,
        uncertain=uncertain,
        parsed_nodes_len=len(nodes),
        bound_log_len=len(bound_log),
        new_from_transcript_len=len(annotated),
    )
    return bind_index, i, annotated, divergence_parent, diagnostics


def _requires_execution_evidence(node: dict) -> bool:
    return node.get("metadata", {}).get("execution_requires_evidence") is True


def _adjacent_config_load_resolution(
    *, source_message_id: str | None, events: list[dict]
) -> dict | None:
    """Return the immutable result written immediately after one load control."""
    if not source_message_id:
        return None
    for index, event in enumerate(events[:-1]):
        if event.get("id") != source_message_id:
            continue
        resolution = events[index + 1]
        payload = resolution.get("payload")
        if (
            resolution.get("kind") != "config_load_resolution"
            or resolution.get("related_to") != source_message_id
        ):
            return None
        if not isinstance(payload, dict) or payload.get("reconstitution_eligible") is not True:
            return None
        delta = payload.get("delta")
        return delta if isinstance(delta, dict) and delta else None
    return None


def _branch_config_from_direct_declarations(
    *, step_mod, working: list[dict], baseline_config, events: list[dict] | None = None
):
    """Reduce transcript-native config deltas and proven immutable load results."""
    config = baseline_config
    overrides: dict = {}
    applied = False
    update: dict | None
    for node in working[:-1]:
        source_id = node.get("id")
        if _requires_execution_evidence(node):
            for event in events or []:
                if not source_id or event.get("related_to") != source_id:
                    continue
                kind, payload = event.get("kind"), event.get("payload", {})
                if kind == "config_override":
                    update = payload
                elif kind == "policy_override":
                    key, action = payload["key"], payload["action"]
                    if key in {"shell.allowed", "shell.allowed_commands"} and (
                        action in {"add", "remove", "reset"}
                        or action == "unset"
                        and payload.get("value") is not None
                    ):
                        continue
                    if action == "set":
                        update = _nested_override(key, payload["value"])
                    else:
                        update = {"__op__": action, "key": key}
                else:
                    continue
                config, overrides = _apply_live_config_update(
                    config=config,
                    baseline_config=baseline_config,
                    overrides=overrides,
                    update=update,
                )
                applied = True
            continue
        content = node.get("content")
        if not isinstance(content, str):
            continue
        for line in content.splitlines():
            if not line.startswith("/config "):
                continue
            try:
                args = split_operator_command(line[1:])
            except ValueError:
                continue
            update = None
            if (
                len(args) == 4
                and args[1] == "set"
                and (
                    args[2] in step_mod.valid_config_keys()
                    or endpoint_config_field(args[2]) is not None
                )
            ):
                try:
                    updated = step_mod.apply_dotted_override(config, args[2], args[3])
                except ValueError:
                    continue
                update = _nested_override(
                    args[2], config_set_value(args[2], args[3], step_mod.flatten_config(updated))
                )
            elif (
                len(args) == 3
                and args[1] == "unset"
                and (
                    args[2] in step_mod.valid_config_keys()
                    or endpoint_config_field(args[2]) is not None
                )
            ):
                update = {"__op__": "unset", "key": args[2]}
            elif len(args) == 2 and args[1] == "restore":
                update = {"__op__": "restore"}
            elif len(args) >= 3 and args[1] == "endpoint" and args[2] in {"add", "set", "remove"}:
                try:
                    update = endpoint_declaration_update(args[1:], config=config)
                except ValueError:
                    continue
            elif len(args) in {2, 3} and args[1] == "load":
                provenance = node.get("provenance")
                update = _adjacent_config_load_resolution(
                    source_message_id=provenance.get("restep_of")
                    if isinstance(provenance, dict)
                    else None,
                    events=events or [],
                )
            if update is not None:
                config, overrides = _apply_live_config_update(
                    config=config,
                    baseline_config=baseline_config,
                    overrides=overrides,
                    update=update,
                )
                applied = True
        # Model discovery/capture is observational: retain the recorded catalog
        # on the selected durable message, without probing the endpoint again.
        if source_id:
            for event in events or []:
                if event.get("kind") != "config_override" or event.get("related_to") != source_id:
                    continue
                llm_update = event.get("payload", {}).get("llm", {})
                catalog_update = {
                    key: llm_update[key] for key in ("endpoints", "targets") if key in llm_update
                }
                if not catalog_update:
                    continue
                config, overrides = _apply_live_config_update(
                    config=config,
                    baseline_config=baseline_config,
                    overrides=overrides,
                    update={"llm": catalog_update},
                )
                applied = True
    return config, applied


def _branch_command_context_from_direct_declarations(
    *,
    working: list[dict],
    command_cwd: str,
    previous_command_cwd: str | None,
    workspace_mode: str,
    workspace_roots: list[str],
    events: list[dict] | None = None,
) -> tuple[str, str | None, bool]:
    """Reduce valid direct `/cd` declarations before the current frontier."""
    from .operator_command_workspace import _guard_workspace_target, _resolve_cd_target

    cwd = command_cwd
    previous_cwd = previous_command_cwd
    applied = False
    for node in working[:-1]:
        if _requires_execution_evidence(node):
            for event in events or []:
                if (
                    event.get("kind") == "command_context"
                    and event.get("related_to") == node.get("id")
                    and node.get("id")
                ):
                    cwd, previous_cwd = (
                        event["payload"]["cwd"],
                        event["payload"].get("previous_cwd"),
                    )
                    applied = True
            continue
        content = node.get("content")
        if not isinstance(content, str):
            continue
        for line in content.splitlines():
            if not line.startswith("/cd "):
                continue
            try:
                args = split_operator_command(line[1:])
            except ValueError:
                continue
            if len(args) != 2 or args[0] != "cd":
                continue
            context = SimpleNamespace(
                command_cwd=cwd,
                previous_command_cwd=previous_cwd,
                workspace_mode=workspace_mode,
                workspace_roots=workspace_roots,
            )
            try:
                target = _resolve_cd_target(args[1], context=context)
                _guard_workspace_target(target, args[1], context=context)
            except ValueError:
                continue
            previous_cwd = str(Path(cwd).expanduser().resolve())
            cwd = str(target)
            applied = True
    return cwd, previous_cwd, applied


def _stabilize_lcp_for_assistant_tail_replay(
    *, nodes: list[dict], bound_log: list[dict], lcp_index: int
) -> int:
    """Prevent n-1 fallback when only terminal assistant replay text drifts.

    This protects transcript-first progression for the observed sequence:
    step without append -> append replayed consequence -> repeated append.
    """
    if lcp_index < 0:
        return lcp_index
    if len(nodes) != len(bound_log):
        return lcp_index
    if not nodes or not bound_log:
        return lcp_index
    if lcp_index != len(nodes) - 1:
        return lcp_index
    tail_node = nodes[-1]
    tail_bound = bound_log[-1]
    tail_role = tail_node.get("role")
    if tail_role != "assistant" or tail_role != tail_bound.get("role"):
        return lcp_index
    tail_content = str(tail_node.get("content", ""))
    bound_content = str(tail_bound.get("content", ""))
    if (
        "## RESULT" not in tail_content
        and "### RESULT" not in tail_content
        and "## RESULT" not in bound_content
        and "### RESULT" not in bound_content
    ):
        return lcp_index
    # If all prior messages remain identical and only the final body differs,
    # keep full frontier alignment to avoid reusing n-1.
    for left, right in zip(nodes[:-1], bound_log[:-1], strict=False):
        if left.get("role") != right.get("role") or left.get("content") != right.get("content"):
            return lcp_index
    return len(nodes)


def _map_lcp_index_to_lineage_boundary_index(
    *,
    lcp_index: int,
    bound_log: list[dict] | None = None,
    bound_lineage: list[dict] | None = None,
) -> int | None:
    """Map transcript/message-space LCP index to bound-lineage boundary index."""
    if lcp_index <= 0:
        return None
    # Keep translation explicit in one seam; current policy is trivial i-1.
    return lcp_index - 1


def _execute_frontier_consequences(
    env: FrontierRunEnv,
    *,
    stream_stdout_enabled: bool | None = None,
    preview: bool = False,
):
    consequences: list[dict] = []
    should_return_early = False
    if not env.working:
        return consequences, should_return_early
    frontier = env.working[-1]
    intents = _collect_frontier_intents(
        step_mod=env.step_mod,
        frontier=frontier,
        working=env.working,
        config=env.config,
        stream_stdout_enabled=stream_stdout_enabled,
    )
    from .shell_runtime import active_shell_runtime

    route_config = resolve_branch_native_lane(env.config, working=env.working, events=env.events)
    with (
        active_shell_runtime(env.config.runtime.shell_runtime),
        active_spill_policy(env.config.spill),
        active_tool_visibility(capability=route_config.capability_advertisement),
        delegation_runtime_context(
            operator_config=env.config, working=env.working, events=env.events
        ),
        active_claim_branch(working=env.working, events=env.events),
    ):
        should_return_early = _route_frontier_consequence_path(
            env,
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            preview=preview,
        )
    diagnostic_notice = (env.config_sources or {}).get("__diagnostics__")
    if diagnostic_notice and not _has_config_diagnostic(
        working=env.working, consequences=consequences, signature=diagnostic_notice
    ):
        consequences.append(
            _build_config_diagnostic_warning_node(diagnostic_notice, frontier=frontier)
        )
    return consequences, should_return_early


def _has_config_diagnostic(
    *, working: list[dict], consequences: list[dict], signature: str
) -> bool:
    for node in consequences:
        content = str(node.get("content", ""))
        if "source=config.diagnostic" in content or signature in content:
            return True
    for node in working:
        content = str(node.get("content", ""))
        if "source=config.diagnostic" in content and signature in content:
            return True
    return False


def _build_config_diagnostic_warning_node(diagnostic_notice: str, *, frontier: dict) -> dict:
    from ..tools_cluster.rendering import render_fenced_output

    body = (
        f"[!] Config Warning: {diagnostic_notice}\n"
        "File was ignored; using defaults. Run /config show for details."
    )
    content = render_fenced_output(
        content=body,
        kind="warning",
        source="config.diagnostic",
        potency="inert",
    )
    role = frontier.get("role") if isinstance(frontier, dict) else None
    origin_role = role if role in {"user", "control"} else "user"
    return make_result_node(
        content,
        origin_role=origin_role,
        origin_kind="slash_command",
    )


def _working_with_transcript_tail_frontier(
    *,
    transcript_nodes: list[dict],
    reconstructed_working: list[dict],
    newly_materialized_nodes: list[dict] | None = None,
) -> list[dict]:
    """Use transcript tail as the only frontier candidate."""
    transcript_tail = transcript_nodes[-1] if transcript_nodes else None
    if transcript_tail is None:
        return reconstructed_working
    if not reconstructed_working:
        return [transcript_tail]
    if newly_materialized_nodes and reconstructed_working[-1] is newly_materialized_nodes[-1]:
        materialized_tail = newly_materialized_nodes[-1]
        if transcript_tail.get("role") == materialized_tail.get("role") and transcript_tail.get(
            "content"
        ) == materialized_tail.get("content"):
            return reconstructed_working
    if _requires_execution_evidence(reconstructed_working[-1]) and _lcp(
        [transcript_tail], reconstructed_working[-1:]
    ):
        return reconstructed_working
    return reconstructed_working[:-1] + [transcript_tail]


def _make_assistant_tool_error_node(message: str, *, origin_role: str = "assistant") -> dict:
    node = make_result_node(message, origin_role=origin_role, origin_kind="tool_call")
    if feeds_back_tool_errors() and origin_role == "assistant":
        node["_completed_command_failure"] = True
    return node


def _route_frontier_consequence_path(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    preview: bool = False,
) -> bool:
    if preview and frontier["role"] not in {"user", "control"}:
        return False
    if _should_project_assistant_single_shell(
        step_mod=env.step_mod,
        frontier=frontier,
        loose_command=intents.loose_command,
        plan=intents.plan,
    ):
        consequences.append(
            env.step_mod._assistant_loose_command_projection(
                intents.loose_command,
                recovered=intents.loose_command_recovered,
            )
        )
        return False
    if frontier["role"] in {"user", "control"}:
        should_return_early = _handle_user_or_control_frontier(
            env,
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            preview=preview,
        )
        return should_return_early if consequences else False
    assistant_candidates = (
        _select_assistant_plan_candidates(
            content=frontier["content"],
            plan=intents.plan,
            yaml_position=env.config.extraction.yaml_position,
        )
        if frontier["role"] == "assistant" and not intents.turn_inert
        else []
    )
    if assistant_candidates:
        plan_candidates = [c for c in assistant_candidates if c["kind"] != "unsupported_exec"]
        plan_index = 0
        for candidate in assistant_candidates:
            if candidate["kind"] == "unsupported_exec":
                language = candidate["value"].get("language") or "unknown"
                reason = candidate["value"].get("reason") or "unsupported executable fence"
                consequences.append(
                    _make_assistant_tool_error_node(
                        f"[ERROR] executable fence `{language} exec`: {reason}"
                    )
                )
                continue
            if _handle_plan_frontier(
                env,
                frontier=frontier,
                consequences=consequences,
                intents=intents,
                plan_call=PlanCallContext(
                    plan=candidate["value"],
                    action_plan=_action_plan_from_candidate(candidate=candidate, frontier=frontier),
                    plan_index=plan_index,
                    following_candidates=plan_candidates[plan_index + 1 :],
                    candidate=candidate,
                ),
            ):
                break
            plan_index += 1
        return False
    if intents.plan is not None:
        _handle_plan_frontier(
            env,
            frontier=frontier,
            consequences=consequences,
            intents=intents,
            plan_call=PlanCallContext(plan=intents.plan),
        )
        return False
    if frontier["role"] == "assistant":
        consequences.append(
            _handle_assistant_non_plan_frontier(
                step_mod=env.step_mod,
                loose_command=intents.loose_command,
                loose_command_recovered=intents.loose_command_recovered,
            )
        )
    return False


def _should_project_assistant_single_shell(
    *, step_mod, frontier: dict, loose_command, plan
) -> bool:
    return (
        frontier["role"] == "assistant"
        and loose_command is not None
        and plan is not None
        and step_mod._plan_is_single_shell(plan)
    )


def _handle_plan_frontier(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    plan_call: PlanCallContext,
) -> bool:
    authored_plan = plan_call.plan
    action_plan = plan_call.action_plan
    plan = action_plan.as_normalized_plan() if action_plan is not None else authored_plan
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
    frontier_content = frontier["content"]
    bash_denial = bool(
        authorization_denied
        and action_plan is not None
        and action_plan.language_fence
        # A compound write-and-run fence cannot retry one operation by replaying the fence.
        and len(plan) == 1
        and plan[0]["tool_name"] == "shell_script"
    )
    assistant_shell_authorization = (
        frontier["role"] == "assistant"
        and len(plan) == 1
        and env.step_mod._plan_contains_shell(plan)
        and env.step_mod._assistant_results_include_shell_block(results)
    )
    recovery_staged = False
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
        recovery_staged = True
    elif (
        bool(plan_call.following_candidates) and authorization_denied
    ) or not assistant_shell_authorization:
        recovery_staged = _append_plan_recovery_consequence(
            consequences=consequences,
            plan=plan,
            results=results,
            frontier_content=frontier_content,
            allow_failure_recovery=frontier["role"] != "user",
            plan_call=plan_call,
        )
    if not recovery_staged and not (
        feeds_back_tool_errors() and failed_index is not None and not authorization_denied
    ):
        repair_frontier = _build_plan_repair_frontier(results=results, plan_size=len(plan))
        if repair_frontier is not None:
            consequences.append(repair_frontier)
    if not recovery_staged and _should_auto_stage_assistant_shell_block(
        step_mod=env.step_mod,
        frontier_role=frontier["role"],
        plan=plan,
        results=results,
        config=env.config,
    ):
        consequences.append(
            _build_assistant_auto_staged_plan(step_mod=env.step_mod, plan=plan, config=env.config)
        )
    return should_stop_following_candidates(
        has_following_scope=plan_call.following_candidates is not None,
        results=results,
        authored_plan=authored_plan,
        authorization_denied=authorization_denied,
        recovery_staged=recovery_staged,
    )


def _append_plan_recovery_consequence(
    *,
    consequences: list[dict],
    plan: list[dict],
    results: list[dict],
    frontier_content: str,
    allow_failure_recovery: bool = True,
    plan_call: PlanCallContext | None = None,
    recovery: RecoveryRenderOptions | None = None,
) -> bool:
    if not allow_failure_recovery:
        return False
    failed_index = mark_or_select_plan_failure(results)
    if failed_index is None:
        return False
    opts = recovery or RecoveryRenderOptions()
    parts = resolve_recovery_plan_parts(
        frontier_content=frontier_content,
        own_plan=plan,
        failed_index=failed_index,
        results=results,
        plan_call=plan_call,
    )
    consequences.append(
        {
            "role": "user",
            "content": render_plan_recovery(
                parts.retry_call,
                parts.remainder,
                retry_source=opts.retry_source
                if opts.retry_source is not None
                else parts.failed_source,
                retry_content=opts.retry_content
                if opts.retry_content is not None
                else parts.retry_content,
                retry_note=opts.retry_note,
                remainder_source=None
                if opts.remainder_reference is not None
                else parts.remainder_source,
                remainder_reference=opts.remainder_reference,
            ),
            "provenance": {"source": "adopted", **(opts.recovery_provenance or {})},
            "recovery_transition": "frontier",
        }
    )
    return True


def _repair_command_arg(*, result: dict, operation_index: int | None = None) -> str | None:
    suggestion = result.get("repair_suggestion")
    if not isinstance(suggestion, dict):
        payload = result.get("payload")
        if isinstance(payload, dict):
            suggestion = payload.get("repair_suggestion")
    if not isinstance(suggestion, dict):
        return None
    if suggestion.get("type") != "frontier_repair":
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


def _build_repair_frontier(*, result: dict) -> dict | None:
    command_arg = _repair_command_arg(result=result)
    if command_arg is None:
        return None
    return {
        "role": "user",
        "content": f"/heal {command_arg}",
        "provenance": {"source": "adopted"},
    }


def _build_plan_repair_frontier(*, results: list[dict], plan_size: int) -> dict | None:
    indexed = plan_size > 1
    command_args = [
        command_arg
        for index, result in enumerate(results, start=1)
        if (
            command_arg := _repair_command_arg(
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


def _should_auto_stage_assistant_shell_block(
    *, step_mod, frontier_role: str, plan, results: list[dict], config
) -> bool:
    has_shell = step_mod._plan_contains_shell(plan)
    auto_stage = config.extraction.shell_staging == "auto"
    blocked_shell = step_mod._assistant_results_include_shell_block(results)
    return frontier_role == "assistant" and has_shell and auto_stage and blocked_shell


def _handle_assistant_non_plan_frontier(
    *, step_mod, loose_command, loose_command_recovered: bool
) -> dict:
    if loose_command is not None:
        return step_mod._assistant_loose_command_projection(
            loose_command, recovered=loose_command_recovered
        )
    return {
        "role": "user",
        "content": "",
        "metadata": {"transient_projection": "frontier_flip"},
    }


def _build_assistant_auto_staged_plan(*, step_mod, plan, config) -> dict:
    staged_content = step_mod._render_plan_as_yaml_preview(
        plan,
        projection_shape=getattr(config.extraction, "projection_shape", "auto"),
    )
    staged_plan, _ = step_mod.extract_plan_with_status(
        staged_content,
        yaml_position=config.extraction.yaml_position,
    )
    staged_shell_command = step_mod._extract_user_shell_command(staged_content)
    if staged_plan is None and staged_shell_command is None:
        staged_content = step_mod._render_plan_as_yaml_preview(plan, verbose=True)
    return {
        "role": "user",
        "content": staged_content,
        "provenance": {"source": "adopted"},
    }


def _mixed_turn_retry_node(
    *,
    frontier: dict,
    candidate: dict,
    failed_index: int = 0,
    recovery_content: str | None = None,
    preserve_staged: bool = False,
) -> dict:
    return {
        "role": frontier["role"],
        "content": render_mixed_turn_retry_content(
            content=frontier["content"],
            candidate=candidate,
            failed_index=failed_index,
            recovery_content=recovery_content,
            preserve_staged=preserve_staged,
        ),
        "metadata": {"transient_projection": "mixed_turn_retry"},
        "provenance": {"source": "adopted", "mixed_turn_retry": True},
        "recovery_transition": "frontier",
    }


def _handle_user_or_control_frontier(
    env: FrontierRunEnv,
    *,
    frontier: dict,
    consequences: list[dict],
    intents: FrontierIntents,
    preview: bool = False,
) -> bool:
    candidates = _select_user_intent_candidates(
        content=frontier["content"],
        plan=intents.plan,
        shell_command=intents.shell_command,
        shell_argv=intents.shell_argv,
        yaml_position=env.config.extraction.yaml_position,
        include_plan_candidates=not intents.turn_inert,
        operator_commands=intents.operator_commands,
    )
    if preview and (
        intents.staged_plan
        or not all(_allows_generation_preview(candidate) for candidate in candidates)
    ):
        return False
    retry = (frontier.get("provenance") or {}).get("mixed_turn_retry")
    kinds = {c["kind"] for c in candidates}
    recover_on_failure = retry or (
        (len(candidates) > 1 and kinds != {"shell"})
        or (bool(intents.staged_plan) and "operator" in kinds)
    )
    if recover_on_failure and "id" not in frontier:
        frontier.setdefault("metadata", {})["execution_requires_evidence"] = True
    for candidate in candidates:
        consequence_start = len(consequences)
        with (
            active_spill_policy(env.config.spill),
            active_tool_visibility(capability=env.config.capability_advertisement),
        ):
            _run_user_intent_candidate(
                env,
                candidate=candidate,
                frontier=frontier,
                consequences=consequences,
                intents=intents,
                record_execution=bool(retry),
            )
        emitted = consequences[consequence_start:]
        recovery_idx = next(
            (
                index
                for index, node in enumerate(emitted)
                if node.get("recovery_transition") == "frontier"
            ),
            None,
        )
        if recovery_idx is not None:
            if recover_on_failure:
                consequences[consequence_start + recovery_idx] = _mixed_turn_retry_node(
                    frontier=frontier,
                    candidate=candidate,
                    recovery_content=emitted[recovery_idx]["content"],
                    preserve_staged=bool(intents.staged_plan),
                )
            break
        failed_index = next(
            (index for index, node in enumerate(emitted) if _is_failed_frontier_result(node)),
            None,
        )
        if recover_on_failure and failed_index is not None:
            consequences.append(
                _mixed_turn_retry_node(
                    frontier=frontier,
                    candidate=candidate,
                    failed_index=failed_index,
                    preserve_staged=bool(intents.staged_plan),
                )
            )
            break
        for node in emitted:
            if isinstance(node, dict):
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
                        ),
                    )
    else:
        if intents.staged_plan and not any(
            _is_failed_frontier_result(node) for node in consequences
        ):
            consequences.append(
                {
                    "role": "user",
                    "content": render_promoted_staged_plan(
                        frontier["content"], intents.staged_plan
                    ),
                    "provenance": {"source": "adopted"},
                }
            )
            return False
    return _handle_user_generation_fallback(
        step_mod=env.step_mod,
        frontier=frontier,
        consequences=consequences,
        candidates=candidates,
        working=env.working,
        config=env.config,
        generate=env.generate,
    )


def _is_failed_frontier_result(node: dict) -> bool:
    return (
        isinstance(node.get("payload"), dict)
        and node["payload"].get("ok") is False
        or node.get("origin_kind") == "slash_command"
        and node["content"].startswith("[ERROR]")
    )


def _allows_generation_preview(candidate: dict) -> bool:
    if candidate["kind"] != "operator":
        return False
    command, _args = candidate["value"]
    descriptor = get_default_operator_command_registry().get(command)
    return descriptor is not None and descriptor.preview_generation


def _handle_user_generation_fallback(
    *,
    step_mod,
    frontier: dict,
    consequences: list[dict],
    candidates: list[dict],
    working: list[dict],
    config,
    generate,
) -> bool:
    if candidates:
        return False
    if frontier["role"] == "control":
        consequences.append(
            {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
        )
        return False
    guarded = step_mod._generation_guard_result(working=working, config=config)
    if guarded is not None:
        consequences.append(guarded)
        return True
    consequences.extend(step_mod._as_nodes(generate(working)))
    return False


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


def _build_run_step_frontier_context(
    *, step_mod, transcript: str, log: list[dict], bind_index: int = 0
) -> ReconciliationHandoff:
    bind_index, lcp_index, new_from_transcript, divergence_parent, diagnostics = (
        _build_new_transcript_nodes(
            step_mod=step_mod,
            transcript=transcript,
            log=log,
            lineage=log,
            bind_index=bind_index,
            anchor_index=None,
            bind_parent=None,
            storage_tip_parent=None,
        )
    )
    reconstructed_working = log[bind_index : bind_index + lcp_index] + new_from_transcript
    transcript_nodes = step_mod.parse_transcript(transcript)
    working_for_frontier = _working_with_transcript_tail_frontier(
        transcript_nodes=transcript_nodes,
        reconstructed_working=reconstructed_working,
        newly_materialized_nodes=new_from_transcript,
    )
    frontier = working_for_frontier[-1] if working_for_frontier else None
    handoff = ReconciliationHandoff(
        working_for_frontier=working_for_frontier,
        submitted_turns=transcript_nodes,
        new_from_transcript=new_from_transcript,
        frontier=frontier if isinstance(frontier, dict) else None,
        divergence_parent=divergence_parent,
        bind_index=bind_index,
        lcp_index=lcp_index,
        diagnostics=diagnostics,
    )
    _log_run_step_frontier_context(handoff, log=log)
    return handoff


def _preview_content(node: dict | None) -> str | None:
    if not isinstance(node, dict) or not node.get("content"):
        return None
    return str(node.get("content", ""))[:160]


def _log_run_step_frontier_context(handoff: ReconciliationHandoff, *, log: list[dict]) -> None:
    lineage_tail = log[-1] if log else None
    lcp_lineage_tail = (
        log[handoff.lcp_index - 1]
        if handoff.lcp_index > 0 and handoff.lcp_index - 1 < len(log)
        else None
    )
    frontier = handoff.frontier
    _append_frontier_debug(
        {
            "phase": "run_step_frontier",
            "log_len": len(log),
            "working_len": len(handoff.working_for_frontier),
            "bind_index": handoff.bind_index,
            "lcp_index": handoff.lcp_index,
            "divergence_parent": handoff.divergence_parent,
            "frontier_role": frontier.get("role") if isinstance(frontier, dict) else None,
            "frontier_id": frontier.get("id") if isinstance(frontier, dict) else None,
            "frontier_preview": _preview_content(frontier),
            "lineage_tail_id": lineage_tail.get("id") if isinstance(lineage_tail, dict) else None,
            "lineage_tail_role": lineage_tail.get("role")
            if isinstance(lineage_tail, dict)
            else None,
            "lineage_tail_preview": _preview_content(lineage_tail),
            "lcp_lineage_tail_id": lcp_lineage_tail.get("id")
            if isinstance(lcp_lineage_tail, dict)
            else None,
            "lcp_lineage_tail_role": lcp_lineage_tail.get("role")
            if isinstance(lcp_lineage_tail, dict)
            else None,
            "lcp_lineage_tail_preview": _preview_content(lcp_lineage_tail),
        }
    )


def run_step(  # noqa: PLR0913
    transcript: str,
    log: list[dict],
    generate=None,
    execute=None,
    command_cwd=".",
    previous_command_cwd=None,
    workspace_mode="strict",
    workspace_roots=None,
    config=None,
    config_sources: dict[str, str] | None = None,
    already_executed_indices=None,
    events: list[dict] | None = None,
    stream_stdout_enabled: bool | None = None,
    bind_index: int = 0,
    file_config: OperatorConfig | None = None,
    preview: bool = False,
    session_path: Path | None = None,
    events_path: Path | None = None,
    on_marker_decorations=None,
):
    step_mod = importlib.import_module("toas.step")

    workspace_roots = workspace_roots or [str(Path.cwd().resolve())]
    config = config or OperatorConfig()
    durable_events = list(events if events is not None else log)
    baseline_config = file_config or config_from_discovered_paths(
        workdir=Path(command_cwd).expanduser().resolve()
    )

    handoff = _build_run_step_frontier_context(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        bind_index=bind_index,
    )
    session_context = None
    if session_path is not None:
        session_context = ExecutionSessionContext(
            path=session_path.absolute(),
            turns=tuple((turn["role"], turn["content"]) for turn in handoff.submitted_turns),
        )

    is_rewrite = handoff.lcp_index < len(log) - handoff.bind_index
    branch_source_ids = {
        node["id"]
        for node in handoff.working_for_frontier[:-1]
        if _requires_execution_evidence(node) and "id" in node
    }
    branch_config, branch_config_present = _branch_config_from_direct_declarations(
        step_mod=step_mod,
        working=handoff.working_for_frontier,
        baseline_config=baseline_config,
        events=durable_events,
    )
    workspace_baseline_mode = "strict" if is_rewrite else workspace_mode
    workspace_baseline_roots = [str(Path.cwd().resolve())] if is_rewrite else workspace_roots
    workspace_mode, workspace_roots, _branch_workspace_present = reduce_workspace_scope(
        working=handoff.working_for_frontier,
        baseline_mode=workspace_baseline_mode,
        baseline_roots=workspace_baseline_roots,
        events=durable_events,
    )
    context_baseline_cwd = str(Path.cwd().resolve()) if is_rewrite else command_cwd
    context_baseline_previous_cwd = None if is_rewrite else previous_command_cwd
    command_cwd, previous_command_cwd, _branch_context_present = (
        _branch_command_context_from_direct_declarations(
            working=handoff.working_for_frontier,
            command_cwd=context_baseline_cwd,
            previous_command_cwd=context_baseline_previous_cwd,
            workspace_mode=workspace_mode,
            workspace_roots=workspace_roots,
            events=durable_events,
        )
    )
    config = resolve_branch_native_lane(
        branch_config if is_rewrite or branch_config_present else config,
        working=handoff.working_for_frontier,
        events=durable_events,
    )
    if is_rewrite and branch_source_ids:
        # Keep command inspection and execution on the same reconstructed branch.
        durable_events = [
            event
            for event in durable_events
            if (
                event.get("kind") not in {"policy_override", "config_override", "shell_scope_grant"}
                or session_shell_grant_edit(event)
                or event.get("related_to") in branch_source_ids
            )
        ]
    generate, execute = _resolve_execution_dependencies(
        step_mod=step_mod,
        command_cwd=command_cwd,
        workspace_mode=workspace_mode,
        workspace_roots=workspace_roots,
        config=config,
        generate=generate,
        execute=execute,
        events=durable_events,
        session_context=session_context,
        config_sources=config_sources,
        stream_stdout_enabled=stream_stdout_enabled,
    )

    if not handoff.working_for_frontier and config.session.bootstrap_prompt_ref:
        return _bootstrap_seed_consequences(step_mod=step_mod, config=config)

    handoff_new = _decorate_user_telemetry(
        new_from_transcript=handoff.new_from_transcript,
        working=handoff.working_for_frontier,
        events=durable_events,
        config=config,
    )
    if on_marker_decorations is not None:
        markers = [
            {"role": n["role"], "marker": n["marker"], "content": n.get("content", "")}
            for n in handoff_new
            if n.get("role") == "user" and isinstance(n.get("marker"), str)
        ]
        if markers:
            on_marker_decorations(markers)

    callable_intent_present = _frontier_has_callable_intent(
        step_mod=step_mod,
        frontier=handoff.frontier,
        working=handoff.working_for_frontier,
        config=config,
    )
    callable_near_miss_error = _frontier_callable_near_miss_error(
        step_mod=step_mod,
        frontier=handoff.frontier,
        config=config,
    )
    if callable_near_miss_error and not callable_intent_present:
        consequences = _decorate_result_telemetry(
            new_from_transcript=handoff_new,
            consequences=[
                _make_assistant_tool_error_node(
                    callable_near_miss_error,
                    origin_role=handoff.frontier["role"]
                    if isinstance(handoff.frontier, dict)
                    else "user",
                )
            ],
            frontier=handoff.frontier,
            working=handoff.working_for_frontier,
            events=durable_events,
            config=config,
        )
        return handoff_new + consequences, consequences
    persisted_prefix = log[handoff.bind_index : handoff.bind_index + handoff.lcp_index]
    with (
        active_provenance_env(
            _provenance_env_for_working(
                persisted_prefix, session_path=session_path, events_path=events_path
            )
        ),
        active_shell_sections_policy(
            config.shell.user_sections,
            config.shell.assistant_sections,
            show_silent=config.shell.show_silent,
        ),
    ):
        consequences, should_return_early = _execute_frontier_consequences(
            FrontierRunEnv(
                step_mod=step_mod,
                events=durable_events,
                working=handoff.working_for_frontier,
                transcript=transcript,
                execute=execute,
                generate=generate,
                config=config,
                config_sources=config_sources,
                already_executed_indices=already_executed_indices,
                workspace=CommandWorkspaceState(
                    command_cwd=command_cwd,
                    previous_command_cwd=previous_command_cwd,
                    workspace_mode=workspace_mode,
                    workspace_roots=workspace_roots,
                ),
            ),
            stream_stdout_enabled=stream_stdout_enabled,
            preview=preview,
        )
    if callable_intent_present and not consequences and not preview:
        _append_frontier_debug(
            {
                "phase": "run_step_callable_guard",
                "error": "callable frontier produced no consequences",
                "frontier_role": handoff.frontier.get("role")
                if isinstance(handoff.frontier, dict)
                else None,
                "frontier_preview": (
                    str(handoff.frontier.get("content", ""))[:160]
                    if isinstance(handoff.frontier, dict) and handoff.frontier.get("content")
                    else None
                ),
                "log_len": len(log),
                "working_len": len(handoff.working_for_frontier),
                "lcp_index": handoff.lcp_index,
            }
        )
        raise RuntimeError("callable frontier produced no consequences")
    consequences = _decorate_result_telemetry(
        new_from_transcript=handoff_new,
        consequences=consequences,
        frontier=handoff.frontier,
        working=handoff.working_for_frontier,
        events=durable_events,
        config=config,
    )
    return handoff_new + consequences, consequences


def _telemetry_context(
    *,
    new_from_transcript: list[dict],
    working: list[dict],
    events: list[dict],
    config: OperatorConfig,
):
    session_policy = getattr(config, "session", None)
    estimator = getattr(session_policy, "telemetry_token_estimator", "adaptive")
    new_node_ids = {id(n) for n in new_from_transcript}
    prior_working = [n for n in working if id(n) not in new_node_ids]
    prior_ids = {n.get("id") for n in prior_working if isinstance(n, dict) and n.get("id")}
    if not prior_working:
        prior_events = []
    elif prior_ids:
        prior_events = [
            e for e in events if isinstance(e, dict) and e.get("id") in prior_ids
        ] or list(prior_working)
    else:
        prior_events = list(events)
    mode = getattr(session_policy, "turn_namespace_mode", "shared_dense")
    return session_policy, estimator, prior_working, prior_events, mode


def _decorate_user_telemetry(
    *,
    new_from_transcript: list[dict],
    working: list[dict],
    events: list[dict],
    config: OperatorConfig,
) -> list[dict]:
    telemetry_style = getattr(getattr(config, "session", None), "telemetry_decorations", "off")
    if telemetry_style not in {"compact", "inline", "comment"}:
        return new_from_transcript

    from ..graph import format_short_message_id, message_id_for
    from .turn_telemetry import (
        allocate_turn_handle,
        compute_cumulative_tokens,
        compute_human_dwell_ms,
        count_actual_turns,
        decorate_user_turn_node,
        is_human_user_turn,
    )

    session_policy, estimator, prior_working, prior_events, mode = _telemetry_context(
        new_from_transcript=new_from_transcript,
        working=working,
        events=events,
        config=config,
    )
    cum_items = list(prior_events)
    user_ns = getattr(
        session_policy,
        "turn_user_namespace",
        "numeric" if mode in {"role_partitioned", "role"} else "nato",
    )
    if mode not in {"role_partitioned", "role"}:
        user_ns = getattr(session_policy, "turn_assistant_namespace", "nato")

    prior_actual_turns = count_actual_turns(
        prior_working,
        role="user" if mode in {"role_partitioned", "role"} else None,
        mode=mode,
    )
    dwell_ms = compute_human_dwell_ms(prior_events)
    known_ids = [
        eid
        for item in events
        if isinstance(item, dict) and isinstance((eid := item.get("id")), str)
    ]
    current_parent_id = next(
        (
            item["id"]
            for item in reversed(prior_events)
            if isinstance(item, dict)
            and "role" in item
            and "content" in item
            and isinstance(item.get("id"), str)
        ),
        None,
    )
    human_turn_count = 0
    for node in new_from_transcript:
        cum_items.append(node)
        predicted_id = (
            node["id"]
            if isinstance(node.get("id"), str)
            else message_id_for(
                parent=current_parent_id,
                role=str(node.get("role", "user")),
                content=str(node.get("content", "")),
            )
        )
        if predicted_id not in known_ids:
            known_ids.append(predicted_id)
        current_parent_id = predicted_id
        if is_human_user_turn(node):
            turn_idx = prior_actual_turns + human_turn_count
            human_turn_count += 1
            user_handle = allocate_turn_handle(
                turn_idx,
                namespace=user_ns,
                role="user",
            )
            tokens_count = compute_cumulative_tokens(cum_items, heuristic=estimator)
            node_hint = format_short_message_id(predicted_id, known_ids)
            decorate_user_turn_node(
                node,
                style=telemetry_style,
                turn_id=user_handle,
                duration_ms=dwell_ms,
                tokens=tokens_count,
                node_hint=node_hint,
            )
    return new_from_transcript


def _decorate_result_telemetry(
    *,
    new_from_transcript: list[dict],
    consequences: list[dict],
    frontier: dict | None,
    working: list[dict],
    events: list[dict],
    config: OperatorConfig,
) -> list[dict]:
    telemetry_style = getattr(getattr(config, "session", None), "telemetry_decorations", "off")
    if telemetry_style not in {"compact", "inline", "comment"}:
        return consequences

    result_nodes = [node for node in consequences if node.get("role") == "result"]
    if not result_nodes:
        return consequences

    from .turn_telemetry import (
        compute_cumulative_tokens,
        count_actual_turns,
        decorate_result_node,
        format_result_hierarchical_id,
        resolve_node_handle,
    )

    _policy, estimator, _prior_working, prior_events, mode = _telemetry_context(
        new_from_transcript=new_from_transcript,
        working=working,
        events=events,
        config=config,
    )
    cum_items = [*prior_events, *new_from_transcript]
    frontier_idx = (
        count_actual_turns(working[: working.index(frontier) + 1], mode=mode) - 1
        if frontier in working
        else (count_actual_turns(working, mode=mode) - 1 if working else 0)
    )
    parent_handle = resolve_node_handle(frontier, max(0, frontier_idx))
    for op_idx, node in enumerate(result_nodes, start=1):
        cum_items.append(node)
        tokens_count = compute_cumulative_tokens(cum_items, heuristic=estimator)
        hierarchical_id = format_result_hierarchical_id(
            parent_handle,
            plan_index=node.get("plan_index", 1),
            op_index=op_idx,
        )
        decorate_result_node(
            node,
            style=telemetry_style,
            turn_id=hierarchical_id,
            tokens=tokens_count,
        )
    return consequences


def _decorate_step_telemetry(
    *,
    new_from_transcript: list[dict],
    consequences: list[dict],
    frontier: dict | None,
    working: list[dict],
    events: list[dict],
    config: OperatorConfig,
) -> tuple[list[dict], list[dict]]:
    decorated_new = _decorate_user_telemetry(
        new_from_transcript=new_from_transcript,
        working=working,
        events=events,
        config=config,
    )
    decorated_consequences = _decorate_result_telemetry(
        new_from_transcript=decorated_new,
        consequences=consequences,
        frontier=frontier,
        working=working,
        events=events,
        config=config,
    )
    return decorated_new, decorated_consequences


def _frontier_has_callable_intent(
    *, step_mod, frontier: dict | None, working: list[dict], config
) -> bool:
    if not isinstance(frontier, dict):
        return False
    intents = _collect_frontier_intents(
        step_mod=step_mod, frontier=frontier, working=working, config=config
    )
    return any(
        (
            intents.plan is not None,
            intents.staged_plan,
            config.extraction.operator_command
            and step_mod._extract_operator_command(frontier["content"]) is not None,
            intents.shell_command is not None,
            intents.shell_argv is not None,
            intents.loose_command is not None,
            not intents.turn_inert
            and frontier.get("role") == "assistant"
            and _select_assistant_plan_candidates(
                content=frontier["content"],
                plan=intents.plan,
                yaml_position=config.extraction.yaml_position,
            ),
        )
    )


def _frontier_callable_near_miss_error(*, step_mod, frontier: dict | None, config) -> str | None:
    if (
        not isinstance(frontier, dict)
        or frontier.get("role") != "assistant"
        or not (content := str(frontier.get("content", "")))
    ):
        return None
    if xml_error := diagnose_xml_fence_near_miss(content):
        return xml_error
    if not any(token in content for token in ("operation:", "tool_name:", "command:", "cmd:")):
        return None
    extractor = getattr(step_mod, "_extract_frontier_assistant_candidates", None)
    if not callable(extractor):
        return None
    candidates, skipped = extractor(
        content, projection_shape=getattr(config.extraction, "projection_shape", "auto")
    )
    if candidates or not skipped or "yaml parse error" not in skipped[0]:
        return None
    return (
        "[ERROR] callable-looking assistant block is not valid YAML for extraction\n" + skipped[0]
    )
