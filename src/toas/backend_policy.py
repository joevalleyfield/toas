import os
from dataclasses import dataclass, replace

from .config import OperatorConfig
from .config_overrides import deep_merge
from .config_parsing import parse_optional_bool, parse_optional_int_nonnegative
from .generation_effort import DIALECT_ONLY_EFFORT_VALUES
from .llm import NO_THINKING, Settings


@dataclass(frozen=True)
class BackendGenerationPolicy:
    name: str
    extra_body: dict | None
    avoid_terms: tuple[str, ...]
    max_tokens: int | None = None
    max_retries: int = 0
    retry_delay_s: float = 1.0
    effort: str | None = None
    effort_outcome: str = ""
    effort_error: str = ""
    continuation: object = None


def default_backend_policy() -> BackendGenerationPolicy:
    # Fields for prompt-version and action-format steering were removed because they
    # were never wired to any runtime consumer; reintroduce only when prompt
    # selection is explicitly driven from config and injected into generation input.
    return BackendGenerationPolicy(
        name="openai-compatible-awkward-backend",
        extra_body=NO_THINKING,
        max_tokens=None,
        avoid_terms=("tool", "tool-call", "function", "function-call"),
    )


def generation_policy_from_config(config: OperatorConfig) -> BackendGenerationPolicy:
    generation = config.generation
    max_tokens: int | None = generation.max_tokens or None
    extra_body: dict[str, object] | None
    if generation.thinking_mode == "disabled":
        extra_body = NO_THINKING
    elif generation.thinking_budget_tokens > 0:
        extra_body = {"thinking": {"budget_tokens": generation.thinking_budget_tokens}}
    else:
        extra_body = None

    id_slot = generation.id_slot
    if (raw_id_slot := os.environ.get("TOAS_LLM_ID_SLOT")) is not None and raw_id_slot.strip():
        id_slot = parse_optional_int_nonnegative(raw_id_slot, dotted_key="TOAS_LLM_ID_SLOT")

    cache_prompt = generation.cache_prompt
    if (
        raw_cache_prompt := os.environ.get("TOAS_LLM_CACHE_PROMPT")
    ) is not None and raw_cache_prompt.strip():
        cache_prompt = parse_optional_bool(raw_cache_prompt, dotted_key="TOAS_LLM_CACHE_PROMPT")

    effort = generation.effort if generation.effort not in {"unset", ""} else None
    extra_body_values: dict[str, object] = {}
    if effort is not None:
        extra_body_values["reasoning_effort"] = effort
    if id_slot is not None:
        extra_body_values["id_slot"] = id_slot
    if cache_prompt is not None:
        extra_body_values["cache_prompt"] = cache_prompt
    if extra_body_values:
        extra_body = {**(extra_body or {}), **extra_body_values}

    return BackendGenerationPolicy(
        name="openai-compatible-awkward-backend",
        extra_body=extra_body,
        max_tokens=max_tokens,
        avoid_terms=tuple(generation.avoid_terms),
        max_retries=generation.max_retries,
        retry_delay_s=generation.retry_delay_s,
        effort=effort,
    )


def apply_effort_mapping(
    policy: BackendGenerationPolicy,
    config: OperatorConfig,
    endpoint: str,
    settings: Settings,
) -> BackendGenerationPolicy:
    effort = getattr(policy, "effort", None)
    if effort is None:
        return policy

    model = settings.llm_model
    mapping = config.llm.effort_mappings.get(endpoint, {}).get(model)
    if mapping is None and effort not in DIALECT_ONLY_EFFORT_VALUES:
        is_resp = settings.llm_provider == "openai-responses"
        extra = {
            k: v
            for k, v in (policy.extra_body or {}).items()
            if not (is_resp and k == "reasoning_effort")
        }
        return replace(
            policy,
            extra_body=deep_merge(extra, {"reasoning": {"effort": effort}})
            if is_resp
            else policy.extra_body,
            effort_outcome=f"sent as {'reasoning.effort' if is_resp else 'reasoning_effort'}={effort!r}",
        )

    extra = dict(policy.extra_body or {})
    extra.pop("reasoning_effort", None)
    if mapping is None or (mapping.path and effort not in mapping.values):
        accepted = ", ".join(mapping.values) if mapping else "low, medium, high"
        error = (
            f"generation.effort {effort!r} unsupported for endpoint {endpoint or '(default)'!r}, "
            f"model {model!r}. Accepted values: {accepted}, or unset."
        )
        return replace(policy, extra_body=extra or None, effort_outcome=error, effort_error=error)
    if not mapping.path:
        return replace(
            policy, extra_body=extra or None, effort_outcome="suppressed by target mapping"
        )
    if settings.llm_provider not in {"openai", "openai-responses"}:
        error = f"generation.effort mapping unsupported for provider {settings.llm_provider!r}. Wire mappings require an OpenAI-compatible provider."
        return replace(policy, extra_body=extra or None, effort_outcome=error, effort_error=error)

    payload: object = mapping.values[effort]
    for field in reversed(mapping.path.split(".")):
        payload = {field: payload}
    assert isinstance(payload, dict)
    return replace(
        policy,
        extra_body=deep_merge(extra, payload),
        effort_outcome=f"sent as {mapping.path}={mapping.values[effort]!r}",
    )
