"""Declarative fence-to-tool parsers for active Markdown fences."""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from ..tools_cluster.file_match_ops import REPLACE_BLOCK_MATCH_MODES
from ..tools_cluster.registry import SPILL_CONTROLS, SPILL_MODES
from .fence_activation import (
    BOUND_ATTRIBUTES,
    FENCE_TOOL_SPECS,
    FenceActivation,
    FenceToolSpec,
    classify_fence_activation,
    resolve_fence_activation_tokens,
    resolve_fence_body_text,
)
from .markdown_fence import (
    MarkdownFence,
    resolve_block_fence_body,
    scan_block_reference_fences,
    scan_markdown_fences,
    strip_fence_separator,
)
from .toolset_fence_lanes import is_toolset_fence, parse_toolset_fence_plan

_ACTIVATION_ATTRIBUTES = frozenset(
    {"ref", "search", "stdin", "out", "err", "append_out", "append_err", "toolset", "toolsets"}
)
_LINE_NUMBER_PREFIX_RE = re.compile(r"^\s*(\d+): ")


def _read_text_if_file(path: Path) -> tuple[bool, str | None]:
    """Return ``(existed_as_file, text_or_none_on_oserror)``."""
    if not path.is_file():
        return False, None
    try:
        return True, path.read_text(encoding="utf-8")
    except OSError:
        return True, None


def _scratch_file_path(name: str, workspace_root: Path | None = None) -> Path:
    base = (
        (workspace_root / ".toas" / "scratch")
        if workspace_root is not None
        else Path(".toas/scratch")
    )
    return base / f"{name}.txt"


def _resolve_file_or_scratch(name: str, workspace_root: Path | None = None) -> str | None:
    target = (workspace_root / name) if workspace_root else Path(name)
    existed, text = _read_text_if_file(target)
    return text if existed else _read_text_if_file(_scratch_file_path(name, workspace_root))[1]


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
        existed, text = _read_text_if_file(_scratch_file_path(block_id, workspace_root))
        if existed:
            return text
        if content:
            for item in scan_block_reference_fences(content):
                if f"block_id={block_id}" in item.info_tokens and not item.is_spill_preview:
                    return item.body.removesuffix("\n")
        return None

    return _resolve_file_or_scratch(stdin_val, workspace_root)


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


def _parse_int(name: str, value: str, *, positive: bool = True) -> int:
    if not (value.isascii() and value.isdigit() and (not positive or int(value) > 0)):
        qualifier = "positive" if positive else "non-negative"
        raise ValueError(f"{name} must be a {qualifier} int (got {value!r})")
    return int(value)


def _parse_choice(name: str, choices: tuple[str, ...], value: str) -> str:
    if value not in choices:
        raise ValueError(
            f"{name} must be {', '.join(choices[:-1])}, or {choices[-1]} (got {value!r})"
        )
    return value


_INSTRUCTION_PARSERS: dict[str, Callable[[str], Any]] = {
    **{
        k: partial(_parse_bool, k)
        for k in (
            "show_silent",
            "overwrite",
            "force",
            "append",
            "continue_on_error",
            "ensure_trailing_newline",
            "trailing_newline",
        )
    },
    "runtime": _parse_runtime,
    "streams": partial(_parse_choice, "streams", ("separate", "combined")),
    "sections": partial(_parse_choice, "sections", ("auto", "off", "xtrace")),
    "max_blocks": partial(_parse_int, "max_blocks"),
    "cwd": partial(_parse_nonempty, "cwd"),
    "path": partial(_parse_nonempty, "path"),
    "mode": _parse_mode,
    "match_mode": partial(_parse_choice, "match_mode", REPLACE_BLOCK_MATCH_MODES),
    "expected_count": partial(_parse_int, "expected_count"),
    "search_indent": partial(_parse_int, "search_indent", positive=False),
    "replacement_indent": partial(_parse_int, "replacement_indent", positive=False),
}


@dataclass(frozen=True)
class ParsedFenceHeader:
    bounds: dict[str, int | str]
    instructions: dict[str, Any]
    warnings: list[str]
    error: str | None = None


def _parse_bound_token(
    key: str, value: str, bounds: dict[str, int | str], warnings: list[str]
) -> None:
    if key == "spill_mode":
        normalized_mode = value.strip().lower()
        if normalized_mode in SPILL_MODES:
            bounds[key] = normalized_mode
        else:
            warnings.append(
                f"ignored invalid fence bound {key}={value!r} (expected one of {', '.join(SPILL_MODES)}); using default"
            )
        return
    if key in {"head_lines", "tail_lines"}:
        if value.isascii() and value.isdigit():
            bounds[key] = int(value)
        else:
            warnings.append(
                f"ignored invalid fence bound {key}={value!r} (expected non-negative int); using default"
            )
        return
    if value.isascii() and value.isdigit() and int(value) > 0:
        bounds[key] = int(value)
    else:
        warnings.append(
            f"ignored invalid fence bound {key}={value!r} (expected positive int); using default"
        )


def _lane_label(spec: FenceToolSpec, *, lane_key: str, has_write: bool, has_exec: bool) -> str:
    if has_write and has_exec:
        return f"{lane_key} write exec"
    if spec.verb is not None:
        return spec.verb
    return f"{lane_key} exec"


def parse_fence_header_tokens(
    fence: MarkdownFence,
    *,
    lane_key: str,
    has_write: bool = False,
    has_exec: bool = True,
    has_replace: bool = False,  # noqa: ARG001 - retained for call-site compatibility
) -> ParsedFenceHeader:
    """Parse active fence header tokens via the shared ``FENCE_TOOL_SPECS`` table."""
    spec = FENCE_TOOL_SPECS[lane_key]
    supports_bounds = spec.supports_bounds and has_exec
    allowed_instructions = frozenset(spec.arg_map) | {"continue_on_error"}
    if has_write:
        allowed_instructions |= frozenset(FENCE_TOOL_SPECS["write"].arg_map)
    if has_write or spec.body_mode == "raw":
        allowed_instructions |= {"trailing_newline"}
    label = _lane_label(spec, lane_key=lane_key, has_write=has_write, has_exec=has_exec)
    bounds: dict[str, int | str] = {}
    instructions: dict[str, Any] = {}
    warnings: list[str] = []

    for token in resolve_fence_activation_tokens(fence):
        key, sep, value = token.partition("=")
        if not sep or key in _ACTIVATION_ATTRIBUTES:
            continue
        if key in BOUND_ATTRIBUTES:
            if not supports_bounds:
                return ParsedFenceHeader(
                    bounds,
                    instructions,
                    warnings,
                    error=f"{label} fence does not support {key} attribute",
                )
            _parse_bound_token(key, value, bounds, warnings)
            continue
        if key not in allowed_instructions:
            return ParsedFenceHeader(
                bounds,
                instructions,
                warnings,
                error=f"{label} fence does not support {key} attribute",
            )
        parser = _INSTRUCTION_PARSERS.get(key)
        try:
            instructions[key] = parser(value) if parser is not None else _parse_nonempty(key, value)
        except ValueError as exc:
            return ParsedFenceHeader(bounds, instructions, warnings, error=str(exc))

    if spec.exec_mode == "interpreter" and "runtime" not in instructions:
        return ParsedFenceHeader(
            bounds, instructions, warnings, error=f"{label} fence requires runtime attribute"
        )
    if instructions.get("sections") == "xtrace" and lane_key != "bash":
        return ParsedFenceHeader(
            bounds, instructions, warnings, error=f"{label} fence does not support sections=xtrace"
        )
    return ParsedFenceHeader(bounds, instructions, warnings)


def _resolve_lane_key(activation: FenceActivation) -> str:
    if activation.has_exec:
        spec = FENCE_TOOL_SPECS.get(activation.language or "")
        return spec.name if spec is not None and spec.exec_mode is not None else "interpreter"
    assert activation.non_exec_verb is not None
    return activation.non_exec_verb


def _find_block_id_fence(
    block_id: str, *, fences: list[MarkdownFence], exclude_offset: int
) -> MarkdownFence | None:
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


def _resolve_explicit_replace_search(
    search_id: str,
    *,
    fence: MarkdownFence,
    fences: list[MarkdownFence],
    workspace_root: Path | None,
) -> tuple[str | None, str | None]:
    matched = _find_block_id_fence(search_id, fences=fences, exclude_offset=fence.opening_offset)
    if matched is not None and not matched.is_spill_preview:
        body, body_err = resolve_block_fence_body(matched, search_id)
        if body_err is not None or body is None:
            return None, body_err
        return (
            (body, None)
            if body.strip()
            else (None, f"replace search target {search_id!r} is empty")
        )
    existed, text = _read_text_if_file(_scratch_file_path(search_id, workspace_root))
    if not existed:
        return None, f"replace search target {search_id!r} was not found"
    if text is None:
        return None, f"replace search target {search_id!r} could not be read"
    if _looks_like_numbered_read_file(text):
        return (
            None,
            f"replace search target {search_id!r} appears to contain read_file line numbers; "
            "re-read without show_line_numbers or write an explicit search fence",
        )
    return (text, None) if text.strip() else (None, f"replace search target {search_id!r} is empty")


def _resolve_replace_search(
    fence: MarkdownFence,
    activation: FenceActivation,
    *,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> tuple[str | None, str | None]:
    fences = scan_markdown_fences(content) if content is not None else []
    if activation.search:
        return _resolve_explicit_replace_search(
            activation.search, fence=fence, fences=fences, workspace_root=workspace_root
        )

    missing_msg = "replace fence without search= requires an immediately preceding search fence with no text between them"
    if content is None:
        return None, missing_msg
    prev = next(
        (
            fences[idx - 1]
            for idx, item in enumerate(fences)
            if item.opening_offset == fence.opening_offset and idx > 0
        ),
        None,
    )
    if prev is None:
        return None, missing_msg
    prev_verbs = {token.casefold() for token in prev.info_tokens[1:] if "=" not in token}
    if (
        classify_fence_activation(prev).status != "inert"
        or "search" not in prev_verbs
        or content[prev.closing_line_end : fence.opening_offset].strip() != ""
    ):
        return None, missing_msg
    if not prev.body.strip():
        return None, "preceding search fence is empty"
    return prev.body, None


_ExtraArgsResolver = Callable[
    [MarkdownFence, FenceActivation, str | None, Path | None],
    tuple[dict[str, Any] | None, str | None],
]


def _resolve_replace_extra_args(
    fence: MarkdownFence,
    activation: FenceActivation,
    content: str | None,
    workspace_root: Path | None,
) -> tuple[dict[str, Any] | None, str | None]:
    search_block, error = _resolve_replace_search(
        fence, activation, content=content, workspace_root=workspace_root
    )
    if error is not None or search_block is None:
        return None, error
    return {"search_block": search_block}, None


_EXTRA_ARG_RESOLVERS: dict[str, _ExtraArgsResolver] = {
    "replace": _resolve_replace_extra_args,
}


def diagnose_executable_fence(
    fence: MarkdownFence,
    activation: FenceActivation,
    *,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> str | None:
    """Return a header-instruction refusal diagnostic for an active fence, or None."""
    if is_toolset_fence(activation):
        _, toolset_error = parse_toolset_fence_plan(
            fence, activation, content=content, workspace_root=workspace_root
        )
        return toolset_error
    lane_key = _resolve_lane_key(activation)
    header_error = parse_fence_header_tokens(
        fence,
        lane_key=lane_key,
        has_write=activation.has_write,
        has_exec=activation.has_exec,
        has_replace=activation.has_replace,
    ).error
    if header_error is not None:
        return header_error
    resolver = _EXTRA_ARG_RESOLVERS.get(lane_key)
    if resolver is not None:
        _, extra_error = resolver(fence, activation, content, workspace_root)
        return extra_error
    return None


def _build_exec_call(
    spec: FenceToolSpec,
    args: dict[str, Any],
    activation: FenceActivation,
    *,
    parsed: ParsedFenceHeader,
    content: str | None,
) -> dict[str, Any] | None:
    if activation.stdin:
        resolved_stdin = _resolve_fence_stdin(activation.stdin, content=content)
        if resolved_stdin is None:
            return None
        args["input"] = resolved_stdin
    call: dict[str, Any] = {"tool_name": spec.tool_name, "args": args}
    for key, value in parsed.bounds.items():
        if key in SPILL_CONTROLS:
            call[key] = value
        else:
            args[key] = value
    if parsed.warnings:
        call["warnings"] = list(parsed.warnings)
    if "continue_on_error" in parsed.instructions:
        call["continue_on_error"] = parsed.instructions["continue_on_error"]
    _apply_activation_io_channels(call, activation)
    return call


def _mapped_instructions(instructions: dict[str, Any], arg_map: Any) -> dict[str, Any]:
    return {target: instructions[key] for key, target in arg_map.items() if key in instructions}


def _resolve_fence_body(
    fence: MarkdownFence,
    spec: FenceToolSpec,
    activation: FenceActivation,
    *,
    trailing_newline: bool,
) -> str | None:
    effective_body = resolve_fence_body_text(fence)
    if spec.body_mode == "raw":
        if not effective_body.strip() and activation.ref:
            return _resolve_file_or_scratch(activation.ref)
        return effective_body if trailing_newline else strip_fence_separator(effective_body)
    script = effective_body.rstrip("\r\n")
    nonempty = [line for line in effective_body.splitlines() if line.strip()]
    if (
        spec.body_mode == "bash_script"
        and nonempty
        and all(line.lstrip().startswith("$ ") for line in nonempty)
    ):
        script = "\n".join(line.lstrip()[2:] for line in nonempty)
    if not script.strip():
        resolved = _resolve_file_or_scratch(activation.ref) if activation.ref else None
        return resolved.rstrip("\r\n") if resolved and resolved.strip() else None
    return script


def _compile_single_spec_plan(
    fence: MarkdownFence,
    spec: FenceToolSpec,
    activation: FenceActivation,
    parsed: ParsedFenceHeader,
    *,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> list[dict[str, Any]] | None:
    body = _resolve_fence_body(
        fence, spec, activation, trailing_newline=parsed.instructions.get("trailing_newline", True)
    )
    if body is None:
        return None
    extra_args: dict[str, Any] = {}
    resolver = _EXTRA_ARG_RESOLVERS.get(spec.name)
    if resolver is not None:
        resolved_extra, extra_error = resolver(fence, activation, content, workspace_root)
        if extra_error is not None or resolved_extra is None:
            return None
        extra_args = resolved_extra
    base_args: dict[str, Any] = (
        {"language": activation.language, "runtime": None}
        if spec.exec_mode == "interpreter"
        else {}
    )
    args: dict[str, Any] = {
        **base_args,
        **_mapped_instructions(parsed.instructions, spec.arg_map),
        **extra_args,
        spec.body_arg: body,
    }
    if spec.exec_mode is not None:
        call = _build_exec_call(spec, args, activation, parsed=parsed, content=content)
        return None if call is None else [call]
    call = {"tool_name": spec.tool_name, "args": args}
    if "continue_on_error" in parsed.instructions:
        call["continue_on_error"] = parsed.instructions["continue_on_error"]
    return [call]


def _compile_write_plan(
    fence: MarkdownFence,
    activation: FenceActivation,
    lane_key: str,
    parsed: ParsedFenceHeader,
    *,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> list[dict[str, Any]] | None:
    write_plan = _compile_single_spec_plan(
        fence,
        FENCE_TOOL_SPECS["write"],
        activation,
        parsed,
        content=content,
        workspace_root=workspace_root,
    )
    if write_plan is None or not activation.has_exec:
        return write_plan
    exec_spec = FENCE_TOOL_SPECS[lane_key]
    exec_args: dict[str, Any] = {
        "path": activation.path,
        **_mapped_instructions(parsed.instructions, exec_spec.arg_map),
    }
    if exec_spec.exec_mode == "interpreter":
        exec_args["language"] = activation.language
    exec_call = _build_exec_call(exec_spec, exec_args, activation, parsed=parsed, content=content)
    return None if exec_call is None else [*write_plan, exec_call]


def parse_fence_plan(
    fence: MarkdownFence,
    content: str | None = None,
    *,
    workspace_root: Path | None = None,
    activation: FenceActivation | None = None,
) -> list[dict[str, Any]] | None:
    """Compile any active Markdown fence into a canonical TOAS tool plan via ``FENCE_TOOL_SPECS``."""
    resolved = classify_fence_activation(fence) if activation is None else activation
    if resolved.status != "active":
        return None
    if is_toolset_fence(resolved):
        plan, _ = parse_toolset_fence_plan(
            fence, resolved, content=content, workspace_root=workspace_root
        )
        return plan
    lane_key = _resolve_lane_key(resolved)
    parsed = parse_fence_header_tokens(
        fence,
        lane_key=lane_key,
        has_write=resolved.has_write,
        has_exec=resolved.has_exec,
        has_replace=resolved.has_replace,
    )
    if parsed.error is not None:
        return None
    if resolved.has_write:
        return _compile_write_plan(
            fence, resolved, lane_key, parsed, content=content, workspace_root=workspace_root
        )
    return _compile_single_spec_plan(
        fence,
        FENCE_TOOL_SPECS[lane_key],
        resolved,
        parsed,
        content=content,
        workspace_root=workspace_root,
    )


def parse_script_exec_fence(
    fence: MarkdownFence,
    content: str | None = None,
    *,
    lane: str | None = None,
) -> list[dict[str, Any]] | None:
    """Parse a standalone bash/python/powershell/interpreter exec fence; ``lane`` restricts the match."""
    activation = classify_fence_activation(fence)
    if (
        activation.status != "active"
        or not activation.has_exec
        or activation.has_write
        or is_toolset_fence(activation)
    ):
        return None
    lane_key = _resolve_lane_key(activation)
    if lane is not None and lane_key != lane:
        return None
    return parse_fence_plan(fence, content=content, activation=activation)


def parse_json_exec_fence(fence: MarkdownFence) -> list[dict[str, Any]] | None:
    activation = classify_fence_activation(fence)
    if (
        activation.status != "active"
        or activation.language != "json"
        or not activation.has_exec
        or activation.has_write
    ):
        return None
    plan, _ = parse_toolset_fence_plan(fence, activation)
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
    if activation.status != "active" or not activation.has_write:
        return None
    return parse_fence_plan(fence, content=content, activation=activation)


def parse_replace_fence(
    fence: MarkdownFence,
    content: str | None = None,
    *,
    workspace_root: Path | None = None,
) -> list[dict[str, Any]] | None:
    activation = classify_fence_activation(fence)
    if activation.status != "active" or not activation.has_replace:
        return None
    return parse_fence_plan(
        fence, content=content, workspace_root=workspace_root, activation=activation
    )


def extract_all_fence_plans(content: str) -> list[tuple[list[dict[str, Any]], int, str | None]]:
    """Extract all active fence plans in source order with ``(plan, opening_offset, toolset)``."""
    plans: list[tuple[list[dict[str, Any]], int, str | None]] = []
    for fence in scan_markdown_fences(content):
        activation = classify_fence_activation(fence)
        plan = parse_fence_plan(fence, content=content, activation=activation)
        if plan is not None:
            source = activation.toolset if is_toolset_fence(activation) else None
            plans.append((plan, fence.opening_offset, source))
    return plans


def extract_fence_plans(content: str, lane: str) -> list[tuple[list[dict[str, Any]], int]]:
    """Plans with opening offsets for every fence in ``content`` that ``lane`` accepts."""
    plans: list[tuple[list[dict[str, Any]], int]] = []
    for fence in scan_markdown_fences(content):
        activation = classify_fence_activation(fence)
        if activation.status != "active":
            continue
        if lane == "json":
            matched = (
                activation.language == "json" and activation.has_exec and not activation.has_write
            )
        elif lane == "write":
            matched = activation.has_write
        else:
            matched = (
                _resolve_lane_key(activation) == lane
                and not activation.has_write
                and not is_toolset_fence(activation)
            )
        if not matched:
            continue
        plan = parse_fence_plan(fence, content=content, activation=activation)
        if plan is not None:
            plans.append((plan, fence.opening_offset))
    return plans
