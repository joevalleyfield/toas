"""LLM endpoint catalog, target catalog, and wire policy dataclasses."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .generation_effort import EffortMappings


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


@dataclass(frozen=True)
class LLMWirePolicy:
    effort_mappings: EffortMappings = field(default_factory=dict)
    continuation: LLMContinuationPolicy = field(default_factory=LLMContinuationPolicy)
    endpoint_profiles: dict[str, str] = field(default_factory=dict)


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
