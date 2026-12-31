"""Ordered executable grant evaluation for assistant-directed runtimes."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

from .command_decision_evidence import launch_evidence
from .environment_policy import RuntimeEnvironmentBinding

Matcher = Callable[[Sequence[str]], bool | None]
PayloadHook = Callable[["ExecutionRequest"], bool | None]


@dataclass(frozen=True)
class ExecutionContextAccessor:
    """Bounded read-only context lookup for inference-based deciders."""

    read_file: Callable[[str], str]
    recent_turns: Callable[[int], tuple[dict[str, Any], ...]]


@dataclass(frozen=True)
class ExecutionSessionContext:
    """Selected session path and a snapshot of submitted main-thread turns."""

    path: Path
    turns: tuple[tuple[str, str], ...]

    def recent_turns(self, limit: int) -> tuple[dict[str, Any], ...]:
        if limit <= 0:
            return ()
        return tuple({"role": role, "content": content} for role, content in self.turns[-limit:])


@dataclass(frozen=True)
class _ExecutionRequestCore:
    """Core normalized invocation and workspace context for authorization."""

    tool_name: str
    argv: tuple[str, ...]
    cwd: Path
    env_overrides: Mapping[str, str | None]
    workspace_roots: tuple[Path, ...]
    context_accessor: ExecutionContextAccessor
    intent: str | None


@dataclass(frozen=True)
class ExecutionRequest(_ExecutionRequestCore):
    """Normalized execution payload and ambient context for authorization."""

    script: str | None = None
    stdin: str | None = None
    resolved_executable: str | None = None
    runtime_source: str | None = None
    session_path: Path | None = None
    launch_argv: tuple[str, ...] = ()
    env: Mapping[str, str] | None = None
    workspace_mode: str = "strict"
    environment_bindings: tuple[RuntimeEnvironmentBinding, ...] = ()
    call_env_keys: tuple[str, ...] = ()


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
    def __init__(
        self,
        tool_name: str,
        argv: Sequence[str],
        decision: ExecutableGrantDecision,
        *,
        resolved_executable: str | None = None,
        environment: dict | None = None,
    ):
        super().__init__(
            f"tool {tool_name} disallows runtime: {' '.join(argv)} (grant policy {decision.source})"
        )
        self.tool_name = tool_name
        self.argv = tuple(argv)
        self.decision = decision
        self.resolved_executable = resolved_executable
        self.environment = environment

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


_PAUSE_ON_DENIAL: ContextVar[bool] = ContextVar(
    "toas_pause_on_executable_grant_denial", default=False
)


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
    payload_hook: PayloadHook | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.default, bool):
            raise TypeError("executable grant default must be bool")

    def evaluate_payload_hook(self, request: ExecutionRequest) -> ExecutableGrantDecision | None:
        """Evaluate and validate an explicit payload decision."""
        if self.payload_hook is None:
            return None
        decision = self.payload_hook(request)
        if decision is None:
            return None
        if not isinstance(decision, bool):
            raise TypeError("executable grant payload_hook must return bool or None")
        return ExecutableGrantDecision(
            allowed=decision,
            source="payload_hook",
            prefix=request.argv[0] if request.argv else None,
        )

    def evaluate_request(self, request: ExecutionRequest) -> ExecutableGrantDecision:
        """Evaluate payload hook first, then fall back to prefix_matchers/default."""
        return self.evaluate_payload_hook(request) or self.evaluate(list(request.argv))

    def authorize(self, request: ExecutionRequest) -> None:
        """Enforce the policy on this prepared launch, retaining only safe pause evidence."""
        decision = self.evaluate_request(request)
        if not decision.allowed:
            raise ExecutableGrantDenied(
                request.tool_name,
                request.argv,
                decision,
                resolved_executable=request.resolved_executable,
                environment=launch_evidence(request)
                if request.tool_name == "exec" and pauses_on_executable_grant_denial()
                else None,
            )

    def merge(self, other: ExecutableGrantPolicy) -> ExecutableGrantPolicy:
        """Combine two policies, letting other's matchers and hook take precedence."""
        merged: dict[str, tuple[Matcher, ...]] = {
            prefix: tuple(matchers) for prefix, matchers in (self.prefix_matchers or {}).items()
        }
        for prefix, matchers in (other.prefix_matchers or {}).items():
            existing = merged.get(prefix, ())
            merged[prefix] = (*tuple(matchers), *existing)

        self_hook = self.payload_hook
        other_hook = other.payload_hook
        if self_hook is not None and other_hook is not None:

            def combined_hook(request: ExecutionRequest) -> bool | None:
                result = other_hook(request)
                if result is not None:
                    return result
                return self_hook(request)

            hook: PayloadHook | None = combined_hook
        else:
            hook = other_hook or self_hook

        return ExecutableGrantPolicy(
            default=other.default,
            prefix_matchers=merged or None,
            payload_hook=hook,
        )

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
