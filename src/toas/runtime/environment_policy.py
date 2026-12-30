from __future__ import annotations

import os
import shutil
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from dataclasses import dataclass
from pathlib import Path

from .platform_paths import msys_drive_to_windows


@dataclass(frozen=True)
class EnvironmentProfile:
    name: str
    variables: tuple[tuple[str, str], ...] = ()
    path_prepend: tuple[str, ...] = ()
    path_append: tuple[str, ...] = ()


class SessionOverrides(dict[str, str | None]):
    """Session modifiers with additive PATH edits evaluated against the launch's lower layers."""

    def __init__(self) -> None:
        super().__init__()
        self.path_edits: list[EnvironmentProfile] = []

    def for_launch(self, lower: dict[str, str]) -> dict[str, str | None]:
        overrides = dict(self)
        if self.path_edits:
            path = lower.get("PATH", "")
            for edit in self.path_edits:
                path = compose_path(path, edit)
            overrides["PATH"] = path
        return overrides


@dataclass(frozen=True)
class RuntimeEnvironmentBinding:
    selector: str
    profile: str
    mode: str = "merge"


@dataclass(frozen=True)
class EnvironmentPolicy:
    mode: str = "inherit"
    profiles: tuple[EnvironmentProfile, ...] = ()
    bindings: tuple[RuntimeEnvironmentBinding, ...] = ()


_ACTIVE_POLICY: ContextVar[EnvironmentPolicy | None] = ContextVar(
    "toas_environment_policy", default=None
)
_ACTIVE_OVERRIDES: ContextVar[dict[str, str | None] | None] = ContextVar(
    "toas_environment_overrides", default=None
)
_ACTIVE_PROVENANCE_ENV: ContextVar[dict[str, str] | None] = ContextVar(
    "toas_provenance_env", default=None
)
_STREAM_STDOUT: ContextVar[bool] = ContextVar("toas_stream_stdout", default=False)


@contextmanager
def active_environment_policy(policy: EnvironmentPolicy | None):
    token = _ACTIVE_POLICY.set(policy)
    try:
        yield
    finally:
        _ACTIVE_POLICY.reset(token)


def current_environment_policy() -> EnvironmentPolicy | None:
    return _ACTIVE_POLICY.get()


@contextmanager
def active_environment_overrides(overrides: dict[str, str | None] | None):
    """Apply transcript/process environment modifiers to nested subprocesses."""
    token = _ACTIVE_OVERRIDES.set(copy(overrides) if overrides else None)
    try:
        yield
    finally:
        _ACTIVE_OVERRIDES.reset(token)


def current_environment_overrides() -> dict[str, str | None] | None:
    return _ACTIVE_OVERRIDES.get()


@contextmanager
def active_provenance_env(values: dict[str, str] | None):
    """Export calling-turn provenance coordinates to nested subprocesses."""
    token = _ACTIVE_PROVENANCE_ENV.set(dict(values) if values else None)
    try:
        yield
    finally:
        _ACTIVE_PROVENANCE_ENV.reset(token)


def current_provenance_env() -> dict[str, str] | None:
    return _ACTIVE_PROVENANCE_ENV.get()


@contextmanager
def active_stream_stdout(enabled: bool):
    """Set the in-process subprocess streaming flag for the dispatch scope.

    This is a process-internal transport signal. It must never be placed in
    the child process environment; use it to choose the subprocess capture
    strategy only.
    """
    token = _STREAM_STDOUT.set(bool(enabled))
    try:
        yield
    finally:
        _STREAM_STDOUT.reset(token)


def current_stream_stdout() -> bool:
    return _STREAM_STDOUT.get()


def resolve_executable(argv0: str, *, env: dict[str, str], cwd: Path | None = None) -> str:
    """Resolve the outer executable using the effective PATH and child cwd."""
    if sys.platform == "win32":
        argv0 = msys_drive_to_windows(argv0)
    if not argv0 or os.path.dirname(argv0):
        return str(cwd / argv0) if argv0 and cwd is not None else argv0
    if cwd is None:
        return shutil.which(argv0, path=env.get("PATH")) or argv0
    path = os.pathsep.join(str(cwd / entry) for entry in os.get_exec_path(env))
    resolved = shutil.which(argv0, path=path)
    return str(Path.cwd() / resolved) if resolved is not None else argv0


def _selector_matches(selector: str, executable: str) -> tuple[int, str]:
    normalized = os.path.normcase(os.path.normpath(executable))
    selector = selector.strip()
    if selector.startswith("exact:"):
        wanted = os.path.normcase(os.path.normpath(selector[6:]))
        return (2, selector) if wanted == normalized else (0, "")
    family = PathStem(executable)
    wanted = selector.removeprefix("family:").lower()
    return (1, selector) if wanted == family else (0, "")


def PathStem(path: str) -> str:
    name = os.path.basename(path).lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name


def compose_path(path: str, profile: EnvironmentProfile) -> str:
    entries = path.split(os.pathsep) if path else []
    return os.pathsep.join(
        _deduplicate_path(
            [*profile.path_prepend, *entries, *profile.path_append],
            windows=os.name == "nt" or sys.platform.startswith("win"),
        )
    )


def _deduplicate_path(entries: list[str], *, windows: bool) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for entry in entries:
        key = entry.casefold() if windows else entry
        if key not in seen:
            seen.add(key)
            result.append(entry)
    return result


def apply_environment_policy(
    env: dict[str, str],
    argv: list[str],
    *,
    policy: EnvironmentPolicy | None = None,
    cwd: Path | None = None,
) -> tuple[list[str], dict[str, str]]:
    from .delegation_guard import delegated_worker_active

    policy = policy or current_environment_policy()
    effective = dict(env)
    resolved = resolve_executable(argv[0], env=effective, cwd=cwd)
    if policy is None:
        if delegated_worker_active():
            effective["TOAS_DELEGATED_WORKER"] = "1"
        return [resolved, *argv[1:]], effective

    selected: RuntimeEnvironmentBinding | None = None
    selected_rank = 0
    for binding in policy.bindings:
        rank, _ = _selector_matches(binding.selector, resolved)
        if rank > selected_rank:
            selected = binding
            selected_rank = rank

    profile = None
    mode = policy.mode
    if selected is not None:
        mode = selected.mode
        profile = next((item for item in policy.profiles if item.name == selected.profile), None)
    if mode not in {"inherit", "replace", "merge"}:
        raise RuntimeError(f"invalid environment mode: {mode}")
    if mode == "replace":
        effective = {}
    if profile is not None:
        effective.update(dict(profile.variables))
        effective["PATH"] = compose_path(effective.get("PATH", ""), profile)
    if cwd is not None and not os.path.isabs(resolved):
        resolved = resolve_executable(resolved, env=effective, cwd=cwd)
    if delegated_worker_active():
        effective["TOAS_DELEGATED_WORKER"] = "1"
    return [resolved, *argv[1:]], effective
