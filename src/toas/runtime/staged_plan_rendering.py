"""Editable views and lossiness diagnostics for normalized tool plans."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import unified_diff
from typing import Any

import yaml

from ..tools_cluster.registry import SPILL_CONTROLS
from .fence_activation import classify_fence_activation
from .markdown_fence import scan_markdown_fences, sized_backtick_fence
from .native_tool_ingress import render_json_calls, render_mixed_calls
from .toolset_fence_lanes import is_toolset_fence, render_python_toolset_calls

ACTIVE_PLAN_VIEWS: tuple[str, ...] = ("json", "python", "mixed", "yaml", "diff")
_CALL_META_KEYS: tuple[str, ...] = ("intention", "toolset", "continue_on_error", *SPILL_CONTROLS)


@dataclass(frozen=True)
class ViewRenderResult:
    """Rendered staged-call view plus any lossiness warnings."""

    text: str
    warnings: tuple[str, ...] = ()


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
