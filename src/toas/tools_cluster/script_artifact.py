"""Plan an artifact path before authorization and write it only after approval."""
from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .shell_ops import PreparedLaunch, ScriptLaunchAuthorizer, prepare_launch


def _choose_script_path(target: Path) -> Path:
    if "###" not in target.name:
        return target
    prefix, suffix = target.name.split("###", 1)
    return target.with_name(f"{prefix}{secrets.token_hex(8)}{suffix}")


def prepare_script_launch(
    runtime: list[str],
    *,
    target: Path,
    cwd: Path,
    script: str,
    stdin: str | None,
    authorize_launch: ScriptLaunchAuthorizer | None,
) -> tuple[Path, list[str] | PreparedLaunch]:
    path = _choose_script_path(target)
    argv = [*runtime, str(path)]
    if authorize_launch is None:
        return path, argv
    launch = prepare_launch(argv, cwd=cwd)
    authorize_launch(launch, script, stdin)
    return path, launch


@contextmanager
def script_artifact(
    path: Path,
    *,
    target: Path,
    script: str,
    persist: bool,
    overwrite: bool,
) -> Iterator[None]:
    if path != target:
        # Reserve the preauthorized random name exclusively, with the same
        # permissions as a tempfile. Never use a different path on collision.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        handle = os.fdopen(fd, "w", encoding="utf-8")
    else:
        handle = path.open("w" if overwrite else "x", encoding="utf-8")
    try:
        with handle:
            handle.write(script)
        yield
    finally:
        if not persist:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
