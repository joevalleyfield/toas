"""Resolve callable plan references in the visible transcript prefix."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from ..config import SessionPolicy
from ..transcript import parse_transcript
from .intent_arbitration_edges import select_user_intent_candidates
from .operator_command_context import OperatorCommandContext
from .operator_command_parse import split_operator_command
from .step_telemetry import turn_handles
from .turn_telemetry import format_result_hierarchical_id
from .xml_tool_call_lanes import extract_malformed_xml_fence_repairs

_SELECTOR_RE = re.compile(
    r"^p(?P<plan>-?[1-9][0-9]*)(?:\.o(?P<operation>-?[1-9][0-9]*))?(?P<tail>\.\.)?$"
)
_SELECTOR_USAGE = "[turn|[turn.]pN[.oM][..]|[turn.]oM[..]]"
RUN_USAGE = f"/run {_SELECTOR_USAGE} [--bounded]"
STAGE_USAGE = f"/stage {_SELECTOR_USAGE}"
_USAGE = f"usage: {RUN_USAGE} | {STAGE_USAGE}"
_OPERATION_SELECTOR_RE = re.compile(r"^o(?P<operation>-?[1-9][0-9]*)(?P<tail>\.\.)?$")
_TURN_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
_SOURCE_ROLES = {"assistant", "state", "state-diff"}
_EDIT_REFERENCE = re.compile(
    r"Editing (?P<run>/run(?: [^\n]*)?) \((?P<view>json|python|mixed|yaml|diff)\)"
)


def parse_run_line(line: str) -> tuple[str, bool] | None:
    if "\n" in line or line.split()[:1] != ["/run"]:
        return None
    try:
        args, bounded = split_run_flags(split_operator_command(line[1:])[1:], command="run")
        split_turn_selector(args)
    except ValueError:
        return None
    return (args[0] if args else ""), bounded


def materialized_reference(content: str) -> tuple[str, str] | None:
    """Recognize a visible editing header, distinct from denial edits and retries."""
    if match := _EDIT_REFERENCE.fullmatch(content.partition("\n")[0]):
        return match["run"], match["view"]
    return None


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
    turn: str = ""


def _source_index(prefix: list[dict], turn: str, session: SessionPolicy) -> int:
    if turn:
        matches = [i for i, handle in turn_handles(prefix, session) if handle == turn]
        if not matches:
            raise ValueError(f"unknown turn handle: {turn}")
        if len(matches) > 1:
            raise ValueError(f"ambiguous turn handle: {turn}")
        if prefix[matches[0]].get("role") not in _SOURCE_ROLES:
            raise ValueError(f"turn {turn} has no callable plans")
        return matches[0]
    for index in range(len(prefix) - 1, -1, -1):
        if prefix[index].get("role") in _SOURCE_ROLES:
            return index
    raise ValueError("no prior assistant message available for source reference")


def split_turn_selector(args: list[str]) -> tuple[str, list[str]]:
    if len(args) > 1:
        raise ValueError(_USAGE)
    if not args or _SELECTOR_RE.fullmatch(args[0]) or _OPERATION_SELECTOR_RE.fullmatch(args[0]):
        return "", args
    turn, _, selector = args[0].partition(".")
    if not _TURN_RE.fullmatch(turn) or turn.startswith("-") or re.fullmatch(r"[po]-?\d+", turn):
        raise ValueError(_USAGE)
    if selector or "." in args[0]:
        _parse_selector([selector])
    return turn, [selector] if selector else []


def _parse_selector(args: list[str]) -> tuple[int | None, int | None, bool]:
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
    prefix = context.working[:-1]
    if context.transcript:
        # Matched durable messages retain their IDs, but stamps can be edited
        # independently of message content in the submitted transcript.
        submitted = parse_transcript(context.transcript)[:-1]
        if len(submitted) == len(prefix):
            prefix = [
                {**node, "turn_id": turn["turn_id"]} if "turn_id" in turn else node
                for node, turn in zip(prefix, submitted, strict=True)
            ]
    return resolve_reference(prefix, args, session=context.config.session, step_mod=step_mod)


def resolve_reference(
    prefix: list[dict], args: list[str], *, session: SessionPolicy, step_mod=None
) -> tuple[list[SourceSelection], dict]:
    """Resolve a selection against the turns strictly before its command."""
    turn, selector = split_turn_selector(args)
    source_index = _source_index(prefix, turn, session)
    source = prefix[source_index]
    source_content = str(source.get("content", ""))
    source_continue_on_error = False
    if source.get("role") in {"state", "state-diff"}:
        from .state_step import parse_state_turn

        source_continue_on_error = bool(parse_state_turn(source).get("continue_on_error", False))
    candidates = assistant_candidates(source_content, step_mod=step_mod)
    if turn and not candidates:
        raise ValueError(f"turn {turn} has no callable plans")
    selections = select_source_operations(
        source_content, candidates, selector, continue_on_error=source_continue_on_error
    )
    if turn:
        selections = [
            replace(selection, turn=turn, selector=f"{turn}.{selection.selector}")
            for selection in selections
        ]
    return selections, {
        "message_index": source_index,
        "message_id": source.get("id"),
        "candidate_count": len(candidates),
    }


def referenced_plan(selections: list[SourceSelection]) -> list[dict]:
    return [call for selection in selections for call in selection.plan]


def source_result_ids(selections: list[SourceSelection]) -> Iterator[str]:
    """Result stamps for a named run retain the coordinates of each source operation."""
    for selection in selections:
        for operation in range(
            selection.source_operation_start, selection.source_operation_end + 1
        ):
            yield format_result_hierarchical_id(
                selection.turn, plan_index=selection.source_plan_start, op_index=operation
            )


def same_plan(left: list[dict], right: list[dict]) -> bool:
    # Keep JSON booleans distinct from numbers when deciding whether edits can revert.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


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


def link_source_references(
    materialized: list[dict], frontier: dict, result_nodes: list[dict]
) -> None:
    """Bind fresh sources to the IDs assigned in the same append as their command."""
    for node in result_nodes:
        if "_source_distance" in node:
            index = materialized.index(frontier) - node["_source_distance"]
            node["source_reference"]["message_id"] = materialized[index]["id"]
