from __future__ import annotations

import os
import posixpath
import re
import shlex
from collections.abc import Callable
from pathlib import Path

_READ_FILE_SUMMARY_RANGE_RE = re.compile(
    r"^([0-9]+)(?:-([0-9]+))?(?: \(0 lines; file has [0-9]+ lines\))?\Z"
)


def is_abs_path_text(raw_path: str) -> bool:
    return raw_path.startswith("/") or (len(raw_path) >= 2 and raw_path[1] == ":")


def normalize_workspace_path(
    raw_path: str,
    *,
    resolved_path: Path | None = None,
    cwd: str | Path | None = None,
    workspace_root: Path | None = None,
) -> str:
    """Return a clean workspace-relative POSIX path when inside workspace_root."""
    slash_path = raw_path.replace("\\", "/")
    is_abs = is_abs_path_text(slash_path)
    candidate: Path | None = resolved_path
    if candidate is None:
        if is_abs:
            candidate = Path(raw_path)
        elif cwd is not None:
            candidate = Path(cwd) / raw_path
    effective_root = (
        workspace_root
        if workspace_root is not None
        else (Path.cwd() if (candidate is not None and (is_abs or cwd is not None)) else None)
    )
    if candidate is not None and effective_root is not None:
        try:
            return candidate.resolve().relative_to(effective_root.resolve()).as_posix()
        except (OSError, ValueError):
            pass
    if is_abs or slash_path.startswith("~"):
        return slash_path
    return posixpath.normpath(slash_path)


def parse_read_file_summary_bounds(summary: str, raw_path: str) -> tuple[int | None, int | None]:
    """Extract (line_start, line_end) from a legacy read_file summary string."""
    if summary == raw_path:
        return None, None
    if summary.startswith(f"{raw_path}:"):
        match = _READ_FILE_SUMMARY_RANGE_RE.fullmatch(summary[len(raw_path) + 1 :])
    else:
        match = re.search(
            r":([0-9]+)(?:-([0-9]+))?(?: \(0 lines; file has [0-9]+ lines\))?\Z", summary
        )
    if match is None:
        return None, None
    return int(match.group(1)), (int(match.group(2)) if match.group(2) is not None else None)


def resolve_read_file_display(
    result: dict, *, workspace_root: Path | None = None
) -> tuple[str, str, int | None, int | None]:
    """Return (clean_path, status_summary, line_start, line_end) for a read_file result."""
    raw_path = str(result["path"])
    clean_path = normalize_workspace_path(raw_path, workspace_root=workspace_root)
    line_start, line_end = result.get("line_start"), result.get("line_end")
    summary = result.get("summary")
    if line_start is None and line_end is None and isinstance(summary, str):
        line_start, line_end = parse_read_file_summary_bounds(summary, raw_path)
    if isinstance(summary, str) and (summary == raw_path or summary.startswith(f"{raw_path}:")):
        status_summary = f"{clean_path}{summary[len(raw_path) :]}"
    else:
        status_summary = summary if isinstance(summary, str) and summary else clean_path
    return clean_path, status_summary, line_start, line_end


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
        or (
            isinstance(raw_path, list)
            and raw_path
            and all(isinstance(item, str) and item for item in raw_path)
        )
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
