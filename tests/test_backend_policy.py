from toas.backend_policy import (
    BackendGenerationPolicy,
    default_backend_policy,
    generation_policy_from_config,
)
from toas.config import GenerationPolicy, OperatorConfig
from toas.llm import NO_THINKING


def test_backend_generation_policy_allows_legacy_constructor_without_max_tokens():
    policy = BackendGenerationPolicy(
        name="compat",
        extra_body=None,
        avoid_terms=("function-call",),
    )

    assert policy.max_tokens is None


def test_default_backend_policy_matches_current_observed_runtime():
    policy = default_backend_policy()

    assert policy.name == "openai-compatible-awkward-backend"
    assert policy.extra_body == NO_THINKING
    assert policy.max_tokens is None
    assert "tool" in policy.avoid_terms


def test_generation_policy_from_config_enabled_thinking_disables_no_thinking_body():
    config = OperatorConfig(generation=GenerationPolicy(thinking_mode="enabled", avoid_terms=("tool",)))
    policy = generation_policy_from_config(config)

    assert policy.name == "openai-compatible-awkward-backend"
    assert policy.extra_body is None
    assert policy.max_tokens is None
    assert policy.avoid_terms == ("tool",)


def test_generation_policy_from_config_threads_request_budgets():
    config = OperatorConfig(
        generation=GenerationPolicy(
            thinking_mode="enabled",
            thinking_budget_tokens=1024,
            max_tokens=4096,
        )
    )

    policy = generation_policy_from_config(config)

    assert policy.extra_body == {"thinking": {"budget_tokens": 1024}}
    assert policy.max_tokens == 4096


def test_generation_policy_from_config_ignores_thinking_budget_when_thinking_disabled():
    config = OperatorConfig(
        generation=GenerationPolicy(
            thinking_mode="disabled",
            thinking_budget_tokens=1024,
        )
    )

    policy = generation_policy_from_config(config)

    assert policy.extra_body == NO_THINKING


def test_generation_policy_from_config_recovers_null_numeric_overrides():
    config = OperatorConfig(
        generation=GenerationPolicy(
            thinking_budget_tokens=None,  # type: ignore[arg-type]
            max_tokens=None,  # type: ignore[arg-type]
            max_retries=None,  # type: ignore[arg-type]
            retry_delay_s=None,  # type: ignore[arg-type]
        )
    )

    policy = generation_policy_from_config(config)

    assert policy.max_tokens is None
    assert policy.max_retries == 0
    assert policy.retry_delay_s == 1.0
    assert policy.extra_body == NO_THINKING


def test_generation_policy_from_config_threads_cache_hints_without_mutating_no_thinking():
    config = OperatorConfig(
        generation=GenerationPolicy(
            thinking_mode="disabled",
            id_slot=3,
            cache_prompt=True,
        )
    )

    policy = generation_policy_from_config(config)

    assert policy.extra_body == {
        "chat_template_kwargs": {"enable_thinking": False},
        "id_slot": 3,
        "cache_prompt": True,
    }
    assert NO_THINKING == {"chat_template_kwargs": {"enable_thinking": False}}


def test_generation_policy_from_config_cache_hints_with_thinking_enabled_and_env_overrides(monkeypatch):
    config = OperatorConfig(
        generation=GenerationPolicy(
            thinking_mode="enabled",
            id_slot=1,
            cache_prompt=False,
        )
    )
    monkeypatch.setenv("TOAS_LLM_ID_SLOT", "3")
    monkeypatch.setenv("TOAS_LLM_CACHE_PROMPT", "true")

    policy = generation_policy_from_config(config)
    assert policy.extra_body == {"id_slot": 3, "cache_prompt": True}

    monkeypatch.setenv("TOAS_LLM_ID_SLOT", "unset")
    monkeypatch.setenv("TOAS_LLM_CACHE_PROMPT", "none")
    cleared = generation_policy_from_config(config)
    assert cleared.extra_body is None


def test_generation_policy_from_config_sends_no_effort_field_by_default():
    config = OperatorConfig(generation=GenerationPolicy(thinking_mode="enabled"))
    policy = generation_policy_from_config(config)

    assert policy.extra_body is None


def test_generation_policy_from_config_emits_top_level_reasoning_effort():
    config = OperatorConfig(generation=GenerationPolicy(thinking_mode="enabled", effort="high"))
    policy = generation_policy_from_config(config)

    assert policy.extra_body == {"reasoning_effort": "high"}


def test_generation_policy_from_config_composes_effort_with_thinking_suppression():
    config = OperatorConfig(generation=GenerationPolicy(thinking_mode="disabled", effort="low"))
    policy = generation_policy_from_config(config)

    assert policy.extra_body == {
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_effort": "low",
    }
    assert NO_THINKING == {"chat_template_kwargs": {"enable_thinking": False}}


def test_generation_policy_from_config_treats_explicit_unset_as_no_effort_field():
    config = OperatorConfig(generation=GenerationPolicy(thinking_mode="enabled", effort="unset"))
    policy = generation_policy_from_config(config)

    assert policy.extra_body is None


def test_generation_policy_from_config_leaves_thinking_mode_orthogonal_to_effort():
    config = OperatorConfig(generation=GenerationPolicy(thinking_mode="disabled", effort="unset"))
    policy = generation_policy_from_config(config)

    assert policy.extra_body == NO_THINKING
