"""Loaders and source helpers for packaged baseline configuration assets."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any

import tomllib

from .assets.loader import load_packaged_asset
from .config_llm import validate_user_agent
from .config_parsing import validate_generation_values

DEFAULT_CONFIG_ASSET_SOURCE = "asset:defaults.toml"
PROVIDER_PROFILES_ASSET_PREFIX = "asset:provider_profiles.toml:"


@dataclass(frozen=True)
class ProviderProfile:
    """Opt-in provider wire profile loaded from packaged provider_profiles.toml."""

    name: str
    provider: str = ""
    continuation_carriers: tuple[str, ...] = ()
    user_agent: str = ""
    generation: dict[str, Any] = field(default_factory=dict)
    notes: str = ""


def provider_profile_asset_source(profile_name: str) -> str:
    """Return the `/config show --sources` provenance tag for a provider profile."""
    return f"{PROVIDER_PROFILES_ASSET_PREFIX}{profile_name}"


@lru_cache(maxsize=1)
def load_default_config_nested() -> dict[str, Any]:
    """Load the packaged baseline configuration asset as a nested dict."""
    return tomllib.loads(load_packaged_asset("config", "defaults", suffix=".toml").content)


@lru_cache(maxsize=1)
def default_asset_keys() -> frozenset[str]:
    """Return the precomputed set of dotted keys supplied by packaged defaults.toml."""
    keys: set[str] = set()

    def _collect(node: dict[str, Any], prefix: str = "") -> None:
        for key, value in node.items():
            dotted = f"{prefix}.{key}" if prefix else key
            keys.add(dotted)
            if isinstance(value, dict):
                _collect(value, dotted)

    _collect(load_default_config_nested())
    if "shell.allowed_commands" in keys:
        keys.add("shell.allowed")
    return frozenset(keys)


def default_asset_has_key(defaults_nested: dict[str, Any], dotted_key: str) -> bool:
    """Return True when the packaged baseline asset explicitly supplies ``dotted_key``."""
    lookup = "shell.allowed_commands" if dotted_key == "shell.allowed" else dotted_key
    current: object = defaults_nested
    for part in lookup.split("."):
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return True


@lru_cache(maxsize=1)
def load_provider_profiles() -> dict[str, ProviderProfile]:
    """Load and validate packaged opt-in provider wire profiles."""
    from .runtime.continuation_affinity import parse_continuation_carriers

    raw_doc = tomllib.loads(
        load_packaged_asset("config", "provider_profiles", suffix=".toml").content
    )
    profiles: dict[str, ProviderProfile] = {}
    for name, raw in raw_doc["profiles"].items():
        carriers = parse_continuation_carriers(
            raw.get("continuation_carriers"),
            scope=f"provider_profiles.{name}.continuation_carriers",
        )
        generation = validate_generation_values(
            raw.get("generation", {}),
            scope=f"provider_profiles.{name}.generation",
            sparse=True,
        )
        profiles[name] = ProviderProfile(
            name=name,
            provider=str(raw.get("provider", "")).strip().lower(),
            continuation_carriers=carriers,
            user_agent=validate_user_agent(
                raw.get("user_agent"), scope=f"provider_profiles.{name}.user_agent"
            ),
            generation=generation,
            notes=str(raw.get("notes", "")).strip(),
        )
    return profiles


def resolve_provider_profile(name: str, *, scope: str) -> ProviderProfile:
    """Resolve a named provider profile or raise ValueError with available choices."""
    profiles = load_provider_profiles()
    normalized = name.strip().lower()
    if normalized not in profiles:
        choices = ", ".join(sorted(profiles))
        raise ValueError(f"{scope}: unknown provider profile {name!r}; expected one of: {choices}")
    return profiles[normalized]


def _apply_profile_to_endpoint(endpoint: Any, profile: ProviderProfile) -> Any:
    updates: dict[str, Any] = {}
    if not endpoint.provider and profile.provider:
        updates["provider"] = profile.provider
    if profile.generation:
        gen_updates = {
            key: value
            for key, value in profile.generation.items()
            if getattr(endpoint.generation, key) is None
        }
        if gen_updates:
            updates["generation"] = replace(endpoint.generation, **gen_updates)
    return replace(endpoint, **updates) if updates else endpoint


def _drop_stale_profile_defaults(
    config: Any,
    base_carriers: dict[str, tuple[str, ...]],
    base_user_agents: dict[str, str],
    profiles: dict[str, ProviderProfile],
) -> None:
    for old_id, old_name in config.llm.wire.endpoint_profiles.items():
        old_profile = profiles[old_name]
        if (
            old_profile.continuation_carriers
            and base_carriers.get(old_id) == old_profile.continuation_carriers
        ):
            base_carriers.pop(old_id, None)
        if old_profile.user_agent and base_user_agents.get(old_id) == old_profile.user_agent:
            base_user_agents.pop(old_id, None)


def apply_provider_profiles_to_llm(
    config: Any,
    llm_values: dict[str, Any],
    raw_in: dict[str, Any],
) -> tuple[dict[str, str], dict[str, tuple[str, ...]], dict[str, str]]:
    """Apply opt-in provider profiles and endpoint wire fields to incoming endpoints."""
    base_carriers = dict(config.llm.continuation.carriers)
    base_user_agents = dict(config.llm.wire.user_agents)
    raw_endpoints = raw_in.get("endpoints", raw_in.get("backends"))
    if not isinstance(raw_endpoints, (list, tuple)):
        return dict(config.llm.wire.endpoint_profiles), base_carriers, base_user_agents

    _drop_stale_profile_defaults(config, base_carriers, base_user_agents, load_provider_profiles())
    raw_by_id = {
        str(item["id"]).strip(): item
        for item in raw_endpoints
        if isinstance(item, dict) and str(item.get("id", "")).strip()
    }
    endpoint_profiles: dict[str, str] = {}
    updated_endpoints: list[Any] = []
    for endpoint in llm_values["endpoints"]:
        raw_ep = raw_by_id.get(endpoint.id, {})
        if "user_agent" in raw_ep:
            base_user_agents[endpoint.id] = validate_user_agent(
                raw_ep["user_agent"],
                scope=f"llm.endpoints.{endpoint.id}.user_agent",
            )
        raw_profile = str(raw_ep.get("profile", "")).strip().lower()
        if not raw_profile:
            updated_endpoints.append(endpoint)
            continue
        profile = resolve_provider_profile(
            raw_profile, scope=f"llm.endpoints.{endpoint.id}.profile"
        )
        endpoint_profiles[endpoint.id] = profile.name
        updated_endpoints.append(_apply_profile_to_endpoint(endpoint, profile))
        if profile.continuation_carriers:
            base_carriers.setdefault(endpoint.id, profile.continuation_carriers)
        if profile.user_agent:
            base_user_agents.setdefault(endpoint.id, profile.user_agent)
    llm_values["endpoints"] = tuple(updated_endpoints)
    return endpoint_profiles, base_carriers, base_user_agents


def flatten_endpoint_fields(config: Any) -> dict[str, object]:
    from dataclasses import asdict

    result: dict[str, object] = {}
    for endpoint in config.llm.endpoints:
        prefix = f"llm.endpoints.{endpoint.id}"
        for key, value in asdict(endpoint).items():
            if isinstance(value, dict):
                result.update({f"{prefix}.{key}.{field}": item for field, item in value.items()})
            else:
                result[f"{prefix}.{key}"] = value
    return result


def flatten_provider_profile_fields(config: Any) -> dict[str, object]:
    """Emit flat dotted keys for profile-managed endpoint fields when profiles are active."""
    endpoint_profiles = config.llm.wire.endpoint_profiles
    if not endpoint_profiles:
        return {}
    profiles = load_provider_profiles()
    endpoints_by_id = {ep.id: ep for ep in config.llm.endpoints}
    out: dict[str, object] = {}
    for endpoint_id, profile_name in endpoint_profiles.items():
        endpoint = endpoints_by_id[endpoint_id]
        profile = profiles[profile_name]
        out[f"llm.endpoints.{endpoint_id}.profile"] = profile_name
        if profile.provider:
            out[f"llm.endpoints.{endpoint_id}.provider"] = endpoint.provider
        for gen_field in profile.generation:
            out[f"llm.endpoints.{endpoint_id}.generation.{gen_field}"] = getattr(
                endpoint.generation, gen_field
            )
        if profile.continuation_carriers and endpoint_id in config.llm.continuation.carriers:
            out[f"llm.wire.continuation.carriers.{endpoint_id}"] = config.llm.continuation.carriers[
                endpoint_id
            ]
        if profile.user_agent and endpoint_id in config.llm.wire.user_agents:
            out[f"llm.wire.user_agents.{endpoint_id}"] = config.llm.wire.user_agents[endpoint_id]
    return out


def _raw_endpoint_and_source(
    endpoint_id: str,
    *,
    file_nested: dict[str, Any],
    session_overrides: dict[str, Any],
    file_key_sources: dict[str, str] | None,
) -> tuple[dict[str, Any], str]:
    for container, fallback_src in (
        (session_overrides, "session_override"),
        (file_nested, "config_file"),
    ):
        llm_dict = container.get("llm")
        if not isinstance(llm_dict, dict):
            continue
        raw_eps = llm_dict.get("endpoints", llm_dict.get("backends"))
        if isinstance(raw_eps, dict):
            item = raw_eps.get(endpoint_id)
            if isinstance(item, dict) and item.get("profile"):
                source = fallback_src
                if fallback_src == "config_file":
                    source = (file_key_sources or {}).get(
                        f"llm.endpoints.{endpoint_id}.profile",
                        (file_key_sources or {}).get("llm.endpoints", fallback_src),
                    )
                return item, source
        if not isinstance(raw_eps, (list, tuple)):
            continue
        for item in raw_eps:
            if isinstance(item, dict) and str(item.get("id", "")).strip() == endpoint_id:
                src = fallback_src
                if (
                    fallback_src == "config_file"
                    and file_key_sources
                    and "llm.endpoints" in file_key_sources
                ):
                    src = file_key_sources["llm.endpoints"]
                return item, src
    return {}, "config_file"


def _explicit_wire_key_source(dotted_key: str, *, source_inputs: dict[str, Any]) -> str | None:
    policy_sources = source_inputs["policy_sources"]
    if policy_sources and dotted_key in policy_sources:
        entry = policy_sources[dotted_key]
        scope = entry.get("scope", "session") if isinstance(entry, dict) else str(entry)
        source_id = entry.get("source_id") if isinstance(entry, dict) else None
        return f"{scope} ({source_id})" if source_id else scope
    if default_asset_has_key(source_inputs["session_overrides"], dotted_key):
        return "session_override"
    file_key_sources = source_inputs["file_key_sources"]
    if file_key_sources and dotted_key in file_key_sources:
        return file_key_sources[dotted_key]
    if default_asset_has_key(source_inputs["file_nested"], dotted_key):
        return "config_file"
    return None


def _endpoint_profile_sources(
    endpoint_id: str,
    profile: ProviderProfile,
    *,
    operator_config: Any,
    source_inputs: dict[str, Any],
) -> tuple[dict[str, str], dict[str, str]]:
    profile_src = provider_profile_asset_source(profile.name)
    raw_ep, ep_src = _raw_endpoint_and_source(
        endpoint_id,
        file_nested=source_inputs["file_nested"],
        session_overrides=source_inputs["session_overrides"],
        file_key_sources=source_inputs["file_key_sources"],
    )
    out = {f"llm.endpoints.{endpoint_id}.profile": ep_src}
    section_tags: dict[str, str] = {}
    if profile.provider:
        out[f"llm.endpoints.{endpoint_id}.provider"] = _explicit_wire_key_source(
            f"llm.endpoints.{endpoint_id}.provider", source_inputs=source_inputs
        ) or (ep_src if str(raw_ep.get("provider", "")).strip() else profile_src)
    raw_gen: dict[str, Any] = (
        raw_ep["generation"] if isinstance(raw_ep.get("generation"), dict) else {}
    )
    for gen_field in profile.generation:
        out[f"llm.endpoints.{endpoint_id}.generation.{gen_field}"] = _explicit_wire_key_source(
            f"llm.endpoints.{endpoint_id}.generation.{gen_field}", source_inputs=source_inputs
        ) or (ep_src if raw_gen.get(gen_field) is not None else profile_src)
    for section_key, has_field, inline_override in (
        (
            "llm.wire.continuation.carriers",
            bool(
                profile.continuation_carriers
                and endpoint_id in operator_config.llm.continuation.carriers
            ),
            False,
        ),
        (
            "llm.wire.user_agents",
            bool(profile.user_agent and endpoint_id in operator_config.llm.wire.user_agents),
            "user_agent" in raw_ep,
        ),
    ):
        if not has_field:
            continue
        explicit_src = _explicit_wire_key_source(
            f"{section_key}.{endpoint_id}", source_inputs=source_inputs
        ) or (ep_src if inline_override else None)
        out[f"{section_key}.{endpoint_id}"] = explicit_src or profile_src
        if explicit_src is None:
            section_tags[section_key] = profile_src
    return out, section_tags


def apply_provider_profile_sources(
    sources: dict[str, str],
    *,
    operator_config: Any,
    file_nested: dict[str, Any],
    session_overrides: dict[str, Any],
    file_key_sources: dict[str, str] | None,
    policy_sources: dict[str, dict[str, Any]] | None,
) -> None:
    """Annotate `/config show --sources` in place for profile-managed fields."""
    if not operator_config.llm.wire.endpoint_profiles:
        return
    profiles = load_provider_profiles()
    source_inputs = {
        "file_nested": file_nested,
        "session_overrides": session_overrides,
        "file_key_sources": file_key_sources,
        "policy_sources": policy_sources,
    }
    section_tags: dict[str, list[str]] = {}
    for endpoint_id, profile_name in operator_config.llm.wire.endpoint_profiles.items():
        ep_sources, ep_tags = _endpoint_profile_sources(
            endpoint_id,
            profiles[profile_name],
            operator_config=operator_config,
            source_inputs=source_inputs,
        )
        sources.update(ep_sources)
        for key, tag in ep_tags.items():
            section_tags.setdefault(key, []).append(tag)
    for key in section_tags:
        if sources.get(key) == "default":
            sources[key] = ", ".join(dict.fromkeys(section_tags[key]))
