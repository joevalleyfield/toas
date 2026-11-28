"""Ordered executable grant evaluation for assistant-directed runtimes."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TypedDict

Matcher = Callable[[Sequence[str]], bool | None]


@dataclass(frozen=True)
class ExecutableGrantDecision:
    """The result of evaluating one resolved executable invocation."""

    allowed: bool
    source: str
    prefix: str | None = None
    matcher_index: int | None = None


class ExecutableGrantDenial(TypedDict):
    tool_name: str
    argv: list[str]
    plan_index: int
    operation_index: int
    source: str
    prefix: str | None
    matcher_index: int | None


class ExecutableGrantDenied(RuntimeError):
    def __init__(self, tool_name: str, argv: Sequence[str], decision: ExecutableGrantDecision):
        super().__init__(f"tool {tool_name} disallows runtime: {' '.join(argv)} (grant policy {decision.source})")
        self.tool_name = tool_name
        self.argv = tuple(argv)
        self.decision = decision

    def details(self, operation_index: int) -> ExecutableGrantDenial:
        return {
            "tool_name": self.tool_name,
            "argv": list(self.argv),
            "plan_index": 0,
            "operation_index": operation_index,
            "source": self.decision.source,
            "prefix": self.decision.prefix,
            "matcher_index": self.decision.matcher_index,
        }


_PAUSE_ON_DENIAL: ContextVar[bool] = ContextVar("toas_pause_on_executable_grant_denial", default=False)


@contextmanager
def executable_grant_pause(enabled: bool):
    token = _PAUSE_ON_DENIAL.set(enabled)
    try:
        yield
    finally:
        _PAUSE_ON_DENIAL.reset(token)


def pauses_on_executable_grant_denial() -> bool:
    return _PAUSE_ON_DENIAL.get()


@dataclass(frozen=True)
class ExecutableGrantPolicy:
    """An ordered, prefix-indexed policy over resolved executable argv."""

    default: bool = False
    prefix_matchers: Mapping[str, Sequence[Matcher]] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.default, bool):
            raise TypeError("executable grant default must be bool")

    def evaluate(self, argv: Sequence[str]) -> ExecutableGrantDecision:
        """Evaluate matchers in order, stopping at the first decision."""
        if not argv or not argv[0] or not all(isinstance(part, str) for part in argv):
            raise ValueError("argv must be a non-empty sequence[str]")

        prefix = argv[0]
        matchers = (self.prefix_matchers or {}).get(prefix, ())
        for matcher_index, matcher in enumerate(matchers):
            decision = matcher(argv)
            if decision is None:
                continue
            if not isinstance(decision, bool):
                raise TypeError("executable grant matcher must return bool or None")
            return ExecutableGrantDecision(
                allowed=decision,
                source="matcher",
                prefix=prefix,
                matcher_index=matcher_index,
            )

        return ExecutableGrantDecision(
            allowed=self.default,
            source="default",
            prefix=prefix,
        )


def evaluate_executable_grant(
    argv: Sequence[str],
    *,
    default: bool = False,
    prefix_matchers: Mapping[str, Sequence[Matcher]] | None = None,
) -> ExecutableGrantDecision:
    """Evaluate an invocation without requiring callers to construct a policy."""
    return ExecutableGrantPolicy(
        default=default,
        prefix_matchers=prefix_matchers,
    ).evaluate(argv)
