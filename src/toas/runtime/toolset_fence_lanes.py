"""Declarative toolset-bound Markdown fence parsers and recovery renderers."""

from __future__ import annotations

import ast
import json
from collections.abc import Iterable
from difflib import unified_diff
from pathlib import Path
from typing import Any

import yaml

from ..tools_cluster.registry import SPILL_CONTROLS
from ..tools_cluster.rendering import infer_fence_language
from .fence_activation import FenceActivation, resolve_fence_body_text
from .markdown_fence import (
    MarkdownFence,
    resolve_block_fence_body,
    scan_block_reference_fences,
    scan_markdown_fences,
    scan_visible_staged_fences,
    sized_backtick_fence,
)
from .tool_plan_normalization import normalize_tool_plan

_CALL_CONTROLS = (*SPILL_CONTROLS, "continue_on_error")
# Per-tool human-view spec: (body arg names to extract as inert blocks, language or "path").
_TOOL_BODY_SPECS: dict[str, tuple[tuple[str, ...], str]] = {
    "write_file": (("content",), "path"),
    "replace_block": (("search_block", "replacement_block"), "path"),
    "replace_range": (("replacement_block",), "path"),
    "apply_patch": (("patch",), "diff"),
    "shell_script": (("script",), "bash"),
    "python_script": (("script",), "python"),
    "powershell_script": (("script",), "powershell"),
    "capture_task_thread": (("evidence",), "markdown"),
}


def is_toolset_fence(activation: FenceActivation) -> bool:
    """Return True when *activation* is an active declarative toolset fence."""
    return (
        activation.status == "active"
        and activation.has_exec
        and not activation.has_write
        and bool(activation.toolsets)
    )


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _attach_call_toolsets(
    plan: list[dict[str, Any]],
    toolsets: list[str],
) -> list[dict[str, Any]]:
    include_explicit = len(set(toolsets)) > 1 or any(ts != "toas" for ts in toolsets)
    if not include_explicit:
        return plan
    return [{**call, "toolset": ts} for call, ts in zip(plan, toolsets, strict=True)]


def _parse_structured_toolset_body(
    fence: MarkdownFence,
    toolsets: tuple[str, ...],
    loader: Any,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    try:
        parsed = loader(resolve_fence_body_text(fence))
    except (TypeError, ValueError, yaml.YAMLError):
        return None, None
    plan, _ = normalize_tool_plan(parsed)
    return (
        (_attach_call_toolsets(plan, [toolsets[0]] * len(plan)), None)
        if plan is not None
        else (None, None)
    )


def _resolve_ref_target(
    block_id: str,
    *,
    fence: MarkdownFence | None,
    content: str | None,
    workspace_root: Path | None,
) -> tuple[str | None, str | None]:
    if content is not None:
        exclude = fence.opening_offset if fence is not None else -1
        for candidate in scan_block_reference_fences(content):
            if candidate.opening_offset == exclude or candidate.is_spill_preview:
                continue
            for token in candidate.info_tokens[1:]:
                key, sep, value = token.partition("=")
                if sep and key == "block_id" and value == block_id:
                    return resolve_block_fence_body(candidate, block_id)
    base = (
        (workspace_root / ".toas" / "scratch")
        if workspace_root is not None
        else Path(".toas/scratch")
    )
    scratch_path = base / f"{block_id}.txt"
    if scratch_path.is_file():
        return scratch_path.read_text(encoding="utf-8"), None
    return None, f"ref target {block_id!r} was not found"


def _eval_python_arg(
    node: ast.AST,
    *,
    fence: MarkdownFence | None,
    content: str | None,
    workspace_root: Path | None,
) -> tuple[Any, str | None]:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ref":
        if (
            len(node.args) != 1
            or node.keywords
            or not isinstance(node.args[0], ast.Constant)
            or not isinstance(node.args[0].value, str)
            or not node.args[0].value.strip()
        ):
            return None, "ref(...) requires a single non-empty string block_id"
        return _resolve_ref_target(
            node.args[0].value, fence=fence, content=content, workspace_root=workspace_root
        )
    try:
        return ast.literal_eval(node), None
    except (ValueError, TypeError):
        return (
            None,
            "python exec with toolset= currently supports declarative literal arguments or ref(...) only",
        )


def _parse_python_kwargs(
    keywords: list[ast.keyword],
    *,
    fence: MarkdownFence | None,
    content: str | None,
    workspace_root: Path | None,
) -> tuple[dict[str, Any], str | None, str | None]:
    args: dict[str, Any] = {}
    intent_value: str | None = None
    for kw in keywords:
        key = kw.arg
        assert key is not None  # guarded by caller
        value, error = _eval_python_arg(
            kw.value, fence=fence, content=content, workspace_root=workspace_root
        )
        if error is not None:
            return args, intent_value, error
        if key in {"intent", "intention"}:
            if not isinstance(value, str) or not value.strip():
                return args, intent_value, f"{key} must be a non-empty string"
            if intent_value is not None:
                return args, intent_value, "duplicate intent argument"
            intent_value = value
        else:
            args[key] = value
    return args, intent_value, None


def _parse_python_call(
    call: ast.Call,
    *,
    toolsets: tuple[str, ...],
    fence: MarkdownFence | None,
    content: str | None,
    workspace_root: Path | None,
) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name):
        return None, "python toolset calls must use <toolset>.<tool>(...) syntax"
    ns, tool_name = call.func.value.id, call.func.attr
    if ns not in toolsets:
        return None, f"toolset {ns!r} is not declared in fence header"
    if call.args or any(kw.arg is None for kw in call.keywords):
        return None, "python toolset calls require keyword arguments"
    args, intent_value, error = _parse_python_kwargs(
        call.keywords, fence=fence, content=content, workspace_root=workspace_root
    )
    if error is not None:
        return None, error
    entry: dict[str, Any] = {
        "tool_name": tool_name,
        "args": args,
        "toolset": ns,
        "continue_on_error": args.pop("continue_on_error", None),
    }
    if intent_value is not None:
        entry["intention"] = intent_value
    return entry, None


def parse_python_toolset_body(
    body: str,
    *,
    toolsets: tuple[str, ...],
    fence: MarkdownFence | None = None,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Parse declarative ``<toolset>.<tool>(k=v, ...)`` calls from a Python fence body."""
    try:
        tree = ast.parse(body)
    except SyntaxError as exc:
        return None, f"python toolset fence syntax error: {exc.msg}"
    if not tree.body:
        return None, "python toolset fence is empty"

    raw_calls: list[dict[str, Any]] = []
    call_toolsets: list[str] = []
    for stmt in tree.body:
        if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
            return (
                None,
                "python exec with toolset= currently supports declarative literal calls only",
            )
        parsed_call, error = _parse_python_call(
            stmt.value,
            toolsets=toolsets,
            fence=fence,
            content=content,
            workspace_root=workspace_root,
        )
        if error is not None or parsed_call is None:
            return None, error
        call_toolsets.append(parsed_call.pop("toolset"))
        raw_calls.append(parsed_call)

    plan, error = normalize_tool_plan(raw_calls)
    if plan is None:
        return None, error
    return _attach_call_toolsets(plan, call_toolsets), None


def parse_toolset_fence_plan(
    fence: MarkdownFence,
    activation: FenceActivation,
    *,
    content: str | None = None,
    workspace_root: Path | None = None,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Compile a declarative ``<lang> exec toolset=...`` fence into a canonical plan."""
    if not is_toolset_fence(activation):
        return None, None
    if activation.language == "python":
        return parse_python_toolset_body(
            resolve_fence_body_text(fence),
            toolsets=activation.toolsets,
            fence=fence,
            content=content,
            workspace_root=workspace_root,
        )
    if activation.language == "json":
        return _parse_structured_toolset_body(
            fence,
            activation.toolsets,
            lambda text: json.loads(text, object_pairs_hook=_reject_duplicate_json_keys),
        )
    if activation.language == "yaml":
        return _parse_structured_toolset_body(fence, activation.toolsets, yaml.safe_load)
    return None, None


def _preview_indent_str(value: Any, *, default: str = "") -> str:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return " " * value
    return value if isinstance(value, str) else default


def _apply_preview_indent(text: str, indent: str) -> str:
    if not text or not indent:
        return text
    return "".join(
        indent + line if line.strip() else line for line in text.splitlines(keepends=True)
    )


def _replace_block_diff_preview(kwargs: dict[str, Any]) -> str | None:
    path, search, replacement = (
        kwargs.get("path"),
        kwargs.get("search_block"),
        kwargs.get("replacement_block"),
    )
    if not isinstance(path, str) or not isinstance(search, str) or not isinstance(replacement, str):
        return None
    if ("\n" not in search and "\n" not in replacement) or "\r" in search or "\r" in replacement:
        return None
    search_indent = _preview_indent_str(kwargs.get("search_indent"))
    replacement_indent = _preview_indent_str(
        kwargs.get("replacement_indent"), default=search_indent
    )
    old_lines = _apply_preview_indent(search, search_indent).splitlines()
    new_lines = _apply_preview_indent(replacement, replacement_indent).splitlines()
    diff_lines = list(
        unified_diff(old_lines, new_lines, fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="")
    )
    if not diff_lines:
        return None
    diff_body = "\n".join(diff_lines) + "\n"
    fence = sized_backtick_fence(diff_body)
    return f"{fence}diff inert preview=replace_block\n{diff_body}{fence}"


def _extract_inert_block(
    key: str,
    value: str,
    *,
    lang: str,
    blocks: list[str],
    used_block_ids: set[str],
) -> str:
    counter = 1
    while f"b{counter}" in used_block_ids:
        counter += 1
    block_id = f"b{counter}"
    used_block_ids.add(block_id)
    has_trailing_nl = value.endswith("\n")
    body_text = value if has_trailing_nl else f"{value}\n"
    extra = "" if has_trailing_nl else " trailing_newline=false"
    fence = sized_backtick_fence(body_text)
    blocks.append(f"{fence}{lang} inert block_id={block_id}{extra}\n{body_text}{fence}")
    return f"{key}=ref({block_id!r})"


def _render_call_kwargs(
    call: dict[str, Any],
    *,
    blocks: list[str] | None,
    used_block_ids: set[str],
) -> list[str]:
    kwargs = {
        **(call.get("args") or {}),
        **{key: call[key] for key in _CALL_CONTROLS if key in call},
    }
    body_args, lang_hint = (
        _TOOL_BODY_SPECS.get(call["tool_name"], ((), "text"))
        if blocks is not None
        else ((), "text")
    )
    if (
        blocks is not None
        and call["tool_name"] == "replace_block"
        and (preview := _replace_block_diff_preview(kwargs))
    ):
        blocks.append(preview)
    parts: list[str] = []
    for key, value in kwargs.items():
        if (
            blocks is not None
            and key in body_args
            and isinstance(value, str)
            and "\n" in value
            and "\r" not in value
        ):
            path = kwargs.get("path")
            lang = (
                infer_fence_language(path)
                if lang_hint == "path" and isinstance(path, str)
                else lang_hint
            )
            parts.append(
                _extract_inert_block(
                    key, value, lang=lang, blocks=blocks, used_block_ids=used_block_ids
                )
            )
        else:
            parts.append(f"{key}={value!r}")
    intention = call.get("intention")
    if isinstance(intention, str) and intention.strip():
        parts.append(f"intent={intention!r}")
    return parts


def render_python_toolset_calls(
    calls: list[dict[str, Any]],
    *,
    staged: bool = False,
    extract_blocks: bool = False,
    existing_block_ids: Iterable[str] = (),
) -> str:
    """Render normalized tool calls as a ``python exec toolset=...`` (or staged inert) fence."""
    toolsets: list[str] = []
    lines: list[str] = []
    blocks: list[str] | None = [] if extract_blocks else None
    used_block_ids = set(existing_block_ids)
    for call in calls:
        ns = str(call.get("toolset") or "toas")
        if ns not in toolsets:
            toolsets.append(ns)
        lines.append(
            f"{ns}.{call['tool_name']}({', '.join(_render_call_kwargs(call, blocks=blocks, used_block_ids=used_block_ids))})"
        )
    body = "\n".join(lines)
    fence = sized_backtick_fence(body)
    active = f"{fence}python {'staged' if staged else 'exec'} toolset={','.join(toolsets or ['toas'])}\n{body}\n{fence}"
    return "\n\n".join([*blocks, active]) if blocks else active


def _ref_block_id(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ref":
        arg = node.args[0] if len(node.args) == 1 else None
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
    return None


def _python_ref_ids_in_ast(node: ast.AST) -> list[str]:
    ids: list[str] = []
    for child in ast.walk(node):
        block_id = _ref_block_id(child)
        if block_id is not None and block_id not in ids:
            ids.append(block_id)
    return ids


def referenced_block_fences(
    content: str,
    block_ids: Iterable[str],
    *,
    exclude_offset: int = -1,
    skip_ids: Iterable[str] = (),
) -> list[str]:
    """Return authored ``block_id=`` fences in *content* referenced by *block_ids*."""
    wanted = set(block_ids) - set(skip_ids)
    if not wanted:
        return []
    blocks: list[str] = []
    seen_offsets: set[int] = set()
    for candidate in scan_block_reference_fences(content):
        if (
            candidate.opening_offset == exclude_offset
            or candidate.is_spill_preview
            or candidate.opening_offset in seen_offsets
        ):
            continue
        if any(
            token.partition("=")[1]
            and token.partition("=")[0] == "block_id"
            and token.partition("=")[2] in wanted
            for token in candidate.info_tokens[1:]
        ):
            seen_offsets.add(candidate.opening_offset)
            blocks.append(
                content[candidate.opening_offset : candidate.closing_line_end].rstrip("\r\n")
            )
    return blocks


def python_toolset_self_contained_fence(
    fence: MarkdownFence,
    content: str,
    *,
    skip_ids: Iterable[str] = (),
) -> str:
    """Return *fence* with any referenced ``block_id=`` inert blocks from *content* prepended."""
    authored = content[fence.opening_offset : fence.closing_line_end].rstrip("\r\n")
    tree = ast.parse(resolve_fence_body_text(fence))
    ref_blocks = referenced_block_fences(
        content,
        _python_ref_ids_in_ast(tree),
        exclude_offset=fence.opening_offset,
        skip_ids=skip_ids,
    )
    return "\n\n".join([*ref_blocks, authored]) if ref_blocks else authored


def _inject_timeout_into_call(call_src: str, timeout_s: int) -> str:
    call_node = ast.parse(call_src).body[0].value  # type: ignore[attr-defined]
    if not call_node.keywords:
        close_idx = call_src.rfind(")")
        return f"{call_src[:close_idx]}timeout_s={timeout_s}{call_src[close_idx:]}"
    last_kw = call_node.keywords[-1]
    lines = call_src.splitlines(keepends=True)
    line_char_col = len(
        lines[last_kw.end_lineno - 1].encode("utf-8")[: last_kw.end_col_offset].decode("utf-8")
    )
    insert_at = sum(len(lines[i]) for i in range(last_kw.end_lineno - 1)) + line_char_col
    return f"{call_src[:insert_at]}, timeout_s={timeout_s}{call_src[insert_at:]}"


def _slice_python_calls(body: str, start: int, end: int | None) -> tuple[str, list[str], list[str]]:
    sources: list[str] = []
    toolsets: list[str] = []
    ref_ids: list[str] = []
    for stmt in ast.parse(body).body[start:end]:
        seg = ast.get_source_segment(body, stmt)
        assert seg is not None
        ns = stmt.value.func.value.id  # type: ignore[attr-defined]
        if ns not in toolsets:
            toolsets.append(ns)
        ref_ids.extend(_python_ref_ids_in_ast(stmt))
        sources.append(seg)
    return "\n".join(sources), toolsets, ref_ids


def render_python_toolset_slice(
    fence: MarkdownFence,
    *,
    content: str,
    start: int,
    end: int | None = None,
    staged: bool = False,
    skip_block_ids: Iterable[str] = (),
) -> str:
    """Slice calls ``[start:end]`` from a Python toolset fence with any referenced inert blocks."""
    sliced_body, toolsets, ref_ids = _slice_python_calls(resolve_fence_body_text(fence), start, end)
    ticks = sized_backtick_fence(sliced_body)
    active = f"{ticks}python {'staged' if staged else 'exec'} toolset={','.join(toolsets)}\n{sliced_body}\n{ticks}"
    ref_blocks = referenced_block_fences(
        content, ref_ids, exclude_offset=fence.opening_offset, skip_ids=skip_block_ids
    )
    return "\n\n".join([*ref_blocks, active]) if ref_blocks else active


def materialize_python_toolset_timeout(*, content: str, timeout_s: int) -> str:
    """Inject ``timeout_s=...`` into a single-call ``python exec toolset=...`` retry block."""
    from .fence_activation import classify_fence_activation

    fences = scan_markdown_fences(content)
    active = None
    activation = None
    for fence in fences:
        cand_act = classify_fence_activation(fence)
        if is_toolset_fence(cand_act):
            active = fence
            activation = cand_act
            break
    assert active is not None and activation is not None
    body = resolve_fence_body_text(active)
    stmt = ast.parse(body).body[0]
    seg = ast.get_source_segment(body, stmt)
    assert seg is not None
    patched_body = _inject_timeout_into_call(seg, timeout_s)
    ticks = sized_backtick_fence(patched_body)
    header = (
        " ".join(active.info_tokens)
        if len(active.info_tokens) > 1
        else f"python exec toolset={activation.toolset}"
    )
    replacement = f"{ticks}{header}\n{patched_body}\n{ticks}"
    return (
        content[: active.opening_offset]
        + replacement
        + content[active.closing_line_end :].rstrip("\r\n")
    ).rstrip("\r\n")


def _find_staged_python_toolset_fence(content: str) -> tuple[MarkdownFence, tuple[str, ...]] | None:
    matches: list[tuple[MarkdownFence, tuple[str, ...]]] = []
    for fence in scan_visible_staged_fences(content):
        tokens = fence.info_tokens
        if len(tokens) < 3 or tokens[0].casefold() != "python" or tokens[1].casefold() != "staged":
            continue
        ts_attr = next(
            (t.split("=", 1)[1] for t in tokens[2:] if t.startswith(("toolset=", "toolsets="))),
            None,
        )
        if not ts_attr:
            continue
        toolsets = tuple(part.strip() for part in ts_attr.split(",") if part.strip())
        if toolsets:
            matches.append((fence, toolsets))
    return matches[0] if len(matches) == 1 else None


def extract_staged_python_toolset_plan(content: str) -> list[dict[str, Any]]:
    """Extract a single ``python staged toolset=...`` inert remainder fence, if present."""
    match = _find_staged_python_toolset_fence(content)
    if match is None:
        return []
    fence, toolsets = match
    plan, error = parse_python_toolset_body(
        fence.body, toolsets=toolsets, fence=fence, content=content
    )
    return plan if error is None and plan is not None else []


def promote_staged_python_toolset(content: str) -> str | None:
    """Promote a single ``python staged toolset=...`` block to ``exec``, carrying referenced inert blocks."""
    match = _find_staged_python_toolset_fence(content)
    if match is None:
        return None
    fence, toolsets = match
    plan, error = parse_python_toolset_body(
        fence.body, toolsets=toolsets, fence=fence, content=content
    )
    if error is not None or not plan:
        return None
    tokens = ["exec" if index == 1 else tok for index, tok in enumerate(fence.info_tokens)]
    ticks = "`" * fence.fence_length
    promoted = f"{ticks}{' '.join(tokens)}\n{fence.body}{ticks}"
    ref_blocks = referenced_block_fences(
        content, _python_ref_ids_in_ast(ast.parse(fence.body)), exclude_offset=fence.opening_offset
    )
    return "\n\n".join([*ref_blocks, promoted]) if ref_blocks else promoted


def has_python_toolset_fence(content: str) -> bool:
    """Return True when *content* contains an active or staged ``python ... toolset=...`` fence."""
    for fence in scan_markdown_fences(content):
        tokens = fence.info_tokens
        if (
            len(tokens) >= 3
            and tokens[0].casefold() == "python"
            and tokens[1].casefold() in {"exec", "staged"}
        ):
            if any(token.startswith(("toolset=", "toolsets=")) for token in tokens[2:]):
                return True
    return False
