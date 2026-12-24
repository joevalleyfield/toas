"""Harvester and normalizer for literal XML `<tool_call>` blocks emitted by models such as Qwen."""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from typing import Any

from ..tools_cluster.rendering import render_fenced_output
from .executable_fence_lanes import diagnose_executable_fence, parse_fence_plan
from .fence_activation import _LANGUAGE_ALIASES, classify_fence_activation
from .markdown_fence import MarkdownFence, scan_markdown_fences, sized_backtick_fence
from .tool_plan_normalization import normalize_tool_plan

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)
_FUNCTION_RE = re.compile(r"<function=([A-Za-z0-9_.-]+)>\s*(.*?)\s*</function>", re.DOTALL)
_PARAM_TAG_RE = re.compile(r"<parameter=([A-Za-z0-9_.-]+)>(.*?)</parameter>", re.DOTALL)
_DIRECT_TAG_RE = re.compile(r"<([A-Za-z0-9_.-]+)>(.*?)</\1>", re.DOTALL)
_INERT_SPAN_RE = re.compile(r"\[\[inert\]\].*?\[\[/inert\]\]", re.DOTALL)
_NUMERIC_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_FENCE_OPEN_RE = re.compile(r"^(?P<indent> {0,3})(?P<ticks>`{3,})(?P<info>[^\r\n]*)$")
_FENCE_CLOSE_RE = re.compile(r"^(?P<indent> {0,3})(?P<ticks>`{3,})[ \t]*$")
_XML_SINGLE_LINE_OPEN_RE = re.compile(r"^[ \t]*<tool_call>[ \t]*<function=(?P<rest>[^\r\n]*)$")
_XML_FUNC_LINE_RE = re.compile(r"^[ \t]*<function=(?P<rest>[^\r\n]*)$")
_SAME_LINE_CLOSE_RE = re.compile(r"(?:</function>[ \t]*)?(?:</tool_call>[ \t]*)?$")
_PARAM_WRAPPER_RE = re.compile(
    r"\A<parameter=[A-Za-z0-9_.-]+>(?P<body>.*)</parameter>\Z", re.DOTALL
)
_PARAM_OPEN_LINE_RE = re.compile(r"^[ \t]*<parameter=[A-Za-z0-9_.-]+>[ \t]*$")
_PARAM_CLOSE_LINE_RE = re.compile(r"^[ \t]*</parameter>[ \t]*$")
_NEXT_BOUNDARY_RE = re.compile(r"^[ \t]*(?:<tool_call>[ \t]*(?:$|<function=)|## TOAS:)")
_FENCE_VERBS = frozenset({"exec", "write", "replace"})


@dataclass(frozen=True)
class XmlFenceRepair:
    """One malformed `<tool_call><function=<lang> exec ...>` block normalized into a fence."""

    start: int
    end: int
    fence_text: str
    info_string: str
    body: str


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
    if (
        value in {"true", "false", "null"}
        or value.startswith(("[", "{"))
        or _NUMERIC_RE.match(value)
    ):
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


def _line_spans(content: str) -> list[tuple[str, int, int]]:
    spans: list[tuple[str, int, int]] = []
    offset = 0
    for raw in content.splitlines(keepends=True):
        line = raw.rstrip("\r\n")
        spans.append((line, offset, offset + len(line)))
        offset += len(raw)
    return spans


def _split_xml_fence_header(rest: str) -> tuple[str, str, bool] | None:
    raw_header, _, tail = rest.partition(">") if ">" in rest else (rest, "", "")
    header = raw_header.strip()
    try:
        tokens = shlex.split(header)
    except ValueError:
        return None
    if len(tokens) < 2:
        return None
    lang = tokens[0].casefold()
    verbs = [tok.casefold() for tok in tokens[1:] if "=" not in tok]
    attrs = [tok for tok in tokens[1:] if "=" in tok]
    if not verbs or not all(v in _FENCE_VERBS for v in verbs):
        return None
    if lang not in _LANGUAGE_ALIASES and not any(a.startswith("runtime=") for a in attrs):
        return None
    trimmed_tail = _SAME_LINE_CLOSE_RE.sub("", tail)
    closed_same_line = len(trimmed_tail) != len(tail)
    return header, trimmed_tail, closed_same_line


def _consume_closing_tail(spans: list[tuple[str, int, int]], idx: int) -> tuple[int, int]:
    end_off = spans[idx][2]
    next_idx = idx + 1
    n = len(spans)
    while next_idx < n and _FENCE_CLOSE_RE.match(spans[next_idx][0]) is not None:
        end_off = spans[next_idx][2]
        next_idx += 1
    for tag in ("</function>", "</tool_call>"):
        if next_idx < n and spans[next_idx][0].strip() == tag:
            end_off = spans[next_idx][2]
            next_idx += 1
    return end_off, next_idx


def _scan_xml_fence_body(
    spans: list[tuple[str, int, int]],
    start_idx: int,
    *,
    inert_spans: list[tuple[int, int]],
) -> tuple[str, int, int]:
    body_lines: list[str] = []
    in_inner_fence_len: int | None = None
    idx = start_idx
    n = len(spans)
    while idx < n:
        line, line_start, line_end = spans[idx]
        stripped = line.strip()
        if (
            any(s <= line_start < e for s, e in inert_spans)
            or "[[inert]]" in line
            or "[[/inert]]" in line
            or _NEXT_BOUNDARY_RE.match(line)
        ):
            end_off = spans[idx - 1][2] if idx > start_idx else spans[start_idx - 1][2]
            return "\n".join(body_lines), end_off, idx
        if stripped in {"</function>", "</tool_call>"}:
            end_off = line_end
            next_idx = idx + 1
            if (
                stripped == "</function>"
                and next_idx < n
                and spans[next_idx][0].strip() == "</tool_call>"
            ):
                end_off = spans[next_idx][2]
                next_idx += 1
            return "\n".join(body_lines), end_off, next_idx
        if in_inner_fence_len is None:
            open_m = _FENCE_OPEN_RE.match(line)
            if open_m is not None and open_m.group("info").strip():
                in_inner_fence_len = len(open_m.group("ticks"))
            elif _FENCE_CLOSE_RE.match(line) is not None:
                end_off, next_idx = _consume_closing_tail(spans, idx)
                return "\n".join(body_lines), end_off, next_idx
        else:
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m is not None and len(close_m.group("ticks")) >= in_inner_fence_len:
                in_inner_fence_len = None
        body_lines.append(line)
        idx += 1
    return "\n".join(body_lines), spans[-1][2], idx


def _trim_blank_edges(lines: list[str]) -> list[str]:
    start = 0
    end = len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _clean_repaired_body(raw_body: str) -> str:
    lines = _trim_blank_edges(raw_body.splitlines())
    if not lines:
        return ""
    wrapped = _PARAM_WRAPPER_RE.match("\n".join(lines))
    if wrapped is not None:
        return "\n".join(_trim_blank_edges(wrapped.group("body").splitlines()))
    if _PARAM_OPEN_LINE_RE.match(lines[0]):
        lines = lines[1:]
    if lines and _PARAM_CLOSE_LINE_RE.match(lines[-1]):
        lines = lines[:-1]
    return "\n".join(_trim_blank_edges(lines))


def _render_markdown_fence(info_string: str, body: str) -> str:
    fence = sized_backtick_fence(body)
    return f"{fence}{info_string}\n{body}\n{fence}" if body else f"{fence}{info_string}\n{fence}"


def _match_xml_fence_open(
    spans: list[tuple[str, int, int]], idx: int
) -> tuple[int, int, str, int] | None:
    line, line_start, line_end = spans[idx]
    if single := _XML_SINGLE_LINE_OPEN_RE.match(line):
        return line_start, line_end, single.group("rest"), idx + 1
    if line.strip() == "<tool_call>" and idx + 1 < len(spans):
        if func := _XML_FUNC_LINE_RE.match(spans[idx + 1][0]):
            return line_start, spans[idx + 1][2], func.group("rest"), idx + 2
    return None


def _extract_body_for_header(
    spans: list[tuple[str, int, int]],
    *,
    header_end: int,
    body_start_idx: int,
    same_line_body: str,
    closed_same_line: bool,
    inert_spans: list[tuple[int, int]],
) -> tuple[str, int, int]:
    if closed_same_line:
        return same_line_body, header_end, body_start_idx
    scanned_body, end_off, next_idx = _scan_xml_fence_body(
        spans, body_start_idx, inert_spans=inert_spans
    )
    raw_body = f"{same_line_body}\n{scanned_body}" if same_line_body.strip() else scanned_body
    return raw_body, end_off, next_idx


def _extract_one_xml_fence_repair(
    spans: list[tuple[str, int, int]],
    idx: int,
    *,
    fences: list[MarkdownFence],
    inert_spans: list[tuple[int, int]],
) -> tuple[XmlFenceRepair | None, int]:
    opened = _match_xml_fence_open(spans, idx)
    if opened is None or _is_protected_offset(opened[0], fences, inert_spans):
        return None, idx + 1
    parsed = _split_xml_fence_header(opened[2])
    if parsed is None:
        return None, idx + 1
    raw_body, end_off, next_idx = _extract_body_for_header(
        spans,
        header_end=opened[1],
        body_start_idx=opened[3],
        same_line_body=parsed[1],
        closed_same_line=parsed[2],
        inert_spans=inert_spans,
    )
    body = _clean_repaired_body(raw_body)
    step = max(idx + 1, next_idx)
    if not body.strip() and "ref=" not in parsed[0]:
        return None, step
    return XmlFenceRepair(
        start=opened[0],
        end=end_off,
        fence_text=_render_markdown_fence(parsed[0], body),
        info_string=parsed[0],
        body=body,
    ), step


def extract_malformed_xml_fence_repairs(content: str) -> list[XmlFenceRepair]:
    """Extract normalized Markdown fence repairs for malformed `<tool_call><function=<lang> exec ...>` blocks."""
    if "<tool_call>" not in content or "<function=" not in content:
        return []
    fences = scan_markdown_fences(content)
    inert_spans = [(m.start(), m.end()) for m in _INERT_SPAN_RE.finditer(content)]
    spans = _line_spans(content)
    repairs: list[XmlFenceRepair] = []
    idx = 0
    while idx < len(spans):
        repair, idx = _extract_one_xml_fence_repair(
            spans, idx, fences=fences, inert_spans=inert_spans
        )
        if repair is not None:
            repairs.append(repair)
    return repairs


def normalize_xml_fence_tool_calls(content: str) -> str:
    """Normalize malformed `<tool_call><function=<lang> exec ...>` misfires into Markdown fences."""
    repairs = extract_malformed_xml_fence_repairs(content)
    if not repairs:
        return content
    chunks: list[str] = []
    cursor = 0
    for repair in repairs:
        chunks.append(content[cursor : repair.start])
        chunks.append(repair.fence_text)
        cursor = repair.end
    chunks.append(content[cursor:])
    return "".join(chunks)


def resolve_xml_fence_repair_plan(
    repair: XmlFenceRepair,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Validate a repaired fence header and compile its tool plan when resolvable."""
    fence = scan_markdown_fences(repair.fence_text)[0]
    activation = classify_fence_activation(fence)
    if activation.status != "active":
        return None, f"xml. invalid executable fence `{repair.info_string}`: {activation.reason}"
    if header_error := diagnose_executable_fence(fence, activation, content=repair.fence_text):
        return None, f"xml. invalid executable fence `{repair.info_string}`: {header_error}"
    return parse_fence_plan(fence, content=repair.fence_text, activation=activation), None


def diagnose_xml_fence_near_miss(content: str) -> str | None:
    """Return an explicit near-miss diagnostic for malformed `<tool_call>` fence-verb blocks."""
    repairs = extract_malformed_xml_fence_repairs(content)
    if not repairs:
        return None
    valid_repairs: list[XmlFenceRepair] = []
    errors: list[str] = []
    for repair in repairs:
        _plan, error = resolve_xml_fence_repair_plan(repair)
        if error is not None:
            errors.append(error)
        else:
            valid_repairs.append(repair)
    if not valid_repairs and errors:
        return "[ERROR] malformed XML <tool_call> fence-verb block in assistant turn\n" + errors[0]
    preview = render_fenced_output(
        content="\n\n".join(repair.fence_text for repair in valid_repairs),
        kind="repair",
        source="runtime.frontier",
        potency="inert",
        allow_spill=False,
    )
    return (
        "[ERROR] malformed XML <tool_call> fence-verb misfire in assistant turn; "
        "run `/extract` (or adopt the normalized fence below) before stepping:\n\n"
        f"{preview}"
    )
