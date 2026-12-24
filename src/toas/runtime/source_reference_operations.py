"""Local transcript operations for referencing assistant-authored plans."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

from ..tools import REGISTRY
from .executable_grants import ExecutableGrantPolicy
from .fence_activation import classify_fence_activation
from .frontier_resolution import extract_plan_source
from .intent_arbitration_edges import select_user_intent_candidates
from .markdown_fence import scan_markdown_fences
from .operator_command_context import OperatorCommandContext
from .plan_recovery_projection import RecoveryRenderOptions, authored_fence_with_context
from .retry_materialization import materialize_executable_fence_timeout, materialize_yaml_timeout
from .toolset_fence_lanes import (
    is_toolset_fence,
    materialize_python_toolset_timeout,
    render_python_toolset_slice,
)
from .xml_tool_call_lanes import extract_malformed_xml_fence_repairs

_SELECTOR_RE = re.compile(r"^p(?P<plan>-?[1-9][0-9]*)(?:\.o(?P<operation>-?[1-9][0-9]*))?(?P<tail>\.\.)?$")
RUN_USAGE = "/run [pN|pN..|pN.oM|pN.oM..|oM|oM..] [--bounded]"
STAGE_USAGE = "/stage [pN|pN..|pN.oM|pN.oM..|oM|oM..]"
_USAGE = f"usage: {RUN_USAGE} | {STAGE_USAGE}"
_OPERATION_SELECTOR_RE = re.compile(r"^o(?P<operation>-?[1-9][0-9]*)(?P<tail>\.\.)?$")


@dataclass(frozen=True)
class SourceSelection:
    """A resolved, source-ordered selection from one assistant turn."""

    plan: list[dict]
    selector: str
    source_plan_start: int
    source_operation_start: int
    source_operation_end: int
    operation_sources: tuple[str, ...] = ()
    operation_forms: tuple[str, ...] = ()
    continue_on_error: bool = False


def _latest_assistant_message(working: list[dict]) -> tuple[dict, int]:
    # The trailing frontier is the current command. Results and intervening
    # user turns do not change the lexical source root.
    for index in range(len(working) - 2, -1, -1):
        message = working[index]
        if message.get("role") in {"assistant", "state", "state-diff"}:
            return message, index
    raise ValueError("no prior assistant message available for source reference")


def _parse_selector(args: list[str], *, command: str) -> tuple[int | None, int | None, bool]:
    if len(args) > 1:
        raise ValueError(_USAGE)
    if not args:
        return None, None, True
    operation_match = _OPERATION_SELECTOR_RE.fullmatch(args[0])
    if operation_match is not None:
        return 1, int(operation_match["operation"]), bool(operation_match["tail"])
    match = _SELECTOR_RE.fullmatch(args[0])
    if match is None:
        raise ValueError(_USAGE)
    plan = int(match["plan"])
    operation = int(match["operation"]) if match["operation"] else None
    return plan, operation, bool(match["tail"])


def _resolve_index(value: int, size: int, *, label: str) -> int:
    resolved = value if value > 0 else size + value + 1
    if resolved < 1 or resolved > size:
        raise ValueError(f"{label} index out of range: {value}")
    return resolved


def _assistant_candidates(*, step_mod, content: str, context: OperatorCommandContext) -> list[dict]:
    selector = getattr(step_mod, "_select_assistant_plan_candidates", None)
    if callable(selector):
        candidates = selector(
            content=content,
            plan=None,
            yaml_position="any",
        )
    else:
        candidates = select_user_intent_candidates(
            content=content,
            plan=None,
            operator_command=None,
            shell_command=None,
            shell_argv=None,
            yaml_position="any",
            include_plan_candidates=True,
            include_shell_candidates=False,
        )
    return [candidate for candidate in candidates if candidate.get("kind") == "plan"]


def _candidate_operation_sources(*, content: str, candidate: dict, plan: list[dict]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    source_plan = extract_plan_source(content, plan=plan, source_position=candidate.get("position"))
    if source_plan is not None:
        return source_plan.operation_sources, tuple("yaml" for _ in plan)
    position = candidate.get("position")
    fence = next((item for item in scan_markdown_fences(content) if item.opening_offset == position), None)
    if fence is not None:
        activation = classify_fence_activation(fence)
        if activation.status == "active":
            if is_toolset_fence(activation) and activation.language == "python":
                sources = tuple(
                    render_python_toolset_slice(fence, content=content, start=idx, end=idx + 1)
                    for idx in range(len(plan))
                )
                return sources, tuple("python_toolset" for _ in plan)
            if activation.language in {"json", "yaml"} or len(plan) == 1:
                # JSON/YAML fences preview the complete fence even for an operation selection.
                source = authored_fence_with_context(fence, activation, content=content)
                return (source,) * len(plan), ("fence",) * len(plan)
    return tuple("" for _ in plan), tuple("unknown" for _ in plan)


def _no_addressable_plans_error(source_content: str) -> ValueError:
    if extract_malformed_xml_fence_repairs(source_content):
        return ValueError(
            "latest assistant message has no addressable executable plans; "
            "run `/extract` to normalize malformed XML <tool_call> fence-verb blocks"
        )
    return ValueError("latest assistant message has no addressable executable plans")


def resolve_source_selections(
    *, step_mod, context: OperatorCommandContext, args: list[str], command: str
) -> tuple[list[SourceSelection], dict]:
    source, source_index = _latest_assistant_message(context.working)
    source_content = str(source.get("content", ""))
    source_continue_on_error = False
    if source.get("role") in {"state", "state-diff"}:
        from .state_step import parse_state_turn

        source_continue_on_error = bool(parse_state_turn(source).get("continue_on_error", False))
    plan_index, operation_index, tail = _parse_selector(args, command=command)
    candidates = _assistant_candidates(step_mod=step_mod, content=source_content, context=context)
    if not candidates:
        raise _no_addressable_plans_error(source_content)

    if plan_index is None:
        plan_start = 1
        plan_end = len(candidates)
    else:
        plan_start = _resolve_index(plan_index, len(candidates), label="plan")
        plan_end = len(candidates) if tail and operation_index is None else plan_start

    selections: list[SourceSelection] = []
    for candidate_number in range(plan_start, plan_end + 1):
        candidate = candidates[candidate_number - 1]
        plan = list(candidate["value"])
        if not plan:
            continue
        operation_sources, operation_forms = _candidate_operation_sources(content=source_content, candidate=candidate, plan=plan)
        if operation_index is None:
            operation_start = 1
            operation_end = len(plan)
        else:
            operation_start = _resolve_index(operation_index, len(plan), label="operation")
            operation_end = len(plan) if tail else operation_start
        selections.append(
            SourceSelection(
                plan=plan[operation_start - 1 : operation_end],
                selector=(
                    f"p{candidate_number}"
                    + (f".o{operation_start}" if operation_index is not None else "")
                    + (".." if tail else "")
                ),
                source_plan_start=candidate_number,
                source_operation_start=operation_start,
                source_operation_end=operation_end,
                operation_sources=operation_sources[operation_start - 1 : operation_end],
                operation_forms=operation_forms[operation_start - 1 : operation_end],
                continue_on_error=source_continue_on_error,
            )
        )

    if operation_index is not None and tail and plan_index is not None:
        # An operation tail crosses later plans in source order. Add those
        # plans as complete selections, preserving one canonical coordinate
        # space and making the resolved projection stable.
        for candidate_number in range(plan_start + 1, len(candidates) + 1):
            plan = list(candidates[candidate_number - 1]["value"])
            if plan:
                operation_sources, operation_forms = _candidate_operation_sources(
                    content=source_content, candidate=candidates[candidate_number - 1], plan=plan
                )
                selections.append(
                    SourceSelection(
                        plan=plan,
                        selector=f"p{candidate_number}",
                        source_plan_start=candidate_number,
                        source_operation_start=1,
                        source_operation_end=len(plan),
                        operation_sources=operation_sources,
                        operation_forms=operation_forms,
                        continue_on_error=source_continue_on_error,
                    )
                )

    if not selections:
        raise ValueError("source selection contains no executable operations")
    return selections, {"message_index": source_index, "message_id": source.get("id"), "candidate_count": len(candidates)}


def _reference_content(selections: list[SourceSelection]) -> str:
    if len(selections) == 1:
        return "/run " + selections[0].selector
    first = selections[0]
    if all(
        selection.source_operation_start == 1
        and selection.source_operation_end == len(selection.plan)
        for selection in selections
    ):
        return f"/run p{first.source_plan_start}.."
    return "/run " + selections[0].selector


def _stage(selections: list[SourceSelection], provenance: dict) -> list[dict]:
    content = _reference_content(selections)
    return [
        {
            "role": "user",
            "content": content,
            "provenance": {
                "source": "assistant_reference",
                "mode": "quiet_stage",
                "reference": provenance,
            },
        }
    ]


def _materialize_retry_projection(
    *,
    selections: list[SourceSelection],
    plan: list[dict],
    nodes: list[dict],
    assistant_timeout_s: int,
) -> tuple[str | None, str | None, str | None]:
    failed_index = _failed_index(nodes)
    retry_source = _selected_source_for_index(selections=selections, index=failed_index) if failed_index is not None else None
    if failed_index is None or retry_source is None:
        return None, None, None
    retry_form = _selected_form_for_index(selections=selections, index=failed_index)
    call = plan[failed_index]
    tool = REGISTRY.get(cast(str, call.get("tool_name")))
    needs_timeout = tool is not None and "timeout_s" in tool.optional_args
    retry_yaml: str | None = None
    retry_content: str | None = None
    reason: str | None = None
    if retry_form == "python_toolset":
        if (
            needs_timeout
            and "timeout_s" not in call.get("args", {})
            and isinstance(assistant_timeout_s, int)
            and assistant_timeout_s > 0
        ):
            retry_content = materialize_python_toolset_timeout(content=retry_source, timeout_s=assistant_timeout_s)
        else:
            retry_content = retry_source
    elif retry_form == "fence":
        if needs_timeout:
            materialization = materialize_executable_fence_timeout(
                content=retry_source, opening_offset=0, timeout_s=assistant_timeout_s
            )
            retry_content, reason = (materialization.content or retry_source), materialization.reason
        else:
            retry_content = retry_source
    elif retry_form == "yaml":
        if needs_timeout:
            materialization = materialize_yaml_timeout(content=retry_source, call=call, timeout_s=assistant_timeout_s)
            retry_yaml, reason = (materialization.content or retry_source), materialization.reason
        else:
            retry_yaml = retry_source
    return retry_yaml, retry_content, reason


def _run(
    *, selections: list[SourceSelection], provenance: dict, step_mod, context: OperatorCommandContext, bounded: bool = False,
) -> list[dict]:
    plan = [call for selection in selections for call in selection.plan]
    batch_continue_on_error = any(selection.continue_on_error for selection in selections)
    env_modifiers = step_mod.resolve_effective_env_modifiers(context.working)
    run_context = {
        "command_cwd": context.command_cwd,
        "workspace_mode": context.workspace_mode,
        "workspace_roots": context.workspace_roots,
        "env_modifiers": env_modifiers,
        "stream_stdout_enabled": step_mod.resolve_effective_shell_stream_stdout(context.config, env_modifiers),
    }

    def execute_bounded(calls, *, allow_all_commands: bool = False):
        extra = {"executable_grant_policy": ExecutableGrantPolicy(default=True)} if allow_all_commands else {}
        return step_mod._execute_plan(
            calls,
            origin_role="assistant",
            assistant_timeout_s=context.config.shell.assistant_timeout_s,
            shell_allowed_commands=step_mod.resolve_effective_shell_allowed(context.working, context.config, context.events),
            continue_on_error=batch_continue_on_error,
            **extra,
            **run_context,
        )

    if bounded:
        nodes = execute_bounded(plan, allow_all_commands=True)
    elif context.frontier_role in {"user", "control"} and any(call.get("tool_name") in {"exec", "shell", "shell_script"} for call in plan):
        nodes = step_mod._execute_plan_user_context(
            plan,
            origin_role="user",
            execute_non_shell=execute_bounded,
            continue_on_error=batch_continue_on_error,
            **run_context,
        )
    else:
        nodes = execute_bounded(plan)
    for node in nodes:
        if isinstance(node, dict):
            node["source_reference"] = provenance
    from .step_runtime import _append_plan_recovery_consequence

    retry_yaml, retry_content, reason = _materialize_retry_projection(
        selections=selections, plan=plan, nodes=nodes, assistant_timeout_s=context.config.shell.assistant_timeout_s,
    )
    _append_plan_recovery_consequence(
        consequences=nodes,
        plan=plan,
        results=nodes,
        frontier_content="",
        allow_failure_recovery=not batch_continue_on_error,
        recovery=RecoveryRenderOptions(
            retry_source=retry_yaml,
            retry_content=retry_content,
            retry_note=(
                f"Timeout could not be safely materialized: {reason}. "
                "Copy only the failed operation into an executable block and set its timeout explicitly before stepping."
                if reason is not None else None
            ),
            remainder_reference=_tail_reference(selections=selections, results=nodes, bounded=bounded),
            recovery_provenance={"source_reference": provenance},
        ),
    )
    return nodes


def _completed_shell_failure(node: dict) -> bool:
    payload = node.get("payload")
    return (
        isinstance(payload, dict)
        and payload.get("tool_name") in {"exec", "shell", "shell_script"}
        and type(payload.get("exit_code")) is int
    )


def _tail_selectors_for_failure(*, selections: list[SourceSelection], failed_index: int) -> list[str]:
    position = 0
    for selection_index, selection in enumerate(selections):
        selection_end = position + len(selection.plan)
        if failed_index < selection_end:
            offset = failed_index - position
            next_operation = selection.source_operation_start + offset + 1
            if next_operation <= selection.source_operation_end:
                if not selection.selector.endswith("..") and len(selections) == 1:
                    return [
                        f"p{selection.source_plan_start}.o{operation}"
                        for operation in range(next_operation, selection.source_operation_end + 1)
                    ]
                return [f"p{selection.source_plan_start}.o{next_operation}.."]
            next_selection = selections[selection_index + 1 :]
            if next_selection:
                return [f"p{next_selection[0].source_plan_start}.."]
            return []
        position = selection_end
    return []


def _failed_index(nodes: list[dict]) -> int | None:
    for index, node in enumerate(nodes):
        payload = node.get("payload") if isinstance(node, dict) else None
        if isinstance(payload, dict) and payload.get("ok") is False:
            return index
    return None


def _selected_source_for_index(*, selections: list[SourceSelection], index: int) -> str | None:
    position = 0
    for selection in selections:
        end = position + len(selection.plan)
        if index < end:
            source_index = index - position
            return selection.operation_sources[source_index] or None
        position = end
    return None


def _selected_form_for_index(*, selections: list[SourceSelection], index: int) -> str | None:
    position = 0
    for selection in selections:
        end = position + len(selection.plan)
        if index < end:
            source_index = index - position
            return selection.operation_forms[source_index] if source_index < len(selection.operation_forms) else None
        position = end
    return None


def _tail_reference(*, selections: list[SourceSelection], results: list[dict], bounded: bool) -> str | None:
    failed_index = _failed_index(results)
    if failed_index is None or _completed_shell_failure(results[failed_index]):
        return None
    selectors = _tail_selectors_for_failure(selections=selections, failed_index=failed_index)
    if not selectors:
        return None
    authority = "bounded" if bounded else "user shell authority"
    flag = " --bounded" if bounded else ""
    commands = "\n".join(f"/run {selector}{flag}" for selector in selectors)
    return f"Remaining referenced assistant source ({authority}):\n\n{commands}"


def _split_run_flags(args: list[str], *, command: str) -> tuple[list[str], bool]:
    bounded = False
    selector_args: list[str] = []
    for arg in args:
        if arg == "--bounded":
            if command != "run" or bounded:
                raise ValueError(_USAGE)
            bounded = True
        else:
            selector_args.append(arg)
    return selector_args, bounded


def handle_source_reference_commands(
    command: str,
    args: list[str],
    *,
    step_mod,
    context: OperatorCommandContext,
) -> list[dict] | None:
    if command not in {"run", "stage"}:
        return None
    selector_args, bounded = _split_run_flags(args, command=command)
    selections, provenance = resolve_source_selections(
        step_mod=step_mod, context=context, args=selector_args, command=command,
    )
    provenance = {**provenance, "operation": command, "selectors": [selection.selector for selection in selections]}
    if command == "stage":
        return _stage(selections, provenance)
    return _run(selections=selections, provenance=provenance, step_mod=step_mod, context=context, bounded=bounded)
