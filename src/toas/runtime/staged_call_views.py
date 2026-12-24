"""Reversible view flipping and durable original recovery for staged tool calls."""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from difflib import unified_diff
from pathlib import Path
from typing import Any

import yaml

from ..cli_usage import FLIP_VIEW_USAGE
from ..graph import read_log
from ..graph_integrity_edges import _VIRTUAL_ROOT_SENTINEL_ID
from ..graph_message_edges import message_events
from ..tools_cluster.registry import SPILL_CONTROLS
from ..transcript import parse_transcript_document
from .disallow_frontier_views import flip_disallow_turn_content, resolve_disallow_context
from .fence_activation import classify_fence_activation
from .intention_outline import _scan_turn_header_lines
from .markdown_fence import MarkdownFence, scan_markdown_fences, sized_backtick_fence
from .native_tool_ingress import render_json_calls, render_mixed_calls
from .request_ops import resolve_events_path, resolve_session_path
from .toolset_fence_lanes import is_toolset_fence, render_python_toolset_calls

ACTIVE_PLAN_VIEWS: tuple[str, ...] = ("json", "python", "mixed", "yaml", "diff")
STAGED_CALL_VIEWS: tuple[str, ...] = (*ACTIVE_PLAN_VIEWS, "original")
_CYCLE_ORDER: tuple[str, ...] = ("python", "mixed", "diff", "json", "original")
_CALL_META_KEYS: tuple[str, ...] = ("intention", "toolset", "continue_on_error", *SPILL_CONTROLS)
_SHORT_ID_RE = re.compile(r"\b(m_[0-9a-z]+\*[0-9a-z]+)\b")


@dataclass(frozen=True)
class ViewRenderResult:
    """Rendered staged-call view plus any lossiness warnings."""

    text: str
    warnings: tuple[str, ...] = ()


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


def _indent_prefix(value: Any, *, default: str = "") -> str:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return " " * value
    return value if isinstance(value, str) else default


def _apply_indent(text: str, indent: str) -> str:
    if not text or not indent:
        return text
    return "".join(
        indent + line if line.strip() else line for line in text.splitlines(keepends=True)
    )


def _replace_block_warnings(path: str, args: dict[str, Any], *, hunk_count: int) -> list[str]:
    warnings: list[str] = []
    if args.get("search_indent") not in {None, "", 0} or args.get("replacement_indent") not in {
        None,
        "",
        0,
    }:
        warnings.append(f"{path}: search_indent/replacement_indent baked into diff lines")
    expected_count = args.get("expected_count", 1)
    if expected_count != 1:
        warnings.append(
            f"{path}: expected_count={expected_count} dropped (apply_patch replaces first match)"
        )
    match_mode = args.get("match_mode", "default")
    if match_mode != "default":
        warnings.append(
            f"{path}: match_mode={match_mode!r} dropped (apply_patch uses line/indent matching)"
        )
    if "ensure_trailing_newline" in args:
        warnings.append(
            f"{path}: ensure_trailing_newline={args['ensure_trailing_newline']!r} dropped "
            "(apply_patch preserves file trailing newline)"
        )
    search, replacement = str(args["search_block"]), str(args["replacement_block"])
    if (search and not search.endswith("\n")) or (replacement and not replacement.endswith("\n")):
        warnings.append(
            f"{path}: trailing-newline boundary approximated (apply_patch operates on whole lines)"
        )
    if hunk_count > 1:
        warnings.append(f"{path}: multi-hunk diff elided interior unchanged lines")
    return warnings


def _build_patch_body(old_lines: list[str], new_lines: list[str]) -> tuple[list[str], int]:
    raw_diff = list(unified_diff(old_lines, new_lines, lineterm="", n=3))
    if not raw_diff:
        return ["@@", *(f" {line}" for line in old_lines)], 1
    body_lines = ["@@" if line.startswith("@@") else line for line in raw_diff[2:]]
    return body_lines, sum(1 for line in body_lines if line == "@@")


def _replace_block_to_apply_patch(call: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    raw_args = call.get("args")
    args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
    path, search, replacement = (
        args.get("path"),
        args.get("search_block"),
        args.get("replacement_block"),
    )
    if (
        not isinstance(path, str)
        or not path
        or not isinstance(search, str)
        or not search
        or not isinstance(replacement, str)
    ):
        return call, [
            "replace_block kept unconverted (missing path/search_block/replacement_block)"
        ]

    search_indent = _indent_prefix(args.get("search_indent"))
    replacement_indent = _indent_prefix(args.get("replacement_indent"), default=search_indent)
    old_lines = (
        _apply_indent(search, search_indent).replace("\r\n", "\n").replace("\r", "\n").splitlines()
    )
    new_lines = (
        _apply_indent(replacement, replacement_indent)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .splitlines()
    )
    body_lines, hunk_count = _build_patch_body(old_lines, new_lines)
    patch_text = (
        "\n".join(["*** Begin Patch", f"*** Update File: {path}", *body_lines, "*** End Patch"])
        + "\n"
    )
    converted: dict[str, Any] = {
        "tool_name": "apply_patch",
        "args": {"patch": patch_text},
        **{key: call[key] for key in _CALL_META_KEYS if key in call},
    }
    return converted, _replace_block_warnings(path, args, hunk_count=hunk_count)


def _render_yaml_plan(plan: list[dict[str, Any]]) -> str:
    dumped = yaml.safe_dump(plan, sort_keys=False).strip()
    fence = sized_backtick_fence(dumped)
    return f"{fence}yaml\n{dumped}\n{fence}"


def _render_diff_plan(plan: list[dict[str, Any]]) -> ViewRenderResult:
    converted: list[dict[str, Any]] = []
    warnings: list[str] = []
    for call in plan:
        if call.get("tool_name") == "replace_block":
            patched, call_warnings = _replace_block_to_apply_patch(call)
            converted.append(patched)
            warnings.extend(call_warnings)
        else:
            converted.append(call)
    text = render_python_toolset_calls(converted, extract_blocks=True)
    return ViewRenderResult(text=text, warnings=tuple(warnings))


def render_plan_view(plan: list[dict[str, Any]], *, view: str) -> ViewRenderResult:
    """Render a normalized tool plan in one of the active staged-call views."""
    normalized = view.strip().lower()
    if normalized == "json":
        return ViewRenderResult(text=render_json_calls(plan))
    if normalized == "python":
        return ViewRenderResult(text=render_python_toolset_calls(plan, extract_blocks=True))
    if normalized == "mixed":
        return ViewRenderResult(text=render_mixed_calls(plan))
    if normalized == "yaml":
        return ViewRenderResult(text=_render_yaml_plan(plan))
    if normalized == "diff":
        return _render_diff_plan(plan)
    raise ValueError(
        f"unsupported staged-call view: {view!r} (expected one of {', '.join(ACTIVE_PLAN_VIEWS)})"
    )


def format_view_warnings(warnings: tuple[str, ...]) -> str:
    """Format lossiness warnings as concise ``[WARN]`` lines."""
    return "\n".join(f"[WARN] {warning}" for warning in warnings)


def detect_staged_turn_view(content: str) -> str | None:
    """Detect the active staged-call view currently rendered in *content*."""
    fences = scan_markdown_fences(content)
    has_diff_block = any(
        fence.info_tokens
        and fence.info_tokens[0].lower() == "diff"
        and any(tok.startswith("block_id=") for tok in fence.info_tokens[1:])
        for fence in fences
    )
    has_json_exec = False
    has_yaml = False
    for fence in fences:
        activation = classify_fence_activation(fence)
        if is_toolset_fence(activation) and activation.language == "python":
            if (
                has_diff_block
                and ".apply_patch(" in fence.body
                and ".replace_block(" not in fence.body
            ):
                return "diff"
            return "python"
        if activation.status == "active" and any(
            verb in {"write", "replace"} for verb in activation.verbs
        ):
            return "mixed"
        if activation.status == "active" and activation.language == "json":
            has_json_exec = True
        elif (
            fence.info_tokens
            and fence.info_tokens[0].lower() == "yaml"
            and "inert" not in fence.info_tokens[1:]
            and "staged" not in fence.info_tokens[1:]
        ):
            has_yaml = True
    if has_json_exec:
        return "json"
    return "yaml" if has_yaml else None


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
    from .intent_arbitration_edges import select_user_intent_candidates

    candidates = select_user_intent_candidates(
        content=content,
        plan=None,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position="tail",
        include_shell_candidates=False,
    )
    plan = [call for cand in candidates if cand["kind"] == "plan" for call in cand["value"]]
    if not plan:
        raise ValueError("target assistant turn has no staged callable tool plan")
    return plan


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
    active_cycle = _CYCLE_ORDER[:-1]
    if original_content is not None and content.strip() == original_content.strip():
        if current_view in active_cycle:
            return active_cycle[(active_cycle.index(current_view) + 1) % len(active_cycle)]
        return active_cycle[0]
    cycle = _CYCLE_ORDER if original_content is not None else active_cycle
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


def _select_target_turn_index(
    turns: list[dict[str, Any]],
    header_lines: list[int],
    total_lines: int,
    *,
    cursor_line: int | None,
) -> int:
    if cursor_line is not None:
        for idx, msg in enumerate(turns):
            start = header_lines[idx]
            end = header_lines[idx + 1] - 1 if idx + 1 < len(header_lines) else total_lines
            if start <= cursor_line <= end:
                if (
                    msg.get("role") == "assistant"
                    or resolve_disallow_context(turns, idx) is not None
                ):
                    return idx
    if turns and resolve_disallow_context(turns, len(turns) - 1) is not None:
        return len(turns) - 1
    for idx in range(len(turns) - 1, -1, -1):
        if turns[idx].get("role") == "assistant":
            return idx
    raise ValueError("no assistant turn found in transcript")


def _turn_body_line_range(
    lines: list[str], header_lines: list[int], turn_idx: int
) -> tuple[int, int]:
    header_line = header_lines[turn_idx]
    next_header_line = (
        header_lines[turn_idx + 1] if turn_idx + 1 < len(header_lines) else len(lines) + 1
    )
    body_start = header_line + 1
    body_end = next_header_line - 1
    if body_start <= body_end and not lines[body_start - 1].strip():
        body_start += 1
    while body_end >= body_start and not lines[body_end - 1].strip():
        body_end -= 1
    return body_start, max(body_start, body_end)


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


def _flip_turn_at_index(
    turns: list[dict[str, Any]],
    turn_idx: int,
    *,
    target_view: str | None,
    events: list[dict[str, Any]],
) -> FlipViewResult:
    disallow_ctx = resolve_disallow_context(turns, turn_idx)
    if disallow_ctx is not None:
        chosen, prev, content = flip_disallow_turn_content(
            str(turns[turn_idx]["content"]), target_view=target_view, context=disallow_ctx
        )
        return FlipViewResult(view=chosen, previous_view=prev, content=content)
    return flip_staged_turn_content(
        str(turns[turn_idx]["content"]),
        target_view=target_view,
        working=turns,
        events=events,
        target_index=turn_idx,
    )


def run_flip_view_cli(args: list[str], *, stdin_text: str | None = None) -> str:
    """Execute ``toas flip-view`` and return formatted text or JSON."""
    opts = _parse_flip_view_argv(args)
    text = _load_flip_transcript(opts, stdin_text)
    events_file = Path(opts.events_path) if opts.events_path is not None else resolve_events_path()
    events = read_log(str(events_file)) if events_file.exists() else []
    turns = parse_transcript_document(text).main_turns
    lines = text.splitlines()
    header_lines = _scan_turn_header_lines(text)
    turn_idx = _select_target_turn_index(
        turns, header_lines, max(1, len(lines)), cursor_line=opts.cursor_line
    )
    body_start, body_end = _turn_body_line_range(lines, header_lines, turn_idx)
    result = _flip_turn_at_index(turns, turn_idx, target_view=opts.view, events=events)
    if opts.as_json:
        return json.dumps(
            {
                "view": result.view,
                "previous_view": result.previous_view,
                "content": result.content,
                "warnings": list(result.warnings),
                "turn_index": turn_idx + 1,
                "body_start_line": body_start,
                "body_end_line": body_end,
            },
            indent=2,
        )
    return (
        f"{format_view_warnings(result.warnings)}\n\n{result.content}"
        if result.warnings
        else result.content
    )
