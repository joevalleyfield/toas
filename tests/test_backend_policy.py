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
    config = OperatorConfig(
        generation=GenerationPolicy(thinking_mode="enabled", avoid_terms=("tool",))
    )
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


def test_generation_policy_from_config_preserves_valid_request_bodies(tmp_path):
    from unittest.mock import MagicMock

    from toas.config import config_from_file
    from toas.llm import OpenAIDriver, Settings
    from toas.runtime.model_targets import resolve_model_target, resolve_target_invocation

    toml_path = tmp_path / "toas.toml"
    toml_path.write_text(
        "[generation]\n"
        'thinking_mode = "enabled"\n'
        "thinking_budget_tokens = 256\n"
        "max_tokens = 1024\n"
        'avoid_terms = ["tool", "custom"]\n'
        "max_retries = 2\n"
        "retry_delay_s = 1\n"
        'transport_mode = "chat_messages"\n'
        "id_slot = 2\n"
        "cache_prompt = true\n"
        'effort = "medium"\n'
        "\n"
        "[[llm.endpoints]]\n"
        'id = "ep"\n'
        'base_url = "http://127.0.0.1:8080/v1"\n'
        'default_model = "m"\n'
        'generation = { effort = "high", id_slot = 4 }\n'
        "\n"
        "[llm.targets.tgt]\n"
        'endpoint = "ep"\n'
        'generation = { thinking_mode = "disabled", cache_prompt = false }\n',
        encoding="utf-8",
    )
    cfg = config_from_file(toml_path)
    global_policy = generation_policy_from_config(cfg)
    assert global_policy.extra_body == {
        "thinking": {"budget_tokens": 256},
        "reasoning_effort": "medium",
        "id_slot": 2,
        "cache_prompt": True,
    }
    assert global_policy.max_tokens == 1024
    assert global_policy.avoid_terms == ("tool", "custom")
    assert global_policy.max_retries == 2
    assert global_policy.retry_delay_s == 1.0
    assert global_policy.effort == "medium"

    target = resolve_model_target(cfg, "tgt")
    assert target is not None
    inv = resolve_target_invocation(
        cfg,
        target,
        Settings(llm_base_url="", llm_api_key="k", llm_model="", llm_stream_mode="disabled"),
    )
    assert inv is not None
    assert inv.generation.extra_body == {
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_effort": "high",
        "id_slot": 4,
        "cache_prompt": False,
    }
    assert inv.generation.max_tokens == 1024
    assert inv.generation.retry_delay_s == 1.0

    fake_client = MagicMock()
    fake_client.chat.completions.create.return_value = MagicMock(
        choices=[
            MagicMock(message=MagicMock(content="ok", reasoning_content=None, tool_calls=None))
        ],
        model="m",
        usage=None,
    )
    OpenAIDriver().call(
        [{"role": "user", "content": "hi"}],
        settings=inv.settings,
        extra_body=inv.generation.extra_body,
        max_tokens=inv.generation.max_tokens,
        client=fake_client,
    )
    sent = fake_client.chat.completions.create.call_args.kwargs
    assert sent == {
        "model": "m",
        "messages": [{"role": "user", "content": "hi"}],
        "extra_body": {
            "chat_template_kwargs": {"enable_thinking": False},
            "reasoning_effort": "high",
            "id_slot": 4,
            "cache_prompt": False,
        },
        "max_tokens": 1024,
    }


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


def test_generation_policy_from_config_cache_hints_with_thinking_enabled_and_env_overrides(
    monkeypatch,
):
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
