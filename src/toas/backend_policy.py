import os
from dataclasses import dataclass

from .config import OperatorConfig
from .config_parsing import parse_optional_bool, parse_optional_int_nonnegative
from .llm import NO_THINKING


@dataclass(frozen=True)
class BackendGenerationPolicy:
    name: str
    extra_body: dict | None
    avoid_terms: tuple[str, ...]
    max_tokens: int | None = None
    max_retries: int = 0
    retry_delay_s: float = 1.0
    effort: str | None = None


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
    thinking_mode = config.generation.thinking_mode
    thinking_budget_tokens = config.generation.thinking_budget_tokens
    if not isinstance(thinking_budget_tokens, int) or thinking_budget_tokens < 0:
        thinking_budget_tokens = 0
    max_tokens: int | None = config.generation.max_tokens
    if not isinstance(max_tokens, int) or max_tokens < 0:
        max_tokens = 0
    max_tokens = max_tokens or None
    extra_body: dict[str, object] | None
    if thinking_mode == "disabled":
        extra_body = NO_THINKING
    elif thinking_budget_tokens > 0:
        extra_body = {"thinking": {"budget_tokens": thinking_budget_tokens}}
    else:
        extra_body = None

    id_slot = config.generation.id_slot
    if not isinstance(id_slot, int) or isinstance(id_slot, bool) or id_slot < 0:
        id_slot = None
    if (raw_id_slot := os.environ.get("TOAS_LLM_ID_SLOT")) is not None and raw_id_slot.strip():
        id_slot = parse_optional_int_nonnegative(raw_id_slot, dotted_key="TOAS_LLM_ID_SLOT")

    cache_prompt = config.generation.cache_prompt if isinstance(config.generation.cache_prompt, bool) else None
    if (raw_cache_prompt := os.environ.get("TOAS_LLM_CACHE_PROMPT")) is not None and raw_cache_prompt.strip():
        cache_prompt = parse_optional_bool(raw_cache_prompt, dotted_key="TOAS_LLM_CACHE_PROMPT")

    effort = config.generation.effort
    extra_body_values: dict[str, object] = {}
    if effort not in {"unset", ""}:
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
        avoid_terms=tuple(config.generation.avoid_terms),
        max_retries=(config.generation.max_retries if isinstance(config.generation.max_retries, int) and config.generation.max_retries >= 0 else 0),
        retry_delay_s=(config.generation.retry_delay_s if isinstance(config.generation.retry_delay_s, (int, float)) and config.generation.retry_delay_s >= 0 else 1.0),
        effort=effort if isinstance(effort, str) and effort not in {"unset", ""} else None,
    )
