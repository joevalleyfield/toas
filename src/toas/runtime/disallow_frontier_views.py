"""Reversible resolution view flipping for staged user disallow frontiers."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import Any

from .fence_activation import classify_fence_activation
from .intent_arbitration_edges import select_user_intent_candidates
from .markdown_fence import scan_markdown_fences
from .plan_recovery_projection import authored_fence_with_context

DISALLOW_CYCLE: tuple[str, ...] = ("run", "grant-session", "grant-workspace", "edit")
DISALLOW_VIEWS: tuple[str, ...] = (*DISALLOW_CYCLE, "bounded")

_DISALLOW_RE = re.compile(r"tool (?:exec|shell|shell_script) disallows commands?: ([^\n(]+)")
_RESULT_PLAN_RE = re.compile(r"^### RESULT \[[^\]\s]+\.p(\d+)\.o(\d+)\b", re.MULTILINE)
_SELECTOR_PLAN_RE = re.compile(r"^p(\d+)")


@dataclass(frozen=True)
class DisallowFrontierContext:
    """Resolved context for a staged user turn following a shell disallow result."""

    commands: tuple[str, ...]
    selector: str
    edit_content: str


def _parse_run_line(line: str) -> tuple[str, bool] | None:
    stripped = line.strip()
    if not stripped.startswith("/run"):
        return None
    parts = stripped.split()
    if parts[0] != "/run":
        return None
    bounded = False
    selector = ""
    for token in parts[1:]:
        if token == "--bounded" and not bounded:
            bounded = True
        elif not token.startswith("-") and not selector:
            selector = token
        else:
            return None
    return selector, bounded


def detect_disallow_turn_view(content: str) -> str:
    """Classify the current view of a staged user disallow frontier."""
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if len(lines) == 1:
        parsed = _parse_run_line(lines[0])
        if parsed is not None:
            return "bounded" if parsed[1] else "run"
    if len(lines) == 2 and lines[0].startswith("/shell add ") and _parse_run_line(lines[1]) is not None:
        return "grant-workspace" if "--scope workspace" in lines[0] else "grant-session"
    return "edit"


def _extract_selector_from_user_turn(content: str) -> str | None:
    for line in content.splitlines():
        parsed = _parse_run_line(line)
        if parsed is not None:
            return parsed[0]
    return None


def _is_result_turn(turn: dict[str, Any]) -> bool:
    role = turn.get("role")
    if role == "result":
        return True
    return role == "user" and str(turn.get("content", "")).lstrip().startswith("### RESULT")


def _render_candidate_edit(assistant_content: str, candidates: list[dict[str, Any]], *, selector: str) -> str:
    plan_match = _SELECTOR_PLAN_RE.match(selector)
    plan_num = int(plan_match.group(1)) if plan_match else 1
    candidate = candidates[min(max(plan_num, 1), len(candidates)) - 1]
    pos = candidate.get("position")
    fence = next((item for item in scan_markdown_fences(assistant_content) if item.opening_offset == pos), None)
    if fence is None:
        raise ValueError("unable to expand blocked operation into an editable fence")
    body = authored_fence_with_context(fence, classify_fence_activation(fence), content=assistant_content)
    if selector.endswith("..") and plan_num < len(candidates):
        next_num = plan_num + 1
        suffix = ".." if next_num < len(candidates) else ""
        return f"{body}\n\n/run p{next_num}{suffix}"
    return body


def build_compact_disallow_frontier(*, plan_index: int, has_following: bool) -> dict[str, Any]:
    """Build the compact ``/run`` user frontier staged on a shell-script disallow."""
    plan_num = plan_index + 1
    staged_run = "/run" if plan_num == 1 and not has_following else f"/run p{plan_num}{'..' if has_following else ''}"
    return {"role": "user", "content": staged_run, "provenance": {"source": "adopted"}, "recovery_transition": "frontier"}


def _preceding_disallow_result(turns: list[dict[str, Any]], turn_idx: int) -> tuple[int, tuple[str, ...], str] | None:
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
            return idx, commands, text
    return None


def resolve_disallow_context(turns: list[dict[str, Any]], turn_idx: int) -> DisallowFrontierContext | None:
    """Return disallow-frontier metadata if *turns[turn_idx]* is a user disallow frontier."""
    if turn_idx <= 0 or turn_idx >= len(turns) or turns[turn_idx].get("role") != "user" or _is_result_turn(turns[turn_idx]):
        return None
    found = _preceding_disallow_result(turns, turn_idx)
    if found is None:
        return None
    assistant_idx, commands, result_text = found
    assistant_content = str(turns[assistant_idx].get("content", ""))
    candidates = [
        cand for cand in select_user_intent_candidates(
            content=assistant_content, plan=None, operator_command=None, shell_command=None, shell_argv=None,
            yaml_position="any", include_plan_candidates=True, include_shell_candidates=False,
        )
        if cand.get("kind") == "plan"
    ]
    if not candidates:
        return None

    selector = _extract_selector_from_user_turn(str(turns[turn_idx].get("content", "")))
    if selector is None:
        plan_match = _RESULT_PLAN_RE.search(result_text)
        plan_num = int(plan_match.group(1)) if plan_match else 1
        selector = "" if len(candidates) == 1 and len(candidates[0]["value"]) == 1 else f"p{plan_num}{'..' if plan_num < len(candidates) else ''}"

    return DisallowFrontierContext(
        commands=commands,
        selector=selector,
        edit_content=_render_candidate_edit(assistant_content, candidates, selector=selector),
    )


def _render_disallow_view(view: str, context: DisallowFrontierContext) -> str:
    run_cmd = f"/run {context.selector}".strip()
    if view == "run":
        return run_cmd
    if view == "bounded":
        return f"{run_cmd} --bounded"
    if view == "edit":
        return context.edit_content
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
        raise ValueError(f"unsupported view: {target_view!r} (expected one of {', '.join(DISALLOW_VIEWS)})")

    previous_view = detect_disallow_turn_view(content)
    if requested is None:
        if previous_view in DISALLOW_CYCLE:
            chosen_view = DISALLOW_CYCLE[(DISALLOW_CYCLE.index(previous_view) + 1) % len(DISALLOW_CYCLE)]
        else:
            chosen_view = DISALLOW_CYCLE[0]
    else:
        chosen_view = requested

    return chosen_view, previous_view, _render_disallow_view(chosen_view, context)
