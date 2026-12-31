"""Active delegation and policy-gated write authority shared by tool paths."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

_ACTIVE_WORKER: ContextVar[tuple[Path, ...] | None] = ContextVar("delegated_worker", default=None)


@dataclass(frozen=True)
class _PolicyGatedWriteScope:
    state_dir: Path
    scratch_dir: Path
    policy_path: Path | None = None


_POLICY_GATED_SCOPE: ContextVar[_PolicyGatedWriteScope | None] = ContextVar(
    "policy_gated_write_scope", default=None
)
_APPROVED_POLICY_GATED_DECISION: ContextVar[str | None] = ContextVar(
    "approved_policy_gated_decision", default=None
)


@contextmanager
def approved_policy_gated_decision(decision_id: str | None) -> Iterator[None]:
    """Allow one human-approved `/decision allow <id>` during a policy-gated resume."""
    if not decision_id:
        yield
        return
    token = _APPROVED_POLICY_GATED_DECISION.set(decision_id)
    try:
        yield
    finally:
        _APPROVED_POLICY_GATED_DECISION.reset(token)


def current_approved_policy_gated_decision() -> str | None:
    """Return the active human-approved command decision ID for policy-gated resume, if any."""
    return _APPROVED_POLICY_GATED_DECISION.get()


@contextmanager
def policy_gated_write_scope(
    workspace_root: Path, *, policy_path: Path | None = None
) -> Iterator[None]:
    """Block assistant writes to `.toas/` state/policy/transcripts (allowing `.toas/scratch`)."""
    root = workspace_root.resolve()
    state_dir = (root / ".toas").resolve()
    scope = _PolicyGatedWriteScope(
        state_dir=state_dir,
        scratch_dir=(state_dir / "scratch").resolve(),
        policy_path=policy_path.resolve() if policy_path is not None else None,
    )
    token = _POLICY_GATED_SCOPE.set(scope)
    try:
        yield
    finally:
        _POLICY_GATED_SCOPE.reset(token)


def check_delegated_write_path(path: Path) -> Path:
    resolved = path.resolve()
    protected = _ACTIVE_WORKER.get()
    if protected is not None and (
        resolved.name in {"events.jsonl", "session.md"} or resolved in protected
    ):
        raise RuntimeError("delegated worker cannot modify parent session or history")
    scope = _POLICY_GATED_SCOPE.get()
    if scope is not None:
        in_scratch = resolved == scope.scratch_dir or scope.scratch_dir in resolved.parents
        in_state = resolved == scope.state_dir or scope.state_dir in resolved.parents
        if (in_state and not in_scratch) or (
            scope.policy_path is not None and resolved == scope.policy_path
        ):
            raise RuntimeError(
                "policy-gated execution cannot modify .toas state, policy, or transcript files"
            )
    return path


def delegated_worker_active() -> bool:
    return _ACTIVE_WORKER.get() is not None
