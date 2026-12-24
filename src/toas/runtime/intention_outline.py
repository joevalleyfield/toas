"""Mechanical lax intention-tail extraction and transcript outline projection."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..transcript import (
    _CHANNEL_END_RE,
    _CHANNEL_START_RE,
    _CODE_FENCE_CLOSE_RE,
    _CODE_FENCE_OPEN_RE,
    _THINKING_END_MARKER,
    _THINKING_START_MARKER,
    _TRANSCRIPT_ROLE_MARKER_RE,
    parse_transcript_document,
)
from .markdown_fence import MarkdownFence, scan_markdown_fences
from .request_ops import resolve_session_path

_BULLET_RE = re.compile(r"^([ \t]*)[-*+][ \t]+(\S.*)$")
_HEADING_TAIL_RE = re.compile(
    r"^(?:#{1,6}\s+)?(?:TOAS\s+)?(?:INTENTION|INTENT|FOCUS)\s*(?:TAIL|TREE|HIERARCHY)?\s*:?\s*$",
    re.IGNORECASE,
)
_MARKDOWN_FENCE_HEADS = frozenset({"", "md", "markdown", "text", "txt"})
_EXEC_FENCE_TOKENS = frozenset({"exec", "write", "replace", "search", "inert"})
_TOOL_FENCE_HEADS = frozenset(
    {"yaml", "yml", "json", "bash", "sh", "zsh", "python", "py", "powershell", "ps1"}
)


@dataclass(frozen=True)
class TailNode:
    text: str
    indent: int
    children: tuple[TailNode, ...] = ()


@dataclass(frozen=True)
class ExtractedTail:
    status: str  # observed | tentative | unavailable
    reason: str
    nodes: tuple[TailNode, ...] = ()

    def paths(self) -> list[tuple[str, ...]]:
        out: list[tuple[str, ...]] = []

        def _walk(node: TailNode, prefix: tuple[str, ...]) -> None:
            current = (*prefix, node.text)
            if not node.children:
                out.append(current)
            else:
                for child in node.children:
                    _walk(child, current)

        for root in self.nodes:
            _walk(root, ())
        return out

    def max_depth(self) -> int:
        return max((len(path) for path in self.paths()), default=0)


@dataclass
class _TurnSpan:
    start_turn: int
    end_turn: int
    start_handle: str
    end_handle: str
    start_line: int
    end_line: int

    def extend(self, other: _TurnSpan) -> None:
        self.end_turn = other.end_turn
        self.end_handle = other.end_handle
        self.end_line = max(self.end_line, other.end_line)

    @property
    def handle_span(self) -> str:
        return (
            self.start_handle
            if self.start_handle == self.end_handle
            else f"{self.start_handle}\u2013{self.end_handle}"
        )


@dataclass
class _OutlineNode:
    label: str
    norm: str
    depth: int
    status: str
    span: _TurnSpan
    children: list[_OutlineNode] = field(default_factory=list)


def _scan_turn_header_lines(text: str) -> list[int]:
    """Return 1-based header line numbers for each main turn in transcript text."""
    header_lines: list[int] = []
    in_channel = False
    in_thinking = False
    active_fence: tuple[str, str] | None = None

    for line_number, line in enumerate(text.splitlines(), start=1):
        if active_fence is not None:
            close_match = _CODE_FENCE_CLOSE_RE.fullmatch(line)
            if (
                close_match
                and close_match["indent"] == active_fence[0]
                and close_match["fence"][0] == active_fence[1][0]
                and len(close_match["fence"]) >= len(active_fence[1])
            ):
                active_fence = None
            continue
        if in_thinking:
            if line == _THINKING_END_MARKER:
                in_thinking = False
            continue
        if line == _THINKING_START_MARKER:
            in_thinking = True
            continue
        if _CHANNEL_START_RE.fullmatch(line):
            in_channel = True
            continue
        if _CHANNEL_END_RE.fullmatch(line):
            in_channel = False
            continue
        if not in_channel and _TRANSCRIPT_ROLE_MARKER_RE.fullmatch(line):
            header_lines.append(line_number)
            continue
        fence_match = _CODE_FENCE_OPEN_RE.fullmatch(line)
        if fence_match and (fence_match["fence"][0] != "`" or "`" not in fence_match["info"]):
            active_fence = (fence_match["indent"], fence_match["fence"])
    return header_lines


def _parse_bullet_tree(lines: list[str]) -> tuple[TailNode, ...] | None:
    items: list[tuple[int, str]] = []
    for raw in lines:
        if not raw.strip():
            continue
        match = _BULLET_RE.match(raw)
        if match is None:
            return None
        indent = len(match.group(1).expandtabs(2))
        items.append((indent, match.group(2).strip()))
    if not items:
        return None

    roots: list[tuple[int, str, list]] = []
    stack: list[tuple[int, str, list]] = []
    for indent, text in items:
        entry: tuple[int, str, list] = (indent, text, [])
        while stack and stack[-1][0] >= indent:
            stack.pop()
        (stack[-1][2] if stack else roots).append(entry)
        stack.append(entry)

    def _freeze(entry: tuple[int, str, list]) -> TailNode:
        return TailNode(
            text=entry[1], indent=entry[0], children=tuple(_freeze(c) for c in entry[2])
        )

    return tuple(_freeze(r) for r in roots)


def _is_markdown_fence(fence: MarkdownFence) -> bool:
    if _is_tool_fence(fence):
        return False
    head = fence.info_tokens[0].lower() if fence.info_tokens else ""
    return head in _MARKDOWN_FENCE_HEADS


def _is_inert_prose_fence(fence: MarkdownFence) -> bool:
    tokens = [tok.lower() for tok in fence.info_tokens]
    return tokens == ["inert"] or ("toas-output" in tokens and "kind=native-text" in tokens)


def _is_tool_fence(fence: MarkdownFence) -> bool:
    tokens = [tok.lower() for tok in fence.info_tokens]
    return bool(tokens) and (
        tokens[0] in _TOOL_FENCE_HEADS or any(tok in _EXEC_FENCE_TOKENS for tok in tokens)
    )


def _trailing_fences(text: str, fences: list[MarkdownFence]) -> list[MarkdownFence]:
    cursor = len(text)
    trailing: list[MarkdownFence] = []
    for block in reversed(fences):
        if text[block.closing_line_end : cursor].strip():
            break
        trailing.append(block)
        cursor = block.opening_offset
    return trailing


def _extract_fenced_tail(fences: list[MarkdownFence]) -> ExtractedTail | None:
    for block in fences:
        if _is_markdown_fence(block):
            tree = _parse_bullet_tree(block.body.splitlines())
            if tree is not None:
                return ExtractedTail("observed", "fenced", tree)
    return None


def _collect_trailing_bullets(prose: str) -> tuple[list[str], str]:
    lines = prose.splitlines()
    idx = len(lines) - 1
    bullet_lines: list[str] = []
    while idx >= 0:
        line = lines[idx]
        if not line.strip() or not _BULLET_RE.match(line):
            break
        bullet_lines.append(line)
        idx -= 1
    bullet_lines.reverse()
    prev_non_empty = next((lines[j].strip() for j in range(idx, -1, -1) if lines[j].strip()), "")
    return bullet_lines, prev_non_empty


def extract_intention_tail(content: str) -> ExtractedTail:
    """Laxly extract an intention-tail bullet tree from an assistant turn."""
    text = content.rstrip()
    if not text:
        return ExtractedTail("unavailable", "empty")

    trailing = _trailing_fences(text, scan_markdown_fences(text))
    direct_fenced = _extract_fenced_tail(trailing)
    if direct_fenced is not None:
        return direct_fenced

    prose_end = len(text)
    for block in trailing:
        if _is_inert_prose_fence(block):
            nested = extract_intention_tail(block.body)
            if nested.status != "unavailable":
                return nested
            prose_end = block.opening_offset
        elif _is_tool_fence(block):
            prose_end = block.opening_offset
        else:
            break
    prose = text[:prose_end].rstrip()
    if not prose:
        return ExtractedTail("unavailable", "tool_fence_only")

    bullet_lines, prev_non_empty = _collect_trailing_bullets(prose)
    tree = _parse_bullet_tree(bullet_lines)
    if tree is None:
        return ExtractedTail("unavailable", "no_trailing_bullets")

    extracted = ExtractedTail("observed", "unfenced_nested", tree)
    if _HEADING_TAIL_RE.match(prev_non_empty):
        status, reason = "observed", "unfenced_headed"
    elif extracted.max_depth() >= 2 and not prev_non_empty.endswith(":"):
        status, reason = "observed", "unfenced_nested"
    else:
        status, reason = "tentative", "unfenced_flat_or_leadin"
    return ExtractedTail(status, reason, tree)


def _normalize_label(label: str) -> str:
    cleaned = label.strip()
    if len(cleaned) >= 2 and cleaned.startswith("<") and cleaned.endswith(">"):
        cleaned = cleaned[1:-1].strip()
    cleaned = re.sub(r"`+", "", cleaned.lower())
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _turn_handle(msg: dict[str, str], turn_index: int) -> str:
    turn_id = msg.get("turn_id")
    return turn_id if isinstance(turn_id, str) and turn_id else f"#{turn_index}"


def _first_summary_line(content: str) -> str:
    for line in content.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped if len(stripped) <= 72 else f"{stripped[:69]}..."
    return "(empty)"


def _flatten_nodes(nodes: list[_OutlineNode], out: list[dict[str, object]]) -> None:
    for node in nodes:
        span = node.span
        suffix = " [tentative]" if node.status == "tentative" else ""
        display = f"{'  ' * (node.depth - 1)}- {node.label} [{span.handle_span}]{suffix}"
        out.append(
            {
                "label": node.label,
                "depth": node.depth,
                "status": node.status,
                "start_handle": span.start_handle,
                "end_handle": span.end_handle,
                "handle_span": span.handle_span,
                "start_turn": span.start_turn,
                "end_turn": span.end_turn,
                "start_line": span.start_line,
                "end_line": span.end_line,
                "display_line": display,
            }
        )
        _flatten_nodes(node.children, out)


def _build_fallback_items(
    turns: list[dict[str, str]],
    header_lines: list[int],
    total_lines: int,
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for index, msg in enumerate(turns, start=1):
        handle = _turn_handle(msg, index)
        role = str(msg.get("role", "unknown")).upper()
        summary = _first_summary_line(str(msg.get("content", "")))
        start_line = header_lines[index - 1]
        end_line = max(
            start_line, header_lines[index] - 1 if index < len(header_lines) else total_lines
        )
        label = f"{role}: {summary}"
        items.append(
            {
                "label": label,
                "depth": 1,
                "status": "fallback",
                "start_handle": handle,
                "end_handle": handle,
                "handle_span": handle,
                "start_turn": index,
                "end_turn": index,
                "start_line": start_line,
                "end_line": end_line,
                "display_line": f"- {label} [{handle}]",
            }
        )
    return items


def _insert_focus_path(
    roots: list[_OutlineNode],
    path: tuple[str, ...],
    status: str,
    span: _TurnSpan,
) -> None:
    siblings = roots
    for depth, label in enumerate(path, start=1):
        norm = _normalize_label(label)
        if siblings and siblings[-1].norm == norm:
            node = siblings[-1]
            node.span.extend(span)
            if status == "observed":
                node.status = "observed"
        else:
            node = _OutlineNode(
                label=label,
                norm=norm,
                depth=depth,
                status=status,
                span=_TurnSpan(
                    span.start_turn,
                    span.end_turn,
                    span.start_handle,
                    span.end_handle,
                    span.start_line,
                    span.end_line,
                ),
            )
            siblings.append(node)
        siblings = node.children


def _collect_focus_roots(
    turns: list[dict[str, str]],
    header_lines: list[int],
    total_lines: int,
    max_depth: int | None,
) -> tuple[list[_OutlineNode], int, int]:
    roots: list[_OutlineNode] = []
    observed_tails = 0
    tentative_tails = 0
    for index, msg in enumerate(turns, start=1):
        if str(msg.get("role", "")).lower() != "assistant":
            continue
        ext = extract_intention_tail(str(msg.get("content", "")))
        if ext.status == "unavailable":
            continue
        observed_tails += ext.status == "observed"
        tentative_tails += ext.status == "tentative"
        handle = _turn_handle(msg, index)
        start_line = header_lines[index - 1]
        end_line = max(
            start_line, header_lines[index] - 1 if index < len(header_lines) else total_lines
        )
        span = _TurnSpan(index, index, handle, handle, start_line, end_line)
        for path in ext.paths():
            _insert_focus_path(
                roots, path[:max_depth] if max_depth is not None else path, ext.status, span
            )
    return roots, observed_tails, tentative_tails


def build_transcript_outline(
    text: str,
    *,
    max_depth: int | None = 2,
    turns_mode: bool = False,
) -> dict[str, object]:
    """Build a focus-trace outline (with fallback) from transcript text."""
    turns = parse_transcript_document(text).main_turns
    total_lines = max(1, len(text.splitlines()))
    header_lines = _scan_turn_header_lines(text)

    if turns_mode:
        items = _build_fallback_items(turns, header_lines, total_lines)
        mode, observed_tails, tentative_tails = "turns", 0, 0
    else:
        roots, observed_tails, tentative_tails = _collect_focus_roots(
            turns, header_lines, total_lines, max_depth
        )
        if roots:
            items = []
            _flatten_nodes(roots, items)
            mode = "focus"
        else:
            items = _build_fallback_items(turns, header_lines, total_lines)
            mode = "fallback"

    return {
        "mode": mode,
        "depth": max_depth,
        "turn_count": len(turns),
        "observed_tails": observed_tails,
        "tentative_tails": tentative_tails,
        "items": items,
        "text": "\n".join(str(item["display_line"]) for item in items)
        if items
        else "outline: no messages",
    }


def _parse_depth_value(raw: str) -> int | None:
    if raw.lower() == "all":
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"invalid --depth value: {raw!r} (expected positive integer or 'all')"
        ) from exc
    if value < 1:
        raise ValueError(f"invalid --depth value: {raw!r} (expected positive integer or 'all')")
    return value


def parse_outline_argv(args: list[str]) -> tuple[str | None, bool, int | None, bool, bool]:
    """Parse CLI args for `toas outline` -> (path, use_stdin, max_depth, as_json, turns_mode)."""
    path: str | None = None
    use_stdin = False
    max_depth: int | None = 2
    as_json = False
    turns_mode = False
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--stdin":
            use_stdin = True
        elif tok == "--json":
            as_json = True
        elif tok == "--turns":
            turns_mode = True
        elif tok == "--depth":
            if i + 1 >= len(args):
                raise ValueError(
                    "usage: toas outline [path] [--stdin] [--depth <N|all>] [--json] [--turns]"
                )
            i += 1
            max_depth = _parse_depth_value(args[i])
        elif tok.startswith("-"):
            raise ValueError(f"unknown outline option: {tok}")
        else:
            if path is not None:
                raise ValueError(
                    "usage: toas outline [path] [--stdin] [--depth <N|all>] [--json] [--turns]"
                )
            path = tok
        i += 1
    if use_stdin and path is not None:
        raise ValueError("outline accepts either a path or --stdin, not both")
    return path, use_stdin, max_depth, as_json, turns_mode


def run_outline_cli(args: list[str], *, stdin_text: str | None = None) -> str:
    """Execute `toas outline` and return formatted text or JSON."""
    path_arg, use_stdin, max_depth, as_json, turns_mode = parse_outline_argv(args)
    if use_stdin:
        text = sys.stdin.read() if stdin_text is None else stdin_text
    else:
        target = Path(path_arg) if path_arg is not None else resolve_session_path()
        if not target.exists():
            raise ValueError(f"transcript not found: {target}")
        text = target.read_text(encoding="utf-8", errors="replace")
    payload = build_transcript_outline(text, max_depth=max_depth, turns_mode=turns_mode)
    return json.dumps(payload, indent=2) if as_json else str(payload["text"])
