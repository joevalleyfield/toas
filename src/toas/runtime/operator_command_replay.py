"""Operator commands for extraction, replay, queueing, and healing."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

import yaml

from ..assets.presentation_loader import render_template
from ..shell_intent import extract_yaml_blocks, strip_inert_regions
from ..tools import validate_call
from ..yaml_loader import safe_load_yaml
from .operator_command_registry import OperatorCommandDescriptor, build_command_result_node
from .tool_plan_normalization import normalize_tool_plan


def render_extract_candidates(candidates: list[dict], skipped: list[str], *, verbose: bool) -> str:
    """Render candidates extracted from the latest assistant message."""
    lines = [
        "extract candidates from latest assistant message:",
        *[
            f"{i}. {c['kind']} [#{c['intent_id']}]\n{c.get('preview_verbose', c['preview']) if verbose else c['preview']}"
            for i, c in enumerate(candidates, start=1)
        ],
    ]
    if skipped:
        lines.extend(["skipped callable-looking blocks:", *skipped])
    return "\n".join(lines)


def render_extract_salvageable_sources(sources: list[dict]) -> str:
    """Render salvageable YAML literal blocks overview."""
    lines = [
        "salvageable YAML source fences from latest assistant message:",
        *[
            f"#s{s['index']} unindented {', '.join(s['keys'])} literal{'s' if len(s['keys']) > 1 else ''}"
            for s in sources
        ],
    ]
    return "\n".join(lines)


def render_extract_coalescible_sources(sources: list[dict]) -> str:
    """Render coalescible YAML plan runs overview."""
    lines = [
        "coalescible YAML plan runs from latest assistant message:",
        *[f"#c{s['index']} {s['count']} adjacent single-operation plans" for s in sources],
    ]
    return "\n".join(lines)


from .replay_queue_edges import (
    TERMINAL_QUEUE_STATUSES as _TERMINAL_QUEUE_STATUSES,
)
from .replay_queue_edges import (
    derive_already_executed_indices,
    format_replay_candidates_view,
    render_replay_candidates_list,  # noqa: F401
    render_replay_operations,
    summarize_replay_plan,
)
from .replay_queue_edges import (
    entry_for_call as _entry_for_call,
)
from .replay_queue_edges import (
    is_shell_authorization_block as _is_shell_authorization_block,
)
from .replay_queue_edges import (
    iter_queue_payloads as _iter_queue_payloads,  # noqa: F401
)
from .replay_queue_edges import (
    latest_queue_state as _latest_queue_state,
)
from .replay_queue_edges import (
    latest_queue_states_by_id as _latest_queue_states_by_id,
)
from .replay_queue_edges import (
    next_queue_id as _next_queue_id,
)
from .replay_queue_edges import (
    queue_summary as _queue_summary,
)
from .staged_call_views import STAGED_CALL_VIEWS, resolve_original_staged_view

if TYPE_CHECKING:
    from .operator_command_context import OperatorCommandContext

_EXTRACT_USAGE = "usage: /extract [--verbose] [--shape <auto|yaml|shell|json|python|mixed|diff|original>] [index] | --salvage-indent [#sN] | --coalesce [#cN]"
_EXTRACT_SHAPES = frozenset({"auto", "shell", *STAGED_CALL_VIEWS})
_EXTRACT_SALVAGE_USAGE = "usage: /extract --salvage-indent [#sN]"
_EXTRACT_COALESCE_USAGE = "usage: /extract --coalesce [#cN]"
_REPLAY_USAGE = "usage: /replay [--dry-run] [--index <n>] [--force]"
_REPLAY_QUEUE_USAGE = (
    "usage: /replay [--dry-run] [--index <n|rN>] [--force] "
    "[--resume <queue_id> | --approve <queue_id> | --skip <queue_id> | --cancel <queue_id>]"
)
_QUEUE_USAGE = "usage: /queue [<queue_id>] [resume|approve|skip|cancel]"
_SALVAGE_LITERAL_KEYS = {"search_block", "replacement_block", "patch"}
_LITERAL_OWNER_RE = re.compile(
    r"^(?P<indent> *)(?P<key>[A-Za-z_][A-Za-z0-9_-]*):[ \t]*(?P<indicator>[|>][+-]?)[ \t]*(?:#.*)?(?:\r?\n)?$"
)
_YAML_MAPPING_OR_ITEM_RE = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_-]*:|-\s)")
_COALESCE_YAML_FENCE_RE = re.compile(r"```yaml\s*\n(.*?)\n```", re.DOTALL)
_HEAL_USAGE = "usage: /heal search_indent=N | /heal POSITION:search_indent=N [...]"


def _result_node(
    content: str, *, context: OperatorCommandContext, source: str = "command.replay", **fields: Any
) -> dict:
    fenced = "\n" in content
    node_source = source if fenced else "command.operator"
    return build_command_result_node(
        content, context=context, source=node_source, fenced=fenced, **fields
    )


def _format_intent_id(index: int) -> str:
    return f"d{index}"


def _parse_extract_index_token(token: str) -> int:
    raw = token.strip()
    if raw.startswith("#"):
        raw = raw[1:]
    if raw.startswith("d"):
        raw = raw[1:]
    if not raw:
        raise ValueError(_EXTRACT_USAGE)
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(_EXTRACT_USAGE) from exc


def _parse_salvage_source_token(token: str) -> int:
    match = re.fullmatch(r"#s([1-9][0-9]*)", token.strip())
    if match is None:
        raise ValueError(_EXTRACT_SALVAGE_USAGE)
    return int(match.group(1))


def _parse_coalesce_source_token(token: str) -> int:
    match = re.fullmatch(r"#c([1-9][0-9]*)", token.strip())
    if match is None:
        raise ValueError(_EXTRACT_COALESCE_USAGE)
    return int(match.group(1))


def _validated_plan_from_yaml(block: str) -> list[dict] | None:
    try:
        parsed = safe_load_yaml(block)
    except yaml.YAMLError:
        return None
    plan, error = normalize_tool_plan(parsed)
    if plan is None or error is not None:
        return None
    try:
        for call in plan:
            validate_call(call)
    except RuntimeError:
        return None
    return plan


def _repair_unindented_yaml_literal(block: str) -> tuple[str, tuple[str, ...]] | None:
    try:
        safe_load_yaml(block)
    except yaml.YAMLError:
        pass
    else:
        return None

    lines = block.splitlines(keepends=True)
    repairs: list[tuple[int, int, int, str]] = []
    for owner_index, owner_line in enumerate(lines):
        owner = _LITERAL_OWNER_RE.fullmatch(owner_line)
        if owner is None or owner["key"] not in _SALVAGE_LITERAL_KEYS:
            continue
        owner_indent = len(owner["indent"])
        body_start = owner_index + 1
        body_end = body_start
        while body_end < len(lines):
            current = lines[body_end]
            current_text = current.rstrip("\r\n")
            current_indent = len(current_text) - len(current_text.lstrip(" "))
            if (
                current_text.strip()
                and current_indent <= owner_indent
                and _YAML_MAPPING_OR_ITEM_RE.match(current_text.lstrip(" "))
            ):
                break
            body_end += 1
        body = lines[body_start:body_end]
        first_content = next((line for line in body if line.strip()), None)
        if first_content is None:
            continue
        first_indent = len(first_content) - len(first_content.lstrip(" "))
        if first_indent > owner_indent:
            continue
        repairs.append((body_start, body_end, owner_indent + 2, owner["key"]))

    if not repairs:
        return None
    repaired_lines = list(lines)
    for body_start, body_end, required_indent, _key in repairs:
        for index in range(body_start, body_end):
            if repaired_lines[index].strip():
                repaired_lines[index] = " " * required_indent + repaired_lines[index]
    repaired = "".join(repaired_lines)
    keys = tuple(key for _start, _end, _indent, key in repairs)
    return (repaired, keys) if _validated_plan_from_yaml(repaired) is not None else None


def _salvageable_yaml_sources(content: str) -> list[dict]:
    sources: list[dict] = []
    for index, block in enumerate(extract_yaml_blocks(content), start=1):
        repaired = _repair_unindented_yaml_literal(block)
        if repaired is None:
            continue
        projected, keys = repaired
        sources.append({"index": index, "keys": keys, "projected": projected})
    return sources


def _coalescible_yaml_sources(content: str) -> list[dict]:
    content = strip_inert_regions(content)
    sources: list[dict] = []
    active: list[dict] = []
    previous_end = 0

    def finish_active() -> None:
        if len(active) < 2:
            return
        sources.append(
            {
                "index": len(sources) + 1,
                "plan": [call for item in active for call in item["plan"]],
                "count": len(active),
            }
        )

    for match in _COALESCE_YAML_FENCE_RE.finditer(content):
        plan = _validated_plan_from_yaml(match.group(1))
        adjacent = bool(active) and not content[previous_end : match.start()].strip()
        if plan is None or len(plan) != 1:
            finish_active()
            active = []
        elif adjacent:
            active.append({"plan": plan})
        else:
            finish_active()
            active = [{"plan": plan}]
        previous_end = match.end()
    finish_active()
    return sources


def _render_coalesced_plan(plan: list[dict]) -> str:
    dumped = yaml.safe_dump(plan, sort_keys=False).strip()
    return f"```yaml\n{dumped}\n```"


def _parse_replay_index_token(token: str) -> int:
    raw = token.strip()
    if raw.startswith("#"):
        raw = raw[1:]
    if raw.startswith("r"):
        raw = raw[1:]
    if not raw:
        raise ValueError(_REPLAY_QUEUE_USAGE)
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(_REPLAY_QUEUE_USAGE) from exc


def _parse_extract_selection(args: list[str]) -> tuple[int | None, bool, str | None]:
    extract_selection: int | None = None
    verbose = False
    projection_shape: str | None = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--verbose":
            verbose = True
            i += 1
            continue
        if arg == "--shape":
            if i + 1 >= len(args):
                raise ValueError(_EXTRACT_USAGE)
            shape = args[i + 1].strip().lower()
            if shape not in _EXTRACT_SHAPES:
                raise ValueError(_EXTRACT_USAGE)
            projection_shape = shape
            i += 2
            continue
        if extract_selection is not None:
            raise ValueError(_EXTRACT_USAGE)
        extract_selection = _parse_extract_index_token(arg)
        i += 1
    return extract_selection, verbose, projection_shape


def _latest_assistant_target(working: list[dict]) -> tuple[dict, int]:
    for i, message in enumerate(reversed(working[:-1]), start=1):
        if message["role"] == "assistant":
            return message, len(working) - 1 - i + 1
    raise ValueError("no prior assistant message available for /extract")


def _handle_extract_yaml_source(
    args: list[str],
    *,
    usage: str,
    prefix: str,
    empty_error: str,
    parse_token: Callable[[str], int],
    collect_sources: Callable[[str], list[dict]],
    render_sources: Callable[[list[dict]], str],
    format_content: Callable[[dict], str],
    provenance_source: str,
    context: OperatorCommandContext,
) -> list[dict]:
    if len(args) > 1:
        raise ValueError(usage)
    source_index = parse_token(args[0]) if args else None
    target_message, _target_message_index = _latest_assistant_target(context.working)
    sources = collect_sources(target_message["content"])
    if not sources:
        raise ValueError(empty_error)
    if source_index is None:
        content = render_sources(sources)
        return [_result_node(content, context=context, source="command.extract")]

    source = next((item for item in sources if item["index"] == source_index), None)
    if source is None:
        raise ValueError(f"source handle out of range: #{prefix}{source_index}")
    return [
        {
            "role": "user",
            "content": format_content(source),
            "provenance": {"source": provenance_source},
        }
    ]


def _handle_extract_salvage(
    args: list[str], *, step_mod: Any = None, context: OperatorCommandContext
) -> list[dict]:
    return _handle_extract_yaml_source(
        args,
        usage=_EXTRACT_SALVAGE_USAGE,
        prefix="s",
        empty_error="no salvageable YAML literal blocks in latest assistant message",
        parse_token=_parse_salvage_source_token,
        collect_sources=_salvageable_yaml_sources,
        render_sources=render_extract_salvageable_sources,
        format_content=lambda s: f"```yaml\n{s['projected']}\n```",
        provenance_source="salvaged",
        context=context,
    )


def _handle_extract_coalesce(
    args: list[str], *, step_mod: Any = None, context: OperatorCommandContext
) -> list[dict]:
    return _handle_extract_yaml_source(
        args,
        usage=_EXTRACT_COALESCE_USAGE,
        prefix="c",
        empty_error="no coalescible YAML plan runs in latest assistant message",
        parse_token=_parse_coalesce_source_token,
        collect_sources=_coalescible_yaml_sources,
        render_sources=render_extract_coalescible_sources,
        format_content=lambda s: _render_coalesced_plan(s["plan"]),
        provenance_source="coalesced",
        context=context,
    )


def _render_extract_candidates(
    candidates: list[dict],
    skipped: list[str],
    *,
    verbose: bool,
    context: OperatorCommandContext,
    step_mod: Any = None,
) -> list[dict]:
    augmented_candidates = [
        {**candidate, "intent_id": _format_intent_id(i)}
        for i, candidate in enumerate(candidates, start=1)
    ]
    content = render_extract_candidates(augmented_candidates, skipped, verbose=verbose)
    return [_result_node(content, context=context, source="command.extract")]


def handle_extract_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> list[dict]:
    """Execute /extract operator command."""
    if args and args[0] == "--salvage-indent":
        return _handle_extract_salvage(args[1:], step_mod=step_mod, context=context)
    if args and args[0] == "--coalesce":
        return _handle_extract_coalesce(args[1:], step_mod=step_mod, context=context)
    extract_selection, verbose, projection_shape_override = _parse_extract_selection(args)
    target_message, target_message_index = _latest_assistant_target(context.working)
    projection_shape = projection_shape_override or getattr(
        context.config.extraction, "projection_shape", "auto"
    )

    if projection_shape == "original":
        original = resolve_original_staged_view(
            context.working, context.events, target_index=target_message_index - 1
        )
        if original is None:
            raise ValueError(
                "no durable pre-conversion assistant turn found in history for --shape original"
            )
        candidates = [{"kind": "original_staged", "preview": original, "adopt": original}]
        skipped: list[str] = []
    else:
        candidates, skipped = step_mod._extract_frontier_assistant_candidates(
            target_message["content"],
            projection_shape=projection_shape,
        )
    if not candidates:
        if skipped:
            detail = "\n".join(skipped)
            raise ValueError(
                "latest assistant message has no extractable callable intent\n"
                f"skipped callable-looking blocks:\n{detail}"
            )
        raise ValueError("latest assistant message has no extractable callable intent")

    if extract_selection is None:
        return _render_extract_candidates(
            candidates,
            skipped,
            verbose=verbose,
            context=context,
            step_mod=step_mod,
        )

    if extract_selection < 1 or extract_selection > len(candidates):
        raise ValueError(f"index out of range: {extract_selection}")
    chosen_candidate = candidates[extract_selection - 1]
    if verbose:
        chosen = chosen_candidate.get(
            "adopt_verbose", chosen_candidate.get("adopt", chosen_candidate["preview"])
        )
    else:
        chosen = chosen_candidate.get("adopt", chosen_candidate["preview"])
    return [{"role": "user", "content": chosen, "provenance": {"source": "adopted"}}]


def _parse_replay_args(args: list[str]) -> tuple[bool, bool, int | None, tuple[str, str] | None]:
    dry_run = False
    force = False
    replay_selection: int | None = None
    queue_action: tuple[str, str] | None = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--dry-run":
            dry_run = True
            i += 1
            continue
        if arg == "--force":
            force = True
            i += 1
            continue
        if arg == "--index":
            if i + 1 >= len(args):
                raise ValueError(_REPLAY_QUEUE_USAGE)
            replay_selection = _parse_replay_index_token(args[i + 1])
            i += 2
            continue
        if arg in {"--resume", "--approve", "--skip", "--cancel"}:
            if i + 1 >= len(args):
                raise ValueError(_REPLAY_QUEUE_USAGE)
            if queue_action is not None:
                raise ValueError(_REPLAY_QUEUE_USAGE)
            queue_id = args[i + 1].strip()
            if not queue_id:
                raise ValueError(_REPLAY_QUEUE_USAGE)
            queue_action = (arg[2:], queue_id)
            i += 2
            continue
        raise ValueError(_REPLAY_QUEUE_USAGE)

    if queue_action is not None and replay_selection is not None:
        raise ValueError(_REPLAY_QUEUE_USAGE)
    if queue_action is not None and dry_run:
        raise ValueError(_REPLAY_QUEUE_USAGE)
    return dry_run, force, replay_selection, queue_action


def _execute_call_for_queue(
    call: dict,
    *,
    as_approved_user_call: bool,
    step_mod: Any,
    context: OperatorCommandContext,
) -> list[dict]:
    if as_approved_user_call:
        return step_mod._execute_plan_user_context(
            [call],
            origin_role=context.frontier_role,
            command_cwd=context.command_cwd,
            workspace_mode=context.workspace_mode,
            workspace_roots=context.workspace_roots,
            env_modifiers=step_mod.resolve_effective_env_modifiers(context.working),
        )
    try:
        shell_allowed_commands = step_mod.resolve_effective_shell_allowed(
            context.working, context.config, context.events
        )
    except TypeError:
        shell_allowed_commands = step_mod.resolve_effective_shell_allowed(
            context.working, context.config
        )
    return step_mod._execute_plan(
        [call],
        origin_role=context.frontier_role,
        command_cwd=context.command_cwd,
        workspace_mode=context.workspace_mode,
        workspace_roots=context.workspace_roots,
        env_modifiers=step_mod.resolve_effective_env_modifiers(context.working),
        shell_allowed_commands=shell_allowed_commands,
    )


def _validate_queue_plan_state(queue: dict) -> tuple[list, int]:
    plan = queue.get("plan")
    if not isinstance(plan, list):
        raise ValueError(f"queue {queue.get('id')} is missing plan payload")
    next_index = queue.get("next_index", 0)
    if not isinstance(next_index, int) or next_index < 0 or next_index > len(plan):
        raise ValueError(f"queue {queue.get('id')} has invalid next_index")
    return plan, next_index


def _normalized_queue_entries(queue: dict) -> list[dict]:
    entries = queue.get("entries")
    if not isinstance(entries, list):
        entries = []
    return [dict(entry) for entry in entries if isinstance(entry, dict)]


def _cancel_queue_remaining(
    queue: dict, *, plan: list, entries: list[dict], next_index: int
) -> dict:
    for i in range(next_index, len(plan)):
        entries.append(_entry_for_call(i, plan[i], status="cancelled"))
    queue["entries"] = entries
    queue["status"] = "cancelled"
    queue["next_index"] = len(plan)
    return queue


def _apply_queue_skip(queue: dict, *, plan: list, entries: list[dict], next_index: int) -> int:
    if next_index >= len(plan):
        raise ValueError(f"queue {queue.get('id')} has no pending operation to skip")
    entries.append(_entry_for_call(next_index, plan[next_index], status="skipped"))
    next_index += 1
    queue["entries"] = entries
    queue["next_index"] = next_index
    return next_index


def _queue_step_outcome(nodes: list[dict]) -> str:
    blocked = any(_is_shell_authorization_block(node) for node in nodes if isinstance(node, dict))
    if blocked:
        return "blocked"
    failed = any(
        isinstance(node, dict)
        and isinstance(node.get("payload"), dict)
        and not bool(node["payload"].get("ok", True))
        and not _is_shell_authorization_block(node)
        for node in nodes
    )
    return "failed" if failed else "ran"


def _run_queue_until_boundary(
    queue: dict,
    *,
    step_mod: Any,
    context: OperatorCommandContext,
    action: str,
) -> tuple[list[dict], dict]:
    plan, next_index = _validate_queue_plan_state(queue)
    entries = _normalized_queue_entries(queue)
    out_nodes: list[dict] = []

    if action == "cancel":
        queue = _cancel_queue_remaining(queue, plan=plan, entries=entries, next_index=next_index)
        content = f"replay queue cancelled: {_queue_summary(queue)}"
        out_nodes.append(
            _result_node(content, context=context, source="command.queue", queue_update=queue)
        )
        return out_nodes, queue

    if action == "skip":
        next_index = _apply_queue_skip(queue, plan=plan, entries=entries, next_index=next_index)

    approve_index = next_index if action == "approve" else None
    while next_index < len(plan):
        call = plan[next_index]
        nodes = step_mod._as_nodes(
            _execute_call_for_queue(
                call,
                as_approved_user_call=(approve_index is not None and next_index == approve_index),
                step_mod=step_mod,
                context=context,
            )
        )
        out_nodes.extend(nodes)
        outcome = _queue_step_outcome(nodes)
        if outcome == "blocked":
            entries.append(_entry_for_call(next_index, call, status="blocked"))
            queue["entries"] = entries
            queue["status"] = "blocked"
            queue["next_index"] = next_index
            out_nodes.append(
                _result_node(
                    _render_queue_boundary_message(
                        queue=queue, plan=plan, call=call, next_index=next_index
                    ),
                    context=context,
                    source="command.queue",
                    queue_update=queue,
                )
            )
            return out_nodes, queue
        if outcome == "failed":
            entries.append(_entry_for_call(next_index, call, status="failed"))
            queue["entries"] = entries
            queue["status"] = "failed"
            queue["next_index"] = next_index + 1
            content = f"replay queue failed: {_queue_summary(queue)}"
            out_nodes.append(
                _result_node(content, context=context, source="command.queue", queue_update=queue)
            )
            return out_nodes, queue

        ran_status = (
            "approved" if approve_index is not None and next_index == approve_index else "ran"
        )
        entries.append(_entry_for_call(next_index, call, status=ran_status))
        next_index += 1
        queue["entries"] = entries
        queue["next_index"] = next_index

    queue["status"] = "completed"
    content = f"replay queue completed: {_queue_summary(queue)}"
    out_nodes.append(
        _result_node(content, context=context, source="command.queue", queue_update=queue)
    )
    return out_nodes, queue


def _collect_replay_candidates(*, step_mod: Any, context: OperatorCommandContext) -> list[dict]:
    replay_candidates: list[dict] = []
    for idx, message in enumerate(context.working[:-1], start=1):
        msg_id = message.get("id") if isinstance(message.get("id"), str) else None
        plan, ambiguous = step_mod.extract_plan_with_status(message["content"], yaml_position="any")
        if ambiguous:
            continue
        if plan is not None:
            summary = summarize_replay_plan(plan)
            preview = (
                f"message #{idx} {message['role']}: tool plan ({summary})"
                if summary
                else f"message #{idx} {message['role']}: tool plan"
            )
            replay_candidates.append(
                {
                    "index": idx,
                    "kind": "tool_plan",
                    "preview": preview,
                    "plan": plan,
                    **({"message_id": msg_id} if msg_id else {}),
                }
            )
            continue
        if message["role"] == "assistant":
            loose_command, _ = step_mod._extract_loose_command(message["content"])
            if loose_command is not None:
                try:
                    argv = step_mod.shlex.split(loose_command)
                except ValueError:
                    continue
                if argv:
                    replay_candidates.append(
                        {
                            "index": idx,
                            "kind": "assistant_loose_command",
                            "preview": f"message #{idx} assistant loose command: $ {loose_command}",
                            "plan": [{"tool_name": "exec", "args": {"argv": argv}}],
                            **({"message_id": msg_id} if msg_id else {}),
                        }
                    )
    return replay_candidates


def _effective_executed_indices(context: OperatorCommandContext) -> set[int]:
    if context.already_executed_indices is not None:
        return context.already_executed_indices
    return derive_already_executed_indices(working=context.working, events=context.events)


def _render_queue_boundary_message(*, queue: dict, plan: list, call: dict, next_index: int) -> str:
    return render_template(
        "replay",
        "queue_blocked",
        step=next_index + 1,
        total=len(plan),
        tool_name=call.get("tool_name", ""),
        queue_id=queue.get("id", ""),
    )


def _render_replay_candidates(
    replay_candidates: list[dict],
    *,
    dry_run: bool,
    step_mod: Any = None,
    context: OperatorCommandContext,
) -> list[dict]:
    del step_mod
    content = format_replay_candidates_view(
        replay_candidates,
        dry_run=dry_run,
        executed_indices=_effective_executed_indices(context),
        render_template_fn=render_template,
    )
    return [_result_node(content, context=context)]


def _execute_replay_choice(
    chosen: dict,
    *,
    dry_run: bool,
    step_mod: Any,
    context: OperatorCommandContext,
    already_executed: bool = False,
) -> list[dict]:
    if dry_run:
        status_detail = (
            "already executed (rerun requires --force)" if already_executed else "not executed"
        )
        content = render_template(
            "replay",
            "replay_dry_run",
            choice_index=chosen["choice_index"],
            preview=chosen["preview"],
            index=chosen["index"],
            status_detail=status_detail,
            operations=render_replay_operations(chosen["plan"]),
            confirm_flags=" --force" if already_executed else "",
        )
        return [_result_node(content, context=context)]

    if len(chosen["plan"]) > 1:
        queue = {
            "id": _next_queue_id(context=context),
            "status": "running",
            "next_index": 0,
            "target_message_index": chosen["index"],
            "plan": chosen["plan"],
            "entries": [],
        }
        executed_nodes, _ = _run_queue_until_boundary(
            queue, step_mod=step_mod, context=context, action="resume"
        )
    else:
        execute = cast(Callable[[list[dict], list[dict]], object], context.execute)
        executed_nodes = step_mod._as_nodes(execute(context.working, chosen["plan"]))
    replay_exec = {
        "target_message_index": chosen["index"],
        "request_plan": chosen["plan"],
        **({"target_message_id": chosen["message_id"]} if chosen.get("message_id") else {}),
    }
    for node in executed_nodes:
        node["replay_execution"] = dict(replay_exec)
    return executed_nodes


def _handle_replay_queue_action(
    queue_action: tuple[str, str], *, step_mod: Any, context: OperatorCommandContext
) -> list[dict]:
    action, queue_id = queue_action
    queue = _latest_queue_state(queue_id, context=context)
    if queue is None:
        raise ValueError(f"unknown replay queue id: {queue_id}")
    if queue.get("status") in _TERMINAL_QUEUE_STATUSES:
        content = f"replay queue already terminal: {_queue_summary(queue)}"
        return [_result_node(content, context=context, source="command.queue")]
    if action not in {"resume", "approve", "skip", "cancel"}:
        raise ValueError(_REPLAY_QUEUE_USAGE)

    out_nodes, _ = _run_queue_until_boundary(
        queue, step_mod=step_mod, context=context, action=action
    )
    for node in out_nodes:
        if isinstance(node, dict):
            node["replay_queue"] = {"id": queue_id, "action": action}
    return out_nodes


def _resolve_default_queue_id(*, context: OperatorCommandContext) -> str:
    active_ids = sorted(
        queue_id
        for queue_id, payload in _latest_queue_states_by_id(context=context).items()
        if payload.get("status") not in _TERMINAL_QUEUE_STATUSES
    )
    if not active_ids:
        raise ValueError("no active replay queue found; run /replay --index <n> first")
    if len(active_ids) > 1:
        raise ValueError(
            "multiple active replay queues; specify queue id (for example: /queue q2 approve)"
        )
    return active_ids[0]


def _parse_queue_args(args: list[str], *, context: OperatorCommandContext) -> tuple[str, str]:
    allowed_actions = {"resume", "approve", "skip", "cancel"}
    action = "approve"
    queue_id: str | None = None
    tokens = [arg.strip() for arg in args if arg.strip()]
    if len(tokens) > 2:
        raise ValueError(_QUEUE_USAGE)
    if len(tokens) == 1:
        token = tokens[0]
        if token in allowed_actions:
            action = token
        elif token.startswith("q"):
            queue_id = token
        else:
            raise ValueError(_QUEUE_USAGE)
    elif len(tokens) == 2:
        first, second = tokens
        if first in allowed_actions and second.startswith("q"):
            action = first
            queue_id = second
        elif first.startswith("q") and second in allowed_actions:
            queue_id = first
            action = second
        else:
            raise ValueError(_QUEUE_USAGE)
    if queue_id is None:
        queue_id = _resolve_default_queue_id(context=context)
    return action, queue_id


def handle_queue_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> list[dict]:
    """Execute /queue operator command."""
    action, queue_id = _parse_queue_args(args, context=context)
    return _handle_replay_queue_action((action, queue_id), step_mod=step_mod, context=context)


def handle_replay_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> list[dict]:
    """Execute /replay operator command."""
    dry_run, force, replay_selection, queue_action = _parse_replay_args(args)
    if queue_action is not None:
        return _handle_replay_queue_action(queue_action, step_mod=step_mod, context=context)

    replay_candidates = _collect_replay_candidates(step_mod=step_mod, context=context)
    if not replay_candidates:
        raise ValueError("no replayable callable messages found in history")

    if replay_selection is None:
        return _render_replay_candidates(replay_candidates, dry_run=dry_run, context=context)

    if replay_selection < 1 or replay_selection > len(replay_candidates):
        raise ValueError(f"index out of range: {replay_selection}")
    chosen = dict(replay_candidates[replay_selection - 1])
    chosen["choice_index"] = replay_selection
    already_executed = chosen["index"] in _effective_executed_indices(context)
    if already_executed and not force and not dry_run:
        raise ValueError("target already has tool_request records; rerun with --force")
    return _execute_replay_choice(
        chosen,
        dry_run=dry_run,
        step_mod=step_mod,
        context=context,
        already_executed=already_executed,
    )


def _parse_heal_args(args: list[str]) -> list[tuple[int | None, int]]:
    if not args:
        raise ValueError(_HEAL_USAGE)
    parsed = []
    for arg in args:
        position = None
        patch = arg
        if ":" in arg:
            position_text, patch = arg.split(":", 1)
            try:
                position = int(position_text)
            except ValueError as exc:
                raise ValueError(_HEAL_USAGE) from exc
            if position < 1:
                raise ValueError(_HEAL_USAGE)
        if not patch.startswith("search_indent="):
            raise ValueError(_HEAL_USAGE)
        try:
            search_indent = int(patch.split("=", 1)[1])
        except ValueError as exc:
            raise ValueError(_HEAL_USAGE) from exc
        if search_indent < 0:
            raise ValueError(_HEAL_USAGE)
        parsed.append((position, search_indent))
    if len(parsed) > 1 and any(position is None for position, _indent in parsed):
        raise ValueError(_HEAL_USAGE)
    positions = [position for position, _indent in parsed if position is not None]
    if len(positions) != len(set(positions)):
        raise ValueError(_HEAL_USAGE)
    return parsed


def handle_heal_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> list[dict]:
    """Execute /heal operator command."""
    repairs = _parse_heal_args(args)

    candidates = _collect_replay_candidates(step_mod=step_mod, context=context)
    if not candidates:
        raise ValueError("no prior callable frontier available to heal")
    plan = candidates[-1]["plan"]
    if repairs[0][0] is None:
        if len(plan) != 1:
            raise ValueError(
                "latest callable frontier has multiple operations; indexed heal required"
            )
        repairs = [(1, repairs[0][1])]
    healed_calls = []
    for position, search_indent in repairs:
        if position is None or position > len(plan):
            raise ValueError("heal operation position is outside the latest callable frontier")
        call = dict(plan[position - 1])
        if call.get("tool_name") != "replace_block":
            raise ValueError(f"operation {position} is not replace_block")
        call_args = call.get("args")
        if not isinstance(call_args, dict):
            raise ValueError(f"replace_block operation {position} has invalid arguments")
        call["args"] = {**call_args, "search_indent": search_indent}
        healed_calls.append(call)
    return step_mod._execute_plan_user_context(
        healed_calls,
        origin_role=context.frontier_role,
        command_cwd=context.command_cwd,
        workspace_mode=context.workspace_mode,
        workspace_roots=context.workspace_roots,
        env_modifiers=step_mod.resolve_effective_env_modifiers(context.working),
    )


def get_replay_command_descriptors() -> tuple[OperatorCommandDescriptor, ...]:
    """Return command descriptors for replay, extraction, queue, and heal commands."""
    return (
        OperatorCommandDescriptor(
            "extract",
            "extract callable actions from assistant response",
            _EXTRACT_USAGE,
            "replay",
            handle_extract_command,
            source="command.extract",
        ),
        OperatorCommandDescriptor(
            "replay",
            "replay or preview execution of prior callable messages",
            _REPLAY_USAGE,
            "replay",
            handle_replay_command,
            source="command.replay",
        ),
        OperatorCommandDescriptor(
            "queue",
            "inspect or advance blocked/paused replay queues",
            _QUEUE_USAGE,
            "replay",
            handle_queue_command,
            source="command.queue",
        ),
        OperatorCommandDescriptor(
            "heal",
            "heal and execute unindented replace_block operations from latest callable frontier",
            _HEAL_USAGE,
            "replay",
            handle_heal_command,
            source="command.replay",
        ),
    )
