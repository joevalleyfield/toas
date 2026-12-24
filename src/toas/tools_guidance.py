from __future__ import annotations

from .tools import REGISTRY as TOOL_REGISTRY
from .tools import SHELL_ALLOWED


def _tool_lines(
    *,
    compact: bool,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> list[str]:
    lines: list[str] = ["tools:"]
    lines.append("")
    for name in sorted(TOOL_REGISTRY):
        tool = TOOL_REGISTRY[name]
        args_str = ", ".join(tool.required_args) if tool.required_args else "none"
        lines.append(f"- {name} (args: {args_str})")
        if tool.optional_args:
            lines.append(f"  optional args: {', '.join(tool.optional_args)}")
        if tool.default_args:
            lines.append(f"  defaults: {', '.join(tool.default_args)}")
        if name == "search":
            lines.append(
                "  use when structured query/path/limit handling is needed; for first-pass discovery prefer `$ rg ...`."
            )
            lines.append(
                "  timeout: any positive timeout_s; omitted values use shell.assistant_timeout_s"
            )
        if name == "exec":
            commands = SHELL_ALLOWED if shell_allowed_commands is None else shell_allowed_commands
            allowed = (
                ", ".join(sorted({str(cmd).strip() for cmd in commands if str(cmd).strip()}))
                or "(none)"
            )
            lines.append(f"  allowed commands (shell.allowed_commands): {allowed}")
            lines.append(
                "  timeout: any positive timeout_s; omitted values use shell.assistant_timeout_s"
            )
            lines.append("  limits: workspace-bounded")
    lines.append("")
    lines.append("callable aliases: operation/tool_name, arguments/args/params, intent/intention")
    if not compact:
        lines.append(
            "use a single operation by default; use a YAML list for tightly coupled multi-file updates"
        )
    return lines


def render_tools_help_full() -> str:
    return "\n".join(_tool_lines(compact=False))


def render_tools_guidance_compact(
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str:
    return "\n".join(_tool_lines(compact=True, shell_allowed_commands=shell_allowed_commands))
