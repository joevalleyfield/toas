from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ..runtime.rendering_edges import apply_newline_style, detect_newline_style
from .apply_patch_matching import PatchContextMismatch, apply_update_change_chunks
from .apply_patch_syntax import parse_apply_patch_hunks, render_apply_patch_hunks
from .file_write_edges import write_text_with_tool_newline_policy

__all__ = [
    "ApplyPatchExecutionError",
    "PatchContextMismatch",
    "parse_apply_patch_hunks",
    "render_apply_patch_hunks",
    "run_apply_patch",
]


class ApplyPatchExecutionError(RuntimeError):
    """Structured execution failure raised when applying a patch hunk fails."""

    def __init__(
        self,
        message: str,
        *,
        applied_hunks: list[dict] | None = None,
        failed_hunk: dict | None = None,
        skipped_hunks: list[dict] | None = None,
        files_touched: list[str] | None = None,
        unapplied_patch: str | None = None,
    ) -> None:
        super().__init__(message)
        self.applied_hunks = applied_hunks if applied_hunks is not None else []
        self.failed_hunk = failed_hunk
        self.skipped_hunks = skipped_hunks if skipped_hunks is not None else []
        self.files_touched = files_touched if files_touched is not None else []
        self.unapplied_patch = unapplied_patch


class _PatchStore(Protocol):
    def exists(self, path: Path) -> bool: ...
    def is_existing_dir(self, path: Path) -> bool: ...
    def read_text(self, path: Path) -> str | None: ...
    def write_text(self, path: Path, text: str, newline_policy: str) -> None: ...
    def delete(self, path: Path) -> None: ...
    def commit(self) -> None: ...


def _read_disk_text(path: Path) -> str | None:
    if not path.is_file():
        return None
    with path.open(encoding="utf-8", newline="") as handle:
        return handle.read()


class _StagedPatchStore:
    def __init__(self) -> None:
        self._file_state: dict[Path, str | None] = {}
        self._planned_actions: list[tuple[str, Path, str, str]] = []

    def exists(self, path: Path) -> bool:
        if path in self._file_state:
            return self._file_state[path] is not None
        return path.exists()

    def is_existing_dir(self, path: Path) -> bool:
        return path not in self._file_state and path.is_dir()

    def read_text(self, path: Path) -> str | None:
        if path in self._file_state:
            return self._file_state[path]
        content = _read_disk_text(path)
        if content is not None:
            self._file_state[path] = content
        return content

    def write_text(self, path: Path, text: str, newline_policy: str) -> None:
        self._file_state[path] = apply_newline_style(
            text, "\r\n" if newline_policy == "crlf" else "\n"
        )
        self._planned_actions.append(("write", path, text, newline_policy))

    def delete(self, path: Path) -> None:
        self._file_state[path] = None
        self._planned_actions.append(("delete", path, "", ""))

    def commit(self) -> None:
        for action, path, text, newline_policy in self._planned_actions:
            if action == "delete":
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                write_text_with_tool_newline_policy(
                    path=path,
                    text=text,
                    newline_style_policy=newline_policy,
                )


class _DirectPatchStore:
    def exists(self, path: Path) -> bool:
        return path.exists()

    def is_existing_dir(self, path: Path) -> bool:
        return path.is_dir()

    def read_text(self, path: Path) -> str | None:
        return _read_disk_text(path)

    def write_text(self, path: Path, text: str, newline_policy: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_with_tool_newline_policy(
            path=path,
            text=text,
            newline_style_policy=newline_policy,
        )

    def delete(self, path: Path) -> None:
        path.unlink()

    def commit(self) -> None:
        return None


@dataclass
class _PatchExecutionState:
    patch: str
    hunks: list[dict]
    atomic: bool
    applied_hunks: list[dict] = field(default_factory=list)
    touched: list[str] = field(default_factory=list)


def _resolve_atomic_flag(args: dict, config: object) -> bool:
    if "atomic" not in args:
        return bool(getattr(getattr(config, "tool_writes", None), "patch_atomic", True))
    raw_atomic = args["atomic"]
    if isinstance(raw_atomic, str):
        return raw_atomic.lower() not in {"false", "0", "no"}
    return bool(raw_atomic)


def _execution_error(
    state: _PatchExecutionState,
    index: int,
    error_text: str,
    *,
    missing_path: bool = False,
) -> ApplyPatchExecutionError:
    total_hunks = len(state.hunks)
    path_arg = state.hunks[index].get("path")
    skipped = [
        {"index": j + 1, "path": state.hunks[j].get("path", "")}
        for j in range(index + 1, total_hunks)
    ]
    failed_hunk = {
        "index": index + 1,
        "path": path_arg or "" if missing_path else path_arg,
        "error": error_text,
    }
    if state.atomic:
        message = (
            f"tool apply_patch failed at hunk {index + 1}/{total_hunks}: invalid apply_patch hunk: missing file path"
            if missing_path
            else f"tool apply_patch failed at hunk {index + 1}/{total_hunks} ({path_arg}): {error_text}"
        )
        return ApplyPatchExecutionError(
            message,
            failed_hunk=failed_hunk,
            skipped_hunks=skipped,
            unapplied_patch=state.patch,
        )

    unique_touched = list(dict.fromkeys(state.touched))
    if missing_path:
        message = (
            f"tool apply_patch non-atomic failed at hunk {index + 1}/{total_hunks}: "
            "invalid apply_patch hunk: missing file path"
        )
    else:
        applied_summary = (
            f"{len(state.applied_hunks)} hunk(s) applied "
            f"({', '.join(unique_touched) if unique_touched else 'none'})"
        )
        message = (
            f"tool apply_patch non-atomic execution failed at hunk {index + 1}/{total_hunks} "
            f"({path_arg}): {error_text}\n"
            f"{applied_summary}; {len(skipped)} hunk(s) skipped."
        )
    return ApplyPatchExecutionError(
        message,
        applied_hunks=state.applied_hunks,
        failed_hunk=failed_hunk,
        skipped_hunks=skipped,
        files_touched=unique_touched,
        unapplied_patch=render_apply_patch_hunks(state.hunks[index:]),
    )


def _apply_add_hunk(
    path: Path,
    path_arg: str,
    lines: list[str],
    *,
    store: _PatchStore,
    newline_style_policy: str,
) -> list[str]:
    if store.exists(path):
        raise RuntimeError(f"tool apply_patch add failed: file already exists: {path_arg}")
    content = "\n".join(lines)
    if lines and not content.endswith("\n"):
        content += "\n"
    store.write_text(path, content, newline_style_policy)
    return [path_arg]


def _apply_delete_hunk(path: Path, path_arg: str, store: _PatchStore) -> list[str]:
    if not store.exists(path):
        raise RuntimeError(f"tool apply_patch delete failed: file does not exist: {path_arg}")
    if store.is_existing_dir(path):
        raise RuntimeError(f"tool apply_patch delete failed: path is a directory: {path_arg}")
    store.delete(path)
    return [path_arg]


def _apply_update_hunk(
    path: Path,
    hunk: dict,
    *,
    store: _PatchStore,
    workspace_path_fn: Callable[[str], Path],
    newline_style_policy: str,
    patch: str,
) -> list[str]:
    path_arg = hunk["path"]
    content = store.read_text(path)
    if content is None:
        raise RuntimeError(f"tool apply_patch update failed: file does not exist: {path_arg}")
    updated_lines = apply_update_change_chunks(content, hunk["change_chunks"], path_arg, patch)
    updated = "\n".join(updated_lines)
    if content.endswith(("\n", "\r")):
        updated += "\n"
    write_policy = newline_style_policy
    if write_policy == "auto":
        write_policy = "crlf" if detect_newline_style(content) == "\r\n" else "lf"
    move_to = hunk.get("move_to")
    if isinstance(move_to, str) and move_to:
        target = workspace_path_fn(move_to)
        if store.exists(target):
            raise RuntimeError(f"tool apply_patch move failed: target exists: {move_to}")
        store.delete(path)
        store.write_text(target, updated, write_policy)
        return [path_arg, move_to]
    store.write_text(path, updated, write_policy)
    return [path_arg]


def _apply_hunk(
    hunk: dict,
    *,
    store: _PatchStore,
    workspace_path_fn: Callable[[str], Path],
    newline_style_policy: str,
    patch: str,
) -> list[str]:
    kind = hunk["kind"]
    path_arg = hunk["path"]
    path = workspace_path_fn(path_arg)
    if kind == "add":
        return _apply_add_hunk(
            path,
            path_arg,
            hunk["lines"],
            store=store,
            newline_style_policy=newline_style_policy,
        )
    if kind == "delete":
        return _apply_delete_hunk(path, path_arg, store)
    if kind == "update":
        return _apply_update_hunk(
            path,
            hunk,
            store=store,
            workspace_path_fn=workspace_path_fn,
            newline_style_policy=newline_style_policy,
            patch=patch,
        )
    raise RuntimeError(f"invalid apply_patch hunk kind: {kind}")


def run_apply_patch(args: dict, *, workspace_path_fn: Callable[[str], Path]) -> dict:
    """Validate, apply, and report an apply_patch tool invocation."""
    patch = args.get("patch")
    if not isinstance(patch, str) or not patch.strip():
        raise RuntimeError(
            "invalid arguments for tool apply_patch: patch must be a non-empty string"
        )

    config = importlib.import_module("toas.tools")._workspace_config()
    newline_style_policy = config.tool_writes.newline_style
    atomic = _resolve_atomic_flag(args, config)
    hunks = parse_apply_patch_hunks(patch)
    store: _PatchStore = _StagedPatchStore() if atomic else _DirectPatchStore()
    state = _PatchExecutionState(patch=patch, hunks=hunks, atomic=atomic)

    for index, hunk in enumerate(hunks):
        path_arg = hunk.get("path")
        if not isinstance(path_arg, str) or not path_arg:
            raise _execution_error(state, index, "missing file path", missing_path=True)
        try:
            state.touched.extend(
                _apply_hunk(
                    hunk,
                    store=store,
                    workspace_path_fn=workspace_path_fn,
                    newline_style_policy=newline_style_policy,
                    patch=patch,
                )
            )
        except Exception as err:
            raise _execution_error(state, index, str(err)) from None
        state.applied_hunks.append(hunk)

    store.commit()
    unique_touched = list(dict.fromkeys(state.touched))
    return {
        "tool_name": "apply_patch",
        "ok": True,
        "summary": f"applied {len(hunks)} hunk(s) across {len(unique_touched)} file(s)",
        "hunks_applied": len(hunks),
        "files_touched": unique_touched,
        "atomic": atomic,
    }
