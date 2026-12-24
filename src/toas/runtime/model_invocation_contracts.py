from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any

from ..backend_policy import (
    BackendGenerationPolicy,
    apply_effort_mapping,
    generation_policy_from_config,
)
from ..capability_prompts import tool_summary, visible_tool_names
from ..cli_streaming import StreamPresenter
from ..config import EndpointRateLimitPolicy, OperatorConfig
from ..graph import active_policy_state, message_lineage, read_log, write_llm_call_record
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
from ..tools_cluster.registry import SPILL_CONTROL_ENUMS, SPILL_CONTROL_TYPES
from .context_assembly import build_context_packet, shape_messages_for_packet
from .continuation_affinity import apply_continuation_affinity
from .model_targets import (
    infer_endpoint_default_model,
    resolve_branch_model_selection,
    resolve_endpoint_generation,
    resolve_model_target,
    resolve_route_native_lane,
    resolve_target_invocation,
)
from .native_tool_results import project_native_tool_results
from .reasoning_roundtrip import resolve_reasoning_by_message_id
from .settled_claims import project_settled_claims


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


def plan_provenance_fields(plan: ResolvedModelInvocation) -> dict[str, object]:
    settings, generation = plan.selected_settings, getattr(plan, "generation", None)
    fields: dict[str, object] = {
        "effort": getattr(generation, "effort", None),
        "target": getattr(plan, "target_id", None),
        "endpoint_id": getattr(plan, "endpoint_id", None),
        "endpoint_base_url": getattr(settings, "llm_base_url", None) or None,
        "api_protocol": getattr(settings, "llm_provider", None) or None,
    }
    if (continuation := getattr(generation, "continuation", None)) is not None:
        fields["continuation"] = continuation.audit_dict()
    return fields


def build_request_sending_payload(
    plan: Any,
    call_settings: Any,
    model_name_fn: Callable[[Any], str],
    *,
    attempt: int = 1,
) -> dict[str, Any]:
    """Build ephemeral pre-connect stage metadata when dispatching a model request."""
    payload: dict[str, Any] = {
        "stage": "llm_request_sending",
        "attempt": attempt,
        "max_attempts": getattr(plan, "attempts", 1),
        "stream": getattr(call_settings, "llm_stream_mode", None) == "enabled",
    }
    optional = {
        "provider": getattr(call_settings, "llm_provider", None),
        "model": model_name_fn(call_settings),
        "target": getattr(plan, "target_id", None),
        "endpoint_id": getattr(plan, "endpoint_id", None),
        "base_url": getattr(call_settings, "llm_base_url", None),
    }
    for key, val in optional.items():
        if isinstance(val, str) and val:
            payload[key] = val
    return payload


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
    if (
        override_tools is None
        and lane is None
        and selected_tools is None
        and capability.native_echo
    ):
        selected_tools = ("echo",)
        source_key = "capability_advertisement.native_echo"
    if (override_tools is not None and lane != "native") or (
        lane is None and selected_tools is None
    ):
        return None, []
    request_fields: dict = {}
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
    if advertised_names:
        if gemini_native:
            request_fields = {
                "tools": [
                    {
                        "functionDeclarations": [
                            {
                                "name": s["name"],
                                "description": s["description"],
                                "parametersJsonSchema": s["parameters"],
                            }
                            for s in (_native_tool_schema(n) for n in advertised_names)
                        ]
                    }
                ],
                "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
            }
        elif selected_settings.llm_provider == "openai-responses":
            request_fields = {
                "tools": [
                    {"type": "function", **_native_tool_schema(n), "strict": False}
                    for n in advertised_names
                ],
                "tool_choice": "auto",
            }
        else:
            request_fields = {
                "tools": [
                    {"type": "function", "function": _native_tool_schema(n)}
                    for n in advertised_names
                ],
                "tool_choice": "auto",
            }
    advertisement: dict = {
        "source": settings_sources.get(source_key, "operator_config"),
        "request_fields": request_fields,
    }
    if lane is not None:
        advertisement["lane"] = lane
        advertisement["lane_source"] = settings_sources.get(
            "capability_advertisement.lane", "operator_config"
        )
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


@dataclass(frozen=True)
class _RouteResolvers:
    policy: BackendGenerationPolicy
    selected_endpoint: Callable[[list[dict]], str | None] = resolve_selected_endpoint
    selected_model: Callable[[list[dict]], str | None] = resolve_selected_model
    secret_resolver: Callable[..., str] = resolve_secret
    llm_stream_mode: str | None = None


@dataclass(frozen=True)
class _ResolvedRoute:
    selected_settings: Settings
    selected_model_source: str
    selected_endpoint_source: str
    selected_api_key_source: str
    selected_generation: BackendGenerationPolicy
    active_target_id: str | None
    resolved_endpoint_id: str | None
    rate_limit: EndpointRateLimitPolicy


def _resolve_endpoint_route(
    endpoint_id: str,
    *,
    operator_config: OperatorConfig,
    base_settings: Settings,
    secret_resolver: Callable[..., str],
) -> _ResolvedRoute | None:
    endpoint_entry = next(
        (entry for entry in operator_config.llm.endpoints if entry.id == endpoint_id), None
    )
    if endpoint_entry is None:
        return None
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
    selected_generation = generation_policy_from_config(
        replace(operator_config, generation=endpoint_generation)
    )
    selected_settings = Settings(
        llm_base_url=endpoint_entry.base_url or base_settings.llm_base_url,
        llm_api_key=endpoint_api_key,
        llm_model=endpoint_model,
        llm_trace=base_settings.llm_trace,
        llm_transport_mode=endpoint_generation.transport_mode,
        llm_stream_mode=base_settings.llm_stream_mode,
        llm_provider=endpoint_entry.provider or base_settings.llm_provider,
        llm_ca_file=base_settings.llm_ca_file,
        llm_user_agent=operator_config.llm.resolve_user_agent(
            endpoint_id, fallback=base_settings.llm_user_agent
        ),
    )
    return _ResolvedRoute(
        selected_settings=selected_settings,
        selected_model_source=f"endpoint:{endpoint_id}:{endpoint_model_source}",
        selected_endpoint_source=f"endpoint:{endpoint_id}",
        selected_api_key_source=f"{endpoint_entry.api_key_source}:{endpoint_entry.api_key_ref}",
        selected_generation=selected_generation,
        active_target_id=None,
        resolved_endpoint_id=endpoint_id,
        rate_limit=endpoint_entry.rate_limit,
    )


def _resolve_invocation_route(
    *,
    working: list[dict],
    events: list[dict],
    operator_config: OperatorConfig,
    base_settings: Settings,
    settings_sources: dict[str, str],
    resolvers: _RouteResolvers,
) -> _ResolvedRoute:
    operator_config, active_target_id = resolve_branch_model_selection(
        working=working, events=events, config=operator_config
    )
    active_target = (
        resolve_model_target(operator_config, active_target_id) if active_target_id else None
    )
    target_inv = (
        resolve_target_invocation(
            operator_config, active_target, base_settings, secret_resolver=resolvers.secret_resolver
        )
        if active_target is not None
        else None
    )
    if active_target_id and target_inv is None:
        raise ValueError(f"active model target unavailable: {active_target_id}")
    if target_inv is not None:
        resolved_ep_id = (
            active_target.endpoint.strip()
            if active_target and active_target.endpoint.strip()
            else None
        )
        ep_entry = (
            next((e for e in operator_config.llm.endpoints if e.id == resolved_ep_id), None)
            if resolved_ep_id
            else None
        )
        route = _ResolvedRoute(
            selected_settings=target_inv.settings,
            selected_model_source=target_inv.model_source,
            selected_endpoint_source=target_inv.endpoint_source,
            selected_api_key_source=target_inv.api_key_source,
            selected_generation=target_inv.generation,
            active_target_id=active_target_id,
            resolved_endpoint_id=resolved_ep_id,
            rate_limit=ep_entry.rate_limit if ep_entry else EndpointRateLimitPolicy(),
        )
    else:
        endpoint_id = resolvers.selected_endpoint(working)
        route = (
            _resolve_endpoint_route(
                endpoint_id,
                operator_config=operator_config,
                base_settings=base_settings,
                secret_resolver=resolvers.secret_resolver,
            )
            if endpoint_id
            else None
        ) or _ResolvedRoute(
            selected_settings=base_settings,
            selected_model_source=settings_sources["model"],
            selected_endpoint_source=settings_sources["endpoint"],
            selected_api_key_source=settings_sources["api_key"],
            selected_generation=resolvers.policy,
            active_target_id=None,
            resolved_endpoint_id=endpoint_id,
            rate_limit=EndpointRateLimitPolicy(),
        )
    if target_inv is None and (transcript_model := resolvers.selected_model(working)):
        route = replace(
            route,
            selected_settings=replace(
                route.selected_settings,
                llm_model=transcript_model,
                llm_trace=base_settings.llm_trace,
                llm_transport_mode=base_settings.llm_transport_mode,
                llm_stream_mode=base_settings.llm_stream_mode,
            ),
            selected_model_source="transcript:/model",
        )
    if resolvers.llm_stream_mode in {"enabled", "disabled"}:
        route = replace(
            route,
            selected_settings=replace(
                route.selected_settings, llm_stream_mode=resolvers.llm_stream_mode
            ),
        )
    return route


def _project_invocation_messages(
    *,
    working: list[dict],
    events: list[dict],
    operator_config: OperatorConfig,
    selected_settings: Settings,
    project_messages: Callable[..., list[dict]],
    advertised_names: list[str],
) -> list[dict]:
    projection = project_messages
    project_kwargs: dict[str, object] = {}
    if operator_config.session.model_turn_ids != "off":
        project_kwargs["model_turn_ids"] = operator_config.session.model_turn_ids
    if reasoning_by_id := resolve_reasoning_by_message_id(
        working=working,
        events=events,
        settings=selected_settings,
        policy=operator_config.llm,
    ):
        project_kwargs["reasoning_by_id"] = reasoning_by_id
    if project_kwargs:
        projection = partial(projection, **project_kwargs)
    if advertised_names and selected_settings.llm_provider in {
        "openai",
        "openai-responses",
        "gemini-rest",
    }:
        projection = partial(
            project_native_tool_results,
            events=events,
            project_text=projection,
            advertised_names=set(advertised_names),
            provider=selected_settings.llm_provider,
        )
    packet = build_context_packet(
        working=working, project_messages_fn=projection, events=events, config=operator_config
    )
    return project_settled_claims(
        shape_messages_for_packet(packet),
        working=working,
        events=events,
        mode=operator_config.prompt.settled_claims,
    )


def project_model_input_envelope(
    *,
    working: list[dict],
    events: list[dict],
    operator_config: OperatorConfig,
    base_settings: Settings,
    settings_sources: dict[str, str],
    project_messages: Callable[..., list[dict]],
) -> list[dict]:
    route = _resolve_invocation_route(
        working=working,
        events=events,
        operator_config=operator_config,
        base_settings=base_settings,
        settings_sources=settings_sources,
        resolvers=_RouteResolvers(
            policy=generation_policy_from_config(operator_config), secret_resolver=lambda **_kw: ""
        ),
    )
    operator_config, settings_sources = resolve_route_native_lane(
        operator_config,
        endpoint_id=route.resolved_endpoint_id,
        target_id=route.active_target_id,
        settings_sources=settings_sources,
    )
    _, advertised_names = build_native_tool_advertisement(
        selected_settings=route.selected_settings,
        operator_config=operator_config,
        settings_sources=settings_sources,
    )
    return _project_invocation_messages(
        working=working,
        events=events,
        operator_config=operator_config,
        selected_settings=route.selected_settings,
        project_messages=project_messages,
        advertised_names=advertised_names,
    )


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
    route = _resolve_invocation_route(
        working=working,
        events=events,
        operator_config=operator_config,
        base_settings=base_settings,
        settings_sources=settings_sources,
        resolvers=_RouteResolvers(
            policy=policy,
            selected_endpoint=selected_endpoint,
            selected_model=selected_model,
            secret_resolver=secret_resolver,
            llm_stream_mode=llm_stream_mode,
        ),
    )
    operator_config, settings_sources = resolve_route_native_lane(
        operator_config,
        endpoint_id=route.resolved_endpoint_id,
        target_id=route.active_target_id,
        settings_sources=settings_sources,
    )
    native_tool_advertisement, advertised_names = (
        build_native_tool_advertisement(
            selected_settings=route.selected_settings,
            operator_config=operator_config,
            settings_sources=settings_sources,
        )
        if request_messages is None
        else (None, [])
    )
    messages = (
        request_messages
        if request_messages is not None
        else _project_invocation_messages(
            working=working,
            events=events,
            operator_config=operator_config,
            selected_settings=route.selected_settings,
            project_messages=project_messages,
            advertised_names=advertised_names,
        )
    )
    return ResolvedModelInvocation(
        messages=messages,
        selected_settings=route.selected_settings,
        selected_model_source=route.selected_model_source,
        selected_endpoint_source=route.selected_endpoint_source,
        selected_api_key_source=route.selected_api_key_source,
        transport_source=settings_sources["transport"],
        attempts=getattr(
            route.selected_generation, "max_retries", operator_config.generation.max_retries
        )
        + 1,
        retry_delay_s=getattr(
            route.selected_generation, "retry_delay_s", operator_config.generation.retry_delay_s
        ),
        generation=apply_continuation_affinity(
            apply_effort_mapping(
                route.selected_generation,
                operator_config,
                route.resolved_endpoint_id or "",
                route.selected_settings,
            ),
            config=operator_config,
            route=route,
            working=working,
            events=events,
            events_path=events_path,
        ),
        history=tuple(working),
        target_id=route.active_target_id,
        endpoint_id=route.resolved_endpoint_id,
        rate_limit=route.rate_limit,
        native_tool_advertisement=native_tool_advertisement,
    )


def resolve_active_model_settings(
    *,
    workspace_root: Path,
    operator_config: OperatorConfig | None = None,
    working: list[dict] | None = None,
    events: list[dict] | None = None,
) -> Settings:
    """Resolve active Settings for a workspace/session using the canonical route contract."""
    from .policy_edges import load_operator_config_for_workdir, settings_for_runtime

    if events is None:
        events_path = workspace_root / ".toas" / "events.jsonl"
        resolved_events = read_log(str(events_path)) if events_path.exists() else []
    else:
        resolved_events = list(events)
    resolved_working = (
        list(working)
        if working is not None
        else (message_lineage(resolved_events) if resolved_events else [])
    )
    if operator_config is None:
        operator_config = load_operator_config_for_workdir(workspace_root)
    lineage_ids = {m["id"] for m in resolved_working if isinstance(m.get("id"), str)} or None
    session_overrides = (
        active_policy_state(resolved_events, lineage_ids=lineage_ids)["config_overrides"]
        if resolved_events
        else {}
    )
    base_settings, settings_sources = settings_for_runtime(
        operator_config, session_overrides=session_overrides
    )
    return _resolve_invocation_route(
        working=resolved_working,
        events=resolved_events,
        operator_config=operator_config,
        base_settings=base_settings,
        settings_sources=settings_sources,
        resolvers=_RouteResolvers(policy=generation_policy_from_config(operator_config)),
    ).selected_settings
