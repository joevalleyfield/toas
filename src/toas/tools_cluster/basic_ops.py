from __future__ import annotations

import ast
import fnmatch
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from ..runtime.rendering_edges import apply_newline_style
from ..runtime.session_file_edges import read_text_preserve_newlines
from .file_write_edges import write_text_with_tool_newline_policy
from .spill_ops import parse_spill_spec


def _jj_captures_current_file_text(*, path: Path, workspace_root: Path) -> bool:
    try:
        rel_path = path.resolve().relative_to(workspace_root.resolve())
    except ValueError:
        return False
    try:
        completed = subprocess.run(
            ["jj", "file", "show", "-r", "@", str(rel_path)],
            cwd=str(workspace_root),
            capture_output=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    if completed.returncode != 0:
        return False
    current = path.read_bytes()
    return completed.stdout == current


def _git_head_captures_current_file_text(*, path: Path, workspace_root: Path) -> bool:
    try:
        rel_path = path.resolve().relative_to(workspace_root.resolve())
    except ValueError:
        return False
    try:
        completed = subprocess.run(
            ["git", "show", f"HEAD:{rel_path.as_posix()}"],
            cwd=str(workspace_root),
            capture_output=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    if completed.returncode != 0:
        return False
    current = path.read_bytes()
    return completed.stdout == current


def _existing_file_overwrite_is_safe(*, path: Path, workspace_root: Path | None) -> bool:
    if workspace_root is None:
        return False
    return _jj_captures_current_file_text(path=path, workspace_root=workspace_root) or _git_head_captures_current_file_text(
        path=path,
        workspace_root=workspace_root,
    )


def run_write_file(
    args: dict,
    *,
    workspace_path_fn,
    newline_style_policy: str = "auto",
    workspace_root: Path | None = None,
) -> dict:
    path_arg = args["path"]
    content = args["content"]
    force = args.get("force", False)
    append = args.get("append", False)

    if not isinstance(path_arg, str) or not path_arg:
        raise RuntimeError("invalid arguments for tool write_file: path must be a non-empty string")
    if not isinstance(content, str):
        raise RuntimeError("invalid arguments for tool write_file: content must be a string")
    if not isinstance(force, bool):
        raise RuntimeError("invalid arguments for tool write_file: force must be a bool")
    if not isinstance(append, bool):
        raise RuntimeError("invalid arguments for tool write_file: append must be a bool")
    if force and append:
        raise RuntimeError("invalid arguments for tool write_file: force and append cannot both be true")

    path = workspace_path_fn(path_arg)
    if path.exists() and not path.is_file():
        raise RuntimeError(f"tool write_file requires a file path: {path_arg}")

    mode = "create"
    text_to_write = content
    if append and path.exists():
        existing = read_text_preserve_newlines(path)
        newline = write_text_with_tool_newline_policy(
            path=path,
            text=existing + apply_newline_style(content, "\n"),
            newline_style_policy=newline_style_policy,
        )
        return {
            "tool_name": "write_file",
            "ok": True,
            "summary": f"appended {len(content.encode('utf-8'))} bytes",
            "path": path_arg,
            "bytes_written": len(content.encode("utf-8")),
            "newline_style": "crlf" if newline == "\r\n" else "lf",
            "mode": "append",
        }
    if append:
        mode = "append"
    elif path.exists():
        if force:
            mode = "force_overwrite"
        elif _existing_file_overwrite_is_safe(path=path, workspace_root=workspace_root):
            mode = "safe_overwrite"
        else:
            raise RuntimeError(
                "tool write_file refused to overwrite existing file not captured in repository history; "
                "use append=true for non-destructive writes or force=true to replace it"
            )

    path.parent.mkdir(parents=True, exist_ok=True)
    newline = write_text_with_tool_newline_policy(
        path=path,
        text=text_to_write,
        newline_style_policy=newline_style_policy,
    )
    return {
        "tool_name": "write_file",
        "ok": True,
        "summary": f"wrote {len(content.encode('utf-8'))} bytes",
        "path": path_arg,
        "bytes_written": len(content.encode("utf-8")),
        "newline_style": "crlf" if newline == "\r\n" else "lf",
        "mode": mode,
    }


def run_echo_block(args: dict) -> dict:
    block = args["block"]
    if not isinstance(block, str):
        raise RuntimeError("invalid arguments for tool echo_block: block must be a string")
    lines = block.splitlines()
    leading_ws = [len(line) - len(line.lstrip(" ")) for line in lines if line]
    return {
        "tool_name": "echo_block",
        "ok": True,
        "summary": f"block echo: {len(lines)} lines",
        "line_count": len(lines),
        "leading_spaces": leading_ws,
        "content": block,
    }


def run_read_file(args: dict, *, workspace_path_fn) -> dict:
    normalized_args = dict(args)
    if "line_start" in normalized_args and "start_line" not in normalized_args:
        normalized_args["start_line"] = normalized_args.pop("line_start")
    if "line_end" in normalized_args and "end_line" not in normalized_args:
        normalized_args["end_line"] = normalized_args.pop("line_end")

    allowed_args = {
        "path",
        "start_line",
        "end_line",
        "max_lines",
        "show_line_numbers",
        "threshold_lines",
        "spill_mode",
        "spill",
    }
    unknown_args = sorted(set(normalized_args) - allowed_args)
    if unknown_args:
        raise RuntimeError(
            f"invalid arguments for tool read_file: unknown argument(s): {', '.join(unknown_args)}"
        )

    thresh, mode = parse_spill_spec(
        normalized_args.get("spill"),
        threshold_lines=normalized_args.get("threshold_lines"),
        spill_mode=normalized_args.get("spill_mode"),
        tool_name="read_file",
    )

    path_arg = normalized_args["path"]
    if not isinstance(path_arg, str) or not path_arg:
        raise RuntimeError("invalid arguments for tool read_file: path must be a non-empty string")

    show_line_numbers = normalized_args.get("show_line_numbers", False)
    if not isinstance(show_line_numbers, bool):
        raise RuntimeError("invalid arguments for tool read_file: show_line_numbers must be a bool")

    start_line = normalized_args.get("start_line")
    end_line = normalized_args.get("end_line")
    max_lines = normalized_args.get("max_lines")
    if start_line is not None and not isinstance(start_line, int):
        raise RuntimeError("invalid arguments for tool read_file: start_line must be a positive int")
    if end_line is not None and not isinstance(end_line, int):
        raise RuntimeError("invalid arguments for tool read_file: end_line must be a positive int")
    if max_lines is not None and (isinstance(max_lines, bool) or not isinstance(max_lines, int) or max_lines <= 0):
        raise RuntimeError("invalid arguments for tool read_file: max_lines must be a positive int")
    if start_line is not None and start_line < 1:
        raise RuntimeError("invalid arguments for tool read_file: start_line must be a positive int")
    if end_line is not None and end_line < 1:
        raise RuntimeError("invalid arguments for tool read_file: end_line must be a positive int")
    if start_line is not None and end_line is not None and end_line < start_line:
        raise RuntimeError("invalid arguments for tool read_file: end_line must be >= start_line")

    path = workspace_path_fn(path_arg)
    if not path.is_file():
        raise RuntimeError(f"tool read_file requires a file: {path_arg}")

    with open(path, encoding="utf-8", newline="") as f:
        raw_text = f.read()
    if "\r" in raw_text:
        raw_text = raw_text.replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    lines = raw_text.splitlines(keepends=True)
    total_lines = len(lines)
    if start_line is None and end_line is None and max_lines is None:
        content = "".join(lines)
        summary = path_arg
    else:
        effective_start = 1 if start_line is None else start_line
        max_lines_end = effective_start + max_lines - 1 if max_lines is not None else None
        if max_lines_end is not None and end_line is not None:
            requested_end = min(end_line, max_lines_end)
        elif max_lines_end is not None:
            requested_end = max_lines_end
        else:
            requested_end = end_line
        if effective_start > total_lines:
            content = ""
            if requested_end is not None:
                summary = f"{path_arg}:{effective_start}-{requested_end} (0 lines; file has {total_lines} lines)"
            else:
                summary = f"{path_arg}:{effective_start} (0 lines; file has {total_lines} lines)"
        else:
            effective_end = total_lines if requested_end is None else min(requested_end, total_lines)
            content = "".join(lines[effective_start - 1 : effective_end])
            summary = f"{path_arg}:{effective_start}-{effective_end}"

    display_content = content
    if show_line_numbers:
        display_start = 1 if start_line is None else start_line
        display_content = "".join(
            f"{line_no:>4}: {line}"
            for line_no, line in enumerate(content.splitlines(keepends=True), start=display_start)
        )

    result: dict[str, Any] = {
        "tool_name": "read_file",
        "ok": True,
        "summary": summary,
        "path": path_arg,
        "content": content,
        "display_content": display_content,
        "show_line_numbers": show_line_numbers,
        "max_lines": max_lines,
    }
    if thresh is not None:
        result["threshold_lines"] = thresh
    if mode is not None:
        result["spill_mode"] = mode
    return result


def run_search(args: dict, *, workspace_path_fn) -> dict:
    query = args["query"]
    if not isinstance(query, str) or not query:
        raise RuntimeError("invalid arguments for tool search: query must be a non-empty string")

    path_arg = args.get("path", ".")
    if not isinstance(path_arg, str):
        raise RuntimeError("invalid arguments for tool search: path must be a string")

    limit = args.get("limit", 20)
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0):
        raise RuntimeError("invalid arguments for tool search: limit must be a positive int")
    regex = args.get("regex", False)
    if not isinstance(regex, bool):
        raise RuntimeError("invalid arguments for tool search: regex must be a bool")
    timeout_s = args.get("timeout_s", 5)
    if timeout_s is not None and (not isinstance(timeout_s, int) or timeout_s <= 0):
        raise RuntimeError("invalid arguments for tool search: timeout_s must be a positive int")

    path = workspace_path_fn(path_arg)
    command = ["rg", "-n", "--color=never"]
    if limit is not None:
        command.extend(["--max-count", str(limit)])
    if not regex:
        command.append("-F")
    command.extend([query, str(path)])
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        output = _captured_text(getattr(exc, "stdout", None)).strip()
        stderr = _captured_text(getattr(exc, "stderr", None)).strip()
        matches = [line for line in output.splitlines() if line]
        return {
            "tool_name": "search",
            "ok": False,
            "summary": f"timed out after {timeout_s}s ({len(matches)} partial matches)",
            "error": f"search timed out after {timeout_s}s",
            "failure_kind": "timeout",
            "outcome": "indeterminate",
            "timed_out": True,
            "partial": bool(matches),
            "query": query,
            "regex": regex,
            "path": path_arg,
            "matches": matches,
            "stderr": stderr,
            "content": output,
        }
    except FileNotFoundError:
        matches = _fallback_search_matches(path=path, query=query, regex=regex, limit=limit)
        output = "\n".join(matches)
        return {
            "tool_name": "search",
            "ok": True,
            "summary": f"{len(matches)} matches",
            "query": query,
            "regex": regex,
            "path": path_arg,
            "matches": matches,
            "content": output,
        }
    if completed.returncode not in (0, 1):
        stderr = _captured_text(completed.stderr).strip() or "rg failed"
        if regex:
            raise RuntimeError(
                f"tool search failed: {stderr}\n"
                "hint: query was treated as regex; set regex=false for literal matching"
            )
        raise RuntimeError(f"tool search failed: {stderr}")

    output = _captured_text(completed.stdout).strip()
    matches = [line for line in output.splitlines() if line]
    return {
        "tool_name": "search",
        "ok": True,
        "summary": f"{len(matches)} matches",
        "query": query,
        "regex": regex,
        "path": path_arg,
        "matches": matches,
        "content": output,
    }


def _captured_text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value if isinstance(value, str) else ""


def _fallback_search_matches(*, path: Path, query: str, regex: bool, limit: int | None) -> list[str]:
    pattern: re.Pattern[str] | None = None
    if regex:
        try:
            pattern = re.compile(query)
        except re.error as exc:
            raise RuntimeError(
                f"tool search failed: {exc}\n"
                "hint: query was treated as regex; set regex=false for literal matching"
            ) from exc

    candidates: list[Path]
    if path.is_file():
        candidates = [path]
    elif path.is_dir():
        candidates = [candidate for candidate in path.rglob("*") if candidate.is_file()]
    else:
        return []

    results: list[str] = []
    for candidate in sorted(candidates):
        try:
            content = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line_no, line in enumerate(content.splitlines(), start=1):
            matched = bool(pattern.search(line)) if pattern is not None else query in line
            if matched:
                results.append(f"{candidate}:{line_no}:{line}")
                if limit is not None and len(results) >= limit:
                    return results
    return results


def collect_python_structure(path: Path) -> list[dict]:
    try:
        content = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise RuntimeError(f"failed reading {path}: {exc}") from exc
    try:
        tree = ast.parse(content, filename=str(path))
    except SyntaxError as exc:
        raise SyntaxError(
            f"{path}:{exc.lineno}: {exc.msg}",
            (str(path), exc.lineno or 1, exc.offset or 1, exc.text or ""),
        ) from exc

    entries: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "def"
            start = int(getattr(node, "lineno", 1))
            end = int(getattr(node, "end_lineno", start))
            entries.append(
                {
                    "kind": kind,
                    "name": node.name,
                    "start_line": start,
                    "end_line": end,
                    "path": str(path),
                }
            )
    entries.sort(key=lambda item: (item["path"], item["start_line"], item["name"]))
    return entries


def run_get_structure(args: dict, *, workspace_path_fn) -> dict:
    path_arg = args["path"]
    if not isinstance(path_arg, str) or not path_arg:
        raise RuntimeError("invalid arguments for tool get_structure: path must be a non-empty string")

    path = workspace_path_fn(path_arg)
    if path.is_file():
        if path.suffix != ".py":
            raise RuntimeError(f"tool get_structure currently only supports .py files: {path_arg}")
        structure = collect_python_structure(path)
        return {
            "tool_name": "get_structure",
            "ok": True,
            "summary": f"found {len(structure)} symbols",
            "path": path_arg,
            "structure": structure,
        }

    if not path.is_dir():
        raise RuntimeError(f"tool get_structure requires a file or directory: {path_arg}")

    all_structure: list[dict[str, Any]] = []
    for candidate in sorted(path.rglob("*.py")):
        if candidate.is_file():
            all_structure.extend(collect_python_structure(candidate))
    all_structure.sort(key=lambda item: (item["path"], item["start_line"], item["name"]))
    return {
        "tool_name": "get_structure",
        "ok": True,
        "summary": f"found {len(all_structure)} symbols across {path_arg}",
        "path": path_arg,
        "structure": all_structure,
    }


def _validate_find_pos_int(value: object, *, name: str) -> int | None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
        raise RuntimeError(f"invalid arguments for tool find: {name} must be a positive int")
    return value


def _find_ok_result(*, path_arg: str, pattern: str, kind: str, paths: list[str]) -> dict:
    return {
        "tool_name": "find",
        "ok": True,
        "summary": f"{len(paths)} matches",
        "path": path_arg,
        "pattern": pattern,
        "kind": kind,
        "paths": paths,
        "content": "\n".join(paths),
    }


def run_find(args: dict, *, workspace_path_fn) -> dict:
    path_arg = args.get("path", ".")
    if not isinstance(path_arg, str):
        raise RuntimeError("invalid arguments for tool find: path must be a string")

    pattern = args.get("pattern", "*")
    if not isinstance(pattern, str) or not pattern:
        raise RuntimeError("invalid arguments for tool find: pattern must be a non-empty string")

    kind = args.get("kind", "file")
    if kind not in {"file", "dir", "any"}:
        raise RuntimeError("invalid arguments for tool find: kind must be 'file', 'dir', or 'any'")

    max_depth = _validate_find_pos_int(args.get("max_depth"), name="max_depth")
    limit = _validate_find_pos_int(args.get("limit", 100), name="limit")
    timeout_s = _validate_find_pos_int(args.get("timeout_s", 5), name="timeout_s")

    path = workspace_path_fn(path_arg)
    if kind != "file":
        paths = _fallback_find_paths(path=path, pattern=pattern, kind=kind, max_depth=max_depth, limit=limit)
        return _find_ok_result(path_arg=path_arg, pattern=pattern, kind=kind, paths=paths)

    command = ["rg", "--files", "--color=never"]
    if pattern != "*":
        command.extend(["-g", pattern])
    if max_depth is not None:
        command.extend(["--max-depth", str(max_depth)])
    command.append(str(path))
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raw_lines = [line for line in _captured_text(getattr(exc, "stdout", None)).splitlines() if line]
        paths = raw_lines[:limit] if limit is not None else raw_lines
        return {
            "tool_name": "find",
            "ok": False,
            "summary": f"timed out after {timeout_s}s ({len(paths)} partial matches)",
            "error": f"find timed out after {timeout_s}s",
            "failure_kind": "timeout",
            "outcome": "indeterminate",
            "timed_out": True,
            "partial": bool(paths),
            "path": path_arg,
            "pattern": pattern,
            "kind": kind,
            "paths": paths,
            "stderr": _captured_text(getattr(exc, "stderr", None)).strip(),
            "content": "\n".join(paths),
        }
    except FileNotFoundError:
        paths = _fallback_find_paths(path=path, pattern=pattern, kind=kind, max_depth=max_depth, limit=limit)
        return _find_ok_result(path_arg=path_arg, pattern=pattern, kind=kind, paths=paths)

    if completed.returncode not in (0, 1):
        stderr = _captured_text(completed.stderr).strip() or "rg failed"
        raise RuntimeError(f"tool find failed: {stderr}")

    raw_lines = sorted(line for line in _captured_text(completed.stdout).splitlines() if line)
    paths = raw_lines[:limit] if limit is not None else raw_lines
    return _find_ok_result(path_arg=path_arg, pattern=pattern, kind=kind, paths=paths)


def _fallback_find_paths(
    *,
    path: Path,
    pattern: str,
    kind: str,
    max_depth: int | None,
    limit: int | None,
) -> list[str]:
    def _matches(rel_posix: str, name: str) -> bool:
        return fnmatch.fnmatch(rel_posix, pattern) if "/" in pattern else fnmatch.fnmatch(name, pattern)

    if not path.exists():
        return []
    if path.is_file():
        return [str(path)] if kind in {"file", "any"} and _matches(path.name, path.name) else []

    results: list[str] = []
    for root, dirnames, filenames in os.walk(path):
        rel_root = Path(root).relative_to(path)
        depth = 0 if rel_root == Path(".") else len(rel_root.parts)
        dirnames[:] = sorted(d for d in dirnames if d not in {".git", ".jj", "__pycache__"})
        if max_depth is not None and depth >= max_depth:
            dirnames[:] = []
            continue
        if kind in {"dir", "any"}:
            for d in dirnames:
                rel = (rel_root / d).as_posix() if rel_root != Path(".") else d
                if _matches(rel, d):
                    results.append(str(Path(root) / d))
        if kind in {"file", "any"}:
            for f in sorted(filenames):
                rel = (rel_root / f).as_posix() if rel_root != Path(".") else f
                if _matches(rel, f):
                    results.append(str(Path(root) / f))
    results.sort()
    return results[:limit] if limit is not None else results
