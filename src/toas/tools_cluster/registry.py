from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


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
SPILL_CONTROLS = {
    "max_lines": ("threshold_lines", "preview_lines"),
    "max_bytes": ("threshold_bytes",),
    "max_line_length": ("max_line_width",),
}
_BOUNDING_CONTROLS = {"max_lines", "max_bytes"}
_OWN_MEANING = {"read_file": {"max_lines"}}


def spill_control_args(tool: Any) -> tuple[str, ...]:
    """The spill controls the dispatcher registers, validates and applies for this tool."""
    if not tool.spill_controls:
        return ()
    return tuple(name for name in SPILL_CONTROLS if name not in _OWN_MEANING.get(tool.name, ()))


def get_tool(registry: Mapping[str, ToolSpec], name: str) -> ToolSpec:
    try:
        return registry[name]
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


def execute_call(registry: Mapping[str, ToolSpec], call: dict) -> dict:
    tool, args = validate_call(registry, call)
    controls = spill_control_args(tool)
    if not controls:
        return tool.runner(args)
    declared = {name: args[name] for name in controls if args.get(name) is not None}
    for name, value in declared.items():
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise RuntimeError(f"invalid arguments for tool {tool.name}: {name} must be a positive int")
    result = tool.runner({key: value for key, value in args.items() if key not in controls})
    for name, value in declared.items():
        result.update(dict.fromkeys(SPILL_CONTROLS[name], value))
    if declared.keys() & _BOUNDING_CONTROLS:
        result["bounded"] = True
    return result
