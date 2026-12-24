"""LLM endpoint catalog, target catalog, and wire policy dataclasses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .generation_effort import EffortMappings


@dataclass(frozen=True)
class GenerationPolicy:
    thinking_mode: str = "disabled"
    thinking_budget_tokens: int = 0
    max_tokens: int = 0
    avoid_terms: tuple[str, ...] = ("tool", "tool-call", "function", "function-call")
    max_retries: int = 0
    retry_delay_s: float = 1.0
    transport_mode: str = "chat_messages"
    id_slot: int | None = None
    cache_prompt: bool | None = None
    effort: str = "unset"


@dataclass(frozen=True)
class TargetGenerationOverrides:
    """Sparse generation settings carried by a named model target."""

    thinking_mode: str | None = None
    thinking_budget_tokens: int | None = None
    max_tokens: int | None = None
    avoid_terms: tuple[str, ...] | None = None
    max_retries: int | None = None
    retry_delay_s: float | None = None
    transport_mode: str | None = None
    id_slot: int | None = None
    cache_prompt: bool | None = None
    effort: str | None = None


@dataclass(frozen=True)
class TargetCatalogEntry:
    id: str
    endpoint: str = ""
    model: str = ""
    generation: TargetGenerationOverrides = field(default_factory=TargetGenerationOverrides)
    tags: tuple[str, ...] = ()
    notes: str = ""


@dataclass(frozen=True)
class EndpointModelObservation:
    id: str
    last_seen: str = ""


@dataclass(frozen=True)
class EndpointRateLimitPolicy:
    min_interval_s: float = 0.0
    requests_per_minute: int | None = None


@dataclass(frozen=True)
class LLMContinuationPolicy:
    strategy: str = "off"
    carriers: dict[str, tuple[str, ...]] = field(default_factory=dict)


def validate_user_agent(raw: object, *, scope: str = "llm.wire.user_agent") -> str:
    """Validate an HTTP User-Agent string; empty or 'off' suppresses override."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError(f"{scope}: expected a string, got {raw!r}")
    text = raw.strip()
    if not text or text.lower() == "off":
        return ""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise ValueError(f"{scope}: user_agent must not contain control characters")
    return text


def merge_user_agents(base: dict[str, str], incoming: object) -> dict[str, str]:
    """Merge per-endpoint User-Agent overrides, preserving explicit empty suppression."""
    merged = dict(base)
    if incoming is None:
        return merged
    if not isinstance(incoming, dict):
        raise ValueError("llm.wire.user_agents: expected a table keyed by endpoint id")
    for endpoint_id, raw_ua in incoming.items():
        key = str(endpoint_id).strip()
        if not key:
            continue
        merged[key] = validate_user_agent(raw_ua, scope=f"llm.wire.user_agents.{key}")
    return merged


@dataclass(frozen=True)
class ReasoningRoundtripDestination:
    base_url: str
    model: str


@dataclass(frozen=True)
class LLMWirePolicy:
    effort_mappings: EffortMappings = field(default_factory=dict)
    continuation: LLMContinuationPolicy = field(default_factory=LLMContinuationPolicy)
    endpoint_profiles: dict[str, str] = field(default_factory=dict)
    user_agent: str = ""
    user_agents: dict[str, str] = field(default_factory=dict)
    native_lanes: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    reasoning_roundtrip_destinations: tuple[ReasoningRoundtripDestination, ...] = ()


def validate_reasoning_destinations(raw: object) -> tuple[ReasoningRoundtripDestination, ...]:
    scope = "llm.wire.reasoning_roundtrip_destinations"
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{scope}: expected a list of destination tables")
    destinations = []
    for item in raw:
        if not isinstance(item, dict) or item.keys() != {"base_url", "model"}:
            raise ValueError(f"{scope}: each destination requires base_url and model")
        url, model = item["base_url"], item["model"]
        if (
            not isinstance(url, str)
            or not url.strip().rstrip("/")
            or not isinstance(model, str)
            or not model.strip()
        ):
            raise ValueError(f"{scope}: base_url and model must be nonempty strings")
        destinations.append(ReasoningRoundtripDestination(url.strip().rstrip("/"), model.strip()))
    return tuple(destinations)


@dataclass(frozen=True)
class LLMPolicy:
    base_url: str = ""
    model: str = ""
    target: str = ""
    api_key_source: str = "env"
    api_key_ref: str = "TOAS_LLM_API_KEY"
    provider: str = ""
    reasoning_roundtrip: str = "off"
    endpoints: tuple[Any, ...] = ()
    targets: tuple[TargetCatalogEntry, ...] = ()
    wire: LLMWirePolicy = field(default_factory=LLMWirePolicy)

    @property
    def effort_mappings(self) -> EffortMappings:
        return self.wire.effort_mappings

    @property
    def continuation(self) -> LLMContinuationPolicy:
        return self.wire.continuation

    def resolve_user_agent(self, endpoint_id: str | None = None, *, fallback: str = "") -> str:
        """Resolve effective User-Agent: endpoint override/suppression > global > fallback."""
        if endpoint_id and endpoint_id in self.wire.user_agents:
            return self.wire.user_agents[endpoint_id]
        if self.wire.user_agent:
            return self.wire.user_agent
        return fallback


def validate_native_lanes(raw: object) -> dict:
    """Validate sparse route settings using the ordinary lane and view vocabularies."""
    from .config_parsing import (
        _CHOICE_MAP,
        ADVERTISEMENT_LANES,
        _choice_validator,
        _validate_str_tuple,
    )

    if not isinstance(raw, dict) or set(raw) - {"endpoints", "targets"}:
        raise ValueError("llm.wire.native_lanes: expected endpoints and/or targets tables")
    choices = {
        "lane": ADVERTISEMENT_LANES,
        "ingress": _CHOICE_MAP["prompt.ingress"],
        "native_call_view": _CHOICE_MAP["extraction.native_call_view"],
        "model_tool_acceptance": _CHOICE_MAP["extraction.model_tool_acceptance"],
    }
    result: dict = {}
    for group, routes in raw.items():
        if not isinstance(routes, dict):
            raise ValueError(f"llm.wire.native_lanes.{group}: expected route ID tables")
        result[group] = {}
        for route_id, route_fields in routes.items():
            scope = f"llm.wire.native_lanes.{group}.{route_id}"
            if (
                not route_id
                or not isinstance(route_fields, dict)
                or set(route_fields) - {*choices, "native_tools"}
            ):
                raise ValueError(
                    f"{scope}: expected lane, native_tools, ingress, native_call_view or model_tool_acceptance"
                )
            result[group][route_id] = {
                key: (
                    _validate_str_tuple(f"{scope}.{key}", value)
                    if key == "native_tools"
                    else _choice_validator(choices[key])(f"{scope}.{key}", value)
                )
                for key, value in route_fields.items()
            }
    return result
