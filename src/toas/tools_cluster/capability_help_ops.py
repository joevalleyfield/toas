from __future__ import annotations

import functools
from collections.abc import Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from ..assets.loader import load_packaged_asset
from ..yaml_loader import safe_load_yaml

CAPABILITY_TOPICS: dict[str, tuple[str, ...]] = {
    "core": (
        "read_file",
        "search",
        "find",
        "replace_block",
        "apply_patch",
        "exec",
        "shell_script",
        "procedure",
        "env",
        "claim",
    ),
    "editing": (
        "read_file",
        "search",
        "find",
        "replace_block",
        "apply_patch",
        "replace_range",
        "write_file",
    ),
    "shell": ("exec", "shell_script"),
    "runtimes": ("shell_script", "python_script", "powershell_script", "interpreter_script"),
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
    "search": "- operation: search\n  arguments:\n    query: TODO\n    path: .",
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
    "python_script": (
        "- operation: python_script\n"
        "  arguments:\n"
        '    runtime: ["uv", "run", "python"]\n'
        "    script: |\n"
        "      print('hello')"
    ),
    "powershell_script": (
        "- operation: powershell_script\n"
        "  arguments:\n"
        '    runtime: ["powershell", "-NoProfile"]\n'
        "    script: |\n"
        "      Write-Output 'hello'"
    ),
    "interpreter_script": (
        "- operation: interpreter_script\n"
        "  arguments:\n"
        "    language: sql\n"
        '    runtime: ["sqlite3"]\n'
        "    script: |\n"
        "      select 1;"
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
    "echo_block": "- operation: echo_block\n  arguments:\n    block: |\n      line one\n      line two",
    "get_structure": "- operation: get_structure\n  arguments:\n    path: src",
    "code_survey": ("- operation: code_survey\n  arguments:\n    path: src/toas\n    top_n: 15"),
    "capability_help": "- operation: capability_help\n  arguments:\n    topic: core",
    "env": "- operation: env\n  arguments:\n    action: show",
    "claim": (
        "- operation: claim\n"
        "  arguments:\n"
        "    action: set\n"
        "    claim_id: coordinate_order\n"
        '    text: "dataset_b stores (lat, lon) while dataset_a stores (lon, lat)"'
    ),
    "procedure": "- operation: procedure\n  arguments:\n    name: repo_discovery_triage_v1",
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


_TOOL_SUMMARIES: dict[str, str] = {
    "echo": "echo back provided text",
    "read_file": "read UTF-8 files inside the workspace, optionally by line range",
    "search": "search workspace text with rg",
    "find": "find workspace files or directories by glob pattern",
    "write_file": "create, append, or overwrite a workspace file with explicit content",
    "echo_block": "echo multiline block payload for YAML/debug diagnostics",
    "get_structure": "map Python def/class structure for a file or directory",
    "code_survey": "report largest Python files/functions/classes for decomposition planning",
    "replace_range": "replace an explicit line range in a workspace file",
    "exec": "run bounded direct subprocess commands inside the workspace (argv without shell interpretation)",
    "shell_script": "run bounded shell scripts inside the workspace",
    "replace_block": "replace a block of text in a workspace file",
    "apply_patch": "apply structured multi-file patches with strict context matching",
    "capability_help": "return capability/tool detail by topic or tool name",
    "procedure": "load and execute a named reusable procedure asset",
    "capture_task_thread": "synchronously defer side threads, cleanup, risks, or blockers to the task tracker",
    "env": "inspect redacted environment profiles (action: list) or effective settings before executable bindings (action: show)",
    "claim": "propose, update, or retire a model-attributed branch claim (action: set or retire)",
    "python_script": "run Python scripts inside the workspace",
    "powershell_script": "run PowerShell scripts inside the workspace",
    "interpreter_script": "run language scripts via configured runtime inside the workspace",
    "delegate_skill": "delegate a bounded task to an isolated skill inference worker with a curated context packet",
}

_STATIC_TOOL_DETAILS: dict[str, tuple[str, ...]] = {
    "capability_help": (
        "  topics: core, editing, shell, runtimes, debug, all, operator-commands, config, config.<topic>, or any single tool name",
    ),
    "shell_script": (
        '  runtime: fence `bash exec [runtime="..."]`; default auto-selects `sh -lc` (or `bash`/`sh`/`cmd.exe` on Windows) unless `runtime.shell_runtime` is set',
        "  argv shape: inline `script` runs `[*runtime, <script_text>]` (include any command flag like `-lc` or `-Command`); staged `path` runs `[*runtime, <path>]`",
    ),
    "python_script": (
        '  runtime: fence `python exec [runtime="..."]`; default is the active Python interpreter unless `runtime.python_runtime` is set',
        '  argv shape: stages to `.py` and runs `[*runtime, <path>]` (e.g. `runtime="uv run python"`)',
    ),
    "powershell_script": (
        '  runtime: fence `powershell exec [runtime="..."]`; default is `pwsh` (falling back to `powershell` on Windows) unless `runtime.powershell_runtime` is set',
        "  argv shape: stages to `.ps1` and runs `[*runtime, <path>]`; auto-inserts `-File` before `<path>` for `pwsh`/`powershell` when no mode flag (`-File`/`-Command`/`-EncodedCommand`) is given",
    ),
    "interpreter_script": (
        '  runtime: fence `<lang> exec runtime="..."`; explicit `runtime` is required (no default)',
        "  argv shape: stages to a scratch file and runs `[*runtime, <path>]` (include any file-execution flag the interpreter needs)",
    ),
    "env": (
        "  callable shape: use `arguments.action` (`list` or `show`), without values, paths or mutations",
    ),
    "claim": (
        "  callable shape: use `arguments.action` (`set` or `retire`), `arguments.claim_id`, and `arguments.text` (required for `set`)",
        "  authority: tool calls always record `authority=model` and cannot overwrite, retire, or promote operator-confirmed claims",
    ),
    "apply_patch": (
        "  callable shape: use `arguments.patch` with *** Begin Patch / *** End Patch envelope",
        "  behavior: fails on context mismatch; does not silently relocate edits",
    ),
    "code_survey": (
        "  callable shape: use `arguments.path` (optional, default `src`) and `arguments.top_n` (optional, default 20)",
        "  behavior: Python-only AST survey; skips files with parse errors and reports them",
    ),
    "read_file": (
        "  callable shape: use `arguments.path` plus optional `arguments.start_line`, `arguments.end_line`, "
        "`arguments.show_line_numbers`, and call-envelope spill bounds (`max_lines`, `max_bytes`, `max_line_length`)",
        "  behavior: `start_line`/`end_line` define the line window; "
        "`max_lines`/`max_bytes`/`max_line_length` control inline spill/truncation without dropping data; "
        "`show_line_numbers` affects display only",
    ),
    "replace_block": (
        "  indentation: in default mode, when direct matching fails and `search_indent` is omitted, one uniform extra leading prefix is inferred and retained; strict/lax modes and explicit indent controls remain authoritative",
    ),
    "write_file": (
        "  overwrite policy: missing files are created, append=true is non-destructive, and replacing an existing file requires either jj-captured current content or force=true",
    ),
}


@functools.lru_cache(maxsize=8)
def _parse_delegate_skill_help(content: str) -> tuple[tuple[str, ...], str]:
    parsed = safe_load_yaml(content)
    details = tuple(f"  {line}" for line in parsed["details"])
    return details, str(parsed["example"]).strip()


def _load_delegate_skill_help() -> tuple[tuple[str, ...], str]:
    return _parse_delegate_skill_help(
        load_packaged_asset("help", "delegate_skill", suffix=".yaml").content
    )


def tool_summary(name: str) -> str:
    return _TOOL_SUMMARIES.get(name, name)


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
    timeout_label = (
        "unbounded" if deps.assistant_timeout_s is None else f"{deps.assistant_timeout_s}s"
    )
    lines = [f"- `{name}`: {tool_summary(name)}", f"  required args: {required}"]
    if name in {"exec", "shell_script"}:
        if name == "exec":
            lines.append(
                "  callable shape: use `arguments.argv` as list[str] (direct subprocess without shell interpretation; "
                "use `shell_script` for operators like `&&` and `|`). "
                "To run a program in a subdirectory, set `cwd` instead of starting `argv` with `cd`."
            )
            limit = "allowed commands (shell.allowed_commands)"
        else:
            lines.append(
                "  callable shape: use `arguments.script` as shell text for multiline/operators"
            )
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
    if name in {"write_file", "replace_range", "replace_block", "apply_patch"}:
        lines.append(
            "  newline policy: writes obey `tool_writes.newline_style` (`auto` preserves existing file style and defaults new files to LF; `lf`/`crlf` force that style)"
        )
    lines.extend(_STATIC_TOOL_DETAILS.get(name, ()))
    example = TOOL_EXAMPLES.get(name)
    if name == "delegate_skill":
        detail_lines, example = _load_delegate_skill_help()
        lines.extend(detail_lines)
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

    candidates = sorted(
        set(CAPABILITY_TOPICS) | set(deps.registry) | {"all", OPERATOR_COMMAND_TOPIC}
    )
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

    subtopic = requested[len("config") :].lstrip(". ").strip() or None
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
        raise RuntimeError(
            "invalid arguments for tool capability_help: topic must be a non-empty string"
        )
    requested = topic.strip().lower()
    if config_result := _run_config_capability_help(requested):
        return config_result
    normalized = resolve_capability_topic(requested, deps=deps)
    operator_topic = normalized == OPERATOR_COMMAND_TOPIC
    user_cmd = (
        "/help commands"
        if operator_topic
        else "/help runtime"
        if normalized == "runtimes"
        else "/help tools"
    )
    if operator_topic:
        entries = [entry.name for entry in deps.operator_commands]
        lines = [
            f"capability help: {normalized}",
            f"user command: {user_cmd}",
            *operator_command_lines(deps=deps),
        ]
    else:
        entries = list(select_tools_for_topic(normalized, deps=deps))
        lines = [f"capability help: {normalized}", f"user command: {user_cmd}"]
        if normalized != requested:
            lines.append(f"normalized from topic: {requested}")
        lines.append(
            "aliases accepted: operation/tool_name, arguments/args/params, intent/intention"
        )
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
