from collections.abc import Iterable
from dataclasses import dataclass

from .assets.loader import load_packaged_asset
from .backend_policy import BackendGenerationPolicy, default_backend_policy
from .config import DEFAULT_CAPABILITY_ADVERTISEMENT, CapabilityAdvertisementPolicy
from .tools import REGISTRY, SHELL_ALLOWED

_CORE_TOOLS = (
    "read_file",
    "search",
    "find",
    "write_file",
    "replace_block",
    "apply_patch",
    "exec",
    "shell_script",
    "capability_help",
    "capture_task_thread",
    "env",
    "claim",
    "skill",
)
_DEBUG_TOOLS = ("capability_help", "echo_block", "get_structure", "code_survey", "replace_range")

_TOOL_SUMMARIES: dict[str, str] = {
    "echo": "echo back provided text",
    "read_file": "read UTF-8 files inside the workspace, optionally by line range",
    "search": "search workspace text with rg",
    "find": "find workspace files or directories by glob pattern",
    "write_file": "create, append, or overwrite a workspace file with explicit content; writes obey tool_writes.newline_style",
    "echo_block": "echo multiline block payload for YAML/debug diagnostics",
    "get_structure": "map Python def/class structure for a file or directory",
    "code_survey": "report largest Python files/functions/classes for decomposition planning",
    "replace_range": "replace an explicit line range in a workspace file; writes obey tool_writes.newline_style",
    "exec": "run bounded direct subprocess commands inside the workspace (argv without shell interpretation)",
    "shell_script": "run bounded shell scripts inside the workspace",
    "replace_block": "replace a block of text in a workspace file; writes obey tool_writes.newline_style",
    "apply_patch": "apply structured multi-file patches with strict context matching; add/update writes obey tool_writes.newline_style",
    "capture_task_thread": "synchronously defer side threads, cleanup, risks, or blockers to the task tracker",
    "env": "inspect redacted environment profiles (action: list) or effective settings before executable bindings (action: show)",
    "claim": "propose, update, or retire a model-attributed branch claim (action: set or retire)",
    "skill": "activate an agent skill on-demand to load its instructions and companion scripts",
    "activate_skill": "activate an agent skill on-demand to load its instructions and companion scripts",
    "delegate_skill": "delegate a bounded task to an isolated skill inference worker with a curated context packet",
}


def tool_summary(name: str) -> str:
    return _TOOL_SUMMARIES.get(name, name)


def _shell_limits(
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str:
    commands = SHELL_ALLOWED if shell_allowed_commands is None else shell_allowed_commands
    allowed = (
        ", ".join(sorted({str(cmd).strip() for cmd in commands if str(cmd).strip()})) or "(none)"
    )
    return (
        "exec/shell_script are workspace-bounded; timeout_s accepts any positive integer and omitted values use "
        f"shell.assistant_timeout_s; allowed commands (shell.allowed_commands): {allowed}"
    )


def _load_template(name: str) -> str:
    raw = load_packaged_asset("prompts", f"dynamic/capabilities/{name}", suffix=".txt").content
    if raw.startswith("---\n"):
        marker = "\n---\n"
        end = raw.find(marker, 4)
        if end != -1:
            return raw[end + len(marker) :].strip()
    return raw.strip()


_TOOL_SHAPE_HINTS: dict[str, str] = {
    "echo": "- operation: echo\n  arguments:\n    text: hello",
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
    "exec": '- operation: exec\n  arguments:\n    argv: ["pwd"]',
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
    "echo_block": "- operation: echo_block\n  arguments:\n    block: |\n      line one\n      line two",
    "get_structure": "- operation: get_structure\n  arguments:\n    path: src",
    "code_survey": "- operation: code_survey\n  arguments:\n    path: src/toas\n    top_n: 15",
    "replace_range": (
        "- operation: replace_range\n"
        "  arguments:\n"
        "    path: src/app.py\n"
        "    start_line: 10\n"
        "    end_line: 14\n"
        "    replacement_block: |\n"
        "      def new_fn():\n"
        "          return 1\n"
    ),
    "replace_block": (
        "- operation: replace_block\n"
        "  arguments:\n"
        "    path: src/app.py\n"
        "    search_block: old\n"
        "    replacement_block: new\n"
        "    match_mode: default"
    ),
    "apply_patch": (
        "- operation: apply_patch\n"
        "  arguments:\n"
        "    patch: |\n"
        "      *** Begin Patch\n"
        "      *** Update File: src/app.py\n"
        "      @@\n"
        "      -old\n"
        "      +new\n"
        "      *** End Patch"
    ),
    "capture_task_thread": (
        "- operation: capture_task_thread\n"
        "  arguments:\n"
        '    title: "refactor session path resolution"\n'
        '    kind: "cleanup"\n'
        '    evidence: "duplicate logic in cli.py and operator_api.py"\n'
        "    active_task_id: 677\n"
        '    scope_hint: "micro"'
    ),
    "env": "- operation: env\n  arguments:\n    action: show",
    "claim": (
        "- operation: claim\n"
        "  arguments:\n"
        "    action: set\n"
        "    claim_id: coordinate_order\n"
        '    text: "dataset_b stores (lat, lon) while dataset_a stores (lon, lat)"'
    ),
    "skill": "- operation: skill\n  arguments:\n    name: record-task",
    "activate_skill": "- operation: skill\n  arguments:\n    name: record-task",
    "delegate_skill": (
        "- operation: delegate_skill\n"
        "  arguments:\n"
        "    name: code-review\n"
        '    task: "Review src/app.py for error-handling gaps"\n'
        "    context_files:\n"
        "      - path: src/app.py\n"
        "        start_line: 1\n"
        "        end_line: 80"
    ),
}


def _tool_shape_hint(name: str) -> str:
    return _TOOL_SHAPE_HINTS.get(name, f"- operation: {name}\n  arguments: {{}}")


def _profile_tool_names(profile: str) -> list[str]:
    if profile == "core":
        return [name for name in _CORE_TOOLS if name in REGISTRY]
    if profile == "debug":
        names = set(_CORE_TOOLS) | set(_DEBUG_TOOLS)
        return [name for name in sorted(names) if name in REGISTRY]
    return sorted(REGISTRY)


def _visible_tool_names(profile: str, hidden_tools: tuple[str, ...]) -> list[str]:
    hidden = {name for name in hidden_tools if isinstance(name, str)}
    return [name for name in _profile_tool_names(profile) if name not in hidden]


def visible_tool_names(
    *, profile: str = "core", hidden_tools: tuple[str, ...] = ()
) -> tuple[str, ...]:
    """Return effective registry tool names for prompt composition."""
    return tuple(_visible_tool_names(profile, hidden_tools))


@dataclass(frozen=True)
class EffectiveToolVisibility:
    """Resolved visible tool names and active advertisement lane for a capability policy."""

    tools: tuple[str, ...]
    lane: str


def resolve_effective_tool_visibility(
    capability: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
) -> EffectiveToolVisibility:
    """Resolve effective visible tool names and active lane from capability advertisement policy."""
    lane = capability.lane
    if lane == "none":
        return EffectiveToolVisibility(tools=(), lane="none")
    visible = visible_tool_names(profile=capability.profile, hidden_tools=capability.hidden_tools)
    if lane == "text-callable":
        return EffectiveToolVisibility(tools=visible, lane="text-callable")
    visible_set = set(visible)
    if lane == "native":
        tools = (
            visible
            if capability.native_tools is None
            else tuple(
                name for name in dict.fromkeys(capability.native_tools) if name in visible_set
            )
        )
        return EffectiveToolVisibility(tools=tools, lane="native")
    if capability.native_tools is not None:
        tools = tuple(
            name for name in dict.fromkeys(capability.native_tools) if name in visible_set
        )
        return EffectiveToolVisibility(tools=tools, lane="native")
    if capability.native_echo:
        tools = tuple(name for name in ("echo",) if name in visible_set)
        return EffectiveToolVisibility(tools=tools, lane="native")
    return EffectiveToolVisibility(tools=visible, lane="text-callable")


def _render_python_toolset_signatures(tools: tuple[str, ...]) -> list[str]:
    lines = [
        "### TOAS TOOL DEFINITIONS",
        "",
        "Call declarative TOAS tools inside a `python exec toolset=toas` fence using keyword arguments "
        '(optional `intent="..."`, or `ref("<block_id>")` to reuse a prior inert block):',
        "",
        "```python inert",
    ]
    for name in tools:
        tool = REGISTRY[name]
        params = list(tool.required_args) + [f"{opt}=..." for opt in tool.optional_args]
        sig = f"toas.{name}({', '.join(params)})"
        if tool.default_args:
            sig = f"{sig}  # defaults: {', '.join(tool.default_args)}"
        lines.append(sig)
    lines.append("```")
    return lines


def render_python_toolset_definitions(
    *,
    profile: str = "core",
    hidden_tools: tuple[str, ...] = (),
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str:
    """Render a YAML-free fence-lane tool inventory using ``python exec toolset=toas``."""
    tools = visible_tool_names(profile=profile, hidden_tools=hidden_tools)
    lines = [
        *_render_python_toolset_signatures(tools),
        "",
        _shell_limits(shell_allowed_commands),
    ]
    if "skill" in tools or "activate_skill" in tools:
        from .skills import render_skills_catalog

        hint = 'Activate a skill on-demand using `/skill <name>` or `toas.skill(name="<name>")` inside `python exec toolset=toas`.'
        lines.extend(
            [
                "",
                "Available Skills:",
                render_skills_catalog(advertisement=skill_advertisement, activation_hint=hint),
            ]
        )
    return "\n".join(lines)


def render_tool_signature_lines(tools: Iterable[str]) -> list[str]:
    """Render compact YAML signature lines for each registered tool name."""
    lines = ["tools:"]
    for name in tools:
        tool = REGISTRY[name]
        required = ", ".join(tool.required_args) if tool.required_args else "none"
        optional = f", optional: {', '.join(tool.optional_args)}" if tool.optional_args else ""
        lines.append(f"- {name} (args: {required}{optional})")
        if tool.default_args:
            lines.append(f"  defaults: {', '.join(tool.default_args)}")
    return lines


def render_tool_definitions(
    *,
    profile: str = "core",
    hidden_tools: tuple[str, ...] = (),
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
    canonical_arguments_key: str = "arguments",
    inert_schema: bool = False,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str:
    """Render the text-callable tool inventory at an explicit prompt position."""
    if canonical_arguments_key not in {"arguments", "params", "args"}:
        raise ValueError(f"unsupported canonical arguments key: {canonical_arguments_key}")

    tools = visible_tool_names(profile=profile, hidden_tools=hidden_tools)
    lines = [
        "### TOAS TOOL DEFINITIONS",
        "",
        "When invoking workspace actions, use only the following effective tool signatures:",
        "",
        "```yaml",
        *render_tool_signature_lines(tools),
    ]
    lines.extend(
        [
            "```",
            "",
            _shell_limits(shell_allowed_commands),
            "",
            "Schema format:",
            "",
            "```yaml inert" if inert_schema else "```yaml",
            "operation: <operation_name>",
            f"{canonical_arguments_key}:",
            "  key: value",
            "intent: <why_this_action_is_being_taken>",
            "```",
            "",
            "Compatibility aliases are accepted: `tool_name` for `operation`, "
            f"and `args`/`arguments`/`params` for `{canonical_arguments_key}`; "
            "`intention` is accepted for `intent`.",
        ]
    )
    if "skill" in tools or "activate_skill" in tools:
        from .skills import render_skills_catalog

        lines.extend(
            ["", "Available Skills:", render_skills_catalog(advertisement=skill_advertisement)]
        )
    return "\n".join(lines)


def render_capability_overview(
    policy: BackendGenerationPolicy | None = None,
    *,
    profile: str = "core",
    hidden_tools: tuple[str, ...] = (),
) -> str:
    policy = policy or default_backend_policy()
    visible_tools = _visible_tool_names(profile, hidden_tools)
    tool_lines = "\n".join(
        f"- `{name}`: {tool_summary(name)} (required args: {', '.join(REGISTRY[name].required_args) or 'none'})"
        for name in visible_tools
    )
    shape_lines = "\n".join(
        f"`{name}` example:\n```yaml\n{_tool_shape_hint(name)}\n```" for name in visible_tools
    )
    avoid_terms = ", ".join(f"`{term}`" for term in policy.avoid_terms)

    capture_task_thread_policy = ""
    if "capture_task_thread" in visible_tools:
        capture_task_thread_policy = """

Task Capture Policy (when using `capture_task_thread`):
- Trigger: Call when encountering a tangent, cleanup, follow-up, blocker, missing test, or risk that is outside the immediate scope of the primary task.
- Fork Rule: The tool call acts as a fork marker that transfers the side thread out of the current conversation. Do not pursue the side thread inline.
- Payloads: Keep arguments minimal and concise (concise title, short explanation of evidence).
- Resume: On receiving a `continue` directive in the tool outcome, immediately return to the primary task in your next response. Do not bloat the conversation context with details of the captured task."""

    template = _load_template("overview_v1")
    return template.format(
        profile=profile,
        tool_lines=tool_lines,
        shape_lines=shape_lines,
        shell_limits=_shell_limits(),
        avoid_terms=avoid_terms,
        capture_task_thread_policy=capture_task_thread_policy,
    )


_REPO_WORK_CAPABILITY_LINES: tuple[tuple[frozenset[str], tuple[str, ...]], ...] = (
    (
        frozenset({"read_file"}),
        (
            "- `read_file` for reading workspace files (`arguments.path`), optionally windowed by "
            "`arguments.start_line`/`arguments.end_line`, optionally spill-bounded by "
            "`max_lines`/`max_bytes`/`max_line_length` on the call envelope, and optionally numbered with `arguments.show_line_numbers`.",
        ),
    ),
    (
        frozenset({"search"}),
        (
            "- `search` for searching workspace text (`arguments.query`, optional `arguments.path`) when explicit structured matches/limits are needed.",
        ),
    ),
    (
        frozenset({"find"}),
        (
            "- `find` for listing workspace files or directories (`arguments.path`, optional `arguments.pattern`, `arguments.kind`, `arguments.max_depth`, `arguments.limit`).",
        ),
    ),
    (
        frozenset({"exec", "shell_script"}),
        (
            "- `shell` for bounded workspace-local commands (`arguments.argv` list[str], not `command`).",
            "- for fast first-pass repo discovery, prefer `$ rg ...` via user-shell shorthand before switching to structured `search`.",
        ),
    ),
    (
        frozenset({"shell_script"}),
        ("- `shell_script` for bounded multiline/pipeline shell text (`arguments.script`).",),
    ),
    (
        frozenset({"replace_block"}),
        (
            "- `replace_block` for targeted text replacements (`arguments.path`, `arguments.search_block`, `arguments.replacement_block`).",
        ),
    ),
    (
        frozenset({"apply_patch"}),
        (
            "- `apply_patch` for structured multi-file edits (`arguments.patch`); strict context matching, no silent relocation on mismatch.",
        ),
    ),
    (
        frozenset({"code_survey"}),
        (
            "- `code_survey` for ranked module/function/class size diagnostics (`arguments.path`, optional `arguments.top_n`).",
        ),
    ),
    (
        frozenset({"write_file"}),
        (
            "- `write_file` for explicit file creation, append, or overwrite (`arguments.path`, `arguments.content`, optional `arguments.append`, optional `arguments.force`).",
        ),
    ),
    (
        frozenset({"write_file", "replace_range", "replace_block", "apply_patch"}),
        (
            "- file-writing tools honor `tool_writes.newline_style`: `auto` preserves an existing file's newline style and defaults new files to LF; `lf` and `crlf` force those styles.",
        ),
    ),
    (
        frozenset({"capture_task_thread"}),
        (
            "- `capture_task_thread` for synchronously deferring side threads, cleanup, blockers, or missing tests (`arguments.title`, `arguments.kind`).",
        ),
    ),
    (
        frozenset({"env"}),
        (
            "- `env` for read-only inspection of environment profiles (`arguments.action` `list`) or effective settings before executable bindings (`show`), without values or paths.",
        ),
    ),
    (
        frozenset({"claim"}),
        (
            "- `claim` for proposing, updating, or retiring a model-attributed branch claim (`arguments.action` `set`|`retire`, `arguments.claim_id`, `arguments.text` for `set`; never modifies operator claims).",
        ),
    ),
    (
        frozenset({"capability_help"}),
        (
            "- `capability_help` for compact on-demand tool/policy detail by topic or tool name (`arguments.topic`).",
            "- if argument shape is uncertain before first callable action, run `capability_help` first (for example topic `shell`).",
        ),
    ),
)


def render_capability_repo_work(
    *,
    profile: str = "core",
    hidden_tools: tuple[str, ...] = (),
) -> str:
    visible = set(_visible_tool_names(profile, hidden_tools))
    lines = [
        line
        for tools_set, group in _REPO_WORK_CAPABILITY_LINES
        if tools_set & visible
        for line in group
    ]
    lines.append(
        "- transcript/history inspection through transcript projection, LLM-input projection, and history/head controls."
    )
    template = _load_template("repo-work_v1")
    return template.format(capability_lines="\n".join(lines))


def render_capability_start_here() -> str:
    return _load_template("start-here_v1")
