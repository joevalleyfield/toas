from __future__ import annotations

import shlex
from collections.abc import Callable
from dataclasses import dataclass, replace

from ..backend_policy import BackendGenerationPolicy, generation_policy_from_config
from ..config import EndpointCatalogEntry, GenerationPolicy, OperatorConfig, TargetCatalogEntry
from ..graph import active_policy_state
from ..llm import Settings
from ..secrets import resolve_secret


@dataclass(frozen=True)
class ResolvedTargetInvocation:
    target_id: str
    settings: Settings
    generation: BackendGenerationPolicy
    endpoint_source: str
    model_source: str
    api_key_source: str


def infer_endpoint_default_model(
    config: OperatorConfig,
    endpoint,
    *,
    global_model: str = "",
    fallback_model: str = "",
) -> tuple[str, str]:
    """Infer an endpoint default only when the available evidence is unambiguous."""
    if endpoint.default_model.strip():
        return endpoint.default_model.strip(), f"endpoint:{endpoint.id}:default_model"
    known_models = tuple(dict.fromkeys(model_id.strip() for model_id in endpoint.models if model_id.strip()))
    if len(known_models) == 1:
        return known_models[0], f"endpoint:{endpoint.id}:single_known_model"
    if len(config.llm.endpoints) == 1 and global_model.strip():
        return global_model.strip(), "config:llm.model:single_endpoint"
    if fallback_model.strip():
        return fallback_model.strip(), "env_or_default"
    return "", "unresolved"


def resolve_model_target(config: OperatorConfig, target_id: str) -> TargetCatalogEntry | None:
    """Return the effective named target without probing or mutating state."""
    normalized = target_id.strip()
    if not normalized:
        return None
    return next((target for target in config.llm.targets if target.id == normalized), None)


def resolve_endpoint_generation(config: OperatorConfig, endpoint: EndpointCatalogEntry) -> GenerationPolicy:
    """Overlay sparse endpoint generation defaults onto global generation policy."""
    overrides = endpoint.generation
    values = {
        field: value
        for field, value in {
            "thinking_mode": overrides.thinking_mode,
            "thinking_budget_tokens": overrides.thinking_budget_tokens,
            "max_tokens": overrides.max_tokens,
            "avoid_terms": overrides.avoid_terms,
            "max_retries": overrides.max_retries,
            "retry_delay_s": overrides.retry_delay_s,
            "transport_mode": overrides.transport_mode,
            "id_slot": overrides.id_slot,
            "cache_prompt": overrides.cache_prompt,
            "effort": overrides.effort,
        }.items()
        if value is not None
    }
    return replace(config.generation, **values)  # type: ignore[arg-type]


def resolve_target_generation(config: OperatorConfig, target: TargetCatalogEntry) -> GenerationPolicy:
    """Overlay sparse target generation settings onto endpoint defaults and global generation policy."""
    endpoint_id = target.endpoint.strip() if target.endpoint else ""
    endpoint = next((entry for entry in config.llm.endpoints if entry.id == endpoint_id), None) if endpoint_id else None
    baseline = resolve_endpoint_generation(config, endpoint) if endpoint is not None else config.generation
    overrides = target.generation
    values = {
        field: value
        for field, value in {
            "thinking_mode": overrides.thinking_mode,
            "thinking_budget_tokens": overrides.thinking_budget_tokens,
            "max_tokens": overrides.max_tokens,
            "avoid_terms": overrides.avoid_terms,
            "max_retries": overrides.max_retries,
            "retry_delay_s": overrides.retry_delay_s,
            "transport_mode": overrides.transport_mode,
            "id_slot": overrides.id_slot,
            "cache_prompt": overrides.cache_prompt,
            "effort": overrides.effort,
        }.items()
        if value is not None
    }
    return replace(baseline, **values)  # type: ignore[arg-type]


def resolve_target_invocation(
    config: OperatorConfig,
    target: TargetCatalogEntry,
    base_settings: Settings,
    *,
    secret_resolver: Callable[..., str] = resolve_secret,
) -> ResolvedTargetInvocation | None:
    """Resolve a named target into transport settings without probing the endpoint."""
    endpoint_id = target.endpoint.strip()
    endpoint = next((entry for entry in config.llm.endpoints if entry.id == endpoint_id), None) if endpoint_id else None
    if endpoint_id and endpoint is None:
        return None

    if endpoint is None:
        settings = base_settings
        endpoint_source = "target:default"
        api_key_source = "target:default"
        model_source = "target:model" if target.model else "target:default"
    else:
        api_key = secret_resolver(
            source=endpoint.api_key_source,
            ref=endpoint.api_key_ref,
            default=base_settings.llm_api_key,
        )
        endpoint_model, _endpoint_model_source = infer_endpoint_default_model(
            config,
            endpoint,
            global_model=config.llm.model,
            fallback_model=base_settings.llm_model,
        )
        settings = Settings(
            llm_base_url=endpoint.base_url or base_settings.llm_base_url,
            llm_api_key=api_key,
            llm_model=endpoint_model,
            llm_trace=base_settings.llm_trace,
            llm_transport_mode=base_settings.llm_transport_mode,
            llm_stream_mode=base_settings.llm_stream_mode,
            llm_provider=endpoint.provider or base_settings.llm_provider,
            llm_ca_file=base_settings.llm_ca_file,
            llm_user_agent=config.llm.resolve_user_agent(endpoint.id, fallback=base_settings.llm_user_agent),
        )
        endpoint_source = f"target:{target.id}/endpoint:{endpoint.id}"
        api_key_source = f"endpoint:{endpoint.id}:{endpoint.api_key_source}:{endpoint.api_key_ref}"
        model_source = f"target:{target.id}/endpoint:{endpoint.id}:{_endpoint_model_source}"

    if target.model:
        settings = replace(settings, llm_model=target.model)
        model_source = f"target:{target.id}"
    target_generation = resolve_target_generation(config, target)
    settings = replace(settings, llm_transport_mode=target_generation.transport_mode)
    generation_config = replace(config, generation=target_generation)
    return ResolvedTargetInvocation(
        target_id=target.id,
        settings=settings,
        generation=generation_policy_from_config(generation_config),
        endpoint_source=endpoint_source,
        model_source=model_source,
        api_key_source=api_key_source,
    )


def resolve_route_native_lane(config: OperatorConfig, *, endpoint_id: str | None, target_id: str | None, settings_sources: dict[str, str] | None = None) -> tuple[OperatorConfig, dict[str, str]]:
    """Overlay only route-scoped lane fields; authorization remains in the operator config."""
    fields = {"lane": "capability_advertisement", "native_tools": "capability_advertisement",
              "ingress": "prompt", "native_call_view": "extraction"}
    sources = dict(settings_sources or {})
    for group, route_id in (("endpoints", endpoint_id), ("targets", target_id)):
        if route_id is None:
            continue
        for key, value in config.llm.wire.native_lanes.get(group, {}).get(route_id, {}).items():
            section = fields[key]
            config = replace(config, **{section: replace(getattr(config, section), **{key: value})})
            sources[f"{section}.{key}"] = f"llm.wire.native_lanes.{group}.{route_id}.{key}"
    return config, sources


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

def resolve_branch_native_lane(config: OperatorConfig, *, working: list[dict], events: list[dict]) -> OperatorConfig:
    """Render prompts against the same branch-visible selection as model requests."""
    from ..step import resolve_selected_endpoint

    target_id = _branch_visible_target_selection(working=working, events=events, config=config)
    target = resolve_model_target(config, target_id) if target_id else None
    endpoint_id = target.endpoint if target is not None else resolve_selected_endpoint(working)
    return resolve_route_native_lane(config, endpoint_id=endpoint_id, target_id=target_id)[0]
