"""Active delegation authority shared by tool paths and subprocess launches."""
from contextvars import ContextVar
from pathlib import Path

_ACTIVE_WORKER: ContextVar[tuple[Path, ...] | None] = ContextVar("delegated_worker", default=None)


def check_delegated_write_path(path: Path) -> Path:
    protected = _ACTIVE_WORKER.get()
    if protected is not None and (path.name in {"events.jsonl", "session.md"} or path in protected):
        raise RuntimeError("delegated worker cannot modify parent session or history")
    return path


def delegated_worker_active() -> bool:
    return _ACTIVE_WORKER.get() is not None


