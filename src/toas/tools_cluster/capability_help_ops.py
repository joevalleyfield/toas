from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

CAPABILITY_TOPICS: dict[str, tuple[str, ...]] = {
    "core": ("read_file", "search", "find", "replace_block", "apply_patch", "exec", "shell_script", "procedure"),
    "editing": ("read_file", "search", "find", "replace_block", "apply_patch", "replace_range", "write_file"),
    "shell": ("exec", "shell_script"),
    "debug": ("capability_help", "echo_block", "get_structure", "code_survey", "replace_range"),
}

TOOL_EXAMPLES: dict[str, str] = {
    "read_file": (
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/step.py\n"
        "    start_line: 10\n"
        "    end_line: 20\n"
        "    show_line_numbers: true"
    ),
    "search": '- operation: search\n  arguments:\n    query: TODO\n    path: .',
    "find": '- operation: find\n  arguments:\n    pattern: "*.py"\n    path: .',
    "replace_block": (
        "- operation: replace_block\n"
        "  arguments:\n"
        "    path: src/app.py\n"
        "    search_block: old\n"
        "    replacement_block: new\n"
        "    match_mode: default"
    ),
    "replace_range": (
        "- operation: replace_range\n"
        "  arguments:\n"
        "    path: src/app.py\n"
        "    start_line: 10\n"
        "    end_line: 14\n"
        "    replacement_block: |\n"
        "      def new_fn():\n"
        "          return 1"
    ),
    "exec": (
        "- operation: exec\n"
        "  arguments:\n"
        '    argv: ["git", "log", "--oneline", "-10"]\n'
        "    cwd: path/to/nested-repo"
    ),
    "shell_script": (
        "- operation: shell_script\n"
        "  arguments:\n"
        "    script: |\n"
        "      find tasks/open -maxdepth 1 -type f | head -20"
    ),
    "write_file": (
        "- operation: write_file\n"
        "  arguments:\n"
        "    path: notes.txt\n"
        "    content: hello\n"
        "    append: false\n"
        "    force: false"
    ),
    "apply_patch": (
        "- operation: apply_patch\n"
        "  arguments:\n"
        "    patch: |\n"
        "      *** Begin Patch\n"
        "      *** Update File: notes.txt\n"
        "      @@\n"
        "      -old line\n"
        "      +new line\n"
        "      *** End Patch"
    ),
    "echo_block": '- operation: echo_block\n  arguments:\n    block: |\n      line one\n      line two',
    "get_structure": '- operation: get_structure\n  arguments:\n    path: src',
    "code_survey": (
        "- operation: code_survey\n"
        "  arguments:\n"
        "    path: src/toas\n"
        "    top_n: 15"
    ),
    "capability_help": '- operation: capability_help\n  arguments:\n    topic: core',
    "procedure": '- operation: procedure\n  arguments:\n    name: repo_discovery_triage_v1',
}


OPERATOR_COMMAND_TOPIC = "operator-commands"
OPERATOR_COMMAND_USER_ONLY_LINES: tuple[str, ...] = (
    "operator commands: the user runs them, not the model.",
    "hand the exact command over; do not attempt it.",
)


@dataclass(frozen=True)
class OperatorCommandEntry:
    """One operator command as rendered for the model lane."""

    name: str
    usage: str
    category: str


@dataclass(frozen=True)
class CapabilityHelpDeps:
    registry: dict
    shell_allowed: set[str]
    assistant_timeout_s: int | None = 5
    assistant_timeout_source: str = "default"
    operator_commands: tuple[OperatorCommandEntry, ...] = ()


def tool_summary(name: str) -> str:
    if name == "echo":
        return "echo back provided text"
    if name == "read_file":
        return "read UTF-8 files inside the workspace, optionally by line range"
    if name == "search":
        return "search workspace text with rg"
    if name == "find":
        return "find workspace files or directories by glob pattern"
    if name == "write_file":
        return "create, append, or overwrite a workspace file with explicit content"
    if name == "echo_block":
        return "echo multiline block payload for YAML/debug diagnostics"
    if name == "get_structure":
        return "map Python def/class structure for a file or directory"
    if name == "code_survey":
        return "report largest Python files/functions/classes for decomposition planning"
    if name == "replace_range":
        return "replace an explicit line range in a workspace file"
    if name == "exec":
        return "run bounded direct subprocess commands inside the workspace (argv without shell interpretation)"
    if name == "shell_script":
        return "run bounded shell scripts inside the workspace"
    if name == "replace_block":
        return "replace a block of text in a workspace file"
    if name == "apply_patch":
        return "apply structured multi-file patches with strict context matching"
    if name == "capability_help":
        return "return capability/tool detail by topic or tool name"
    if name == "procedure":
        return "load and execute a named reusable procedure asset"
    if name == "capture_task_thread":
        return "synchronously defer side threads, cleanup, risks, or blockers to the task tracker"
    if name == "python_script":
        return "run Python scripts inside the workspace"
    if name == "powershell_script":
        return "run PowerShell scripts inside the workspace"
    if name == "interpreter_script":
        return "run language scripts via configured runtime inside the workspace"
    return name


def tool_definitions(registry: Mapping[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Return structured argument definitions and summaries for registered tools."""
    if registry is None:
        from ..tools import REGISTRY

        effective_registry: Mapping[str, Any] = REGISTRY
    else:
        effective_registry = registry
    definitions: dict[str, dict[str, Any]] = {}
    for name in sorted(effective_registry):
        tool = effective_registry[name]
        defn: dict[str, Any] = {
            "description": tool_summary(name),
            "required_args": list(getattr(tool, "required_args", ())),
            "optional_args": list(getattr(tool, "optional_args", ())),
        }
        default_args = list(getattr(tool, "default_args", ()))
        if default_args:
            defn["default_args"] = default_args
        arg_types = dict(getattr(tool, "arg_types", {}))
        if arg_types:
            defn["arg_types"] = arg_types
        definitions[name] = defn
    return definitions


def tool_detail_lines(name: str, *, deps: CapabilityHelpDeps) -> list[str]:
    if name not in deps.registry:
        raise RuntimeError(f"unknown tool for capability help: {name}")
    required = ", ".join(deps.registry[name].required_args) or "none"
    timeout_label = "unbounded" if deps.assistant_timeout_s is None else f"{deps.assistant_timeout_s}s"
    lines = [f"- `{name}`: {tool_summary(name)}", f"  required args: {required}"]
    if name in {"exec", "shell_script"}:
        if name == "exec":
            lines.append(
                "  callable shape: use `arguments.argv` as list[str] (direct subprocess without shell interpretation; "
                "use `shell_script` for operators like `&&` and `|`)"
            )
            limit = "allowed commands (shell.allowed_commands)"
        else:
            lines.append("  callable shape: use `arguments.script` as shell text for multiline/operators")
            limit = "leading command must be allowed"
        lines.append(
            "  working directory: optional `arguments.cwd` defaults to the workspace root (`.`). "
            "Use a workspace-relative path to an existing directory within the workspace."
        )
        allowed = ", ".join(sorted(deps.shell_allowed))
        lines.append(
            "  timeout: any positive timeout_s; "
            f"omitted default {timeout_label} "
            f"(shell.assistant_timeout_s, source={deps.assistant_timeout_source})"
        )
        lines.append(f"  limits: workspace-bounded; {limit}: {allowed}")
    if name == "capability_help":
        lines.append(
            "  topics: core, editing, shell, debug, all, operator-commands, config, config.<topic>, or any single tool name"
        )
    if name == "apply_patch":
        lines.append("  callable shape: use `arguments.patch` with *** Begin Patch / *** End Patch envelope")
        lines.append("  behavior: fails on context mismatch; does not silently relocate edits")
    if name == "code_survey":
        lines.append("  callable shape: use `arguments.path` (optional, default `src`) and `arguments.top_n` (optional, default 20)")
        lines.append("  behavior: Python-only AST survey; skips files with parse errors and reports them")
    if name == "read_file":
        lines.append(
            "  callable shape: use `arguments.path` plus optional `arguments.start_line`, `arguments.end_line`, "
            "`arguments.show_line_numbers`, and call-envelope spill bounds (`max_lines`, `max_bytes`, `max_line_length`)"
        )
        lines.append(
            "  behavior: `start_line`/`end_line` define the line window; "
            "`max_lines`/`max_bytes`/`max_line_length` control inline spill/truncation without dropping data; "
            "`show_line_numbers` affects display only"
        )
    if name == "replace_block":
        lines.append("  indentation: in default mode, when direct matching fails and `search_indent` is omitted, one uniform extra leading prefix is inferred and retained; strict/lax modes and explicit indent controls remain authoritative")
    if name in {"write_file", "replace_range", "replace_block", "apply_patch"}:
        lines.append("  newline policy: writes obey `tool_writes.newline_style` (`auto` preserves existing file style and defaults new files to LF; `lf`/`crlf` force that style)")
    if name == "write_file":
        lines.append("  overwrite policy: missing files are created, append=true is non-destructive, and replacing an existing file requires either jj-captured current content or force=true")
    example = TOOL_EXAMPLES.get(name)
    if example:
        label = "  example:"
        if name == "exec":
            label += " Replace `path/to/nested-repo` with the path to your repository relative to the workspace root."
        lines.extend([label, f"```yaml\n{example}\n```"])
    return lines


def resolve_capability_topic(topic: str, *, deps: CapabilityHelpDeps) -> str:
    if (
        topic in CAPABILITY_TOPICS
        or topic == "all"
        or topic == OPERATOR_COMMAND_TOPIC
        or topic in deps.registry
    ):
        return topic
    aliases = {
        "capabilities": "core",
        "capability": "core",
        "help": "core",
        "tools": "all",
    }
    if topic in aliases:
        return aliases[topic]

    candidates = sorted(set(CAPABILITY_TOPICS) | set(deps.registry) | {"all", OPERATOR_COMMAND_TOPIC})
    best_name = ""
    best_ratio = 0.0
    for candidate in candidates:
        ratio = SequenceMatcher(a=topic, b=candidate).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_name = candidate
    if best_name and best_ratio >= 0.72:
        return best_name
    suggestion = f" (did you mean '{best_name}'?)" if best_name else ""
    raise RuntimeError(
        f"unknown capability_help topic: {topic}{suggestion}; "
        "operator command syntax lives in the operator lane -- the user runs /help <topic> "
        "(or call capability_help with topic 'operator-commands' or 'config')"
    )


def select_tools_for_topic(topic: str, *, deps: CapabilityHelpDeps) -> tuple[str, ...]:
    if topic == OPERATOR_COMMAND_TOPIC:
        return ()
    if topic in CAPABILITY_TOPICS:
        return tuple(name for name in CAPABILITY_TOPICS[topic] if name in deps.registry)
    if topic == "all":
        return tuple(sorted(deps.registry))
    if topic in deps.registry:
        return (topic,)
    raise RuntimeError(f"unknown capability_help topic: {topic}")


def operator_command_lines(*, deps: CapabilityHelpDeps) -> list[str]:
    lines = list(OPERATOR_COMMAND_USER_ONLY_LINES)
    for entry in deps.operator_commands:
        lines.append(f"- {entry.name} [{entry.category}]: {entry.usage}")
    return lines


def _run_config_capability_help(requested: str) -> dict | None:
    if requested != "config" and not requested.startswith(("config.", "config ")):
        return None
    from ..assets.help_catalog import render_config_help
    from ..config import valid_config_keys

    subtopic = requested[len("config"):].lstrip(". ").strip() or None
    body = render_config_help(subtopic, valid_keys=valid_config_keys())
    user_cmd = f"/help config {subtopic}" if subtopic else "/help config"
    header = "\n".join((f"user command: {user_cmd}", *OPERATOR_COMMAND_USER_ONLY_LINES))
    return {
        "tool_name": "capability_help",
        "ok": True,
        "summary": f"config help: {subtopic or 'overview'} (user: {user_cmd})",
        "topic": f"config.{subtopic}" if subtopic else "config",
        "operator_command": user_cmd,
        "tools": [],
        "commands": [],
        "content": f"{header}\n\n{body}",
    }


def run_capability_help(args: dict, *, deps: CapabilityHelpDeps) -> dict:
    topic = args.get("topic", "core")
    if not isinstance(topic, str) or not topic.strip():
        raise RuntimeError("invalid arguments for tool capability_help: topic must be a non-empty string")
    requested = topic.strip().lower()
    if config_result := _run_config_capability_help(requested):
        return config_result
    normalized = resolve_capability_topic(requested, deps=deps)
    operator_topic = normalized == OPERATOR_COMMAND_TOPIC
    user_cmd = "/help commands" if operator_topic else "/help tools"
    if operator_topic:
        entries = [entry.name for entry in deps.operator_commands]
        lines = [f"capability help: {normalized}", f"user command: {user_cmd}", *operator_command_lines(deps=deps)]
    else:
        entries = list(select_tools_for_topic(normalized, deps=deps))
        lines = [f"capability help: {normalized}", f"user command: {user_cmd}"]
        if normalized != requested:
            lines.append(f"normalized from topic: {requested}")
        lines.append("aliases accepted: operation/tool_name, arguments/args/params, intent/intention")
        for name in entries:
            lines.extend(tool_detail_lines(name, deps=deps))
    label = "command(s)" if operator_topic else "tool(s)"
    return {
        "tool_name": "capability_help",
        "ok": True,
        "summary": f"{normalized}: {len(entries)} {label}",
        "topic": normalized,
        "operator_command": user_cmd,
        "tools": [] if operator_topic else entries,
        "commands": entries if operator_topic else [],
        "content": "\n".join(lines),
    }
