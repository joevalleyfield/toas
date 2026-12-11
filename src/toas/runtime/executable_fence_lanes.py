"""Lane-specific parsers for explicitly activated executable and materialization fences."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from ..graph import normalize_tool_plan
from .fence_activation import FenceActivation, classify_fence_activation
from .markdown_fence import MarkdownFence, scan_markdown_fences


def _resolve_fence_script_ref(ref_str: str) -> str | None:
    ref_path = Path(ref_str)
    if not ref_path.is_file():
        scratch_path = Path(".toas/scratch") / f"{ref_str}.txt"
        if scratch_path.is_file():
            ref_path = scratch_path
    if ref_path.is_file():
        try:
            return ref_path.read_text(encoding="utf-8")
        except OSError:
            return None
    return None


def _resolve_fence_stdin(
    stdin_str: str,
    *,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> str | None:
    stdin_val = stdin_str.strip()
    if not stdin_val:
        return None

    match = re.match(r"^(?:\.toas/)?scratch/(ib_[a-zA-Z0-9_-]+)(?:\.txt)?$", stdin_val)
    block_id = match.group(1) if match else (stdin_val if stdin_val.startswith("ib_") else None)

    if block_id:
        scratch_file = (
            (workspace_root / ".toas" / "scratch" / f"{block_id}.txt")
            if workspace_root
            else Path(".toas/scratch") / f"{block_id}.txt"
        )
        if scratch_file.is_file():
            try:
                return scratch_file.read_text(encoding="utf-8")
            except OSError:
                return None
        if content:
            pattern = re.compile(
                r'(?ms)^(`{3,})[^\n]*block_id="?([a-zA-Z0-9_-]+)"?[^\n]*\n(.*?)\n\1$'
            )
            for m in pattern.finditer(content):
                if m.group(2) == block_id:
                    return m.group(3)
        return None

    target = (workspace_root / stdin_val) if workspace_root else Path(stdin_val)
    if target.is_file():
        try:
            return target.read_text(encoding="utf-8")
        except OSError:
            return None

    scratch_file = (
        (workspace_root / ".toas" / "scratch" / f"{stdin_val}.txt")
        if workspace_root
        else Path(".toas/scratch") / f"{stdin_val}.txt"
    )
    if scratch_file.is_file():
        try:
            return scratch_file.read_text(encoding="utf-8")
        except OSError:
            return None

    return None


def _apply_activation_io_channels(call: dict[str, Any], activation: FenceActivation) -> None:
    if activation.stdin:
        call["stdin"] = activation.stdin
    if activation.out:
        call["out"] = activation.out
    if activation.err:
        call["err"] = activation.err
    if activation.append_out:
        call["append_out"] = True
    if activation.append_err:
        call["append_err"] = True


def _positive_int(value: str) -> int:
    if not value.isdigit() or int(value) <= 0:
        raise ValueError(value)
    return int(value)


def _bool(value: str) -> bool:
    folded = value.casefold()
    if folded not in {"true", "false"}:
        raise ValueError(value)
    return folded == "true"


def _append(value: str) -> bool:
    if value.casefold() not in {"true", "append"}:
        raise ValueError(value)
    return True


_TOKEN_PARSERS: dict[str, Callable[[str], Any]] = {
    "cwd": str,
    "path": str,
    "timeout_s": _positive_int,
    "persist": _bool,
    "overwrite": _bool,
    "force": _bool,
    "append": _append,
    "mode": _append,
}


def _ident(*keys: str) -> dict[str, str]:
    return {key: key for key in keys}


@dataclass(frozen=True)
class _Lane:
    """Info-token to tool-arg maps for one execution lane (standalone and write+exec)."""

    name: str
    tool_name: str
    args: dict[str, str]
    composite_args: dict[str, str]
    shell_runtime: bool = False
    interpreter: bool = False
    composite_persists: bool = True
    strip_prompt: bool = False


_SCRIPT_ARGS = _ident("runtime", "cwd", "path", "timeout_s", "persist", "overwrite")
_SCRIPT_COMPOSITE_ARGS = {
    **_ident("runtime", "cwd", "timeout_s", "overwrite"),
    "force": "overwrite",
}
_WRITE_ARGS = {"overwrite": "force", "force": "force", "append": "append", "mode": "append"}
_LANES: dict[str, _Lane] = {
    "bash": _Lane(
        "bash",
        "shell_script",
        _ident("runtime", "timeout_s"),
        _ident("runtime", "timeout_s"),
        shell_runtime=True,
        composite_persists=False,
        strip_prompt=True,
    ),
    "python": _Lane("python", "python_script", _SCRIPT_ARGS, _SCRIPT_COMPOSITE_ARGS),
    "powershell": _Lane(
        "powershell", "powershell_script", _SCRIPT_ARGS, _ident("runtime", "cwd", "timeout_s")
    ),
}
_INTERPRETER_LANE = _Lane(
    "interpreter", "interpreter_script", _SCRIPT_ARGS, _ident("runtime"), interpreter=True
)


def _collect_args(
    fence: MarkdownFence, arg_map: dict[str, str], *, shell_runtime: bool = False, strict: bool
) -> dict[str, Any] | None:
    """Map `key=value` info tokens through `arg_map`; None when a token is fatally invalid.

    A bad `runtime` is always fatal; other bad values are fatal only when `strict`.
    """
    args: dict[str, Any] = {}
    for token in fence.info_tokens[1:]:
        key, sep, value = token.partition("=")
        target = arg_map.get(key) if sep else None
        if target is None:
            continue
        try:
            if key == "runtime":
                args[target] = shlex.split(value) if shell_runtime else value.split()
            else:
                args[target] = _TOKEN_PARSERS[key](value)
        except ValueError:
            if strict or key == "runtime":
                return None
    return args


def _build_exec_call(
    lane: _Lane, args: dict[str, Any], activation: FenceActivation, content: str | None
) -> dict[str, Any] | None:
    if activation.stdin:
        resolved_stdin = _resolve_fence_stdin(activation.stdin, content=content)
        if resolved_stdin is None:
            return None
        args["input"] = resolved_stdin
    call: dict[str, Any] = {"tool_name": lane.tool_name, "args": args}
    _apply_activation_io_channels(call, activation)
    return call


def _base_exec_args(lane: _Lane, script: str, language: str | None) -> dict[str, Any]:
    if lane.interpreter:
        return {"language": language, "script": script, "runtime": None}
    return {"script": script}


def parse_script_exec_fence(
    fence: MarkdownFence,
    content: str | None = None,
    *,
    lane: str | None = None,
) -> list[dict[str, Any]] | None:
    """Parse a standalone bash/python/powershell/interpreter exec fence; `lane` restricts the match."""
    activation = classify_fence_activation(fence)
    if activation.status != "active" or not activation.has_exec or activation.has_write:
        return None
    spec = _LANES.get(activation.language or "")
    if spec is None and activation.language not in {"json", "yaml"}:
        spec = _INTERPRETER_LANE
    if spec is None or (lane is not None and spec.name != lane):
        return None
    script = fence.body.rstrip("\r\n")
    nonempty = [line for line in fence.body.splitlines() if line.strip()]
    if spec.strip_prompt and nonempty and all(line.lstrip().startswith("$ ") for line in nonempty):
        script = "\n".join(line.lstrip()[2:] for line in nonempty)
    if not script.strip():
        resolved = _resolve_fence_script_ref(activation.ref) if activation.ref else None
        if resolved is None or not resolved.strip():
            return None
        script = resolved.rstrip("\r\n")
    collected = _collect_args(fence, spec.args, shell_runtime=spec.shell_runtime, strict=True)
    if collected is None:
        return None
    call = _build_exec_call(
        spec,
        {**_base_exec_args(spec, script, activation.language), **collected},
        activation,
        content,
    )
    return None if call is None else [call]


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def parse_json_exec_fence(fence: MarkdownFence) -> list[dict[str, Any]] | None:
    activation = classify_fence_activation(fence)
    if (
        activation.status != "active"
        or activation.language != "json"
        or not activation.has_exec
        or activation.has_write
    ):
        return None
    try:
        parsed = json.loads(fence.body, object_pairs_hook=_reject_duplicate_json_keys)
    except (TypeError, ValueError):
        return None
    plan, _ = normalize_tool_plan(parsed)
    return plan


def json_exec_fence_toolset(fence: MarkdownFence) -> str | None:
    activation = classify_fence_activation(fence)
    if activation.status == "active" and activation.language == "json":
        return activation.toolset
    return None


def parse_write_fence(
    fence: MarkdownFence,
    content: str | None = None,
) -> list[dict[str, Any]] | None:
    activation = classify_fence_activation(fence)
    if activation.status != "active" or not activation.has_write or not activation.path:
        return None
    fence_content = fence.body
    if not fence_content.strip() and activation.ref:
        resolved = _resolve_fence_script_ref(activation.ref)
        if resolved is None:
            return None
        fence_content = resolved
    write_args = {"path": activation.path, "content": fence_content}
    write_args.update(_collect_args(fence, _WRITE_ARGS, strict=False) or {})
    plan: list[dict[str, Any]] = [{"tool_name": "write_file", "args": write_args}]
    if not activation.has_exec:
        return plan
    spec = _LANES.get(activation.language or "")
    if spec is None and activation.predicate == "explicit-runtime":
        spec = _INTERPRETER_LANE
    if spec is None:
        return plan
    collected = _collect_args(
        fence, spec.composite_args, shell_runtime=spec.shell_runtime, strict=False
    )
    if collected is None:
        return None
    args = _base_exec_args(spec, fence_content.rstrip("\r\n"), activation.language)
    if spec.composite_persists:
        args |= {"path": activation.path, "persist": True}
    exec_call = _build_exec_call(spec, {**args, **collected}, activation, content)
    if exec_call is None:
        return None
    return [*plan, exec_call]


_PLAN_PARSERS: dict[str, Callable[[MarkdownFence, str], list[dict[str, Any]] | None]] = {
    **{
        name: partial(parse_script_exec_fence, lane=name)
        for name in ("bash", "python", "powershell", "interpreter")
    },
    "json": lambda fence, content: parse_json_exec_fence(fence),
    "write": lambda fence, content: parse_write_fence(fence, content=content),
}


def extract_fence_plans(content: str, lane: str) -> list[tuple[list[dict[str, Any]], int]]:
    """Plans with opening offsets for every fence in `content` that `lane` accepts."""
    parse = _PLAN_PARSERS[lane]
    return [
        (plan, fence.opening_offset)
        for fence in scan_markdown_fences(content)
        if (plan := parse(fence, content)) is not None
    ]
