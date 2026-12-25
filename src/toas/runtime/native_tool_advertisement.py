"""Build the provider tool fields and matching audit evidence from visible registry tools."""

from dataclasses import dataclass
from typing import Any

from ..capability_prompts import tool_summary, visible_tool_names
from ..config import OperatorConfig
from ..llm import Settings
from ..llm_gemini_wire import gemini_tool_fields
from ..tools import REGISTRY
from ..tools_cluster.registry import SPILL_CONTROL_ENUMS, SPILL_CONTROL_TYPES


@dataclass(frozen=True)
class ModelToolPolicy:
    advertisement: dict | None = None
    acceptance: dict | None = None
    native_call_view: str = "json"

    @property
    def mode(self) -> str:
        return self.acceptance["mode"] if self.acceptance else "both"

    @property
    def advertised(self) -> bool:
        return bool(self.advertisement and self.advertisement["request_fields"].get("tools"))

    @property
    def stream_raw_stdout(self) -> bool:
        # Wait for arbitration when native tools are advertised or a lane is
        # explicitly suppressed; captured non-TTY stdout is gated separately.
        return not self.acceptance or (self.mode == "both" and not self.advertised)


_NATIVE_ARGUMENT_SCHEMAS: dict[str, dict[str, Any]] = {
    "str": {"type": "string"},
    "int": {"type": "integer"},
    "float": {"type": "number"},
    "bool": {"type": "boolean"},
    "list[str]": {"type": "array", "items": {"type": "string"}},
    "list[Any]": {"type": "array"},
    "dict[str, str]": {"type": "object", "additionalProperties": {"type": "string"}},
    "dict[str, Any]": {"type": "object"},
}


def _native_tool_schema(name: str) -> dict:
    tool = REGISTRY[name]
    arg_types = {**tool.arg_types, **(SPILL_CONTROL_TYPES if tool.spill_controls else {})}
    arg_enums = {**tool.arg_enums, **(SPILL_CONTROL_ENUMS if tool.spill_controls else {})}
    properties = {
        arg: {
            **_NATIVE_ARGUMENT_SCHEMAS[kind],
            **({"enum": list(arg_enums[arg])} if arg in arg_enums else {}),
        }
        for arg, kind in arg_types.items()
    }
    return {
        "name": tool.name,
        "description": tool_summary(name),
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(tool.required_args),
            "additionalProperties": False,
        },
    }


def _provider_fields(provider: str, names: list[str]) -> dict:
    schemas = [_native_tool_schema(name) for name in names]
    if provider == "gemini-rest":
        return gemini_tool_fields(
            {
                "tools": [
                    {
                        "functionDeclarations": [
                            {
                                "name": s["name"],
                                "description": s["description"],
                                "parametersJsonSchema": s["parameters"],
                            }
                            for s in schemas
                        ]
                    }
                ],
                "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
            }
        )
    tools = (
        [{"type": "function", **schema, "strict": False} for schema in schemas]
        if provider == "openai-responses"
        else [{"type": "function", "function": schema} for schema in schemas]
    )
    return {"tools": tools, "tool_choice": "auto"}


def build_native_tool_advertisement(
    *,
    selected_settings: Settings,
    operator_config: OperatorConfig,
    settings_sources: dict[str, str],
    override_tools: tuple[str, ...] | None = None,
) -> tuple[dict | None, list[str]]:
    capability = operator_config.capability_advertisement
    lane = capability.lane
    selected_tools = (
        override_tools
        if lane == "native" and override_tools is not None
        else capability.native_tools
    )
    source_key = "capability_advertisement.native_tools"
    if (
        override_tools is None
        and lane is None
        and selected_tools is None
        and capability.native_echo
    ):
        selected_tools = ("echo",)
        source_key = "capability_advertisement.native_echo"
    if selected_tools is None or lane in {"none", "text-callable"}:
        source_key = "capability_advertisement.lane"
    advertised_names: list[str] = []
    openai_native = (
        selected_settings.llm_transport_mode == "chat_messages"
        and selected_settings.llm_provider in {"openai", "openai-responses"}
    )
    gemini_native = (
        selected_settings.llm_transport_mode == "chat_messages"
        and selected_settings.llm_provider == "gemini-rest"
    )
    if (openai_native and lane in (None, "native")) or (gemini_native and lane == "native"):
        visible = visible_tool_names(
            profile=capability.profile, hidden_tools=capability.hidden_tools
        )
        if lane == "native" and selected_tools is None:
            advertised_names = list(visible)
            source_key = "capability_advertisement.lane"
        else:
            advertised_names = [
                name for name in dict.fromkeys(selected_tools or ()) if name in visible
            ]
    request_fields = (
        _provider_fields(selected_settings.llm_provider, advertised_names)
        if advertised_names
        else {}
    )
    advertisement: dict = {
        "source": settings_sources.get(source_key, "operator_config"),
        "request_fields": request_fields,
    }
    if lane is not None:
        advertisement["lane"] = lane
        advertisement["lane_source"] = settings_sources.get(
            "capability_advertisement.lane", "operator_config"
        )
    else:
        advertisement["text_lane"] = operator_config.prompt.ingress
        advertisement["text_lane_source"] = settings_sources.get(
            "prompt.ingress", "operator_config"
        )
    if lane == "native" and not advertised_names:
        reason = (
            "the effective native_tools selection has no visible registry tools"
            if openai_native or gemini_native
            else "the selected target does not use OpenAI-compatible chat_messages or Gemini REST chat_messages"
        )
        advertisement["error"] = (
            f"native advertisement unavailable: {reason}. Configure an eligible target and visible tools "
            "or set capability_advertisement.lane to text-callable or none."
        )
    elif selected_settings.llm_provider == "gemini-rest":
        advertisement["request_fields"] = gemini_tool_fields(request_fields)
    return advertisement, advertised_names
