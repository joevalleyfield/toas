from __future__ import annotations

import shlex
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

from ..backend_policy import BackendGenerationPolicy, generation_policy_from_config
from ..capability_prompts import tool_summary, visible_tool_names
from ..cli_streaming import StreamPresenter
from ..config import EndpointRateLimitPolicy, OperatorConfig
from ..graph import active_policy_state, read_log, write_llm_call_record
from ..llm import (
    PermanentGenerationError,
    Settings,
    TransientGenerationError,
    classify_generation_error,
    generate_assistant_message,
    model_name,
)
from ..secrets import resolve_secret
from ..step import resolve_selected_endpoint, resolve_selected_model
from ..tools import REGISTRY
from ..tools_cluster.registry import SPILL_CONTROL_TYPES
from .context_assembly import build_context_packet, shape_messages_for_packet
from .model_targets import (
    infer_endpoint_default_model,
    resolve_endpoint_generation,
    resolve_model_target,
    resolve_target_invocation,
)
from .native_tool_results import project_native_tool_results


def _direct_target_selection(working: list[dict], *, config: OperatorConfig | None = None) -> str | None:
    """Return the last direct `/model select TARGET` declaration in a branch."""
    selected: str | None = None
    for message in working:
        content = message.get("content")
        if not isinstance(content, str):
            continue
        for line in content.splitlines():
            if not line.startswith("/model "):
                continue
            try:
                args = shlex.split(line[1:])
            except ValueError:
                continue
            if len(args) == 3 and args[0] == "model" and args[1] == "select" and args[2].strip():
                selected = args[2].strip()
            elif len(args) == 4 and args[:2] == ["model", "select"] and config is not None:
                from .model_setup import discovered_model_selection

                try:
                    disc = discovered_model_selection(config, args[2], args[3])
                    if "config_update" not in disc:
                        selected = disc["policy_update"]["value"]
                except ValueError:
                    continue
    return selected


def _branch_visible_target_selection(*, working: list[dict], events: list[dict], config: OperatorConfig | None = None) -> str | None:
    message_positions = {
        message["id"]: position for position, message in enumerate(working) if isinstance(message.get("id"), str)
    }
    state = active_policy_state(events, lineage_ids=set(message_positions))
    source_id = state["sources"].get("llm.target", {}).get("source_id")
    direct = _direct_target_selection(working[message_positions.get(source_id, -1) + 1:], config=config)
    if direct is not None:
        return direct
    if state["target"]:
        return state["target"]
    if config is not None and config.llm.target:
        return config.llm.target
    return None


@dataclass(frozen=True)
class ResolvedModelInvocation:
    messages: list[dict]
    selected_settings: Settings
    selected_model_source: str
    selected_endpoint_source: str
    selected_api_key_source: str
    transport_source: str
    attempts: int
    retry_delay_s: float
    generation: BackendGenerationPolicy
    history: tuple[dict, ...] = ()
    target_id: str | None = None
    endpoint_id: str | None = None
    rate_limit: EndpointRateLimitPolicy = field(default_factory=EndpointRateLimitPolicy)
    native_tool_advertisement: dict | None = None


class TerminalGenerationFailure(SystemExit):
    """A failed model invocation with its diagnostic already in the journal."""


@dataclass(frozen=True)
class GenerationOutcome:
    node: dict
    attempt: int
    max_attempts: int
    model_call: dict | None = None


@dataclass(frozen=True)
class GenerationCompletion:
    content: str
    reasoning_content: str | None
    content_origin: str
    attempt: int
    max_attempts: int


@dataclass(frozen=True)
class ModelInvocationPort:
    generate: Callable[..., dict]
    classify_error: Callable[[Exception], Exception]
    model_name: Callable[[Settings], str]
    transient_error: type[Exception]
    permanent_error: type[Exception]
    stream_presenter: type
    write_audit: Callable[..., object]


def default_model_invocation_port() -> ModelInvocationPort:
    return ModelInvocationPort(
        generate=generate_assistant_message,
        classify_error=classify_generation_error,
        model_name=model_name,
        transient_error=TransientGenerationError,
        permanent_error=PermanentGenerationError,
        stream_presenter=StreamPresenter,
        write_audit=write_llm_call_record,
    )


_NATIVE_ARGUMENT_SCHEMAS = {
    "str": {"type": "string"},
    "int": {"type": "integer"},
    "float": {"type": "number"},
    "bool": {"type": "boolean"},
    "list[str]": {"type": "array", "items": {"type": "string"}},
    "dict[str, str]": {"type": "object", "additionalProperties": {"type": "string"}},
    "dict[str, Any]": {"type": "object"},
}


def _native_tool_schema(name: str) -> dict:
    tool = REGISTRY[name]
    properties = {arg: _NATIVE_ARGUMENT_SCHEMAS[kind] for arg, kind in tool.arg_types.items()}
    if tool.spill_controls:
        properties.update({name: _NATIVE_ARGUMENT_SCHEMAS[kind] for name, kind in SPILL_CONTROL_TYPES.items()})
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


def build_native_tool_advertisement(
    *,
    selected_settings: Settings,
    operator_config: OperatorConfig,
    settings_sources: dict[str, str],
    override_tools: tuple[str, ...] | None = None,
) -> tuple[dict | None, list[str]]:
    capability = operator_config.capability_advertisement
    lane = capability.lane
    selected_tools = override_tools if override_tools is not None else capability.native_tools
    source_key = "capability_advertisement.native_tools"
    if override_tools is None and lane is None and selected_tools is None and capability.native_echo:
        selected_tools = ("echo",)
        source_key = "capability_advertisement.native_echo"
    if (override_tools is not None and lane != "native") or (lane is None and selected_tools is None):
        return None, []
    request_fields: dict = {}
    advertised_names: list[str] = []
    openai_native = selected_settings.llm_transport_mode == "chat_messages" and selected_settings.llm_provider == "openai"
    gemini_native = selected_settings.llm_transport_mode == "chat_messages" and selected_settings.llm_provider == "gemini-rest"
    if (openai_native and lane in (None, "native")) or (gemini_native and lane == "native"):
        visible = set(visible_tool_names(profile=capability.profile, hidden_tools=capability.hidden_tools))
        advertised_names = [name for name in dict.fromkeys(selected_tools or ()) if name in visible]
    if advertised_names:
        if gemini_native:
            request_fields = {
                "tools": [{"functionDeclarations": [
                    {"name": s["name"], "description": s["description"], "parametersJsonSchema": s["parameters"]}
                    for s in (_native_tool_schema(n) for n in advertised_names)
                ]}],
                "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
            }
        else:
            request_fields = {
                "tools": [{"type": "function", "function": _native_tool_schema(n)} for n in advertised_names],
                "tool_choice": "auto",
            }
    advertisement: dict = {
        "source": settings_sources.get(source_key, "operator_config"),
        "request_fields": request_fields,
    }
    if lane is not None:
        advertisement["lane"] = lane
        advertisement["lane_source"] = settings_sources.get("capability_advertisement.lane", "operator_config")
    if lane == "native" and not request_fields:
        reason = (
            "the effective native_tools selection has no visible registry tools"
            if openai_native or gemini_native
            else "the selected target does not use OpenAI-compatible chat_messages or Gemini REST chat_messages"
        )
        advertisement["error"] = (
            f"native advertisement unavailable: {reason}. Configure an eligible target and visible tools "
            "or set capability_advertisement.lane to text-callable or none."
        )
    return advertisement, advertised_names


def resolve_model_invocation(
    *,
    working: list[dict],
    operator_config: OperatorConfig,
    base_settings: Settings,
    settings_sources: dict[str, str],
    policy: BackendGenerationPolicy,
    events_path: Path,
    project_messages: Callable[..., list[dict]],
    selected_endpoint: Callable[[list[dict]], str | None] = resolve_selected_endpoint,
    selected_model: Callable[[list[dict]], str | None] = resolve_selected_model,
    secret_resolver: Callable[..., str] = resolve_secret,
    llm_stream_mode: str | None = None,
    request_messages: list[dict] | None = None,
) -> ResolvedModelInvocation:
    events = read_log(str(events_path))
    active_target_id = _branch_visible_target_selection(working=working, events=events, config=operator_config)
    active_target = resolve_model_target(operator_config, active_target_id) if active_target_id else None
    target_invocation = (
        resolve_target_invocation(
            operator_config,
            active_target,
            base_settings,
            secret_resolver=secret_resolver,
        )
        if active_target is not None
        else None
    )
    if active_target_id and target_invocation is None:
        raise ValueError(f"active model target unavailable: {active_target_id}")
    selected_settings = base_settings
    selected_model_source = settings_sources["model"]
    selected_endpoint_source = settings_sources["endpoint"]
    selected_api_key_source = settings_sources["api_key"]
    selected_generation = policy
    resolved_endpoint_id: str | None = None
    rate_limit = EndpointRateLimitPolicy()
    if target_invocation is not None:
        selected_settings = target_invocation.settings
        selected_model_source = target_invocation.model_source
        selected_endpoint_source = target_invocation.endpoint_source
        selected_api_key_source = target_invocation.api_key_source
        selected_generation = target_invocation.generation
        if active_target and active_target.endpoint.strip():
            resolved_endpoint_id = active_target.endpoint.strip()
            endpoint_entry = next((entry for entry in operator_config.llm.endpoints if entry.id == resolved_endpoint_id), None)
            if endpoint_entry is not None:
                rate_limit = endpoint_entry.rate_limit
    else:
        endpoint_id = selected_endpoint(working)
        if endpoint_id:
            resolved_endpoint_id = endpoint_id
            endpoint_entry = next((entry for entry in operator_config.llm.endpoints if entry.id == endpoint_id), None)
            if endpoint_entry is not None:
                rate_limit = endpoint_entry.rate_limit
                endpoint_api_key = secret_resolver(
                    source=endpoint_entry.api_key_source,
                    ref=endpoint_entry.api_key_ref,
                    default=base_settings.llm_api_key,
                )
                endpoint_model, endpoint_model_source = infer_endpoint_default_model(
                    operator_config,
                    endpoint_entry,
                    global_model=operator_config.llm.model,
                    fallback_model=base_settings.llm_model,
                )
                endpoint_generation = resolve_endpoint_generation(operator_config, endpoint_entry)
                generation_config = replace(operator_config, generation=endpoint_generation)
                selected_generation = generation_policy_from_config(generation_config)
                selected_settings = Settings(
                    llm_base_url=endpoint_entry.base_url or base_settings.llm_base_url,
                    llm_api_key=endpoint_api_key,
                    llm_model=endpoint_model,
                    llm_trace=base_settings.llm_trace,
                    llm_transport_mode=endpoint_generation.transport_mode,
                    llm_stream_mode=base_settings.llm_stream_mode,
                    llm_provider=endpoint_entry.provider or base_settings.llm_provider,
                    llm_ca_file=base_settings.llm_ca_file,
                )
                selected_endpoint_source = f"endpoint:{endpoint_id}"
                selected_api_key_source = f"{endpoint_entry.api_key_source}:{endpoint_entry.api_key_ref}"
                selected_model_source = f"endpoint:{endpoint_id}:{endpoint_model_source}"
    transcript_model = selected_model(working) if target_invocation is None else None
    if transcript_model:
        selected_settings = Settings(
            llm_base_url=selected_settings.llm_base_url,
            llm_api_key=selected_settings.llm_api_key,
            llm_model=transcript_model,
            llm_trace=base_settings.llm_trace,
            llm_transport_mode=base_settings.llm_transport_mode,
            llm_stream_mode=base_settings.llm_stream_mode,
            llm_provider=selected_settings.llm_provider,
            llm_ca_file=selected_settings.llm_ca_file,
        )
        selected_model_source = "transcript:/model"
    if llm_stream_mode in {"enabled", "disabled"}:
        selected_settings = Settings(
            llm_base_url=selected_settings.llm_base_url,
            llm_api_key=selected_settings.llm_api_key,
            llm_model=selected_settings.llm_model,
            llm_trace=selected_settings.llm_trace,
            llm_transport_mode=selected_settings.llm_transport_mode,
            llm_stream_mode=llm_stream_mode,
            llm_provider=selected_settings.llm_provider,
            llm_ca_file=selected_settings.llm_ca_file,
        )
    native_tool_advertisement = None
    advertised_names: list[str] = []
    if request_messages is None:
        native_tool_advertisement, advertised_names = build_native_tool_advertisement(
            selected_settings=selected_settings,
            operator_config=operator_config,
            settings_sources=settings_sources,
        )
    messages = request_messages
    if messages is None:
        projection = project_messages
        if operator_config.session.model_turn_ids != "off":
            projection = partial(projection, model_turn_ids=operator_config.session.model_turn_ids)
        if advertised_names and selected_settings.llm_provider == "openai":
            projection = partial(
                project_native_tool_results, events=events, project_text=projection,
                advertised_names=set(advertised_names),
            )
        packet = build_context_packet(
            working=working,
            project_messages_fn=projection,
            events=events,
            config=operator_config,
        )
        messages = shape_messages_for_packet(packet)
    return ResolvedModelInvocation(
        messages=messages,
        selected_settings=selected_settings,
        selected_model_source=selected_model_source,
        selected_endpoint_source=selected_endpoint_source,
        selected_api_key_source=selected_api_key_source,
        transport_source=settings_sources["transport"],
        attempts=getattr(selected_generation, "max_retries", operator_config.generation.max_retries) + 1,
        retry_delay_s=getattr(selected_generation, "retry_delay_s", operator_config.generation.retry_delay_s),
        generation=selected_generation,
        history=tuple(working),
        target_id=active_target_id if target_invocation is not None else None,
        endpoint_id=resolved_endpoint_id,
        rate_limit=rate_limit,
        native_tool_advertisement=native_tool_advertisement,
    )
