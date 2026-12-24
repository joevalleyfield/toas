from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .output_sections import has_output_section


@dataclass(frozen=True)
class ToolSpec:
    name: str
    required_args: tuple[str, ...]
    runner: Any
    optional_args: tuple[str, ...] = ()
    default_args: tuple[str, ...] = ()
    arg_types: dict[str, str] = field(default_factory=dict)
    arg_enums: dict[str, tuple[str, ...]] = field(default_factory=dict)
    spill_controls: bool = False


# Declared spill controls: agent-facing name -> the result keys the renderer reads.
SPILL_MODES: tuple[str, ...] = ("head", "tail", "head_tail", "error_focus", "head_shuf_tail")
SPILL_CONTROLS = {
    "max_lines": ("threshold_lines", "preview_lines"),
    "max_bytes": ("threshold_bytes",),
    "max_line_length": ("max_line_width",),
    "spill_mode": ("spill_mode",),
    "head_lines": ("head_lines",),
    "tail_lines": ("tail_lines",),
}
SPILL_CONTROL_TYPES: dict[str, str] = {
    "max_lines": "int",
    "max_bytes": "int",
    "max_line_length": "int",
    "spill_mode": "str",
    "head_lines": "int",
    "tail_lines": "int",
}
SPILL_CONTROL_ENUMS: dict[str, tuple[str, ...]] = {"spill_mode": SPILL_MODES}
_NON_NEGATIVE_CONTROLS = frozenset({"head_lines", "tail_lines"})
_BOUNDING_CONTROLS = {"max_lines", "max_bytes"}


_SCRIPT_TOOLS = {"shell_script", "python_script", "powershell_script", "interpreter_script"}
SCRIPT_STREAMS: ContextVar[str | None] = ContextVar("script_streams", default=None)
SCRIPT_SECTIONS: ContextVar[str | None] = ContextVar("script_sections", default=None)
SCRIPT_DEFAULT_SECTIONS: ContextVar[str | None] = ContextVar(
    "script_default_sections", default=None
)
SCRIPT_WORKSPACE_ROOT: ContextVar[Path | None] = ContextVar("script_workspace_root", default=None)
_ROLE_SECTIONS_POLICY: ContextVar[tuple[str, str, bool] | None] = ContextVar(
    "role_sections_policy", default=None
)


@contextmanager
def active_shell_sections_policy(
    user_sections: str,
    assistant_sections: str,
    show_silent: bool = False,
) -> Iterator[None]:
    token = _ROLE_SECTIONS_POLICY.set((user_sections, assistant_sections, show_silent))
    try:
        yield
    finally:
        _ROLE_SECTIONS_POLICY.reset(token)


def _resolve_shell_sections_policy(*, workdir: Path | None = None) -> tuple[str, str, bool]:
    policy = _ROLE_SECTIONS_POLICY.get()
    if policy is None:
        from ..config import config_from_discovered_paths

        shell_cfg = config_from_discovered_paths(workdir=(workdir or Path.cwd()).resolve()).shell
        policy = (shell_cfg.user_sections, shell_cfg.assistant_sections, shell_cfg.show_silent)
    return policy


def resolve_default_shell_sections(role: str, *, workdir: Path | None = None) -> str:
    user_sections, assistant_sections, _ = _resolve_shell_sections_policy(workdir=workdir)
    return user_sections if role == "user" else assistant_sections


def resolve_default_show_silent(*, workdir: Path | None = None) -> bool:
    return _resolve_shell_sections_policy(workdir=workdir)[2]


_TOOL_ALIASES: dict[str, str] = {
    "shell": "exec",
}


def get_tool(registry: Mapping[str, ToolSpec], name: str) -> ToolSpec:
    resolved = _TOOL_ALIASES.get(name, name)
    try:
        return registry[resolved]
    except KeyError as exc:
        raise RuntimeError(f"unknown tool: {name}") from exc


def validate_call(registry: Mapping[str, ToolSpec], call: dict) -> tuple[ToolSpec, dict[str, Any]]:
    tool = get_tool(registry, call["tool_name"])
    args = call.get("args", {})

    missing = [name for name in tool.required_args if name not in args]
    if missing:
        raise RuntimeError(f"invalid arguments for tool {tool.name}: missing {', '.join(missing)}")

    return tool, args


def parse_spill_controls(args: Mapping[str, Any], *, tool_name: str) -> dict[str, int | str]:
    declared = {name: args[name] for name in SPILL_CONTROLS if args.get(name) is not None}
    for name, value in declared.items():
        if name == "spill_mode":
            if not isinstance(value, str) or value.strip().lower() not in SPILL_MODES:
                raise RuntimeError(
                    f"invalid arguments for tool {tool_name}: spill_mode must be one of {', '.join(SPILL_MODES)}"
                )
            declared[name] = value.strip().lower()
            continue
        minimum = 0 if name in _NON_NEGATIVE_CONTROLS else 1
        qualifier = "non-negative" if minimum == 0 else "positive"
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise RuntimeError(
                f"invalid arguments for tool {tool_name}: {name} must be a {qualifier} int"
            )
    return declared


def extract_spill_controls(
    envelope: Mapping[str, Any],
    args: Mapping[str, Any],
    *,
    tool_name: str,
) -> dict[str, int | str]:
    raw: dict[str, Any] = {}
    for name in SPILL_CONTROLS:
        top_val = envelope.get(name)
        arg_val = args.get(name)
        if top_val is not None and arg_val is not None and top_val != arg_val:
            raise RuntimeError(
                f"invalid arguments for tool {tool_name}: conflicting spill control key: {name}"
            )
        val = top_val if top_val is not None else arg_val
        if val is not None:
            raw[name] = val
    return parse_spill_controls(raw, tool_name=tool_name)


def apply_spill_controls(result: dict[str, Any], declared: Mapping[str, int | str]) -> None:
    for name, value in declared.items():
        result.update(dict.fromkeys(SPILL_CONTROLS[name], value))
    if declared.keys() & _BOUNDING_CONTROLS:
        result["bounded"] = True


_OUTPUT_DEFAULTS = {"streams": "separate", "sections": "auto", "max_blocks": 20}


def _resolve_show_silent(
    args: Mapping[str, Any],
    *,
    tool_name: str,
    sections: str,
    default_show_silent: bool,
) -> bool:
    explicit = args.get("show_silent")
    if explicit is None:
        return (
            bool(default_show_silent)
            if (tool_name == "shell_script" and sections == "xtrace")
            else False
        )
    if not isinstance(explicit, bool):
        raise RuntimeError("invalid script show_silent: expected a bool")
    if tool_name != "shell_script":
        raise RuntimeError(
            "invalid script show_silent: show_silent is only supported for shell_script"
        )
    if sections != "xtrace":
        raise RuntimeError("invalid script show_silent: show_silent requires sections=xtrace")
    return explicit


def script_output_settings(
    args: Mapping[str, Any],
    call: Mapping[str, Any],
    *,
    tool_name: str = "shell_script",
    default_sections: str | None = None,
    default_show_silent: bool = False,
) -> dict[str, Any]:
    explicit_sections = args.get("sections")
    fallback_sections = (
        default_sections
        if (tool_name == "shell_script" and default_sections is not None)
        else "auto"
    )
    sections = fallback_sections if explicit_sections is None else explicit_sections
    if sections not in ("auto", "off", "xtrace"):
        raise RuntimeError("invalid script sections: expected one of auto, off, xtrace")
    if sections == "xtrace" and tool_name != "shell_script":
        raise RuntimeError("invalid script sections: xtrace is only supported for shell_script")
    has_redirect = bool(call.get("out") or args.get("out") or call.get("err") or args.get("err"))
    if sections == "xtrace" and has_redirect:
        if explicit_sections is not None:
            raise RuntimeError("sections=xtrace cannot be used with out= or err= redirection")
        sections = "auto"
    streams = args.get("streams")
    if sections == "xtrace":
        if streams == "separate":
            raise RuntimeError(
                "sections=xtrace requires combined streams; cannot use streams=separate"
            )
        if streams is None:
            streams = "combined"
    elif streams is None:
        streams = "separate"
    if streams not in ("separate", "combined"):
        raise RuntimeError("invalid script streams: expected one of separate, combined")
    cap = args.get("max_blocks", _OUTPUT_DEFAULTS["max_blocks"])
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        raise RuntimeError("invalid script max_blocks: expected a positive int")
    if streams == "combined" and (call.get("err") or args.get("err")):
        raise RuntimeError("combined streams cannot use err=; use out= for the combined output")
    show_silent = _resolve_show_silent(
        args,
        tool_name=tool_name,
        sections=sections,
        default_show_silent=default_show_silent,
    )
    return {"streams": streams, "sections": sections, "max_blocks": cap, "show_silent": show_silent}


def script_stream_text(value: str) -> str:
    # Section and xtrace bodies are importable text; preserve whitespace around markers.
    if SCRIPT_STREAMS.get() is not None and (
        "::toas:section" in value or "::toas:xtrace:" in value
    ):
        return value
    return value.strip()


def record_script_output_settings(
    result: dict,
    args: Mapping[str, Any],
    settings: Mapping[str, Any],
    *,
    workspace_root: Path | None = None,
) -> None:
    result.update({key: value for key, value in settings.items() if key in args})
    if settings["sections"] == "xtrace":
        result["sections"] = "xtrace"
        result["streams"] = "combined"
        if settings.get("show_silent"):
            result["show_silent"] = True
        if "cwd" in result:
            root = (workspace_root or SCRIPT_WORKSPACE_ROOT.get() or Path.cwd()).resolve()
            try:
                result["script_rel_cwd"] = (
                    Path(result["cwd"]).resolve().relative_to(root).as_posix()
                )
            except (OSError, ValueError):
                pass
        from .xtrace_pipelines import extract_script_pipelines

        script_text = args.get("script") if isinstance(args.get("script"), str) else None
        if (
            script_text is None
            and isinstance(result.get("script_path"), str)
            and Path(result["script_path"]).is_file()
        ):
            script_text = Path(result["script_path"]).read_text(encoding="utf-8")
        if script_text:
            pipelines = extract_script_pipelines(script_text)
            if pipelines:
                result["xtrace_pipelines"] = [spec.to_dict() for spec in pipelines]
    elif settings["sections"] == "auto" and any(
        has_output_section(result.get(stream, "")) for stream in ("stdout", "stderr")
    ):
        result["sections"] = "auto"


def execute_call(registry: Mapping[str, ToolSpec], call: dict) -> dict:
    tool, args = validate_call(registry, call)
    if not tool.spill_controls:
        unsupported = [
            name
            for name in SPILL_CONTROLS
            if call.get(name) is not None or args.get(name) is not None
        ]
        if unsupported:
            raise RuntimeError(
                f"invalid arguments for tool {tool.name}: spill controls not supported ({', '.join(unsupported)})"
            )
        return tool.runner(args)
    declared = extract_spill_controls(call, args, tool_name=tool.name)
    runner_args = {key: value for key, value in args.items() if key not in SPILL_CONTROLS}
    if tool.name in _SCRIPT_TOOLS:
        workdir = SCRIPT_WORKSPACE_ROOT.get()
        default_sections = (
            resolve_default_shell_sections("assistant", workdir=workdir)
            if tool.name == "shell_script"
            else None
        )
        default_show_silent = (
            resolve_default_show_silent(workdir=workdir) if tool.name == "shell_script" else False
        )
        settings = script_output_settings(
            args,
            call,
            tool_name=tool.name,
            default_sections=default_sections,
            default_show_silent=default_show_silent,
        )
        streams_token = SCRIPT_STREAMS.set(settings["streams"])
        sections_token = SCRIPT_SECTIONS.set(settings["sections"])
        try:
            result = tool.runner(runner_args)
        finally:
            SCRIPT_SECTIONS.reset(sections_token)
            SCRIPT_STREAMS.reset(streams_token)
        record_script_output_settings(result, args, settings)
    else:
        result = tool.runner(runner_args)
    apply_spill_controls(result, declared)
    return result
