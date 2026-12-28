from __future__ import annotations

import fnmatch
import re
import shlex
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from .runtime.executable_grants import ExecutableGrantDecision, ExecutableGrantPolicy, Matcher

_WINDOWS = sys.platform == "win32"
_WIN_PATH_BODY = r"[A-Za-z0-9._+~ ()/\\-]*"
_GRANT_TOKEN_RE = re.compile(
    rf"^(?:[A-Za-z]:[\\/]{_WIN_PATH_BODY}|(?:\\\\|//)[^\\/:*?\"<>|\r\n ]+[\\/]{_WIN_PATH_BODY}|/[A-Za-z]/{_WIN_PATH_BODY}|[A-Za-z0-9._+/\\-]+)$"
)
_EXACT_SPECIAL = frozenset({"[", "[["})
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_DRIVE_PATH_RE = re.compile(r"^([A-Za-z]):([\\/].*)$")
_UNC_PATH_RE = re.compile(r"^(?:\\\\|//)([^\\/]+)([\\/].*)$")
_MSYS_PATH_RE = re.compile(r"^/([A-Za-z])(?:/(.*))?$")


def _canonicalize_windows_token(value: str) -> str:
    if match := _DRIVE_PATH_RE.match(value):
        drive, rest = match.groups()
        body = re.sub(r"/+", "/", rest.replace("\\", "/"))
        return f"{drive.lower()}:{body}".casefold()
    if match := _UNC_PATH_RE.match(value):
        server, rest = match.groups()
        body = re.sub(r"/+", "/", rest.replace("\\", "/"))
        return f"//{server}{body}".casefold()
    if match := _MSYS_PATH_RE.match(value):
        drive, rest = match.groups()
        body = re.sub(r"/+", "/", (rest or "").replace("\\", "/")).lstrip("/")
        return f"{drive.lower()}:/{body}".casefold()
    return re.sub(r"/+", "/", value.replace("\\", "/")).casefold()


@dataclass(frozen=True)
class ShellGrant:
    raw: str
    kind: str
    pattern: str


class ShellGrantParser:
    """Explicit parser stages for exact/prefix/glob grant forms."""

    def __call__(self, raw: str) -> ShellGrant:
        text = raw.strip()
        if not text:
            raise ValueError("empty grant")

        parsed = self._parse_prefix(text)
        if parsed is not None:
            return parsed
        parsed = self._parse_glob(text)
        if parsed is not None:
            return parsed
        return self._parse_exact(text)

    @staticmethod
    def _parse_prefix(text: str) -> ShellGrant | None:
        if not text.startswith("prefix:"):
            return None
        pattern = text[len("prefix:") :].strip()
        if not pattern or not _GRANT_TOKEN_RE.fullmatch(pattern):
            raise ValueError("invalid prefix grant; expected prefix:<token>")
        return ShellGrant(raw=f"prefix:{pattern}", kind="prefix", pattern=pattern)

    @staticmethod
    def _parse_glob(text: str) -> ShellGrant | None:
        if not text.startswith("glob:"):
            return None
        pattern = text[len("glob:") :].strip()
        if not pattern:
            raise ValueError("invalid glob grant; expected glob:<pattern>")
        return ShellGrant(raw=f"glob:{pattern}", kind="glob", pattern=pattern)

    @staticmethod
    def _parse_exact(text: str) -> ShellGrant:
        if text not in _EXACT_SPECIAL and not _GRANT_TOKEN_RE.fullmatch(text):
            raise ValueError(
                "invalid exact grant; expected command token, path, or shell test token ([ or [[)"
            )
        return ShellGrant(raw=text, kind="exact", pattern=text)


@dataclass(frozen=True)
class ShellScriptSegmentation:
    """Explicit result of segmenting a shell script into leading command tokens."""

    status: str  # "ok" | "empty" | "parse_error"
    commands: tuple[str, ...]
    error: str | None = None


class ShellScriptCommandSegmenter:
    """Segment pipeline/logical shell script text into leading command tokens."""

    _OPERATORS = frozenset({"|", "|&", "||", "&&", "&", ";"})
    _CONTROL_WORDS = frozenset({"if", "then", "elif", "else", "fi", "while", "until", "do", "done"})
    _GROUPING_TOKENS = frozenset({"{", "}", "(", ")"})

    def segment(self, script: str) -> ShellScriptSegmentation:
        if not script.strip():
            return ShellScriptSegmentation(status="empty", commands=())
        commands: list[str] = []
        try:
            spans = shell_token_spans(script)
        except ValueError as exc:
            return ShellScriptSegmentation(status="parse_error", commands=(), error=str(exc))
        for tokens in spans:
            expect_command = True
            in_for_header = False
            for token in tokens:
                if token in self._OPERATORS:
                    expect_command = True
                    continue
                if in_for_header:
                    if token == "do":
                        in_for_header = False
                        expect_command = True
                    continue
                if expect_command and token == "for":
                    in_for_header = True
                    continue
                if expect_command and (
                    token in self._CONTROL_WORDS
                    or token in self._GROUPING_TOKENS
                    or is_assignment_word(token)
                    or _HEREDOC_START.fullmatch(token) is not None
                ):
                    continue
                if expect_command:
                    commands.append(shlex.split(token)[0] if token[0] in {"'", '"'} else token)
                    expect_command = False
        if not commands:
            return ShellScriptSegmentation(status="empty", commands=())
        return ShellScriptSegmentation(status="ok", commands=tuple(commands))

    def __call__(self, script: str) -> list[str]:
        return list(self.segment(script).commands)


def _consume_single_quoted(text: str, start: int) -> int:
    end = text.find("'", start + 1)
    if end == -1:
        raise ValueError(f"shell_tokens: unclosed single quote at offset {start}")
    return end + 1


def _consume_double_quoted(text: str, start: int) -> int:
    n = len(text)
    i = start + 1
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "$" and i + 1 < n and text[i + 1] == "(":
            i = _consume_command_substitution(text, i)
            continue
        if ch == '"':
            return i + 1
        i += 1
    raise ValueError(f"shell_tokens: unclosed double quote at offset {start}")


def _consume_command_substitution(text: str, start: int) -> int:
    n = len(text)
    i = start + 2
    depth = 1
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "'":
            i = _consume_single_quoted(text, i)
            continue
        if ch == '"':
            i = _consume_double_quoted(text, i)
            continue
        if ch == "$" and i + 1 < n and text[i + 1] == "(":
            depth += 1
            i += 2
            continue
        if ch == ")":
            depth -= 1
            i += 1
            if depth == 0:
                return i
            continue
        i += 1
    raise ValueError(f"shell_tokens: unclosed command substitution at offset {start}")


def _line_continuation_len(text: str, index: int) -> int:
    if text[index] != "\\":
        return 0
    if index + 1 < len(text) and text[index + 1] == "\n":
        return 2
    if index + 2 < len(text) and text[index + 1] == "\r" and text[index + 2] == "\n":
        return 3
    return 0


def _consume_shell_word(script: str, start: int) -> tuple[str, int]:
    n = len(script)
    i = start
    parts: list[str] = []
    chunk_start = i
    while i < n:
        cur = script[i]
        if cur == "&" and i > start and script[i - 1] in "<>":
            i += 1
            continue
        if cur.isspace() or cur in {"|", "&", ";", "(", ")"} or script.startswith("<<", i):
            break
        cont = _line_continuation_len(script, i)
        if cont:
            parts.append(script[chunk_start:i])
            i += cont
            chunk_start = i
            continue
        if cur == "\\" and i + 1 < n:
            i += 2
            continue
        if cur == "'":
            i = _consume_single_quoted(script, i)
            continue
        if cur == '"':
            i = _consume_double_quoted(script, i)
            continue
        if cur == "$" and i + 1 < n and script[i + 1] == "(":
            i = _consume_command_substitution(script, i)
            continue
        i += 1
    parts.append(script[chunk_start:i])
    return "".join(parts), i


_SHELL_OPERATOR = re.compile(r"<<<|&&|\|\||\|&|&>|[|&;()]")

# Recognize delimiters whose quote removal is unambiguous.
_HEREDOC_START = re.compile(
    r"""<<(-?)[ \t]*(?:'([^'\n]*)'|"([^"\\\n]*)"|([A-Za-z0-9_.-]+))(?=$|[ \t\n;&|<>()])"""
)


@dataclass(frozen=True)
class _Heredoc:
    delimiter: str
    strip_tabs: bool
    quoted: bool


def _consume_heredoc_bodies(script: str, start: int, pending: list[_Heredoc]) -> int:
    for heredoc in pending:
        while start < len(script):
            newline = script.find("\n", start)
            end = len(script) if newline == -1 else newline
            line = script[start:end]
            start = end + 1 if newline != -1 else end
            if (line.lstrip("\t") if heredoc.strip_tabs else line) == heredoc.delimiter:
                break
            if not heredoc.quoted and ("$(" in line or "`" in line or line.endswith("\\")):
                raise ValueError(
                    "shell_tokens: expanding heredoc body; quote the delimiter to use literal data"
                )
        else:
            raise ValueError(f"shell_tokens: unterminated heredoc {heredoc.delimiter!r}")
    pending.clear()
    return start


def shell_token_spans(script: str) -> list[list[str]]:
    """Tokenize logical lines, consuming literal heredoc payloads at the next newline."""
    spans: list[list[str]] = [[]]
    pending: list[_Heredoc] = []
    i = 0
    while i < len(script):
        ch = script[i]
        cont = _line_continuation_len(script, i)
        if cont:
            i += cont
        elif ch == "\n":
            spans.append([])
            i = _consume_heredoc_bodies(script, i + 1, pending)
        elif ch.isspace():
            i += 1
        elif ch == "#":
            newline = script.find("\n", i)
            i = len(script) if newline == -1 else newline
        elif operator := _SHELL_OPERATOR.match(script, i):
            spans[-1].append(operator.group())
            i = operator.end()
        elif script.startswith("<<", i):
            match = _HEREDOC_START.match(script, i)
            if match is None:
                raise ValueError(
                    "shell_tokens: unsupported heredoc delimiter; use a quoted literal delimiter"
                )
            strip_tabs, single, double, unquoted = match.groups()
            delimiter = next(value for value in (single, double, unquoted) if value is not None)
            pending.append(_Heredoc(delimiter, bool(strip_tabs), unquoted is None))
            spans[-1].append(match.group())
            i = match.end()
        else:
            word, i = _consume_shell_word(script, i)
            spans[-1].append(word)
    if pending:
        raise ValueError(f"shell_tokens: unterminated heredoc {pending[0].delimiter!r}")
    return spans


def shell_tokens(script: str) -> list[str]:
    """Tokenize a shell span with POSIX quote escaping and nested $(...) support."""
    return [token for span in shell_token_spans(script) for token in span]


def is_assignment_word(token: str) -> bool:
    return bool(_ASSIGNMENT_RE.fullmatch(token))


_SHELL_GRANT_PARSER = ShellGrantParser()
_SCRIPT_SEGMENTER = ShellScriptCommandSegmenter()


@lru_cache(maxsize=512)
def parse_shell_grant(raw: str) -> ShellGrant:
    return _SHELL_GRANT_PARSER(raw)


def normalize_shell_grants(raw_grants: list[str] | tuple[str, ...] | set[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_grants:
        if not isinstance(raw, str):
            continue
        grant = parse_shell_grant(raw)
        if grant.raw not in seen:
            seen.add(grant.raw)
            normalized.append(grant.raw)
    return tuple(normalized)


def shell_command_allowed(command: str, grants: list[str] | tuple[str, ...] | set[str]) -> bool:
    return shell_command_decision(command, grants).allowed


def shell_command_decision(
    command: str,
    grants: list[str] | tuple[str, ...] | set[str],
) -> ExecutableGrantDecision:
    """Evaluate legacy shell grants through the shared executable evaluator."""
    matchers: list[Matcher] = []
    for raw in grants:
        grant = parse_shell_grant(raw)

        def matcher(argv: Sequence[str], grant=grant):
            candidate = argv[0]
            pattern = grant.pattern
            if _WINDOWS or any(
                _DRIVE_PATH_RE.match(t) or _UNC_PATH_RE.match(t) for t in (candidate, pattern)
            ):
                candidate = _canonicalize_windows_token(candidate)
                pattern = _canonicalize_windows_token(pattern)
            if grant.kind == "exact":
                return True if candidate == pattern else None
            if grant.kind == "prefix":
                return True if candidate.startswith(pattern) else None
            return True if fnmatch.fnmatchcase(candidate, pattern) else None

        matchers.append(matcher)
    return ExecutableGrantPolicy(
        default=False,
        prefix_matchers={command: tuple(matchers)},
    ).evaluate((command,))


def segment_shell_script(script: str) -> ShellScriptSegmentation:
    return _SCRIPT_SEGMENTER.segment(script)


def shell_script_segment_commands(script: str) -> list[str]:
    return _SCRIPT_SEGMENTER(script)


def compound_shell_command_count(script: str) -> int:
    """Return the number of logical shell commands in a script (minimum 1 for spill budgeting)."""
    return max(1, len(shell_script_segment_commands(script)))
