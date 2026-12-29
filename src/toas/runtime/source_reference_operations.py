"""Local transcript operations for referencing assistant-authored plans."""

from __future__ import annotations

from dataclasses import replace
from typing import cast

from ..tools import REGISTRY
from .executable_grants import ExecutableGrantPolicy
from .fence_activation import classify_fence_activation
from .frontier_resolution import RETRY_HEADING, STAGED_HEADING
from .markdown_fence import scan_markdown_fences
from .operator_command_context import OperatorCommandContext
from .plan_recovery_projection import (
    RecoveryRenderOptions,
    RemainderSegment,
    authored_fence_with_context,
    pending_retry,
    resolve_failed_candidate_retry,
)
from .retry_materialization import materialize_executable_fence_timeout, materialize_yaml_timeout
from .source_selection import (
    SourceSelection,
    parse_run_line,
    referenced_plan,
    resolve_reference,
    resolve_source_selections,
    same_plan,
    split_run_flags,
)
from .toolset_fence_lanes import (
    is_toolset_fence,
    materialize_python_toolset_timeout,
)
from .turn_telemetry import format_result_hierarchical_id

REFERENCE_REMAINDER_HEADING = "Remaining referenced assistant source"


def retry_for_review(content: str) -> tuple[str, str, str] | None:
    """Isolate the active fence even when a repeated failure drops the retry heading."""
    headed = content.startswith(RETRY_HEADING)
    if not headed and not content.startswith("```"):
        return None
    fences = scan_markdown_fences(content)
    if not fences or content[: fences[0].opening_offset].strip() not in {"", RETRY_HEADING}:
        if headed:
            raise ValueError("cannot isolate the active retry for view conversion")
        return None
    first = fences[0]
    start, end = first.opening_offset, first.closing_line_end
    active = content[start:end].rstrip("\n")
    suffix = content[start + len(active) :]
    if (
        headed
        or suffix.lstrip().startswith((REFERENCE_REMAINDER_HEADING, STAGED_HEADING))
        or pending_retry(content)
    ):
        return content[:start], active, suffix
    return None


def _reference_content(selections: list[SourceSelection]) -> str:
    first = selections[0]
    if len(selections) > 1 and first.source_operation_start == 1:
        return f"/run p{first.source_plan_start}.."
    return "/run " + first.selector


def _stage(selections: list[SourceSelection], provenance: dict, args: list[str]) -> list[dict]:
    content = f"/run {args[0]}" if selections[0].turn else _reference_content(selections)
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
    return resolve_failed_candidate_retry(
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


def execute_reference_plan(
    *,
    plan: list[dict],
    step_mod,
    context,
    bounded: bool,
    batch_continue_on_error: bool,
) -> list[dict]:
    workspace = getattr(context, "workspace", context)
    env_modifiers = step_mod.resolve_effective_env_modifiers(context.working)
    run_context = {
        "command_cwd": workspace.command_cwd,
        "workspace_mode": workspace.workspace_mode,
        "workspace_roots": workspace.workspace_roots,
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
        return execute_bounded(plan, allow_all_commands=True)
    if context.working[-1]["role"] in {"user", "control"} and any(
        call.get("tool_name") in {"exec", "shell", "shell_script"} for call in plan
    ):
        return step_mod._execute_plan_user_context(
            plan,
            origin_role="user",
            execute_non_shell=execute_bounded,
            continue_on_error=batch_continue_on_error,
            **run_context,
        )
    return execute_bounded(plan)


def _recovery_options(
    selections: list[SourceSelection],
    context,
    *,
    bounded: bool,
    edited: list[dict] | None,
    attempted: int,
) -> RecoveryRenderOptions:
    if edited is not None:
        from .plan_recovery_projection import stage_pending_retry
        from .staged_plan_rendering import render_plan_view

        if attempted >= len(edited):
            return RecoveryRenderOptions()
        heading = context.working[-1]["content"].partition("\n")[0]
        body = render_plan_view(edited[attempted:], view="yaml").text
        return RecoveryRenderOptions(
            remainder_reference=stage_pending_retry(f"{heading}\n\n{body}")
        )

    operations = [
        (selection, offset) for selection in selections for offset in range(len(selection.plan))
    ]
    return RecoveryRenderOptions(
        materialize=lambda index: _materialize_operation(
            *operations[index], context.config.shell.assistant_timeout_s
        ),
        remainder_reference=_tail_reference(selections, attempted, bounded=bounded),
    )


def _run(
    *,
    selections: list[SourceSelection],
    provenance: dict,
    step_mod,
    context,
    bounded: bool = False,
    edited: list[dict] | None = None,
) -> list[dict]:
    plan = edited if edited is not None else referenced_plan(selections)
    batch_continue_on_error = any(selection.continue_on_error for selection in selections)
    nodes = execute_reference_plan(
        plan=plan,
        step_mod=step_mod,
        context=context,
        bounded=bounded,
        batch_continue_on_error=batch_continue_on_error,
    )
    source_ids = (
        format_result_hierarchical_id(
            selection.turn, plan_index=selection.source_plan_start, op_index=operation
        )
        for selection in selections
        for operation in range(selection.source_operation_start, selection.source_operation_end + 1)
    )
    for node in nodes:
        if isinstance(node, dict):
            node["source_reference"] = provenance
            if selections[0].turn and edited is None:
                node["_source_turn_id"] = next(source_ids)
            if provenance["message_id"] is None:
                node["_source_distance"] = len(context.working) - 1 - provenance["message_index"]
    from .frontier_plan_execution import build_plan_recovery_consequence

    options = _recovery_options(
        selections, context, bounded=bounded, edited=edited, attempted=len(nodes)
    )
    recovery_node = build_plan_recovery_consequence(
        plan=plan,
        results=nodes,
        frontier_content="",
        allow_failure_recovery=not batch_continue_on_error,
        recovery=replace(options, recovery_provenance={"source_reference": provenance}),
    )
    if recovery_node is not None:
        nodes.append(recovery_node)
    return nodes


def run_materialized_reference(env, line: str, candidates: list[dict]) -> list[dict]:
    """Execute only the visible edited proposal, retaining the reference's authority."""
    parsed = parse_run_line(line)
    if parsed is None or not candidates or any(c["kind"] != "plan" for c in candidates):
        raise ValueError("expected a staged /run reference and callable plan")
    selector, bounded = parsed
    selections, provenance = resolve_reference(
        env.working[:-1], [selector] if selector else [], session=env.config.session
    )
    plan = [call for candidate in candidates for call in candidate["value"]]
    unchanged = same_plan(plan, referenced_plan(selections))
    return _run(
        selections=selections,
        provenance={
            **provenance,
            "operation": "run",
            "selectors": [s.selector for s in selections],
        },
        step_mod=env.step_mod,
        context=env,
        bounded=bounded,
        edited=None if unchanged else plan,
    )


def _tail_reference(
    selections: list[SourceSelection], attempted: int, *, bounded: bool
) -> str | None:
    selectors = tail_selectors(selections=selections, failed_index=attempted - 1)
    if not selectors:
        return None
    authority = "bounded" if bounded else "user shell authority"
    commands = render_run_commands(selectors, bounded=bounded)
    return f"{REFERENCE_REMAINDER_HEADING} ({authority}):\n\n{commands}"


def tail_selectors(*, selections: list[SourceSelection], failed_index: int) -> list[str]:
    position = 0
    for selection_index, selection in enumerate(selections):
        selection_end = position + len(selection.plan)
        if failed_index < selection_end:
            prefix = f"{selection.turn}." if selection.turn else ""
            offset = failed_index - position
            next_operation = selection.source_operation_start + offset + 1
            if next_operation <= selection.source_operation_end:
                if not selection.selector.endswith("..") and len(selections) == 1:
                    return [
                        f"{prefix}p{selection.source_plan_start}.o{operation}"
                        for operation in range(next_operation, selection.source_operation_end + 1)
                    ]
                return [f"{prefix}p{selection.source_plan_start}.o{next_operation}.."]
            next_selection = selections[selection_index + 1 :]
            if next_selection:
                return [f"{prefix}p{next_selection[0].source_plan_start}.."]
            return []
        position = selection_end
    return []


def render_run_commands(selectors: list[str], *, bounded: bool) -> str:
    flag = " --bounded" if bounded else ""
    return "\n".join(f"/run {selector}".strip() + flag for selector in selectors)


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
        return _stage(selections, provenance, selector_args)
    return _run(
        selections=selections,
        provenance=provenance,
        step_mod=step_mod,
        context=context,
        bounded=bounded,
    )
