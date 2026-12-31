from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from difflib import get_close_matches
from typing import Any


@dataclass(frozen=True)
class ToolVisibilityScope:
    """Active visible tools and advertisement lane for error guidance."""

    visible_tools: tuple[str, ...]
    lane: str = "text-callable"
    hidden_tools: tuple[str, ...] = ()


_ACTIVE_TOOL_VISIBILITY: ContextVar[ToolVisibilityScope | None] = ContextVar(
    "toas_active_tool_visibility",
    default=None,
)

_EXTERNAL_TOOL_ALIASES: dict[str, tuple[str, ...]] = {
    "read": ("read_file",),
    "readfile": ("read_file",),
    "view": ("read_file",),
    "view_file": ("read_file",),
    "cat": ("read_file",),
    "open": ("read_file",),
    "bash": ("exec", "shell_script"),
    "sh": ("exec", "shell_script"),
    "zsh": ("exec", "shell_script"),
    "shell": ("exec", "shell_script"),
    "run_command": ("exec", "shell_script"),
    "execute": ("exec", "shell_script"),
    "cmd": ("exec", "shell_script"),
    "terminal": ("exec", "shell_script"),
    "powershell": ("powershell_script", "exec"),
    "python": ("python_script",),
    "write": ("write_file",),
    "writefile": ("write_file",),
    "create_file": ("write_file",),
    "write_to_file": ("write_file",),
    "edit": ("replace_block", "apply_patch", "replace_range"),
    "edit_file": ("replace_block", "apply_patch", "replace_range"),
    "replace": ("replace_block", "replace_range"),
    "multiedit": ("apply_patch", "replace_block"),
    "multi_edit": ("apply_patch", "replace_block"),
    "patch": ("apply_patch", "replace_block"),
    "str_replace": ("replace_block",),
    "str_replace_editor": ("replace_block",),
    "grep": ("search",),
    "grep_search": ("search",),
    "ripgrep": ("search",),
    "rg": ("search",),
    "search_files": ("search", "find"),
    "glob": ("find",),
    "find_files": ("find",),
    "find_by_name": ("find",),
    "ls": ("find",),
    "list": ("find",),
    "list_dir": ("find",),
    "list_files": ("find",),
    "help": ("capability_help",),
    "tools": ("capability_help",),
    "outline": ("get_structure",),
    "symbols": ("get_structure",),
    "task": ("delegate_skill", "capture_task_thread"),
    "agent": ("delegate_skill",),
    "subagent": ("delegate_skill",),
}

_EXAMPLE_TOOL_ARGS: dict[str, dict[str, Any]] = {
    "exec": {"argv": ["pwd"]},
    "capability_help": {"topic": "core"},
    "find": {"pattern": "*"},
    "code_survey": {"path": "."},
    "env": {"action": "show"},
    "claim": {"action": "set", "claim_id": "<value>", "text": "<value>"},
    "apply_patch": {
        "patch": "*** Begin Patch\n*** Update File: <path>\n@@\n-old\n+new\n*** End Patch"
    },
}

_DEFAULT_TYPE_EXAMPLES: dict[str, Any] = {
    "str": "<value>",
    "int": 1,
    "float": 1.0,
    "bool": False,
    "list[str]": ["<value>"],
    "list[Any]": [],
    "dict[str, str]": {},
    "dict[str, Any]": {},
}

_STATIC_REPAIR_HINTS: tuple[tuple[frozenset[str], tuple[str, ...], str, dict[str, Any]], ...] = (
    (
        frozenset({"exec", "shell"}),
        ("argv must be a non-empty list[str]", "must be a string or scalar"),
        '- operation: {tool_name}\n  arguments:\n    argv: ["pwd"]',
        {"argv": ["pwd"]},
    ),
    (
        frozenset({"exec", "shell"}),
        ("cwd must be a string",),
        '- operation: {tool_name}\n  arguments:\n    argv: ["pwd"]\n    cwd: "."',
        {"argv": ["pwd"], "cwd": "."},
    ),
    (
        frozenset({"shell_script"}),
        ("script must be a non-empty string",),
        "- operation: shell_script\n  arguments:\n    script: |\n      pwd\n      ls -la",
        {"script": "pwd\nls -la"},
    ),
    (
        frozenset({"capability_help"}),
        ("topic must be a non-empty string",),
        "- operation: capability_help\n  arguments:\n    topic: core",
        {"topic": "core"},
    ),
    (
        frozenset({"apply_patch"}),
        ("patch must be a non-empty string", "patch must start with"),
        "- operation: apply_patch\n  arguments:\n    patch: |\n      *** Begin Patch\n      *** Update File: path/to/file.txt\n      @@\n      -old\n      +new\n      *** End Patch",
        {
            "patch": "*** Begin Patch\n*** Update File: path/to/file.txt\n@@\n-old\n+new\n*** End Patch"
        },
    ),
)


def get_active_tool_visibility() -> ToolVisibilityScope:
    """Return active tool visibility scope, defaulting to the core text-callable profile."""
    if (active := _ACTIVE_TOOL_VISIBILITY.get()) is not None:
        return active
    from ..capability_prompts import visible_tool_names

    return ToolVisibilityScope(
        visible_tools=visible_tool_names(profile="core", hidden_tools=()),
        lane="text-callable",
    )


@contextmanager
def active_tool_visibility(
    *,
    visible_tools: Iterable[str] | None = None,
    lane: str | None = None,
    capability: Any | None = None,
) -> Iterator[None]:
    """Scope visible tool names and advertisement lane for unknown-tool error rendering."""
    if capability is not None:
        from ..capability_prompts import resolve_effective_tool_visibility

        resolved = resolve_effective_tool_visibility(capability)
        scope = ToolVisibilityScope(
            visible_tools=resolved.tools,
            lane=resolved.lane,
            hidden_tools=tuple(capability.hidden_tools),
        )
    else:
        tools = (
            get_active_tool_visibility().visible_tools
            if visible_tools is None
            else tuple(dict.fromkeys(str(name) for name in visible_tools))
        )
        scope = ToolVisibilityScope(visible_tools=tools, lane=lane or "text-callable")
    token = _ACTIVE_TOOL_VISIBILITY.set(scope)
    try:
        yield
    finally:
        _ACTIVE_TOOL_VISIBILITY.reset(token)


def _suggest_visible_tools(requested: str, visible_tools: tuple[str, ...]) -> list[str]:
    lowered = requested.lower()
    visible_set = set(visible_tools)
    exact_ci = [name for name in visible_tools if name.lower() == lowered]
    alias_hits = [name for name in _EXTERNAL_TOOL_ALIASES.get(lowered, ()) if name in visible_set]
    fuzzy_hits = get_close_matches(lowered, visible_tools, n=3, cutoff=0.6)
    return list(dict.fromkeys([*exact_ci, *alias_hits, *fuzzy_hits]))


def _example_args_for_tool(tool_name: str) -> dict[str, Any]:
    if tool_name in _EXAMPLE_TOOL_ARGS:
        return _EXAMPLE_TOOL_ARGS[tool_name]
    from ..tools import REGISTRY

    tool = REGISTRY.get(tool_name)
    if tool is None:
        return {}
    return {
        arg: _DEFAULT_TYPE_EXAMPLES.get(tool.arg_types.get(arg, "str"), "<value>")
        for arg in tool.required_args
    }


def _format_yaml_value(value: Any) -> str:
    if isinstance(value, str) and value == "<value>":
        return value
    return json.dumps(value)


def _format_call_shape(tool_name: str, args: dict[str, Any], *, lane: str) -> str:
    if lane == "native":
        return f"call function {tool_name} with arguments {json.dumps(args)}"
    if not args:
        return f"- operation: {tool_name}\n  arguments: {{}}"
    lines = [f"- operation: {tool_name}", "  arguments:"]
    for key, value in args.items():
        if isinstance(value, str) and "\n" in value:
            lines.append(f"    {key}: |")
            lines.extend(f"      {part}" for part in value.splitlines())
        else:
            lines.append(f"    {key}: {_format_yaml_value(value)}")
    return "\n".join(lines)


def _format_example_call(tool_name: str, *, lane: str) -> str:
    return _format_call_shape(tool_name, _example_args_for_tool(tool_name), lane=lane)


def _resolve_repair_tool_name(tool_name: str, scope: ToolVisibilityScope) -> str | None:
    if scope.lane == "none" or not scope.visible_tools:
        return None
    from .registry import _TOOL_ALIASES

    canonical = _TOOL_ALIASES.get(tool_name, tool_name)
    if canonical in scope.hidden_tools or tool_name in scope.hidden_tools:
        return None
    if scope.lane == "native":
        visible = set(scope.visible_tools)
        if tool_name in visible:
            return tool_name
        if canonical in visible:
            return canonical
        return None
    return tool_name


def unknown_tool_guidance(*, tool_name: str, detail: str) -> str | None:
    """Return actionable recovery guidance for unknown-tool errors within active visibility."""
    scope = get_active_tool_visibility()
    if scope.lane == "none" or not scope.visible_tools:
        return None
    requested = detail[len("unknown tool:") :].strip() or tool_name
    suggestions = _suggest_visible_tools(requested, scope.visible_tools)
    lines: list[str] = []
    if suggestions:
        lines.append(f"did you mean: {', '.join(suggestions)}")
    lines.append(f"available tools: {', '.join(scope.visible_tools)}")
    if "capability_help" in scope.visible_tools:
        help_shape = '{"topic": "core"}' if scope.lane == "native" else "topic: core or <tool_name>"
        lines.append(f"hint: call capability_help ({help_shape}) for tool schemas")
    example_tool = (
        suggestions[0]
        if suggestions
        else (
            "capability_help"
            if "capability_help" in scope.visible_tools
            else scope.visible_tools[0]
        )
    )
    lines.append("next valid shape:")
    lines.append(_format_example_call(example_tool, lane=scope.lane))
    return "\n".join(lines)


def repair_hint_for_error(*, tool_name: str, detail: str) -> str | None:
    """Return a lane-appropriate repair hint for malformed arguments on visible known tools."""
    scope = get_active_tool_visibility()
    effective_tool = _resolve_repair_tool_name(tool_name, scope)
    if effective_tool is None:
        return None
    missing_match = re.search(r"missing (.+)$", detail)
    if detail.startswith("invalid arguments for tool ") and missing_match is not None:
        missing = [part.strip() for part in missing_match.group(1).split(",") if part.strip()]
        if missing:
            args = dict.fromkeys(missing, "<value>")
            return _format_call_shape(effective_tool, args, lane=scope.lane)
    for tools, needles, yaml_template, native_args in _STATIC_REPAIR_HINTS:
        if tool_name in tools and any(needle in detail for needle in needles):
            if scope.lane == "native":
                return _format_call_shape(effective_tool, native_args, lane="native")
            return yaml_template.format(tool_name=effective_tool)
    return None
