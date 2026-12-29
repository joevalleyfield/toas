"""Reversible view flipping and durable original recovery for staged tool calls."""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..cli_usage import FLIP_VIEW_USAGE
from ..config import SessionPolicy
from ..graph import read_log
from ..graph_integrity_edges import _VIRTUAL_ROOT_SENTINEL_ID
from ..graph_message_edges import message_events
from ..transcript import parse_transcript_document
from .disallow_frontier_views import (
    DISALLOW_VIEWS,
    flip_disallow_turn_content,
    resolve_disallow_context,
)
from .fence_activation import classify_fence_activation
from .markdown_fence import MarkdownFence, scan_markdown_fences
from .policy_edges import load_operator_config_for_workdir
from .request_ops import resolve_events_path, resolve_session_path
from .source_reference_operations import render_run_commands, retry_for_review
from .source_selection import (
    assistant_candidates,
    materialized_reference,
    parse_run_line,
    referenced_plan,
    resolve_reference,
    same_plan,
)
from .staged_plan_rendering import (
    ACTIVE_PLAN_VIEWS,
    detect_staged_turn_view,
    format_view_warnings,
    render_plan_view,
)

STAGED_CALL_VIEWS: tuple[str, ...] = (*ACTIVE_PLAN_VIEWS, "original")
RUN_VIEWS: tuple[str, ...] = ("run", "bounded", *ACTIVE_PLAN_VIEWS)
RETRY_VIEWS = ("json", "python", "yaml")
_CYCLE_ORDER: tuple[str, ...] = ("python", "mixed", "diff", "json", "original")
_SHORT_ID_RE = re.compile(r"\b(m_[0-9a-z]+\*[0-9a-z]+)\b")


@dataclass(frozen=True)
class FlipViewResult:
    """Result of flipping a staged assistant turn to a target view."""

    view: str
    previous_view: str | None
    content: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class _FlipViewCliOptions:
    view: str | None
    session_path: str | None
    use_stdin: bool
    events_path: str | None
    cursor_line: int | None
    as_json: bool


def _is_staged_call_fence(fence: MarkdownFence) -> bool:
    activation = classify_fence_activation(fence)
    if activation.status == "active":
        return True
    if (
        fence.info_tokens
        and fence.info_tokens[0].lower() == "yaml"
        and "inert" not in fence.info_tokens[1:]
        and "staged" not in fence.info_tokens[1:]
    ):
        return True
    return any(tok.startswith(("block_id=", "preview=")) for tok in fence.info_tokens[1:])


def _extract_preserved_prefix(content: str) -> list[str]:
    """Preserve non-callable leading content (``[READY]`` header and prose) across flips."""
    fences = scan_markdown_fences(content)
    first_staged = next(
        (fence.opening_offset for fence in fences if _is_staged_call_fence(fence)), len(content)
    )
    leading = content[:first_staged].strip()
    return [leading] if leading else []


def _extract_turn_plan(content: str) -> list[dict[str, Any]]:
    plan = [call for cand in assistant_candidates(content) for call in cand["value"]]
    if not plan:
        raise ValueError("target assistant turn has no staged callable tool plan")
    return plan


def flip_views_for_turn(turns: list[dict], index: int) -> tuple[str, ...]:
    """Identify a specific editable turn before choosing a view or replacement range."""
    turn = turns[index]
    if turn["role"] == "assistant":
        return STAGED_CALL_VIEWS
    if turn["role"] != "user":
        return ()
    content = turn["content"]
    if resolve_disallow_context(turns, index) is not None:
        return DISALLOW_VIEWS
    if parse_run_line(content) or materialized_reference(content):
        return RUN_VIEWS
    if retry_for_review(content) is not None:
        return RETRY_VIEWS
    # A replacement without a visible source can only cycle the authored plan.
    standalone = content.startswith(("```", "~~~")) and detect_staged_turn_view(content)
    return ACTIVE_PLAN_VIEWS if standalone else ()


def _materialized_view(content: str, hint: str) -> str:
    # Mixed can be entirely JSON and diff can be entirely Python.
    detected = detect_staged_turn_view(content)
    if (hint, detected) in {("mixed", "json"), ("diff", "python")}:
        return hint
    return detected or hint


def _run_proposal(content: str, prefix: list[dict], session: SessionPolicy):
    materialized = materialized_reference(content)
    line, hint = materialized or (content, "")
    parsed = parse_run_line(line)
    if parsed is None:
        raise ValueError("invalid staged /run reference")
    selector, bounded = parsed
    selections, _ = resolve_reference(prefix, [selector] if selector else [], session=session)
    original = referenced_plan(selections)
    plan = _extract_turn_plan(content) if materialized else original
    previous = (
        _materialized_view(content, hint) if materialized else ("bounded" if bounded else "run")
    )
    return selector, bounded, previous, plan, same_plan(plan, original)


def _flip_run_turn(
    content: str, *, prefix: list[dict], session: SessionPolicy, target_view: str | None
) -> FlipViewResult:
    selector, bounded, previous, plan, unchanged = _run_proposal(content, prefix, session)
    reference = "bounded" if bounded else "run"
    requested = (target_view or "next").strip().lower()
    if requested in {"", "next"}:
        cycle = (reference, *ACTIVE_PLAN_VIEWS) if unchanged else ACTIVE_PLAN_VIEWS
        requested = cycle[(cycle.index(previous) + 1) % len(cycle)]
    if requested == "original":
        requested = reference
    if requested not in (RUN_VIEWS if unchanged else ACTIVE_PLAN_VIEWS):
        raise ValueError(f"unsupported view for staged /run: {requested}")
    if requested in {"run", "bounded"}:
        command = render_run_commands([selector], bounded=requested == "bounded")
        return FlipViewResult(requested, previous, command)
    rendered = render_plan_view(plan, view=requested)
    command = render_run_commands([selector], bounded=bounded)
    return FlipViewResult(
        requested,
        previous,
        f"Editing {command} ({requested})\n\n{rendered.text}",
        rendered.warnings,
    )


def _short_id_prefix(marker: object) -> str | None:
    if not isinstance(marker, str):
        return None
    match = _SHORT_ID_RE.search(marker)
    return match.group(1).replace("*", "") if match else None


def _select_original_candidate(
    candidates: list[dict[str, Any]],
    *,
    short_prefix: str | None,
    llm_call_ids: set[str],
) -> dict[str, Any] | None:
    if not candidates:
        return None
    if short_prefix:
        for cand in reversed(candidates):
            if str(cand.get("id", "")).startswith(short_prefix):
                return cand
    llm_backed = [cand for cand in candidates if cand.get("id") in llm_call_ids]
    if llm_backed:
        return llm_backed[-1]
    generated = [
        cand
        for cand in candidates
        if isinstance(cand.get("provenance"), dict)
        and cand["provenance"].get("source") == "llm_generated"
    ]
    return generated[-1] if generated else candidates[-1]


def _match_prefix_frontier(
    prefix: list[dict[str, Any]],
    children_by_parent: dict[str | None, list[dict[str, Any]]],
) -> list[str | None]:
    frontier: list[str | None] = [None]
    for msg in prefix:
        frontier = [
            child["id"]
            for pid in frontier
            for child in children_by_parent.get(pid, ())
            if child.get("role") == msg.get("role")
            and str(child.get("content", "")).strip() == str(msg.get("content", "")).strip()
        ]
        if not frontier:
            break
    return frontier


def resolve_original_staged_view(
    working: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    target_index: int | None = None,
) -> str | None:
    """Locate the durable pre-conversion staged assistant turn in *events*."""
    idx = (
        next(
            (i for i in range(len(working) - 1, -1, -1) if working[i].get("role") == "assistant"),
            None,
        )
        if target_index is None
        else target_index
    )
    if idx is None or idx < 0 or idx >= len(working) or working[idx].get("role") != "assistant":
        return None

    durable = [ev for ev in message_events(events) if isinstance(ev.get("id"), str)]
    if not durable:
        return None
    llm_call_ids = {
        str(ev["payload"]["message_id"])
        for ev in events
        if ev.get("kind") == "llm_call"
        and isinstance(ev.get("payload"), dict)
        and isinstance(ev["payload"].get("message_id"), str)
    }
    children_by_parent: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
    for ev in durable:
        parent = ev.get("parent")
        parent_key = (
            None if not isinstance(parent, str) or parent == _VIRTUAL_ROOT_SENTINEL_ID else parent
        )
        children_by_parent[parent_key].append(ev)

    short_prefix = _short_id_prefix(working[idx].get("marker"))
    assistant_children = [
        child
        for pid in _match_prefix_frontier(working[:idx], children_by_parent)
        for child in children_by_parent.get(pid, ())
        if child.get("role") == "assistant"
    ]
    chosen = _select_original_candidate(
        assistant_children, short_prefix=short_prefix, llm_call_ids=llm_call_ids
    )
    if chosen is None and short_prefix:
        by_short = [
            ev
            for ev in durable
            if ev.get("role") == "assistant" and ev["id"].startswith(short_prefix)
        ]
        chosen = _select_original_candidate(
            by_short, short_prefix=short_prefix, llm_call_ids=llm_call_ids
        )
    return str(chosen["content"]) if chosen is not None else None


def _choose_next_view(
    current_view: str | None, *, content: str, original_content: str | None
) -> str:
    can_restore = original_content is not None and content.strip() != original_content.strip()
    cycle = _CYCLE_ORDER if can_restore else _CYCLE_ORDER[:-1]
    if current_view in cycle:
        return cycle[(cycle.index(current_view) + 1) % len(cycle)]
    return cycle[0]


def flip_staged_turn_content(
    content: str,
    *,
    target_view: str | None = None,
    working: list[dict[str, Any]] | None = None,
    events: list[dict[str, Any]] | None = None,
    target_index: int | None = None,
) -> FlipViewResult:
    """Flip a staged assistant turn between active views or restore durable ``original``."""
    cleaned = target_view.strip().lower() if target_view is not None else ""
    requested = None if cleaned in {"", "next"} else cleaned
    if requested is not None and requested not in STAGED_CALL_VIEWS:
        raise ValueError(
            f"unsupported view: {target_view!r} (expected one of {', '.join(STAGED_CALL_VIEWS)})"
        )

    previous_view = detect_staged_turn_view(content)
    original_content = (
        resolve_original_staged_view(working, events, target_index=target_index)
        if working is not None and events is not None and requested in {None, "original"}
        else None
    )
    chosen_view = (
        _choose_next_view(previous_view, content=content, original_content=original_content)
        if requested is None
        else requested
    )
    if chosen_view == "original":
        if original_content is None:
            raise ValueError(
                "no durable pre-conversion assistant turn found in history for original view"
            )
        return FlipViewResult(
            view="original", previous_view=previous_view, content=original_content
        )

    plan = _extract_turn_plan(content)
    rendered = render_plan_view(plan, view=chosen_view)
    prefix = _extract_preserved_prefix(content)
    new_content = "\n\n".join([*prefix, rendered.text]) if prefix else rendered.text
    return FlipViewResult(
        view=chosen_view,
        previous_view=previous_view,
        content=new_content,
        warnings=rendered.warnings,
    )


def _default_turn_index(turns: list[dict]) -> int:
    if turns and flip_views_for_turn(turns, len(turns) - 1):
        return len(turns) - 1
    for idx in range(len(turns) - 1, -1, -1):
        if turns[idx].get("role") == "assistant":
            return idx
    raise ValueError("no assistant turn found in transcript")


def _parse_positive_line(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"invalid --line value: {raw!r}") from exc
    if value < 1:
        raise ValueError(f"invalid --line value: {raw!r}")
    return value


def _parse_flip_view_argv(args: list[str]) -> _FlipViewCliOptions:
    view: str | None = None
    values: dict[str, str | None] = {"--session": None, "--events": None, "--line": None}
    flags = {"--stdin": False, "--json": False}
    it = iter(args)
    for tok in it:
        if tok in flags:
            flags[tok] = True
        elif tok in values:
            nxt = next(it, None)
            if nxt is None:
                raise ValueError(FLIP_VIEW_USAGE)
            values[tok] = nxt
        elif tok.startswith("-"):
            raise ValueError(f"unknown flip-view option: {tok}")
        elif view is None:
            view = tok
        else:
            raise ValueError(FLIP_VIEW_USAGE)
    if flags["--stdin"] and values["--session"] is not None:
        raise ValueError("flip-view accepts either --session or --stdin, not both")
    line_raw = values["--line"]
    return _FlipViewCliOptions(
        view=view,
        session_path=values["--session"],
        use_stdin=flags["--stdin"],
        events_path=values["--events"],
        cursor_line=_parse_positive_line(line_raw) if line_raw is not None else None,
        as_json=flags["--json"],
    )


def _load_flip_transcript(opts: _FlipViewCliOptions, stdin_text: str | None) -> str:
    if opts.use_stdin:
        return sys.stdin.read() if stdin_text is None else stdin_text
    target = Path(opts.session_path) if opts.session_path is not None else resolve_session_path()
    if not target.exists():
        raise ValueError(f"transcript not found: {target}")
    return target.read_text(encoding="utf-8", errors="replace")


def _flip_user_plan(content: str, target_view: str | None) -> FlipViewResult:
    retry = retry_for_review(content)
    prefix, active, suffix = retry or ("", content, "")
    views = RETRY_VIEWS if retry else ACTIVE_PLAN_VIEWS
    previous = detect_staged_turn_view(active)
    if previous not in views:
        raise ValueError("cannot safely convert the active retry")
    requested = (target_view or "next").strip().lower()
    if requested in {"", "next"}:
        requested = views[(views.index(previous) + 1) % len(views)]
    if retry and requested not in views:
        raise ValueError("retry views are json, python and yaml")
    plan = _extract_turn_plan(active)
    rendered = render_plan_view(plan, view=requested)
    if retry and (len(plan) != 1 or not same_plan(plan, _extract_turn_plan(rendered.text))):
        raise ValueError("retry conversion would change the active operation")
    return FlipViewResult(requested, previous, prefix + rendered.text + suffix, rendered.warnings)


def flip_turn_at_index(
    turns: list[dict[str, Any]],
    turn_idx: int,
    *,
    target_view: str | None,
    events: list[dict[str, Any]],
    session: SessionPolicy,
) -> FlipViewResult:
    content = str(turns[turn_idx]["content"])
    disallow_ctx = resolve_disallow_context(turns, turn_idx)
    if disallow_ctx is not None:
        chosen, prev, content = flip_disallow_turn_content(
            content, target_view=target_view, context=disallow_ctx
        )
        return FlipViewResult(view=chosen, previous_view=prev, content=content)
    if turns[turn_idx].get("role") == "user":
        if parse_run_line(content) or materialized_reference(content):
            return _flip_run_turn(
                content, prefix=turns[:turn_idx], session=session, target_view=target_view
            )
        return _flip_user_plan(content, target_view)
    return flip_staged_turn_content(
        content,
        target_view=target_view,
        working=turns,
        events=events,
        target_index=turn_idx,
    )


def flip_view_document(
    text: str,
    *,
    workdir: Path | None = None,
    view: str | None = None,
    cursor_line: int | None = None,
    events_path: Path | None = None,
) -> dict[str, Any]:
    """Compute a flip-view edit payload for ``text`` without touching process cwd."""
    root = workdir if workdir is not None else Path.cwd()
    events_file = events_path if events_path is not None else resolve_events_path(root)
    events = read_log(str(events_file)) if events_file.exists() else []
    document = parse_transcript_document(text)
    turns = document.main_turns
    turn_idx = (
        _default_turn_index(turns)
        if cursor_line is None
        else document.main_turn_at(cursor_line - 1)
    )
    if turn_idx is None:
        raise ValueError(f"line {cursor_line} is outside a main turn")
    if cursor_line is not None and not flip_views_for_turn(turns, turn_idx):
        raise ValueError(f"no flippable plan on the turn at line {cursor_line}")
    body_start, body_end = document.editable_body_range(text.splitlines(), turn_idx)
    config = load_operator_config_for_workdir(root, events=events)
    result = flip_turn_at_index(
        turns, turn_idx, target_view=view, events=events, session=config.session
    )
    return {
        "view": result.view,
        "previous_view": result.previous_view,
        "content": result.content,
        "warnings": list(result.warnings),
        "turn_index": turn_idx + 1,
        "body_start_line": body_start,
        "body_end_line": body_end,
    }


def run_flip_view_cli(args: list[str], *, stdin_text: str | None = None) -> str:
    """Execute ``toas flip-view`` and return formatted text or JSON."""
    opts = _parse_flip_view_argv(args)
    text = _load_flip_transcript(opts, stdin_text)
    payload = flip_view_document(
        text,
        workdir=Path.cwd(),
        view=opts.view,
        cursor_line=opts.cursor_line,
        events_path=Path(opts.events_path) if opts.events_path is not None else None,
    )
    if opts.as_json:
        return json.dumps(payload, indent=2)
    warnings = payload["warnings"]
    content = str(payload["content"])
    return f"{format_view_warnings(warnings)}\n\n{content}" if warnings else content
