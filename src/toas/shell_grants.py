from __future__ import annotations

import fnmatch
import re
import shlex
from collections.abc import Sequence
from dataclasses import dataclass

from .runtime.executable_grants import ExecutableGrantDecision, ExecutableGrantPolicy, Matcher
from .shell_intent import _scan_shell_line, _shell_command_complete, _ShellScanState

_EXACT_RE = re.compile(r"^[A-Za-z0-9._+/-]+$")
_PREFIX_RE = re.compile(r"^[A-Za-z0-9._+/-]+$")
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")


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
        if not pattern or not _PREFIX_RE.fullmatch(pattern):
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
        if not _EXACT_RE.fullmatch(text):
            raise ValueError("invalid exact grant; expected [A-Za-z0-9._+/-]+")
        return ShellGrant(raw=text, kind="exact", pattern=text)


class ShellScriptCommandSegmenter:
    """Segment pipeline/logical shell script text into leading command tokens."""

    _OPERATORS = frozenset({"|", "||", "&&", ";"})
    _CONTROL_WORDS = frozenset({"if", "then", "elif", "else", "fi", "while", "until", "do", "done"})
    _GROUPING_TOKENS = frozenset({"{", "}", "(", ")"})

    def __call__(self, script: str) -> list[str]:
        stripped = script.strip()
        if not stripped:
            return []
        commands: list[str] = []
        for span in _iter_logical_shell_spans(stripped):
            try:
                tokens = _shell_tokens(span)
            except ValueError:
                return []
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
                    token in self._CONTROL_WORDS or token in self._GROUPING_TOKENS or _is_assignment_word(token)
                ):
                    continue
                if expect_command:
                    commands.append(shlex.split(token)[0] if token[0] in {"'", '"'} else token)
                    expect_command = False
        return commands


def _iter_logical_shell_spans(script: str) -> list[str]:
    spans: list[str] = []
    current: list[str] = []
    state = _ShellScanState()
    for raw_line in script.splitlines():
        current.append(raw_line)
        state = _scan_shell_line(raw_line, state)
        if _shell_command_complete(state):
            span = "\n".join(current).strip()
            if span:
                spans.append(span)
            current = []
    if current:
        span = "\n".join(current).strip()
        if span:
            spans.append(span)
    return spans


def _shell_tokens(script: str) -> list[str]:
    lexer = shlex.shlex(script, posix=False, punctuation_chars="|&;()")
    lexer.whitespace_split = True
    lexer.commenters = "#"
    return list(lexer)


def _is_assignment_word(token: str) -> bool:
    return bool(_ASSIGNMENT_RE.fullmatch(token))


_SHELL_GRANT_PARSER = ShellGrantParser()
_SCRIPT_SEGMENTER = ShellScriptCommandSegmenter()


def parse_shell_grant(raw: str) -> ShellGrant:
    return _SHELL_GRANT_PARSER(raw)


def normalize_shell_grants(raw_grants: list[str] | tuple[str, ...] | set[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    for raw in raw_grants:
        if not isinstance(raw, str):
            continue
        grant = parse_shell_grant(raw)
        if grant.raw not in normalized:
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
            if grant.kind == "exact":
                return True if candidate == grant.pattern else None
            if grant.kind == "prefix":
                return True if candidate.startswith(grant.pattern) else None
            return True if fnmatch.fnmatchcase(candidate, grant.pattern) else None

        matchers.append(matcher)
    return ExecutableGrantPolicy(
        default=False,
        prefix_matchers={command: tuple(matchers)},
    ).evaluate((command,))


def shell_script_segment_commands(script: str) -> list[str]:
    return _SCRIPT_SEGMENTER(script)


def compound_shell_command_count(script: str) -> int:
    """Return the number of logical shell commands in a script (minimum 1)."""
    return max(1, len(shell_script_segment_commands(script)))
