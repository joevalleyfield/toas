from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from dataclasses import dataclass
from pathlib import Path

from .platform_paths import msys_drive_to_windows

_VALID_MODES = frozenset({"inherit", "replace", "merge"})


def is_windows_env() -> bool:
    """Return True when executing with Windows environment-key/PATH semantics."""
    return getattr(os, "name", "") == "nt" or sys.platform.startswith("win")


def get_env_value(target: Mapping[str, str | None], key: str, *, windows: bool) -> str | None:
    """Read an environment variable, matching case-insensitively on Windows."""
    if not windows:
        return target.get(key)
    wanted = key.casefold()
    for name, value in target.items():
        if name.casefold() == wanted:
            return value
    return None


def set_env_value(target: dict[str, str], key: str, value: str | None, *, windows: bool) -> None:
    """Set or unset one environment variable, normalizing PATH and case on Windows."""
    if windows:
        if key.casefold() == "path":
            key = "PATH"
        for existing in [name for name in target if name.casefold() == key.casefold()]:
            del target[existing]
    else:
        target.pop(key, None)
    if value is not None:
        target[key] = value


def apply_env_overrides(
    target: dict[str, str],
    overrides: Mapping[str, str | None] | None,
    *,
    windows: bool | None = None,
) -> None:
    """Apply variable overrides (including SessionOverrides PATH edits) onto target."""
    if not overrides:
        return
    win = is_windows_env() if windows is None else windows
    resolved = (
        overrides.for_launch(target) if isinstance(overrides, SessionOverrides) else overrides
    )
    for key, value in resolved.items():
        set_env_value(target, key, value, windows=win)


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
        self.actions: dict[str, tuple[str, ...]] = {}

    def for_launch(self, lower: Mapping[str, str]) -> dict[str, str | None]:
        overrides = dict(self)
        if self.path_edits:
            path = get_env_value(lower, "PATH", windows=is_windows_env()) or ""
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
    active: tuple[str, ...] = ()

    @property
    def applies_session_overrides(self) -> bool:
        return self.mode != "replace"

    def selected_profiles(self) -> list[EnvironmentProfile]:
        profiles = {item.name: item for item in self.profiles}
        selected = []
        for name in self.active:
            if name not in profiles:
                raise RuntimeError(f"unknown environment profile: {name}")
            selected.append(profiles[name])
        return selected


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
    path_val = get_env_value(env, "PATH", windows=is_windows_env())
    if cwd is None:
        return shutil.which(argv0, path=path_val) or argv0
    path = os.pathsep.join(str(cwd / entry) for entry in os.get_exec_path(env))
    resolved = shutil.which(argv0, path=path)
    return str(Path.cwd() / resolved) if resolved is not None else argv0


def _selector_matches(selector: str, executable: str) -> tuple[int, str]:
    normalized = os.path.normcase(os.path.normpath(executable))
    selector = selector.strip()
    if selector.startswith("exact:"):
        target = selector[6:]
        if sys.platform.startswith("win"):
            target = msys_drive_to_windows(target)
        wanted = os.path.normcase(os.path.normpath(target))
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
    normalize_msys = sys.platform.startswith("win")
    prepend = (
        [msys_drive_to_windows(p) for p in profile.path_prepend]
        if normalize_msys
        else list(profile.path_prepend)
    )
    append = (
        [msys_drive_to_windows(p) for p in profile.path_append]
        if normalize_msys
        else list(profile.path_append)
    )
    return os.pathsep.join(
        _deduplicate_path([*prepend, *entries, *append], windows=is_windows_env())
    )


def _deduplicate_path(entries: list[str], *, windows: bool) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for entry in entries:
        key = entry.replace("/", "\\").casefold() if windows else entry
        if key not in seen:
            seen.add(key)
            result.append(entry)
    return result


def apply_profile(target: dict[str, str], profile: EnvironmentProfile, *, windows: bool) -> None:
    """Apply a profile's variables and PATH adjustments onto target."""
    for key, value in profile.variables:
        set_env_value(target, key, value, windows=windows)
    current_path = get_env_value(target, "PATH", windows=windows) or ""
    set_env_value(target, "PATH", compose_path(current_path, profile), windows=windows)


def _profile_changes_path(profile: EnvironmentProfile) -> bool:
    return bool(
        profile.path_prepend
        or profile.path_append
        or any(key.casefold() == "path" for key, _ in profile.variables)
    )


def policy_changes_path(
    policy: EnvironmentPolicy | None, *, shell_names: tuple[str, ...] = ("sh", "bash")
) -> bool:
    """Return True when active profiles, mode=replace, or shell bindings modify PATH."""
    if policy is None:
        return False
    if policy.mode == "replace":
        return True
    profiles = {p.name: p for p in policy.profiles}
    for name in policy.active:
        profile = profiles.get(name)
        if profile is not None and _profile_changes_path(profile):
            return True
    for binding in policy.bindings:
        if any(_selector_matches(binding.selector, name)[0] > 0 for name in shell_names):
            profile = profiles.get(binding.profile)
            if binding.mode == "replace" or (
                profile is not None and _profile_changes_path(profile)
            ):
                return True
    return False


def binding_selector_key(selector: str) -> tuple[str, str]:
    """Normalize a RuntimeEnvironmentBinding selector for deduplication and matching."""
    stripped = selector.strip()
    if stripped.startswith("exact:"):
        target = stripped[6:]
        if sys.platform.startswith("win"):
            target = msys_drive_to_windows(target)
        return ("exact", os.path.normcase(os.path.normpath(target)))
    return ("family", stripped.removeprefix("family:").lower())


def _matching_bindings(
    bindings: tuple[RuntimeEnvironmentBinding, ...], resolved: str
) -> list[RuntimeEnvironmentBinding]:
    families: dict[tuple[str, str], RuntimeEnvironmentBinding] = {}
    exacts: dict[tuple[str, str], RuntimeEnvironmentBinding] = {}
    for binding in bindings:
        rank, _ = _selector_matches(binding.selector, resolved)
        if rank == 1:
            families[binding_selector_key(binding.selector)] = binding
        elif rank == 2:
            exacts[binding_selector_key(binding.selector)] = binding
    return [*families.values(), *exacts.values()]


def _apply_bindings(
    effective: dict[str, str],
    bindings: list[RuntimeEnvironmentBinding],
    profiles_by_name: dict[str, EnvironmentProfile],
    *,
    windows: bool,
) -> dict[str, str]:
    for binding in bindings:
        if binding.mode not in _VALID_MODES:
            raise RuntimeError(f"invalid environment mode: {binding.mode}")
        if binding.mode == "replace":
            effective = {}
        profile = profiles_by_name.get(binding.profile)
        if profile is not None:
            apply_profile(effective, profile, windows=windows)
    return effective


def apply_environment_policy(
    env: dict[str, str],
    argv: list[str],
    *,
    policy: EnvironmentPolicy | None = None,
    cwd: Path | None = None,
    session_overrides: Mapping[str, str | None] | None = None,
    applied_bindings: list[RuntimeEnvironmentBinding] | None = None,
) -> tuple[list[str], dict[str, str]]:
    from .delegation_guard import delegated_worker_active

    policy = policy or current_environment_policy()
    windows = is_windows_env()
    effective = dict(env)
    if policy is None:
        apply_env_overrides(effective, session_overrides, windows=windows)
        resolved = resolve_executable(argv[0], env=effective, cwd=cwd)
        if delegated_worker_active():
            effective["TOAS_DELEGATED_WORKER"] = "1"
        return [resolved, *argv[1:]], effective

    if policy.mode not in _VALID_MODES:
        raise RuntimeError(f"invalid environment mode: {policy.mode}")
    if policy.mode == "replace":
        effective = {}

    for profile in policy.selected_profiles():
        apply_profile(effective, profile, windows=windows)

    if policy.applies_session_overrides:
        apply_env_overrides(effective, session_overrides, windows=windows)

    resolved = resolve_executable(argv[0], env=effective, cwd=cwd)
    bindings = _matching_bindings(policy.bindings, resolved)
    profiles_by_name = {item.name: item for item in policy.profiles}
    effective = _apply_bindings(effective, bindings, profiles_by_name, windows=windows)
    if applied_bindings is not None:
        applied_bindings.extend(bindings)

    if cwd is not None and not os.path.isabs(resolved):
        resolved = resolve_executable(resolved, env=effective, cwd=cwd)
    if delegated_worker_active():
        effective["TOAS_DELEGATED_WORKER"] = "1"
    return [resolved, *argv[1:]], effective
