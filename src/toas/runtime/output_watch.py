"""Opt-in protection for newly produced output, before previews and persistence."""

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from ..secrets import resolve_secret
from .action_plan import attach_call_warnings

_ENV = "TOAS_OUTPUT_WATCH"
_MARKER = "[REDACTED]"
# These fields drive dispatch and authorization. Treat their values as protocol,
# not as arbitrary strings supplied by a tool.
_PROTOCOL = {"tool_name", "outcome", "failure_kind", "grant_denial", "timestamp"}


@dataclass(frozen=True)
class _Rule:
    label: str
    pattern: re.Pattern[str]
    block: bool


def _literal_rule(item: str, *, canary: bool, block: bool) -> _Rule:
    source, ref = item.split(":", 1)
    if source not in {"env", "keyring"} or (canary and source != "keyring"):
        raise ValueError
    if not re.fullmatch(r"[A-Za-z0-9_.@:-]+", ref):
        raise ValueError
    value = resolve_secret(source=source, ref=ref)
    if len(value) < 8:
        raise ValueError
    label = f"canary:{ref}" if canary else item
    return _Rule(label, re.compile(re.escape(value)), block or canary)


def _rules(raw: str) -> list[_Rule]:
    config = json.loads(raw)
    if not isinstance(config, dict) or config.keys() - {"refs", "patterns", "canaries", "mode"}:
        raise ValueError
    mode = config.get("mode", "elide")
    if mode not in ("elide", "block"):
        raise ValueError
    rules: list[_Rule] = []
    for field in ("refs", "canaries"):
        refs = config.get(field, [])
        if not isinstance(refs, list):
            raise ValueError
        rules.extend(
            _literal_rule(item, canary=field == "canaries", block=mode == "block") for item in refs
        )
    for name, pattern in config.get("patterns", {}).items():
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or not pattern:
            raise ValueError
        rules.append(_Rule(f"pattern:{name}", re.compile(pattern), mode == "block"))
    if not rules:
        raise ValueError
    # A reference name or pattern label must never disclose a matched value.
    for index, rule in enumerate(rules):
        if any(other.pattern.search(rule.label) for other in rules):
            rules[index] = _Rule(f"rule {index + 1}", rule.pattern, rule.block)
    return rules


def _elide(text: str, spans: list[tuple[int, int]]) -> str:
    pieces: list[str] = []
    end = 0
    for start, stop in sorted(spans):
        if start >= end:
            pieces.extend((text[end:start], _MARKER))
        # Keep source line positions stable for numbered reads and range references.
        pieces.extend(re.findall(r"\r\n|\r|\n", text[max(start, end) : stop]))
        end = max(end, stop)
    return "".join([*pieces, text[end:]])


@dataclass
class _Scan:
    rules: list[_Rule]
    labels: set[str]
    blocked: bool = False

    def filter(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {k: v if k in _PROTOCOL else self.filter(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.filter(item) for item in value]
        if not isinstance(value, str):
            return value
        spans = []
        for rule in self.rules:
            for match in rule.pattern.finditer(value):
                if match.start() == match.end():
                    continue
                self.labels.add(rule.label)
                self.blocked |= rule.block
                spans.append(match.span())
        return _elide(value, spans) if spans else value

    def notice(self) -> str:
        action = "blocked" if self.blocked else "elided"
        return f"output watch {action} ({', '.join(sorted(self.labels))})"


@dataclass(frozen=True)
class OutputWatch:
    rules: list[_Rule]
    invalid: bool = False

    def scan(self, value: Any) -> tuple[Any, _Scan]:
        scan = _Scan(self.rules, set())
        if self.invalid:
            scan.labels.add("check TOAS_OUTPUT_WATCH and secret references")
            scan.blocked = True
            return None, scan
        filtered = scan.filter(value)
        return filtered, scan

    def result(self, result: dict) -> dict:
        if not self.rules and not self.invalid:
            return result
        filtered, scan = self.scan(result)
        if not scan.labels:
            return result
        notice = scan.notice()
        if scan.blocked:
            return {
                "tool_name": result.get("tool_name", "unknown"),
                "ok": False,
                "summary": notice,
                "error": notice,
                "failure_kind": "output_watch",
                "outcome": "blocked",
            }
        return attach_call_warnings(filtered, [notice])

    def command(self, content: str) -> str:
        filtered, scan = self.scan(content)
        if scan.blocked:
            return f"[ERROR] {scan.notice()}"
        if scan.labels:
            return f"{filtered}\n[WARN] {scan.notice()}"
        return content


_ACTIVE: ContextVar[OutputWatch | None] = ContextVar("output_watch", default=None)


def output_watch() -> OutputWatch:
    if (active := _ACTIVE.get()) is not None:
        return active
    raw = os.environ.get(_ENV)
    if raw is None:
        return OutputWatch([])
    try:
        return OutputWatch(_rules(raw))
    except Exception:
        # Provider and regex exceptions can include the input. Fail closed without
        # formatting the exception or retaining it in a tool traceback.
        return OutputWatch([], invalid=True)


@contextmanager
def active_output_watch() -> Iterator[OutputWatch]:
    watch = output_watch()
    token = _ACTIVE.set(watch)
    try:
        yield watch
    finally:
        _ACTIVE.reset(token)


def watching_output() -> bool:
    active = _ACTIVE.get()
    return bool(active.rules or active.invalid) if active is not None else _ENV in os.environ


def standalone_result(result: dict) -> dict:
    # A plan still needs the original streams for explicit redirection.
    return output_watch().result(result) if _ACTIVE.get() is None else result
