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
from ..tools_cluster.registry import SPILL_CONTROLS, SPILL_MODES
from .fence_activation import BOUND_ATTRIBUTES, FenceActivation, classify_fence_activation
from .markdown_fence import MarkdownFence, scan_markdown_fences

_ACTIVATION_ATTRIBUTES = frozenset({"ref", "search", "stdin", "out", "err", "append_out", "append_err", "toolset"})
_LINE_NUMBER_PREFIX_RE = re.compile(r"^\s*(\d+): ")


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


def _parse_runtime(value: str) -> list[str]:
    try:
        parts = shlex.split(value)
    except ValueError as exc:
        raise ValueError(f"invalid runtime value {value!r}: {exc}") from exc
    if not parts:
        raise ValueError("runtime value must not be empty")
    return parts


def _parse_nonempty(name: str, value: str) -> str:
    if not value.strip():
        raise ValueError(f"{name} value must not be empty")
    return value


def _parse_bool(name: str, value: str) -> bool:
    folded = value.casefold()
    if folded not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false (got {value!r})")
    return folded == "true"


def _parse_mode(value: str) -> bool:
    folded = value.casefold()
    if folded == "append":
        return True
    if folded == "overwrite":
        return False
    raise ValueError(f"mode must be append or overwrite (got {value!r})")


def _parse_match_mode(value: str) -> str:
    folded = value.casefold()
    if folded not in {"strict", "default", "lax"}:
        raise ValueError(f"match_mode must be strict, default, or lax (got {value!r})")
    return folded


def _parse_positive_int(name: str, value: str) -> int:
    if not (value.isascii() and value.isdigit() and int(value) > 0):
        raise ValueError(f"{name} must be a positive int (got {value!r})")
    return int(value)


def _parse_nonnegative_int(name: str, value: str) -> int:
    if not (value.isascii() and value.isdigit()):
        raise ValueError(f"{name} must be a non-negative int (got {value!r})")
    return int(value)


_INSTRUCTION_PARSERS: dict[str, Callable[[str], Any]] = {
    "runtime": _parse_runtime,
    "cwd": partial(_parse_nonempty, "cwd"),
    "path": partial(_parse_nonempty, "path"),
    "overwrite": partial(_parse_bool, "overwrite"),
    "force": partial(_parse_bool, "force"),
    "append": partial(_parse_bool, "append"),
    "mode": _parse_mode,
    "continue_on_error": partial(_parse_bool, "continue_on_error"),
    "match_mode": _parse_match_mode,
    "expected_count": partial(_parse_positive_int, "expected_count"),
    "search_indent": partial(_parse_nonnegative_int, "search_indent"),
    "replacement_indent": partial(_parse_nonnegative_int, "replacement_indent"),
    "ensure_trailing_newline": partial(_parse_bool, "ensure_trailing_newline"),
}


def _ident(*keys: str) -> dict[str, str]:
    return {key: key for key in keys}


@dataclass(frozen=True)
class _Lane:
    """Info-token to tool-arg maps for one execution lane (standalone and write+exec)."""

    name: str
    tool_name: str
    allowed_instructions: frozenset[str]
    args: dict[str, str]
    supports_bounds: bool = True
    requires_runtime: bool = False
    interpreter: bool = False
    strip_prompt: bool = False


_SCRIPT_INSTRUCTIONS = frozenset({"runtime", "cwd", "continue_on_error"})
_SCRIPT_ARGS = _ident("runtime", "cwd")
_WRITE_INSTRUCTIONS = frozenset({"path", "overwrite", "force", "append", "mode", "continue_on_error"})
_WRITE_ARGS = {"overwrite": "force", "force": "force", "append": "append", "mode": "append"}
_REPLACE_INSTRUCTIONS = frozenset({
    "path",
    "match_mode",
    "expected_count",
    "search_indent",
    "replacement_indent",
    "ensure_trailing_newline",
    "continue_on_error",
})
_REPLACE_ARGS = _ident(
    "match_mode",
    "expected_count",
    "search_indent",
    "replacement_indent",
    "ensure_trailing_newline",
)
_LANES: dict[str, _Lane] = {
    "bash": _Lane("bash", "shell_script", _SCRIPT_INSTRUCTIONS, _SCRIPT_ARGS, strip_prompt=True),
    "python": _Lane("python", "python_script", _SCRIPT_INSTRUCTIONS, _SCRIPT_ARGS),
    "powershell": _Lane("powershell", "powershell_script", _SCRIPT_INSTRUCTIONS, _SCRIPT_ARGS),
    "interpreter": _Lane(
        "interpreter",
        "interpreter_script",
        _SCRIPT_INSTRUCTIONS,
        _SCRIPT_ARGS,
        requires_runtime=True,
        interpreter=True,
    ),
    "write": _Lane("write", "write_file", _WRITE_INSTRUCTIONS, {}, supports_bounds=False),
    "replace": _Lane("replace", "replace_block", _REPLACE_INSTRUCTIONS, _REPLACE_ARGS, supports_bounds=False),
}


@dataclass(frozen=True)
class ParsedFenceHeader:
    bounds: dict[str, int | str]
    instructions: dict[str, Any]
    warnings: list[str]
    error: str | None = None


def parse_fence_header_tokens(
    fence: MarkdownFence,
    *,
    lane_key: str,
    has_write: bool = False,
    has_exec: bool = True,
    has_replace: bool = False,
) -> ParsedFenceHeader:
    """Parse executable/write/replace fence header tokens via one shared lane descriptor table."""
    spec = _LANES[lane_key]
    supports_bounds = spec.supports_bounds and has_exec
    allowed_instructions = spec.allowed_instructions | (_WRITE_INSTRUCTIONS if has_write else frozenset())
    lane_label = (
        "replace"
        if has_replace
        else (
            f"{lane_key} write exec"
            if (has_write and has_exec)
            else ("write" if has_write else f"{lane_key} exec")
        )
    )
    bounds: dict[str, int | str] = {}
    instructions: dict[str, Any] = {}
    warnings: list[str] = []

    for token in fence.info_tokens[1:]:
        key, sep, value = token.partition("=")
        if not sep or key in _ACTIVATION_ATTRIBUTES:
            continue
        if key in BOUND_ATTRIBUTES:
            if not supports_bounds:
                return ParsedFenceHeader(
                    bounds,
                    instructions,
                    warnings,
                    error=f"{lane_label} fence does not support {key} attribute",
                )
            if key == "spill_mode":
                normalized_mode = value.strip().lower()
                if normalized_mode in SPILL_MODES:
                    bounds[key] = normalized_mode
                else:
                    warnings.append(
                        f"ignored invalid fence bound {key}={value!r} (expected one of {', '.join(SPILL_MODES)}); using default"
                    )
            elif key in {"head_lines", "tail_lines"}:
                if value.isascii() and value.isdigit():
                    bounds[key] = int(value)
                else:
                    warnings.append(
                        f"ignored invalid fence bound {key}={value!r} (expected non-negative int); using default"
                    )
            elif value.isascii() and value.isdigit() and int(value) > 0:
                bounds[key] = int(value)
            else:
                warnings.append(
                    f"ignored invalid fence bound {key}={value!r} (expected positive int); using default"
                )
            continue
        if key not in allowed_instructions:
            return ParsedFenceHeader(
                bounds,
                instructions,
                warnings,
                error=f"{lane_label} fence does not support {key} attribute",
            )
        try:
            instructions[key] = _INSTRUCTION_PARSERS[key](value)
        except ValueError as exc:
            return ParsedFenceHeader(bounds, instructions, warnings, error=str(exc))

    if spec.requires_runtime and "runtime" not in instructions:
        return ParsedFenceHeader(
            bounds,
            instructions,
            warnings,
            error=f"{lane_label} fence requires runtime attribute",
        )
    return ParsedFenceHeader(bounds, instructions, warnings)


def _resolve_lane_key(activation: FenceActivation) -> str | None:
    if activation.has_replace:
        return "replace"
    if not activation.has_exec:
        return "write"
    if activation.language in {"json", "yaml"}:
        return None
    if activation.language in {"bash", "python", "powershell"}:
        return activation.language
    return "interpreter"


def _find_block_id_fence(block_id: str, *, fences: list[MarkdownFence], exclude_offset: int) -> MarkdownFence | None:
    for candidate in fences:
        if candidate.opening_offset == exclude_offset:
            continue
        for token in candidate.info_tokens[1:]:
            key, sep, value = token.partition("=")
            if sep and key == "block_id" and value == block_id:
                return candidate
    return None


def _looks_like_numbered_read_file(text: str) -> bool:
    nonempty = [line for line in text.splitlines() if line.strip()]
    if not nonempty:
        return False
    expected: int | None = None
    for line in nonempty:
        match = _LINE_NUMBER_PREFIX_RE.match(line)
        if match is None:
            return False
        line_no = int(match.group(1))
        if expected is None:
            expected = line_no
        elif line_no != expected:
            return False
        expected += 1
    return True


def _resolve_replace_search(
    fence: MarkdownFence,
    activation: FenceActivation,
    *,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> tuple[str | None, str | None]:
    fences = scan_markdown_fences(content) if content is not None else []
    if activation.search:
        matched = _find_block_id_fence(activation.search, fences=fences, exclude_offset=fence.opening_offset)
        if matched is not None:
            if not matched.body.strip():
                return None, f"replace search target {activation.search!r} is empty"
            return matched.body, None
        scratch_path = (
            (workspace_root / ".toas" / "scratch" / f"{activation.search}.txt")
            if workspace_root is not None
            else Path(".toas/scratch") / f"{activation.search}.txt"
        )
        if scratch_path.is_file():
            try:
                text = scratch_path.read_text(encoding="utf-8")
            except OSError:
                return None, f"replace search target {activation.search!r} could not be read"
            if _looks_like_numbered_read_file(text):
                return (
                    None,
                    f"replace search target {activation.search!r} appears to contain read_file line numbers; "
                    "re-read without show_line_numbers or write an explicit search fence",
                )
            if not text.strip():
                return None, f"replace search target {activation.search!r} is empty"
            return text, None
        return None, f"replace search target {activation.search!r} was not found"

    if content is None:
        return None, "replace fence without search= requires an immediately preceding search fence with no text between them"
    prev = next(
        (fences[idx - 1] for idx, item in enumerate(fences) if item.opening_offset == fence.opening_offset and idx > 0),
        None,
    )
    if prev is None:
        return None, "replace fence without search= requires an immediately preceding search fence with no text between them"
    prev_verbs = {token.casefold() for token in prev.info_tokens[1:] if "=" not in token}
    if (
        classify_fence_activation(prev).status != "inert"
        or "search" not in prev_verbs
        or content[prev.closing_line_end : fence.opening_offset].strip() != ""
    ):
        return None, "replace fence without search= requires an immediately preceding search fence with no text between them"
    if not prev.body.strip():
        return None, "preceding search fence is empty"
    return prev.body, None


def diagnose_executable_fence(
    fence: MarkdownFence,
    activation: FenceActivation,
    *,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> str | None:
    """Return a header-instruction refusal diagnostic for an active fence, or None."""
    lane_key = _resolve_lane_key(activation)
    if lane_key is None:
        return None
    header_error = parse_fence_header_tokens(
        fence,
        lane_key=lane_key,
        has_write=activation.has_write,
        has_exec=activation.has_exec,
        has_replace=activation.has_replace,
    ).error
    if header_error is not None:
        return header_error
    if activation.has_replace:
        _, search_error = _resolve_replace_search(fence, activation, content=content, workspace_root=workspace_root)
        return search_error
    return None


def _build_exec_call(
    lane: _Lane,
    args: dict[str, Any],
    activation: FenceActivation,
    content: str | None,
    *,
    bounds: dict[str, int | str] | None = None,
    warnings: list[str] | None = None,
    continue_on_error: bool | None = None,
) -> dict[str, Any] | None:
    if activation.stdin:
        resolved_stdin = _resolve_fence_stdin(activation.stdin, content=content)
        if resolved_stdin is None:
            return None
        args["input"] = resolved_stdin
    call: dict[str, Any] = {"tool_name": lane.tool_name, "args": args}
    if bounds:
        for key, value in bounds.items():
            if key in SPILL_CONTROLS:
                call[key] = value
            else:
                args[key] = value
    if warnings:
        call["warnings"] = list(warnings)
    if continue_on_error is not None:
        call["continue_on_error"] = continue_on_error
    _apply_activation_io_channels(call, activation)
    return call


def _base_exec_args(lane: _Lane, script: str, language: str | None) -> dict[str, Any]:
    if lane.interpreter:
        return {"language": language, "script": script, "runtime": None}
    return {"script": script}


def _mapped_instructions(instructions: dict[str, Any], arg_map: dict[str, str]) -> dict[str, Any]:
    return {target: instructions[key] for key, target in arg_map.items() if key in instructions}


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
    lane_key = _resolve_lane_key(activation)
    if lane_key is None or (lane is not None and lane_key != lane):
        return None
    spec = _LANES[lane_key]
    parsed = parse_fence_header_tokens(fence, lane_key=lane_key, has_write=False, has_exec=True)
    if parsed.error is not None:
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
    args = {
        **_base_exec_args(spec, script, activation.language),
        **_mapped_instructions(parsed.instructions, spec.args),
    }
    call = _build_exec_call(
        spec,
        args,
        activation,
        content,
        bounds=parsed.bounds,
        warnings=parsed.warnings,
        continue_on_error=parsed.instructions.get("continue_on_error"),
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
    lane_key = _resolve_lane_key(activation)
    assert lane_key is not None
    parsed = parse_fence_header_tokens(
        fence,
        lane_key=lane_key,
        has_write=True,
        has_exec=activation.has_exec,
    )
    if parsed.error is not None:
        return None
    fence_content = fence.body
    if not fence_content.strip() and activation.ref:
        resolved = _resolve_fence_script_ref(activation.ref)
        if resolved is None:
            return None
        fence_content = resolved
    write_args = {
        "path": activation.path,
        "content": fence_content,
        **_mapped_instructions(parsed.instructions, _WRITE_ARGS),
    }
    write_call: dict[str, Any] = {"tool_name": "write_file", "args": write_args}
    continue_on_error = parsed.instructions.get("continue_on_error")
    if continue_on_error is not None:
        write_call["continue_on_error"] = continue_on_error
    plan: list[dict[str, Any]] = [write_call]
    if not activation.has_exec:
        return plan
    spec = _LANES[lane_key]
    args: dict[str, Any] = {"path": activation.path, **_mapped_instructions(parsed.instructions, spec.args)}
    if spec.interpreter:
        args["language"] = activation.language
    exec_call = _build_exec_call(
        spec,
        args,
        activation,
        content,
        bounds=parsed.bounds,
        warnings=parsed.warnings,
        continue_on_error=continue_on_error,
    )
    if exec_call is None:
        return None
    return [*plan, exec_call]


def parse_replace_fence(
    fence: MarkdownFence,
    content: str | None = None,
    *,
    workspace_root: Path | None = None,
) -> list[dict[str, Any]] | None:
    activation = classify_fence_activation(fence)
    if activation.status != "active" or not activation.has_replace or not activation.path:
        return None
    parsed = parse_fence_header_tokens(fence, lane_key="replace", has_write=False, has_exec=False, has_replace=True)
    if parsed.error is not None:
        return None
    search_block, search_error = _resolve_replace_search(
        fence, activation, content=content, workspace_root=workspace_root
    )
    if search_error is not None or search_block is None:
        return None
    replacement_block = fence.body
    if not replacement_block.strip() and activation.ref:
        resolved = _resolve_fence_script_ref(activation.ref)
        if resolved is None:
            return None
        replacement_block = resolved
    replace_args: dict[str, Any] = {
        "path": activation.path,
        "search_block": search_block,
        "replacement_block": replacement_block,
        **_mapped_instructions(parsed.instructions, _REPLACE_ARGS),
    }
    call: dict[str, Any] = {"tool_name": "replace_block", "args": replace_args}
    if "continue_on_error" in parsed.instructions:
        call["continue_on_error"] = parsed.instructions["continue_on_error"]
    return [call]


_PLAN_PARSERS: dict[str, Callable[[MarkdownFence, str], list[dict[str, Any]] | None]] = {
    **{
        name: partial(parse_script_exec_fence, lane=name)
        for name in ("bash", "python", "powershell", "interpreter")
    },
    "json": lambda fence, content: parse_json_exec_fence(fence),
    "write": lambda fence, content: parse_write_fence(fence, content=content),
    "replace": lambda fence, content: parse_replace_fence(fence, content=content),
}


def extract_fence_plans(content: str, lane: str) -> list[tuple[list[dict[str, Any]], int]]:
    """Plans with opening offsets for every fence in `content` that `lane` accepts."""
    parse = _PLAN_PARSERS[lane]
    return [
        (plan, fence.opening_offset)
        for fence in scan_markdown_fences(content)
        if (plan := parse(fence, content)) is not None
    ]
