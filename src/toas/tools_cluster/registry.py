from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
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
_NON_NEGATIVE_CONTROLS = frozenset({"head_lines", "tail_lines"})
_BOUNDING_CONTROLS = {"max_lines", "max_bytes"}


_SCRIPT_TOOLS = {"shell_script", "python_script", "powershell_script", "interpreter_script"}
SCRIPT_STREAMS: ContextVar[str | None] = ContextVar("script_streams", default=None)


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
        raise RuntimeError(
            f"invalid arguments for tool {tool.name}: missing {', '.join(missing)}"
        )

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
            raise RuntimeError(f"invalid arguments for tool {tool_name}: {name} must be a {qualifier} int")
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
            raise RuntimeError(f"invalid arguments for tool {tool_name}: conflicting spill control key: {name}")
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


def script_output_settings(args: Mapping[str, Any], call: Mapping[str, Any]) -> dict[str, Any]:
    settings = {key: args.get(key, default) for key, default in _OUTPUT_DEFAULTS.items()}
    for key, values in (("streams", ("separate", "combined")), ("sections", ("auto", "off"))):
        if settings[key] not in values:
            raise RuntimeError(f"invalid script {key}: expected one of {', '.join(values)}")
    cap = settings["max_blocks"]
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        raise RuntimeError("invalid script max_blocks: expected a positive int")
    if settings["streams"] == "combined" and (call.get("err") or args.get("err")):
        raise RuntimeError("combined streams cannot use err=; use out= for the combined output")
    return settings


def script_stream_text(value: str) -> str:
    # Section bodies are importable text; preserve whitespace around candidate markers.
    if SCRIPT_STREAMS.get() is not None and "::toas:section" in value:
        return value
    return value.strip()


def record_script_output_settings(result: dict, args: Mapping[str, Any], settings: Mapping[str, Any]) -> None:
    result.update({key: value for key, value in settings.items() if key in args})
    if settings["sections"] == "auto" and any(
        has_output_section(result.get(stream, "")) for stream in ("stdout", "stderr")
    ):
        result["sections"] = "auto"


def execute_call(registry: Mapping[str, ToolSpec], call: dict) -> dict:
    tool, args = validate_call(registry, call)
    if not tool.spill_controls:
        unsupported = [name for name in SPILL_CONTROLS if call.get(name) is not None or args.get(name) is not None]
        if unsupported:
            raise RuntimeError(
                f"invalid arguments for tool {tool.name}: spill controls not supported ({', '.join(unsupported)})"
            )
        return tool.runner(args)
    declared = extract_spill_controls(call, args, tool_name=tool.name)
    runner_args = {key: value for key, value in args.items() if key not in SPILL_CONTROLS}
    if tool.name in _SCRIPT_TOOLS:
        settings = script_output_settings(args, call)
        token = SCRIPT_STREAMS.set(settings["streams"])
        try:
            result = tool.runner(runner_args)
        finally:
            SCRIPT_STREAMS.reset(token)
        record_script_output_settings(result, args, settings)
    else:
        result = tool.runner(runner_args)
    apply_spill_controls(result, declared)
    return result
