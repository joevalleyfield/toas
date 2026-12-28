"""Structural Markdown backtick-fence scanning without potency decisions."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, replace

_OPENING_RE = re.compile(r"^(?P<indent> {0,3})(?P<ticks>`{3,})(?P<info>[^\r\n]*)$")
_CLOSING_RE = re.compile(r"^(?P<indent> {0,3})(?P<ticks>`{3,})[ \t]*$")
_INFO_TOKEN_RE = re.compile(r"""(?:(?:"(?:\\.|[^"\\])*")|(?:'(?:\\.|[^'\\])*')|[^\s"'])+""")


def sized_backtick_fence(content: str) -> str:
    """Choose a delimiter longer than every backtick run in the payload."""
    longest = max((len(match.group(0)) for match in re.finditer(r"`+", content)), default=0)
    return "`" * max(3, longest + 1)


def strip_fence_separator(body: str) -> str:
    """Remove only the last line break that separates a body from its closing fence."""
    return re.sub(r"(?:\r\n|\n)\Z", "", body)


def resolve_block_fence_body(
    candidate: MarkdownFence, block_id: str
) -> tuple[str | None, str | None]:
    """Return the exact payload of a ``block_id=`` fence, honoring ``trailing_newline=``."""
    trailing_newline = True
    for token in candidate.info_tokens[1:]:
        key, sep, value = token.partition("=")
        if not sep or key != "trailing_newline":
            continue
        folded = value.casefold()
        if folded not in {"true", "false"}:
            return None, f"invalid trailing_newline value {value!r} on block {block_id!r}"
        trailing_newline = folded == "true"
    body = candidate.body
    if not trailing_newline:
        body = strip_fence_separator(body)
    return body, None


@dataclass(frozen=True)
class FenceAttribute:
    """One parsed ``name=value`` fence-header attribute with raw source spans."""

    name: str
    value: str
    value_start: int
    value_end: int
    quote: str | None


@dataclass(frozen=True)
class MarkdownFence:
    """One structurally closed backtick fence and its source locations."""

    info_string: str
    info_tokens: tuple[str, ...]
    body: str
    opening_offset: int
    info_offset: int
    opening_line_end: int
    closing_offset: int
    closing_line_end: int
    opening_line: int
    closing_line: int
    fence_length: int

    @property
    def is_spill_preview(self) -> bool:
        return "toas-output" in self.info_tokens and any(
            token.startswith("mode=") for token in self.info_tokens
        )


def parse_attribute_spans(
    source: str,
    *,
    base_offset: int,
    expected_tokens: tuple[str, ...],
    start_index: int = 0,
) -> tuple[FenceAttribute, ...] | None:
    """Parse ``name=value`` tokens from *source* while retaining value spans."""
    try:
        tokens = list(_INFO_TOKEN_RE.finditer(source))
        if (
            tuple(shlex.split(source)) != expected_tokens
        ):  # pragma: no cover - caller establishes token equivalence
            return None
    except ValueError:  # pragma: no cover - malformed headers have no active fence lane
        return None
    attributes: list[FenceAttribute] = []
    for token in tokens[start_index:]:
        raw = token.group(0)
        if "=" not in raw:
            continue
        name, raw_value = raw.split("=", 1)
        if not name:  # pragma: no cover - active headers require names
            return None
        value_start = base_offset + token.start() + len(name) + 1
        value_end = value_start + len(raw_value)
        quote = raw_value[0] if raw_value[:1] in {"'", '"'} else None
        if quote is not None:
            if (
                len(raw_value) < 2 or raw_value[-1] != quote
            ):  # pragma: no cover - shlex rejects it first
                return None
            value_start += 1
            value_end -= 1
        try:
            value = shlex.split(raw_value)[0]
        except (IndexError, ValueError):  # pragma: no cover - shlex validates active values above
            return None
        attributes.append(
            FenceAttribute(
                name=name, value=value, value_start=value_start, value_end=value_end, quote=quote
            )
        )
    return tuple(attributes)


def fence_attributes(fence: MarkdownFence) -> tuple[FenceAttribute, ...] | None:
    """Parse executable-header attributes while retaining value source spans.

    ``None`` means the information string is not safely tokenizable; callers
    should not attempt a lossy header rewrite in that case.
    """
    return parse_attribute_spans(
        fence.info_string,
        base_offset=fence.info_offset,
        expected_tokens=fence.info_tokens,
        start_index=1,
    )


def _parse_info_tokens(info_string: str) -> tuple[str, ...]:
    if not info_string:
        return ()
    if '"' not in info_string and "'" not in info_string and "\\" not in info_string:
        return tuple(info_string.split())
    try:
        return tuple(shlex.split(info_string))
    except ValueError:
        return ()


def scan_markdown_fences(content: str) -> list[MarkdownFence]:
    """Return closed fences; ignore unterminated openings conservatively."""
    if "```" not in content:
        return []
    lines = content.splitlines(keepends=True)
    fences: list[MarkdownFence] = []
    offset = 0
    index = 0
    while index < len(lines):
        raw_line = lines[index].rstrip("\r\n")
        opening = _OPENING_RE.match(raw_line) if "```" in raw_line else None
        if opening is None:
            offset += len(lines[index])
            index += 1
            continue

        fence_length = len(opening.group("ticks"))
        body_start = offset + len(lines[index])
        body_end = None
        closing_offset = None
        closing_line = None
        cursor = body_start
        for closing_index in range(index + 1, len(lines)):
            closing_line_text = lines[closing_index].rstrip("\r\n")
            closing = _CLOSING_RE.match(closing_line_text) if "```" in closing_line_text else None
            if (
                closing is not None
                and closing.group("indent") == opening.group("indent")
                and len(closing.group("ticks")) >= fence_length
            ):
                body_end = cursor
                closing_offset = cursor
                closing_line = closing_index + 1
                break
            cursor += len(lines[closing_index])

        if body_end is not None and closing_offset is not None and closing_line is not None:
            body = content[body_start:body_end]
            raw_info = opening.group("info")
            leading_info = len(raw_info) - len(raw_info.lstrip())
            info_string = raw_info.strip()
            info_tokens = _parse_info_tokens(info_string)
            fences.append(
                MarkdownFence(
                    info_string=info_string,
                    info_tokens=info_tokens,
                    body=body,
                    opening_offset=offset,
                    info_offset=offset + opening.start("info") + leading_info,
                    opening_line_end=offset + len(raw_line),
                    closing_offset=closing_offset,
                    closing_line_end=cursor + len(lines[closing_line - 1]),
                    opening_line=index + 1,
                    closing_line=closing_line,
                    fence_length=fence_length,
                )
            )
            offset = cursor + len(lines[closing_line - 1])
            index = closing_line
            continue

        offset += len(lines[index])
        index += 1

    return fences


def scan_visible_staged_fences(content: str) -> list[MarkdownFence]:
    """Select top-level staged fences outside explicit inert regions."""
    from ..transcript import transcript_directive_matches

    if "staged" not in content.casefold():
        return []
    visible_offsets = {
        offset
        for offset, _ in transcript_directive_matches(
            content, _OPENING_RE, include_fence_openings=True
        )
    }
    return [
        fence
        for fence in scan_markdown_fences(content)
        if fence.opening_offset in visible_offsets
        and len(fence.info_tokens) > 1
        and fence.info_tokens[1].casefold() == "staged"
    ]


def scan_block_reference_fences(content: str) -> list[MarkdownFence]:
    """Expose only addressable inner fences of a structured output envelope."""
    fences = scan_markdown_fences(content)
    nested = []
    for outer in fences:
        if "toas-output" not in outer.info_tokens or not any(
            tok in {"sections=auto", "sections=xtrace"} for tok in outer.info_tokens
        ):
            continue
        body_start = outer.closing_offset - len(outer.body)
        for inner in scan_markdown_fences(outer.body):
            if "toas-output" in inner.info_tokens and any(
                token.startswith("block_id=") for token in inner.info_tokens
            ):
                nested.append(
                    replace(
                        inner,
                        opening_offset=body_start + inner.opening_offset,
                        info_offset=body_start + inner.info_offset,
                        opening_line_end=body_start + inner.opening_line_end,
                        closing_offset=body_start + inner.closing_offset,
                        closing_line_end=body_start + inner.closing_line_end,
                        opening_line=outer.opening_line + inner.opening_line,
                        closing_line=outer.opening_line + inner.closing_line,
                    )
                )
    return sorted([*fences, *nested], key=lambda fence: fence.opening_offset)
