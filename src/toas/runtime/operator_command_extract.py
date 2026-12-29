"""Operator commands for extracting, repairing, and healing callable plans."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import yaml

from ..shell_intent import extract_yaml_blocks, strip_inert_regions
from ..tools import validate_call
from ..yaml_loader import safe_load_yaml
from .operator_command_registry import OperatorCommandDescriptor, build_command_result_node
from .staged_call_views import STAGED_CALL_VIEWS, resolve_original_staged_view
from .tool_plan_normalization import normalize_tool_plan

if TYPE_CHECKING:
    from .operator_command_context import OperatorCommandContext

_EXTRACT_USAGE = (
    "usage: /extract [--verbose] [--shape <auto|yaml|shell|json|python|mixed|diff|original>] "
    "[index] | --salvage-indent [#sN] | --coalesce [#cN]"
)
_EXTRACT_SHAPES = frozenset({"auto", "shell", *STAGED_CALL_VIEWS})
_EXTRACT_SALVAGE_USAGE = "usage: /extract --salvage-indent [#sN]"
_EXTRACT_COALESCE_USAGE = "usage: /extract --coalesce [#cN]"
_SALVAGE_LITERAL_KEYS = {"search_block", "replacement_block", "patch"}
_LITERAL_OWNER_RE = re.compile(
    r"^(?P<indent> *)(?P<key>[A-Za-z_][A-Za-z0-9_-]*):[ \t]*(?P<indicator>[|>][+-]?)[ \t]*(?:#.*)?(?:\r?\n)?$"
)
_YAML_MAPPING_OR_ITEM_RE = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_-]*:|-\s)")
_COALESCE_YAML_FENCE_RE = re.compile(r"```yaml\s*\n(.*?)\n```", re.DOTALL)
_HEAL_USAGE = "usage: /heal search_indent=N | /heal POSITION:search_indent=N [...]"


@dataclass(frozen=True)
class _YamlSourceSpec:
    usage: str
    prefix: str
    empty_error: str
    parse_token: Callable[[str], int]
    collect_sources: Callable[[str], list[dict]]
    render_sources: Callable[[list[dict]], str]
    format_content: Callable[[dict], str]
    provenance_source: str


def render_extract_candidates(candidates: list[dict], skipped: list[str], *, verbose: bool) -> str:
    """Render candidates extracted from the latest assistant message."""
    lines = [
        "extract candidates from latest assistant message:",
        *[
            f"{i}. {c['kind']} [#{c['intent_id']}]\n"
            f"{c.get('preview_verbose', c['preview']) if verbose else c['preview']}"
            for i, c in enumerate(candidates, start=1)
        ],
    ]
    if skipped:
        lines.extend(["skipped callable-looking blocks:", *skipped])
    return "\n".join(lines)


def render_extract_salvageable_sources(sources: list[dict]) -> str:
    """Render salvageable YAML literal blocks overview."""
    return "\n".join(
        [
            "salvageable YAML source fences from latest assistant message:",
            *[
                f"#s{s['index']} unindented {', '.join(s['keys'])} literal{'s' if len(s['keys']) > 1 else ''}"
                for s in sources
            ],
        ]
    )


def render_extract_coalescible_sources(sources: list[dict]) -> str:
    """Render coalescible YAML plan runs overview."""
    return "\n".join(
        [
            "coalescible YAML plan runs from latest assistant message:",
            *[f"#c{s['index']} {s['count']} adjacent single-operation plans" for s in sources],
        ]
    )


def _result_node(content: str, *, context: OperatorCommandContext) -> dict:
    fenced = "\n" in content
    return build_command_result_node(
        content,
        context=context,
        source="command.extract" if fenced else "command.operator",
        fenced=fenced,
    )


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


def _parse_prefixed_index(token: str, *, prefix: str, usage: str) -> int:
    match = re.fullmatch(rf"#{prefix}([1-9][0-9]*)", token.strip())
    if match is None:
        raise ValueError(usage)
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


def _literal_body_repair(
    lines: list[str], owner_index: int, owner: re.Match[str]
) -> tuple[int, int, int, str] | None:
    owner_indent = len(owner["indent"])
    body_start = owner_index + 1
    body_end = body_start
    while body_end < len(lines):
        current_text = lines[body_end].rstrip("\r\n")
        current_indent = len(current_text) - len(current_text.lstrip(" "))
        if (
            current_text.strip()
            and current_indent <= owner_indent
            and _YAML_MAPPING_OR_ITEM_RE.match(current_text.lstrip(" "))
        ):
            break
        body_end += 1
    first_content = next((line for line in lines[body_start:body_end] if line.strip()), None)
    if first_content is None:
        return None
    first_indent = len(first_content) - len(first_content.lstrip(" "))
    if first_indent > owner_indent:
        return None
    return (body_start, body_end, owner_indent + 2, owner["key"])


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
        repair = _literal_body_repair(lines, owner_index, owner)
        if repair is not None:
            repairs.append(repair)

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
    return [
        {"index": index, "keys": repaired[1], "projected": repaired[0]}
        for index, block in enumerate(extract_yaml_blocks(content), start=1)
        if (repaired := _repair_unindented_yaml_literal(block)) is not None
    ]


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
    spec: _YamlSourceSpec,
    context: OperatorCommandContext,
) -> list[dict]:
    if len(args) > 1:
        raise ValueError(spec.usage)
    source_index = spec.parse_token(args[0]) if args else None
    target_message, _target_message_index = _latest_assistant_target(context.working)
    sources = spec.collect_sources(target_message["content"])
    if not sources:
        raise ValueError(spec.empty_error)
    if source_index is None:
        return [_result_node(spec.render_sources(sources), context=context)]

    source = next((item for item in sources if item["index"] == source_index), None)
    if source is None:
        raise ValueError(f"source handle out of range: #{spec.prefix}{source_index}")
    return [
        {
            "role": "user",
            "content": spec.format_content(source),
            "provenance": {"source": spec.provenance_source},
        }
    ]


_SALVAGE_SPEC = _YamlSourceSpec(
    usage=_EXTRACT_SALVAGE_USAGE,
    prefix="s",
    empty_error="no salvageable YAML literal blocks in latest assistant message",
    parse_token=lambda tok: _parse_prefixed_index(tok, prefix="s", usage=_EXTRACT_SALVAGE_USAGE),
    collect_sources=_salvageable_yaml_sources,
    render_sources=render_extract_salvageable_sources,
    format_content=lambda s: f"```yaml\n{s['projected']}\n```",
    provenance_source="salvaged",
)

_COALESCE_SPEC = _YamlSourceSpec(
    usage=_EXTRACT_COALESCE_USAGE,
    prefix="c",
    empty_error="no coalescible YAML plan runs in latest assistant message",
    parse_token=lambda tok: _parse_prefixed_index(tok, prefix="c", usage=_EXTRACT_COALESCE_USAGE),
    collect_sources=_coalescible_yaml_sources,
    render_sources=render_extract_coalescible_sources,
    format_content=lambda s: f"```yaml\n{yaml.safe_dump(s['plan'], sort_keys=False).strip()}\n```",
    provenance_source="coalesced",
)


def _render_extract_candidates(
    candidates: list[dict],
    skipped: list[str],
    *,
    verbose: bool,
    context: OperatorCommandContext,
) -> list[dict]:
    augmented_candidates = [
        {**candidate, "intent_id": f"d{i}"} for i, candidate in enumerate(candidates, start=1)
    ]
    content = render_extract_candidates(augmented_candidates, skipped, verbose=verbose)
    return [_result_node(content, context=context)]


def _extract_candidates_for_shape(
    target_message: dict,
    target_message_index: int,
    *,
    projection_shape: str,
    context: OperatorCommandContext,
    step_mod: Any,
) -> tuple[list[dict], list[str]]:
    if projection_shape == "original":
        original = resolve_original_staged_view(
            context.working, context.events, target_index=target_message_index - 1
        )
        if original is None:
            raise ValueError(
                "no durable pre-conversion assistant turn found in history for --shape original"
            )
        return [{"kind": "original_staged", "preview": original, "adopt": original}], []
    return step_mod._extract_frontier_assistant_candidates(
        target_message["content"], projection_shape=projection_shape
    )


def handle_extract_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> list[dict]:
    """Execute /extract operator command."""
    if args and args[0] == "--salvage-indent":
        return _handle_extract_yaml_source(args[1:], spec=_SALVAGE_SPEC, context=context)
    if args and args[0] == "--coalesce":
        return _handle_extract_yaml_source(args[1:], spec=_COALESCE_SPEC, context=context)
    extract_selection, verbose, projection_shape_override = _parse_extract_selection(args)
    target_message, target_message_index = _latest_assistant_target(context.working)
    projection_shape = str(
        projection_shape_override or getattr(context.config.extraction, "projection_shape", "auto")
    )
    candidates, skipped = _extract_candidates_for_shape(
        target_message,
        target_message_index,
        projection_shape=projection_shape,
        context=context,
        step_mod=step_mod,
    )
    if not candidates:
        detail = "\nskipped callable-looking blocks:\n" + "\n".join(skipped) if skipped else ""
        raise ValueError(f"latest assistant message has no extractable callable intent{detail}")

    if extract_selection is None:
        return _render_extract_candidates(
            candidates,
            skipped,
            verbose=verbose,
            context=context,
        )

    if extract_selection < 1 or extract_selection > len(candidates):
        raise ValueError(f"index out of range: {extract_selection}")
    chosen_candidate = candidates[extract_selection - 1]
    fallback = chosen_candidate.get("adopt", chosen_candidate["preview"])
    chosen = chosen_candidate.get("adopt_verbose", fallback) if verbose else fallback
    return [{"role": "user", "content": chosen, "provenance": {"source": "adopted"}}]


def _parse_bounded_int(raw: str, *, min_value: int, usage: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(usage) from exc
    if value < min_value:
        raise ValueError(usage)
    return value


def _parse_heal_arg(arg: str) -> tuple[int | None, int]:
    position = None
    patch = arg
    if ":" in arg:
        position_text, patch = arg.split(":", 1)
        position = _parse_bounded_int(position_text, min_value=1, usage=_HEAL_USAGE)
    if not patch.startswith("search_indent="):
        raise ValueError(_HEAL_USAGE)
    search_indent = _parse_bounded_int(patch.split("=", 1)[1], min_value=0, usage=_HEAL_USAGE)
    return position, search_indent


def _parse_heal_args(args: list[str]) -> list[tuple[int | None, int]]:
    if not args:
        raise ValueError(_HEAL_USAGE)
    parsed = [_parse_heal_arg(arg) for arg in args]
    if len(parsed) > 1 and any(position is None for position, _indent in parsed):
        raise ValueError(_HEAL_USAGE)
    positions = [position for position, _indent in parsed if position is not None]
    if len(positions) != len(set(positions)):
        raise ValueError(_HEAL_USAGE)
    return parsed


def _latest_callable_plan(*, step_mod: Any, working: list[dict]) -> list[dict]:
    for message in reversed(working[:-1]):
        plan, ambiguous = step_mod.extract_plan_with_status(message["content"], yaml_position="any")
        if not ambiguous and plan is not None:
            return plan
    raise ValueError("no prior callable frontier available to heal")


def handle_heal_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> list[dict]:
    """Execute /heal operator command."""
    repairs = _parse_heal_args(args)
    plan = _latest_callable_plan(step_mod=step_mod, working=context.working)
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


def get_extract_command_descriptors() -> tuple[OperatorCommandDescriptor, ...]:
    """Return command descriptors for extraction and heal commands."""
    return (
        OperatorCommandDescriptor(
            "extract",
            "extract callable actions from assistant response",
            _EXTRACT_USAGE,
            "execution",
            handle_extract_command,
            source="command.extract",
        ),
        OperatorCommandDescriptor(
            "heal",
            "heal and execute unindented replace_block operations from latest callable frontier",
            _HEAL_USAGE,
            "execution",
            handle_heal_command,
            source="command.heal",
        ),
    )
