from __future__ import annotations

import os
import shlex
from collections.abc import Callable
from pathlib import Path


def split_search_path_tokens(path_arg: str) -> list[str]:
    try:
        tokens = shlex.split(path_arg, posix=False)
    except ValueError:
        return [path_arg]
    cleaned: list[str] = []
    for token in tokens:
        if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
            token = token[1:-1]
        if token:
            cleaned.append(token)
    return cleaned or [path_arg]


def resolve_search_paths(
    path_arg: object,
    *,
    workspace_path_fn: Callable[[str], Path],
) -> list[Path]:
    if isinstance(path_arg, list):
        if not path_arg or not all(isinstance(item, str) and item for item in path_arg):
            raise RuntimeError("invalid arguments for tool search: path must be a string")
        return [workspace_path_fn(item) for item in path_arg]
    if not isinstance(path_arg, str):
        raise RuntimeError("invalid arguments for tool search: path must be a string")
    single = workspace_path_fn(path_arg)
    if single.exists():
        return [single]
    tokens = split_search_path_tokens(path_arg)
    if len(tokens) > 1:
        resolved = [workspace_path_fn(token) for token in tokens]
        if all(path.exists() for path in resolved):
            return resolved
    return [single]


def adapt_search_path_arg(raw_path: object, *, base: Path) -> str | list[str] | None:
    if not (
        isinstance(raw_path, str)
        or (isinstance(raw_path, list) and raw_path and all(isinstance(item, str) and item for item in raw_path))
    ):
        return None
    resolved = resolve_search_paths(
        raw_path,
        workspace_path_fn=lambda p: (
            Path(p).expanduser().resolve()
            if Path(p).expanduser().is_absolute()
            else (base / Path(p).expanduser()).resolve()
        ),
    )
    return str(resolved[0]) if len(resolved) == 1 else [str(path) for path in resolved]


def collect_search_candidates(paths: list[Path]) -> list[Path]:
    candidates: set[Path] = set()
    for path in paths:
        if path.is_file():
            candidates.add(path)
        elif path.is_dir():
            candidates.update(candidate for candidate in path.rglob("*") if candidate.is_file())
    return sorted(candidates)


def search_render_base(result: dict) -> str | None:
    raw = result.get("paths") if isinstance(result.get("paths"), list) else result.get("path", ".")
    if isinstance(raw, list):
        str_paths = [p for p in raw if isinstance(p, str) and p]
        try:
            return os.path.commonpath(str_paths) if str_paths else None
        except ValueError:
            return None
    return raw if isinstance(raw, str) else None
