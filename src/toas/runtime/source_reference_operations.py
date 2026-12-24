"""Local transcript operations for referencing assistant-authored plans."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

import yaml

from ..tools import REGISTRY
from .executable_grants import ExecutableGrantPolicy
from .fence_activation import classify_fence_activation
from .intent_arbitration_edges import select_user_intent_candidates
from .markdown_fence import scan_markdown_fences
from .operator_command_context import OperatorCommandContext
from .plan_recovery_projection import (
    RecoveryRenderOptions,
    RemainderSegment,
    authored_fence_with_context,
    resolve_failed_candidate_retry,
)
from .retry_materialization import materialize_executable_fence_timeout, materialize_yaml_timeout
from .tool_plan_normalization import normalize_tool_plan
from .toolset_fence_lanes import (
    is_toolset_fence,
    materialize_python_toolset_timeout,
)
from .xml_tool_call_lanes import extract_malformed_xml_fence_repairs

_SELECTOR_RE = re.compile(
    r"^p(?P<plan>-?[1-9][0-9]*)(?:\.o(?P<operation>-?[1-9][0-9]*))?(?P<tail>\.\.)?$"
)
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
    source_content: str
    candidate: dict
    continue_on_error: bool = False


def _latest_assistant_message(working: list[dict]) -> tuple[dict, int]:
    # The trailing frontier is the current command. Results and intervening
    # user turns do not change the lexical source root.
    for index in range(len(working) - 2, -1, -1):
        message = working[index]
        if message.get("role") in {"assistant", "state", "state-diff"}:
            return message, index
    raise ValueError("no prior assistant message available for source reference")


def _parse_selector(args: list[str]) -> tuple[int | None, int | None, bool]:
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


def assistant_candidates(content: str, *, step_mod=None) -> list[dict]:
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
    candidates = assistant_candidates(source_content, step_mod=step_mod)
    selections = select_source_operations(
        source_content, candidates, args, continue_on_error=source_continue_on_error
    )
    return selections, {
        "message_index": source_index,
        "message_id": source.get("id"),
        "candidate_count": len(candidates),
    }


def select_source_operations(
    source_content: str,
    candidates: list[dict],
    args: list[str],
    *,
    continue_on_error: bool = False,
) -> list[SourceSelection]:
    plan_index, operation_index, tail = _parse_selector(args)
    if not candidates:
        raise _no_addressable_plans_error(source_content)

    plan_start = _resolve_index(plan_index or 1, len(candidates), label="plan")
    selections: list[SourceSelection] = []
    for candidate_number in range(plan_start, (len(candidates) if tail else plan_start) + 1):
        candidate = candidates[candidate_number - 1]
        plan = candidate["value"]
        if not plan:
            continue
        # An operation tail continues through complete later plans.
        selected_operation = operation_index if candidate_number == plan_start else None
        operation_start = (
            _resolve_index(selected_operation, len(plan), label="operation")
            if selected_operation
            else 1
        )
        operation_end = len(plan) if tail or selected_operation is None else operation_start
        selections.append(
            SourceSelection(
                plan=plan[operation_start - 1 : operation_end],
                selector=(
                    f"p{candidate_number}"
                    + (f".o{operation_start}" if selected_operation is not None else "")
                    + (
                        ".."
                        if tail and (operation_index is None or selected_operation is not None)
                        else ""
                    )
                ),
                source_plan_start=candidate_number,
                source_operation_start=operation_start,
                source_operation_end=operation_end,
                source_content=source_content,
                candidate=candidate,
                continue_on_error=continue_on_error,
            )
        )
    if not selections:
        raise ValueError("source selection contains no executable operations")
    return selections


def _reference_content(selections: list[SourceSelection]) -> str:
    first = selections[0]
    if len(selections) > 1 and first.source_operation_start == 1:
        return f"/run p{first.source_plan_start}.."
    return "/run " + first.selector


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


def operation_source(
    selection: SourceSelection, offset: int, *, isolate_flow: bool = True
) -> tuple[str | None, str | None]:
    """Resolve a single operation against the original unsliced plan and authored position."""
    source, fence = resolve_failed_candidate_retry(
        frontier_content=selection.source_content,
        retry_call=selection.plan[offset],
        source=RemainderSegment(
            selection.candidate["value"],
            selection.source_operation_start - 1 + offset,
            selection.candidate.get("position"),
        ),
        partial_apply_patch=False,
        isolate_flow=isolate_flow,
    )
    # Timeout materialization validates the patched span against the selected call.
    if isolate_flow and source is not None:
        try:
            if normalize_tool_plan(yaml.safe_load(source))[0] != [selection.plan[offset]]:
                return None, None
        except yaml.YAMLError:
            return None, None
    return source, fence


def _materialize_retry_projection(
    *,
    selections: list[SourceSelection],
    nodes: list[dict],
    assistant_timeout_s: int,
) -> tuple[str | None, str | None, str | None]:
    failed_index = _failed_index(nodes)
    if failed_index is None:
        return None, None, None
    operations = (
        (selection, offset) for selection in selections for offset in range(len(selection.plan))
    )
    selection, offset = next(item for index, item in enumerate(operations) if index == failed_index)
    return _materialize_operation(selection, offset, assistant_timeout_s)


def _materialize_operation(
    selection: SourceSelection,
    offset: int,
    timeout_s: int,
) -> tuple[str | None, str | None, str | None]:
    call = selection.plan[offset]
    tool = REGISTRY.get(cast(str, call.get("tool_name")))
    needs_timeout = tool is not None and "timeout_s" in tool.optional_args
    source, fence_text = operation_source(selection, offset, isolate_flow=not needs_timeout)
    if source is not None:
        if needs_timeout:
            patched = materialize_yaml_timeout(content=source, call=call, timeout_s=timeout_s)
            return patched.content or source, None, patched.reason
        return source, None, None
    if fence_text is None and needs_timeout and selection.candidate.get("position") is not None:
        return None, None, "the authored operation cannot be isolated"
    if fence_text is None or not needs_timeout:
        return None, fence_text, None
    fence = scan_markdown_fences(fence_text)[-1]
    activation = classify_fence_activation(fence)
    if is_toolset_fence(activation) and activation.language == "python":
        if "timeout_s" not in call.get("args", {}) and isinstance(timeout_s, int) and timeout_s > 0:
            fence_text = materialize_python_toolset_timeout(content=fence_text, timeout_s=timeout_s)
        return None, fence_text, None
    if activation.language in {"json", "yaml"}:
        # A refusal previews the complete authored fence, inside the inert recovery wrapper.
        original = next(
            item
            for item in scan_markdown_fences(selection.source_content)
            if item.opening_offset == selection.candidate.get("position")
        )
        fence_text = authored_fence_with_context(
            original, activation, content=selection.source_content
        )
    patched = materialize_executable_fence_timeout(
        content=fence_text, opening_offset=0, timeout_s=timeout_s
    )
    return None, patched.content or fence_text, patched.reason


def _run(
    *,
    selections: list[SourceSelection],
    provenance: dict,
    step_mod,
    context: OperatorCommandContext,
    bounded: bool = False,
) -> list[dict]:
    plan = [call for selection in selections for call in selection.plan]
    batch_continue_on_error = any(selection.continue_on_error for selection in selections)
    env_modifiers = step_mod.resolve_effective_env_modifiers(context.working)
    run_context = {
        "command_cwd": context.command_cwd,
        "workspace_mode": context.workspace_mode,
        "workspace_roots": context.workspace_roots,
        "env_modifiers": env_modifiers,
        "stream_stdout_enabled": step_mod.resolve_effective_shell_stream_stdout(
            context.config, env_modifiers
        ),
    }

    def execute_bounded(calls, *, allow_all_commands: bool = False):
        extra = (
            {"executable_grant_policy": ExecutableGrantPolicy(default=True)}
            if allow_all_commands
            else {}
        )
        return step_mod._execute_plan(
            calls,
            origin_role="assistant",
            assistant_timeout_s=context.config.shell.assistant_timeout_s,
            shell_allowed_commands=step_mod.resolve_effective_shell_allowed(
                context.working, context.config, context.events
            ),
            continue_on_error=batch_continue_on_error,
            **extra,
            **run_context,
        )

    if bounded:
        nodes = execute_bounded(plan, allow_all_commands=True)
    elif context.frontier_role in {"user", "control"} and any(
        call.get("tool_name") in {"exec", "shell", "shell_script"} for call in plan
    ):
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
        selections=selections,
        nodes=nodes,
        assistant_timeout_s=context.config.shell.assistant_timeout_s,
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
                if reason is not None
                else None
            ),
            remainder_reference=_tail_reference(
                selections=selections, results=nodes, bounded=bounded
            ),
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


def tail_selectors(*, selections: list[SourceSelection], failed_index: int) -> list[str]:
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


def render_run_commands(selectors: list[str], *, bounded: bool) -> str:
    flag = " --bounded" if bounded else ""
    return "\n".join(f"/run {selector}".strip() + flag for selector in selectors)


def _tail_reference(
    *, selections: list[SourceSelection], results: list[dict], bounded: bool
) -> str | None:
    failed_index = _failed_index(results)
    if failed_index is None or _completed_shell_failure(results[failed_index]):
        return None
    selectors = tail_selectors(selections=selections, failed_index=failed_index)
    if not selectors:
        return None
    authority = "bounded" if bounded else "user shell authority"
    commands = render_run_commands(selectors, bounded=bounded)
    return f"Remaining referenced assistant source ({authority}):\n\n{commands}"


def split_run_flags(args: list[str], *, command: str) -> tuple[list[str], bool]:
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
    selector_args, bounded = split_run_flags(args, command=command)
    selections, provenance = resolve_source_selections(
        step_mod=step_mod,
        context=context,
        args=selector_args,
        command=command,
    )
    provenance = {
        **provenance,
        "operation": command,
        "selectors": [selection.selector for selection in selections],
    }
    if command == "stage":
        return _stage(selections, provenance)
    return _run(
        selections=selections,
        provenance=provenance,
        step_mod=step_mod,
        context=context,
        bounded=bounded,
    )
