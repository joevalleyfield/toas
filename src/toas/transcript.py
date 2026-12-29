import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field

_MAIN_ROLES = "SYSTEM|USER|ASSISTANT|CONTROL|STATE|STATE-DIFF"
_TRANSCRIPT_ROLE_MARKER_RE = re.compile(rf"^## TOAS:({_MAIN_ROLES})(?:/([^ \t]+))?(?:[ \t]+(.*))?$")
_INNER_ROLE_MARKER_RE = re.compile(r"^### TOAS:(USER|ASSISTANT)(?:[ \t]+(.*))?$")
_MARKER_PREFIX = "## TOAS:"
_INNER_MARKER_PREFIX = "### TOAS:"
_CHANNEL_START = "## TOAS:CHANNEL"
_CHANNEL_END = "## /TOAS:CHANNEL"
_CHANNEL_MARKER = rf"(?:{_CHANNEL_START}|{_CHANNEL_END})(?:[ \t][^\r\n]*)?"
_CHANNEL_CONTENT_MARKER = rf"(?:{_CHANNEL_MARKER}|{_INNER_MARKER_PREFIX}[^\r\n]*)"
_CHANNEL_START_RE = re.compile(rf"{_CHANNEL_START}(?:[ \t]+.*)?")
_CHANNEL_END_RE = re.compile(rf"{_CHANNEL_END}(?:[ \t]+.*)?")
_CHANNEL_NAME_RE = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
_MAIN_CONTENT_MARKER = rf"## TOAS:(?:{_MAIN_ROLES})(?:/[^ \t\r\n]+)?(?:[ \t]+[^\r\n]*)?"
_CONTENT_MARKER = rf"(?:{_MAIN_CONTENT_MARKER}|\\*{_CHANNEL_CONTENT_MARKER})"
_CONTENT_MARKER_RE = re.compile(rf"(?m)^{_CONTENT_MARKER}$")
_ESCAPED_CONTENT_MARKER_RE = re.compile(rf"(?m)^\\({_CONTENT_MARKER})$")
_THINKING_START_MARKER = "## TOAS:THINKING"
_THINKING_END_MARKER = "## /TOAS:THINKING"
_CODE_FENCE_OPEN_RE = re.compile(r"^(?P<indent> {0,3})(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_CODE_FENCE_CLOSE_RE = re.compile(r"^(?P<indent> {0,3})(?P<fence>`{3,}|~{3,})[ \t]*$")
_RESULT_HEADER_RE = re.compile(r"^#{2,3} RESULT(?:[ \t]+[^\r\n]*)?$")
_RUN_MARKER_RE = re.compile(r"^## /?TOAS:RUN(?:[ \t]+.*)?$")
_TITLE_LINE_RE = re.compile(r"^#\s+(.+?)\s*$")
STATE_DONE_DIRECTIVE_RE = re.compile(r"(?m)^/done\s*$")


def match_code_fence_open(line: str) -> tuple[str, str] | None:
    """Return `(indent, fence)` when `line` opens a fenced code block."""
    if not line or ("```" not in line and "~~~" not in line):
        return None
    match = _CODE_FENCE_OPEN_RE.fullmatch(line)
    if not match:
        return None
    fence_str = match.group("fence")
    if fence_str[0] == "`" and "`" in match.group("info"):
        return None
    return match.group("indent"), fence_str


def is_code_fence_close(line: str, active_fence: tuple[str, str]) -> bool:
    """Return True when `line` closes `active_fence`."""
    if active_fence[1] not in line:
        return False
    match = _CODE_FENCE_CLOSE_RE.fullmatch(line)
    if not match:
        return False
    fence_str = match.group("fence")
    return (
        match.group("indent") == active_fence[0]
        and fence_str[0] == active_fence[1][0]
        and len(fence_str) >= len(active_fence[1])
    )


def is_result_header(line: str) -> bool:
    """Return True when `line` is a `## RESULT` or `### RESULT` header."""
    return bool(_RESULT_HEADER_RE.fullmatch(line))


def is_transcript_boundary(line: str) -> bool:
    """Return True when `line` starts or closes a transcript turn, channel, or result block."""
    return bool(
        _TRANSCRIPT_ROLE_MARKER_RE.fullmatch(line)
        or _CHANNEL_START_RE.fullmatch(line)
        or _CHANNEL_END_RE.fullmatch(line)
        or _INNER_ROLE_MARKER_RE.fullmatch(line)
        or _RESULT_HEADER_RE.fullmatch(line)
        or _RUN_MARKER_RE.fullmatch(line)
        or line in {_THINKING_START_MARKER, _THINKING_END_MARKER}
    )


def transcript_directive_matches(
    content: str,
    pattern: re.Pattern[str],
    *,
    include_fence_openings: bool = False,
) -> Iterator[tuple[int, re.Match[str]]]:
    """Match authored lines outside fenced/inert regions, optionally including fence openings."""
    from .shell_intent import _INERT_END, _INERT_START

    fence: tuple[str, str] | None = None
    inert_depth = 0
    offset = 0
    for raw in content.splitlines(keepends=True):
        line = raw.rstrip("\r\n")
        if fence is not None:
            closing = _CODE_FENCE_CLOSE_RE.fullmatch(line)
            if closing and closing["indent"] == fence[0] and closing["fence"].startswith(fence[1]):
                fence = None
        elif line.strip() == _INERT_START:
            inert_depth += 1
        elif line.strip() == _INERT_END:
            inert_depth = max(0, inert_depth - 1)
        elif not inert_depth:
            if opening := _CODE_FENCE_OPEN_RE.fullmatch(line):
                if opening["fence"][0] == "~" or "`" not in opening["info"]:
                    fence = (opening["indent"], opening["fence"])
                    if include_fence_openings and (match := pattern.fullmatch(line)):
                        yield offset, match
            elif match := pattern.fullmatch(line):
                yield offset, match
        offset += len(raw)


class TranscriptChannelError(ValueError):
    """Invalid transcript channel syntax or unsupported channel selection."""


@dataclass
class TranscriptChannel:
    """A channel and its position in the normalized main transcript."""

    kind: str
    attributes: dict[str, str]
    main_turn_index: int | None
    body_line: int
    preamble: str = ""
    turns: list[dict[str, str]] = field(default_factory=list)
    closed: bool = False


@dataclass
class TranscriptDocument:
    main_turns: list[dict[str, str]]
    channels: list[TranscriptChannel]
    title: str | None
    # Zero-based source lines, including the frontier marker when there is one.
    frontier_source_lines: list[int] = field(default_factory=list, compare=False, repr=False)
    main_source_lines: list[list[int]] = field(default_factory=list, compare=False, repr=False)

    def main_turn_at(self, line: int) -> int | None:
        """Resolve a zero-based editor line, excluding channels and thinking blocks."""
        return next((i for i, source in enumerate(self.main_source_lines) if line in source), None)

    def editable_body_range(self, lines: list[str], index: int) -> tuple[int, int]:
        """Return the inclusive one-based edit range, preserving marker and telemetry."""
        source = self.main_source_lines[index]
        body = [i for i in source[1:] if lines[i].strip()]
        if self.main_turns[index].get("telemetry_comment"):
            body = body[1:]
        if not body:
            raise ValueError("turn has no editable body")
        start, end = body[0], body[-1]
        if source.index(end) - source.index(start) != end - start:
            raise ValueError("cannot flip a turn split by a channel or thinking block")
        return start + 1, end + 1

    def require_closed_channels(self) -> None:
        if self.active_channel is not None:
            raise ValueError(
                "active transcript channel requires channel-aware handling; close it with '## /TOAS:CHANNEL'"
            )

    @property
    def active_channel(self) -> TranscriptChannel | None:
        if self.channels and not self.channels[-1].closed:
            return self.channels[-1]
        return None


def extract_transcript_title(text: str) -> str | None:
    for line in text.splitlines():
        if _TRANSCRIPT_ROLE_MARKER_RE.fullmatch(line.rstrip()) or _CHANNEL_START_RE.fullmatch(line):
            break
        match = _TITLE_LINE_RE.fullmatch(line)
        if match:
            return match.group(1)
    return None


def escape_transcript_content(content: str) -> str:
    return _CONTENT_MARKER_RE.sub(r"\\\g<0>", content)


def unescape_transcript_content(content: str) -> str:
    return _ESCAPED_CONTENT_MARKER_RE.sub(r"\1", content)


def render_transcript_marker(role: str) -> str:
    upper_role = role.upper()
    if upper_role in {"SYSTEM", "USER", "ASSISTANT", "CONTROL"}:
        return f"## TOAS:{upper_role}"
    if upper_role in {"STATE", "STATE/1"}:
        return "## TOAS:STATE/1"
    if upper_role in {"STATE-DIFF", "STATE-DIFF/1"}:
        return "## TOAS:STATE-DIFF/1"
    if re.match(r"^(STATE|STATE-DIFF)/\d+$", upper_role):
        return f"## TOAS:{upper_role}"
    raise ValueError(f"invalid transcript role: {role}")


def _render_turn(message: dict, separator: str, *, inner: bool = False) -> str:
    marker = message.get("marker") or render_transcript_marker(message["role"])
    if inner and "marker" not in message:
        marker = f"#{marker}"
    telemetry = message.get("telemetry_comment")
    prefix = f"{marker}\n{telemetry}" if telemetry else marker
    return f"{prefix}{separator}{escape_transcript_content(message['content'])}\n"


def _render_channel(channel: TranscriptChannel, separator: str) -> str:
    header = " ".join(
        [
            _CHANNEL_START,
            channel.kind,
            *(f"{key}={value}" for key, value in channel.attributes.items()),
        ]
    )
    parts = [header]
    if channel.preamble:
        parts.append(escape_transcript_content(channel.preamble))
    parts.extend(_render_turn(turn, separator, inner=True).rstrip("\n") for turn in channel.turns)
    if channel.closed:
        parts.append(_CHANNEL_END)
    return "\n".join(parts)


def render_transcript(
    messages: list[dict] | TranscriptDocument, *, spaced: bool = False, title: str | None = None
) -> str:
    separator = "\n\n" if spaced else "\n"
    channels_by_turn: dict[int | None, list[TranscriptChannel]] = defaultdict(list)
    if isinstance(messages, TranscriptDocument):
        for channel in messages.channels:
            channels_by_turn[channel.main_turn_index].append(channel)
        if title is None:
            title = messages.title
        messages = messages.main_turns

    blocks = [f"{_render_channel(channel, separator)}\n" for channel in channels_by_turn[None]]
    for index, message in enumerate(messages):
        turn = _render_turn(message, separator)
        channels = channels_by_turn[index]
        if channels:
            lines = turn.split("\n")
            body_start = separator.count("\n") + bool(message.get("telemetry_comment"))
            for channel in reversed(channels):
                lines.insert(body_start + channel.body_line, _render_channel(channel, separator))
            turn = "\n".join(lines)
        blocks.append(turn)
    rendered = "\n".join(blocks)
    if isinstance(title, str) and title.strip():
        heading = title.strip() if title.strip().startswith("# ") else f"# {title.strip()}"
        return f"{heading}\n\n{rendered}" if rendered else f"{heading}\n"
    return rendered


@dataclass
class _TurnBuffer:
    role: str | None = None
    marker: str | None = None
    stamp: str | None = None
    lines: list[str] = field(default_factory=list)
    channels: list[TranscriptChannel] = field(default_factory=list)

    def finish(self, turns: list[dict[str, str]]) -> None:
        if self.role is None:
            return

        telemetry_comment = None
        telemetry_index = next(
            (i for i, line in enumerate(self.lines) if line.strip()), len(self.lines)
        )
        if telemetry_index < len(self.lines):
            first_line = self.lines[telemetry_index].strip()
            if first_line.startswith("<!-- toas:") and first_line.endswith("-->"):
                telemetry_comment = first_line
                self.lines.pop(telemetry_index)

        raw_body = "\n".join(self.lines)
        body = raw_body.strip()
        if self.channels:
            leading_lines = raw_body.count("\n", 0, len(raw_body) - len(raw_body.lstrip()))
            body_lines = body.count("\n") + 1 if body else 0
            for channel in self.channels:
                removed_telemetry = (
                    telemetry_comment is not None and telemetry_index < channel.body_line
                )
                channel.body_line = min(
                    body_lines, max(0, channel.body_line - removed_telemetry - leading_lines)
                )

        msg = {"role": self.role, "content": unescape_transcript_content(body)}
        if self.marker:
            msg["marker"] = self.marker
        if telemetry_comment:
            msg["telemetry_comment"] = telemetry_comment
        if self.stamp or telemetry_comment:
            from .runtime.turn_telemetry import extract_turn_id

            if turn_id := extract_turn_id(self.stamp, telemetry_comment):
                msg["turn_id"] = turn_id
        turns.append(msg)


def _open_channel(
    line: str, line_number: int, main_turn_index: int | None, body_line: int
) -> TranscriptChannel:
    kind, *fields = line[len(_CHANNEL_START) :].split() or [""]
    if not _CHANNEL_NAME_RE.fullmatch(kind):
        raise TranscriptChannelError(f"invalid channel kind at line {line_number}: {kind!r}")
    attributes = {}
    for token in fields:
        key, _, value = token.partition("=")
        if not _CHANNEL_NAME_RE.fullmatch(key) or not value or key in attributes:
            raise TranscriptChannelError(
                f"invalid channel attribute at line {line_number}: {token!r}"
            )
        attributes[key] = value
    return TranscriptChannel(kind, attributes, main_turn_index, body_line)


def parse_transcript_document(text: str) -> TranscriptDocument:
    """Parse the main thread and its inline channels in one scan."""
    messages: list[dict[str, str]] = []
    channels: list[TranscriptChannel] = []
    main = _TurnBuffer()
    inner = _TurnBuffer()
    channel: TranscriptChannel | None = None
    channel_start_line = 0
    seen_system = False
    in_projection_thinking = False
    active_fence: tuple[str, str] | None = None
    source_lines: list[list[int]] = [[]]

    def finish_inner() -> None:
        assert channel is not None
        if inner.role is None:
            channel.preamble = unescape_transcript_content("\n".join(inner.lines).strip())
        else:
            inner.finish(channel.turns)

    def append_body_line(line_number: int, line: str, current: _TurnBuffer) -> None:
        if channel is None:
            source_lines[-1].append(line_number - 1)
        if current.role is not None or channel is not None:
            current.lines.append(line)

    for line_number, line in enumerate(text.splitlines(), start=1):
        current = inner if channel is not None else main
        if active_fence is not None:
            if is_code_fence_close(line, active_fence):
                active_fence = None
            append_body_line(line_number, line, current)
            continue

        if in_projection_thinking:
            if line == _THINKING_END_MARKER:
                in_projection_thinking = False
            continue
        if line.startswith("##"):
            if line == _THINKING_START_MARKER:
                in_projection_thinking = True
                continue
            outer_match = _TRANSCRIPT_ROLE_MARKER_RE.fullmatch(line)
            channel_start = _CHANNEL_START_RE.fullmatch(line)
            if channel is not None and (outer_match or channel_start):
                raise TranscriptChannelError(
                    f"channel opened at line {channel_start_line} is unclosed at line {line_number}: {line!r}"
                )
            if outer_match:
                main.finish(messages)
                role_name, _, stamp = outer_match.groups()
                role = role_name.lower()
                if role == "system":
                    if seen_system or messages:
                        raise ValueError(
                            "SYSTEM block must appear only once at the top of transcript"
                        )
                    seen_system = True
                main = _TurnBuffer(
                    role, line if line != render_transcript_marker(role) else None, stamp
                )
                source_lines.append([line_number - 1])
                continue
            if channel_start:
                channel = _open_channel(
                    line, line_number, len(messages) if main.role else None, len(main.lines)
                )
                channel_start_line = line_number
                channels.append(channel)
                if main.role:
                    main.channels.append(channel)
                inner = _TurnBuffer()
                continue
            if _CHANNEL_END_RE.fullmatch(line):
                if channel is None or line.rstrip() != _CHANNEL_END:
                    raise TranscriptChannelError(
                        f"invalid channel closer at line {line_number}: {line!r}"
                    )
                finish_inner()
                channel.closed = True
                channel = None
                continue
            if line.startswith(_INNER_MARKER_PREFIX):
                inner_match = _INNER_ROLE_MARKER_RE.fullmatch(line)
                if channel is None or inner_match is None:
                    raise TranscriptChannelError(
                        f"invalid channel turn at line {line_number}: {line!r}"
                    )
                finish_inner()
                role_name, stamp = inner_match.groups()
                inner = _TurnBuffer(
                    role_name.lower(),
                    line if line != f"{_INNER_MARKER_PREFIX}{role_name}" else None,
                    stamp,
                )
                continue
            if line.startswith(_MARKER_PREFIX):
                error = TranscriptChannelError if channel is not None else ValueError
                raise error(f"invalid transcript marker at line {line_number}: {line!r}")

        active_fence = match_code_fence_open(line)
        append_body_line(line_number, line, current)

    if channel is not None:
        finish_inner()
    main.finish(messages)
    return TranscriptDocument(
        messages, channels, extract_transcript_title(text), source_lines[-1], source_lines[1:]
    )


def parse_transcript(text: str) -> list[dict]:
    document = parse_transcript_document(text)
    document.require_closed_channels()
    return document.main_turns


def _eq(a, b):
    return a["role"] == b["role"] and a["content"].strip() == b["content"].strip()


def _lcp(a, b):
    i = 0
    for x, y in zip(a, b, strict=False):
        if _eq(x, y):
            i += 1
        else:
            break
    return i


def _normalize_bind_index(bind_index: int | None, log: list[dict]) -> int:
    if bind_index is None:
        return 0
    if bind_index < 0 or bind_index > len(log):
        raise ValueError(f"bind index out of range: {bind_index}")
    return bind_index


def _normalize_anchor_index(anchor_index: int | None, nodes: list[dict], log: list[dict]) -> int:
    if anchor_index is None:
        return 0
    if anchor_index < 0 or anchor_index > len(nodes) or anchor_index > len(log):
        raise ValueError(f"anchor index out of range: {anchor_index}")
    return anchor_index
