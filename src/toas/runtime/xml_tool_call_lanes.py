"""Harvester for literal XML `<tool_call>` blocks emitted by models such as Qwen."""

from __future__ import annotations

import json
import re
from typing import Any

from ..graph import normalize_tool_plan
from .markdown_fence import MarkdownFence, scan_markdown_fences

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)
_FUNCTION_RE = re.compile(r"<function=([A-Za-z0-9_.-]+)>\s*(.*?)\s*</function>", re.DOTALL)
_PARAM_TAG_RE = re.compile(r"<parameter=([A-Za-z0-9_.-]+)>(.*?)</parameter>", re.DOTALL)
_DIRECT_TAG_RE = re.compile(r"<([A-Za-z0-9_.-]+)>(.*?)</\1>", re.DOTALL)
_INERT_SPAN_RE = re.compile(r"\[\[inert\]\].*?\[\[/inert\]\]", re.DOTALL)
_NUMERIC_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def _is_protected_offset(
    offset: int,
    fences: list[MarkdownFence],
    inert_spans: list[tuple[int, int]],
) -> bool:
    if any(fence.opening_offset <= offset < fence.closing_offset for fence in fences):
        return True
    return any(start <= offset < end for start, end in inert_spans)


def _coerce_xml_value(raw: str) -> Any:
    if "\n" in raw:
        value = re.sub(r"^\r?\n", "", raw, count=1)
        value = re.sub(r"\r?\n$", "", value, count=1)
    else:
        value = raw.strip()
    if value in {"true", "false", "null"} or value.startswith(("[", "{")) or _NUMERIC_RE.match(value):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _parse_function_block(fn_name: str, body: str) -> dict[str, Any] | None:
    param_matches = list(_PARAM_TAG_RE.finditer(body))
    if param_matches:
        args = {m.group(1): _coerce_xml_value(m.group(2)) for m in param_matches}
        return {"tool_name": fn_name, "args": args}

    tag_matches = list(_DIRECT_TAG_RE.finditer(body))
    if tag_matches:
        args = {m.group(1): _coerce_xml_value(m.group(2)) for m in tag_matches}
        return {"tool_name": fn_name, "args": args}

    stripped = body.strip()
    if fn_name in {"shell", "shell_script"} and stripped:
        return {"tool_name": "shell_script", "args": {"script": stripped}}
    if not stripped:
        return {"tool_name": fn_name, "args": {}}
    return None


def _parse_tool_call_body(body: str) -> list[dict[str, Any]] | None:
    stripped = body.strip()
    if not stripped:
        return None
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            return None
        plan, err = normalize_tool_plan(parsed)
        return plan if err is None else None

    calls: list[dict[str, Any]] = []
    for fn_match in _FUNCTION_RE.finditer(stripped):
        call = _parse_function_block(fn_match.group(1), fn_match.group(2))
        if call is None:
            return None
        calls.append(call)
    if not calls:
        return None
    plan, err = normalize_tool_plan(calls)
    return plan if err is None else None


def extract_xml_tool_call_plans(content: str) -> list[tuple[list[dict[str, Any]], int]]:
    """Extract normalized tool plans from non-fenced `<tool_call>` XML blocks."""
    if "<tool_call>" not in content:
        return []
    fences = scan_markdown_fences(content)
    inert_spans = [(m.start(), m.end()) for m in _INERT_SPAN_RE.finditer(content)]
    plans: list[tuple[list[dict[str, Any]], int]] = []
    for match in _TOOL_CALL_RE.finditer(content):
        if _is_protected_offset(match.start(), fences, inert_spans):
            continue
        plan = _parse_tool_call_body(match.group(1))
        if plan is not None:
            plans.append((plan, match.start()))
    return plans
