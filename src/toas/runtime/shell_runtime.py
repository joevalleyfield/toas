"""Effective shell selection for an operator step or standalone tool call."""

import shutil
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from ..config import config_from_discovered_paths
from .environment_policy import (
    current_environment_overrides,
    current_environment_policy,
    policy_changes_path,
)

_SHELL_RUNTIME: ContextVar[tuple[str, ...] | None] = ContextVar("shell_runtime", default=None)


@contextmanager
def active_shell_runtime(runtime: tuple[str, ...]):
    token = _SHELL_RUNTIME.set(runtime)
    try:
        yield
    finally:
        _SHELL_RUNTIME.reset(token)


def configured_shell_runtime(workdir: Path) -> tuple[str, ...]:
    selected = _SHELL_RUNTIME.get()
    if selected is not None:
        return selected
    configured = config_from_discovered_paths(workdir=workdir).runtime.shell_runtime
    if not isinstance(configured, (tuple, list)) or not all(
        isinstance(part, str) and part for part in configured
    ):
        raise RuntimeError(
            "runtime.shell_runtime must be an argv list (empty selects automatic discovery)"
        )
    return tuple(configured)


def _shell_runtime(runtime: list[str] | None, workdir: Path | None) -> list[str]:
    if runtime is None:
        return list(configured_shell_runtime(workdir or Path.cwd()))
    if (
        not isinstance(runtime, list)
        or not runtime
        or not all(isinstance(part, str) and part for part in runtime)
    ):
        raise RuntimeError("shell runtime must be a non-empty list[str]")
    return runtime


def shell_launcher_argv(
    command: str,
    *,
    runtime: list[str] | None = None,
    workdir: Path | None = None,
    session_path_override: bool = False,
) -> list[str]:
    configured = _shell_runtime(runtime, workdir)
    if configured:
        return [*configured, command]
    # Login profiles can reset a session's explicit PATH before the script starts.
    overrides = current_environment_overrides() or {}
    has_override_path = any(key.casefold() == "path" for key in overrides)
    mode = (
        "-c"
        if session_path_override
        or has_override_path
        or policy_changes_path(current_environment_policy())
        else "-lc"
    )
    if sys.platform.startswith("win"):
        bash = shutil.which("bash")
        # System32 bash.exe launches WSL, not a native Windows POSIX shell.
        if bash and not bash.replace("\\", "/").lower().endswith("/system32/bash.exe"):
            return ["bash", mode, command]
        if shutil.which("sh"):
            return ["sh", mode, command]
        git = shutil.which("git")
        if git:
            git_bash = Path(git).parent.parent / "bin" / "bash.exe"
            if git_bash.is_file():
                return [str(git_bash), mode, command]
        return ["cmd.exe", "/d", "/s", "/c", command]
    return ["sh", mode, command]


def shell_file_launcher_argv(
    script_path: Path, *, runtime: list[str] | None = None, workdir: Path | None = None
) -> list[str]:
    configured = _shell_runtime(runtime, workdir)
    if configured:
        base = (
            configured[:-1]
            if runtime is None and len(configured) > 1 and configured[-1] in {"-c", "-lc"}
            else configured
        )
        return [*base, str(script_path)]
    return ["sh", str(script_path)]
