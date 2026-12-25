"""Reversible resolution view flipping for staged user disallow frontiers."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import Any

from .frontier_resolution import render_plan_recovery
from .plan_recovery_projection import RemainderSegment, resolve_remainder_source
from .source_reference_operations import (
    SourceSelection,
    assistant_candidates,
    operation_source,
    render_run_commands,
    select_source_operations,
    split_run_flags,
    tail_selectors,
)

DISALLOW_CYCLE: tuple[str, ...] = ("run", "grant-session", "grant-workspace", "edit")
POLICY_DISALLOW_CYCLE: tuple[str, ...] = ("run", "bounded", "edit")
DISALLOW_VIEWS: tuple[str, ...] = (*DISALLOW_CYCLE, "bounded")

_DISALLOW_RE = re.compile(r"tool (?:exec|shell|shell_script) disallows commands?: ([^\n(]+)")
_RUNTIME_DISALLOW_RE = re.compile(
    r"tool (?:exec|shell|shell_script|python_script) disallows runtime: [^\n]+ \(grant policy [^)]+\)"
)
_RESULT_PLAN_RE = re.compile(r"^### RESULT \[[^\]\s]+\.p(\d+)\.o(\d+)\b", re.MULTILINE)
_EDIT_PREFIX = "Editing "
_LEGACY_PREFIX = "Retry failed operation (edit directly, then step):"


@dataclass(frozen=True)
class DisallowFrontierContext:
    """Resolved context for a staged user turn following a shell disallow result."""

    commands: tuple[str, ...]
    selector: str
    bounded: bool
    default: str
    selections: list[SourceSelection]
    grant_source: str = "shell_allowlist"


def _parse_run_line(line: str) -> tuple[str, bool] | None:
    parts = line.split()
    if not parts or parts[0] != "/run":
        return None
    try:
        args, bounded = split_run_flags(parts[1:], command="run")
    except ValueError:
        return None
    if len(args) > 1:
        return None
    return (args[0] if args else ""), bounded


def _turn_selection(content: str) -> tuple[str, tuple[str, bool] | None]:
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if len(lines) == 1 and (parsed := _parse_run_line(lines[0])) is not None:
        return ("bounded" if parsed[1] else "run"), parsed
    if (
        len(lines) == 2
        and lines[0].startswith("/shell add ")
        and (parsed := _parse_run_line(lines[1])) is not None
    ):
        return ("grant-workspace" if "--scope workspace" in lines[0] else "grant-session"), parsed
    heading = content.partition("\n")[0]
    return "edit", _parse_run_line(heading.removeprefix(_EDIT_PREFIX)) if heading.startswith(
        _EDIT_PREFIX
    ) else None


def _is_result_turn(turn: dict[str, Any]) -> bool:
    role = turn.get("role")
    if role == "result":
        return True
    return role == "user" and str(turn.get("content", "")).lstrip().startswith("### RESULT")


def _render_candidate_edit(context: DisallowFrontierContext) -> str:
    selections = context.selections
    source, fence = operation_source(selections[0], 0)
    if fence is not None:
        body = fence
    elif source is not None:
        body = f"```yaml\n{source.strip()}\n```"
    else:
        raise ValueError("unable to expand blocked operation into an editable fence")
    suffix = tail_selectors(selections=selections, failed_index=0)
    if len(selections) == 2 and suffix == [f"p{selections[-1].source_plan_start}.."]:
        suffix = [suffix[0].removesuffix("..")]
    # The result identifies the default range. Keep the original choice in
    # visible prose whenever the editable operation and its tail are ambiguous.
    if context.selector != context.default or context.bounded:
        body = f"{_EDIT_PREFIX}{render_run_commands([context.selector], bounded=context.bounded)}\n\n{body}"
    if suffix:
        body += "\n\n" + render_run_commands(suffix, bounded=context.bounded)
    return body


def build_compact_disallow_frontier(*, plan_index: int, has_following: bool) -> dict[str, Any]:
    """Build the compact ``/run`` user frontier staged on a shell-script disallow."""
    plan_num = plan_index + 1
    staged_run = (
        "/run"
        if plan_num == 1 and not has_following
        else f"/run p{plan_num}{'..' if has_following else ''}"
    )
    return {
        "role": "user",
        "content": staged_run,
        "provenance": {"source": "adopted"},
        "recovery_transition": "frontier",
    }


def _preceding_disallow_result(
    turns: list[dict[str, Any]], turn_idx: int
) -> tuple[int, tuple[str, ...], str, str] | None:
    result_turns: list[str] = []
    idx = turn_idx - 1
    while idx >= 0 and _is_result_turn(turns[idx]):
        result_turns.append(str(turns[idx].get("content", "")))
        idx -= 1
    if not result_turns or idx < 0 or turns[idx].get("role") != "assistant":
        return None
    for text in result_turns:
        match = _DISALLOW_RE.search(text)
        if match is not None:
            commands = tuple(cmd.strip() for cmd in match.group(1).split(",") if cmd.strip())
            return idx, commands, text, "shell_allowlist"
        if _RUNTIME_DISALLOW_RE.search(text) is not None:
            return idx, (), text, "executable_policy"
    return None


def _legacy_retry_matches(content: str, selections: list[SourceSelection]) -> bool:
    first = selections[0]
    source, fence = operation_source(first, 0)
    remainder = first.plan[1:] + [call for selection in selections[1:] for call in selection.plan]
    retry_args = {"retry_source": source, "retry_content": fence}
    if content == render_plan_recovery(first.plan[0], [], **retry_args):
        return True
    segments = [
        RemainderSegment(
            selection.candidate["value"],
            selection.source_operation_start - 1 + (selection is first),
            selection.candidate.get("position"),
        )
        for selection in selections
        if selection is not first or len(first.plan) > 1
    ]
    staged = resolve_remainder_source(
        first.source_content, segments=segments, retry_text=fence or source
    )
    return content == render_plan_recovery(
        first.plan[0], remainder, remainder_source=staged, **retry_args
    )


def _legacy_selector(content: str, assistant_content: str, candidates: list[dict[str, Any]]) -> str:
    # Display coordinates can flatten several plans into one. Match the retry
    # and its staged remainder against the authored source instead.
    matches = []
    retry = assistant_candidates(content)
    if len(retry) != 1 or len(retry[0]["value"]) != 1:
        raise ValueError("cannot flip an edited or ambiguous disallow retry")
    for plan_num, candidate in enumerate(candidates, 1):
        for operation, call in enumerate(candidate["value"], 1):
            if call != retry[0]["value"][0]:
                continue
            selector = _source_selector(candidates, plan_num, operation)
            selections = select_source_operations(
                assistant_content, candidates, [selector] if selector else []
            )
            if _legacy_retry_matches(content, selections):
                matches.append(selector)
    if len(matches) != 1:
        raise ValueError("cannot flip an edited or ambiguous disallow retry")
    return matches[0]


def _source_selector(candidates: list[dict[str, Any]], plan_num: int, operation: int) -> str:
    if len(candidates) == 1 and len(candidates[0]["value"]) == 1:
        return ""
    start = f"p{plan_num}" if operation == 1 else f"p{plan_num}.o{operation}"
    return start + (".." if plan_num < len(candidates) or operation > 1 else "")


def _default_selector(result_text: str, candidates: list[dict[str, Any]]) -> str:
    match = _RESULT_PLAN_RE.search(result_text)
    plan_num, operation = map(int, match.groups()) if match else (1, 1)
    if not 1 <= plan_num <= len(candidates) or operation != 1:
        return ""
    return _source_selector(candidates, plan_num, operation)


def _matches_auto_staged_disallow(content: str, candidates: list[dict[str, Any]]) -> bool:
    if len(candidates) != 1 or len(candidates[0]["value"]) != 1:
        return False
    from .frontier_resolution import render_plan_preview

    plan = candidates[0]["value"]
    return content in {
        render_plan_preview(plan, projection_shape="auto").strip(),
        render_plan_preview(plan, projection_shape="yaml").strip(),
    }


def resolve_disallow_context(
    turns: list[dict[str, Any]], turn_idx: int
) -> DisallowFrontierContext | None:
    """Return disallow-frontier metadata if *turns[turn_idx]* is a user disallow frontier."""
    if (
        turn_idx <= 0
        or turn_idx >= len(turns)
        or turns[turn_idx].get("role") != "user"
        or _is_result_turn(turns[turn_idx])
    ):
        return None
    found = _preceding_disallow_result(turns, turn_idx)
    if found is None:
        return None
    assistant_content = str(turns[found[0]].get("content", ""))
    candidates = assistant_candidates(assistant_content)
    if not candidates:
        return None

    default = _default_selector(found[2], candidates)
    content = str(turns[turn_idx].get("content", "")).strip()
    view, parsed = _turn_selection(content)
    if content.startswith(_LEGACY_PREFIX):
        selector, bounded = _legacy_selector(content, assistant_content, candidates), False
    else:
        selector, bounded = parsed or (default, False)
    context = DisallowFrontierContext(
        found[1],
        selector,
        bounded,
        default,
        select_source_operations(assistant_content, candidates, [selector] if selector else []),
        grant_source=found[3],
    )
    if (
        view == "edit"
        and not content.startswith(_LEGACY_PREFIX)
        and content != _render_candidate_edit(context)
        and not _matches_auto_staged_disallow(content, candidates)
    ):
        raise ValueError("cannot flip an edited disallow turn without discarding changes")
    return context


def _render_disallow_view(view: str, context: DisallowFrontierContext) -> str:
    run_cmd = render_run_commands(
        [context.selector], bounded=view == "bounded" or (context.bounded and view != "run")
    )
    if view in {"run", "bounded"}:
        return run_cmd
    if view == "edit":
        return _render_candidate_edit(context)
    grant_args = shlex.join(context.commands)
    if view == "grant-session":
        return f"/shell add {grant_args}\n{run_cmd}"
    return f"/shell add {grant_args} --scope workspace\n{run_cmd}"


def flip_disallow_turn_content(
    content: str,
    *,
    target_view: str | None,
    context: DisallowFrontierContext,
) -> tuple[str, str, str]:
    """Return ``(chosen_view, previous_view, rendered_content)`` for a disallow frontier."""
    cleaned = target_view.strip().lower() if target_view is not None else ""
    requested = None if cleaned in {"", "next"} else cleaned
    if requested is not None and requested not in DISALLOW_VIEWS:
        raise ValueError(
            f"unsupported view: {target_view!r} (expected one of {', '.join(DISALLOW_VIEWS)})"
        )
    if context.grant_source == "executable_policy" and requested in {
        "grant-session",
        "grant-workspace",
    }:
        raise ValueError(
            "grant-session and grant-workspace only apply to shell allowlist denials; "
            "update .toas/policy.py or use run, bounded, or edit"
        )

    cycle = POLICY_DISALLOW_CYCLE if context.grant_source == "executable_policy" else DISALLOW_CYCLE
    previous_view = _turn_selection(content)[0]
    if requested is None:
        if previous_view in cycle:
            chosen_view = cycle[(cycle.index(previous_view) + 1) % len(cycle)]
        else:
            chosen_view = cycle[0]
    else:
        chosen_view = requested

    return chosen_view, previous_view, _render_disallow_view(chosen_view, context)
