from __future__ import annotations

import time
from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from toas import cli
from toas.backend_policy import default_backend_policy, generation_policy_from_config
from toas.config import (
    EndpointCatalogEntry,
    EndpointRateLimitPolicy,
    GenerationPolicy,
    LLMPolicy,
    OperatorConfig,
    TargetCatalogEntry,
    TargetGenerationOverrides,
    apply_overrides,
    config_from_file,
    flatten_config,
    parse_config_value,
)
from toas.llm import NO_THINKING, Settings
from toas.runtime import step_generation_runtime as sgr
from toas.runtime.endpoint_throttler import EndpointThrottler
from toas.runtime.model_invocation_contracts import resolve_model_invocation
from toas.runtime.model_targets import (
    resolve_endpoint_generation,
    resolve_model_target,
    resolve_target_generation,
    resolve_target_invocation,
)
from toas.runtime.operator_command_config_help import _handle_config_command
from toas.runtime.operator_command_context import OperatorCommandContext
from toas.runtime.policy_edges import serialize_operator_config_toml


def _make_context(
    config: OperatorConfig, events: list[dict] | None = None, working: list[dict] | None = None
) -> OperatorCommandContext:
    return OperatorCommandContext(
        execute=None,
        generate=None,
        events=events or [],
        working=working or [],
        frontier_role="user",
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[],
        config=config,
        config_sources={},
        already_executed_indices=None,
    )


# ---------------------------------------------------------------------------
# 1. Three-Tier Generation Hierarchy Precedence
# ---------------------------------------------------------------------------


def test_three_tier_generation_hierarchy_target_overrides_endpoint_and_global():
    config = OperatorConfig(
        generation=GenerationPolicy(
            thinking_mode="disabled",
            thinking_budget_tokens=0,
            max_tokens=1000,
            transport_mode="chat_messages",
            max_retries=1,
            retry_delay_s=0.5,
        ),
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="ep-reasoning",
                    base_url="http://reasoning:8000/v1",
                    generation=TargetGenerationOverrides(
                        thinking_mode="enabled",
                        thinking_budget_tokens=2048,
                        transport_mode="single_user_blob",
                    ),
                    rate_limit=EndpointRateLimitPolicy(min_interval_s=1.0),
                ),
            ),
            targets=(
                # Target overrides budget, inherits endpoint thinking_mode & transport_mode, and global max_tokens
                TargetCatalogEntry(
                    id="target-custom-budget",
                    endpoint="ep-reasoning",
                    generation=TargetGenerationOverrides(thinking_budget_tokens=4096),
                ),
                # Target explicitly disables thinking, overriding endpoint default
                TargetCatalogEntry(
                    id="target-disable-thinking",
                    endpoint="ep-reasoning",
                    generation=TargetGenerationOverrides(
                        thinking_mode="disabled", thinking_budget_tokens=0
                    ),
                ),
            ),
        ),
    )

    # 1. Endpoint defaults over global config
    endpoint = config.llm.endpoints[0]
    ep_gen = resolve_endpoint_generation(config, endpoint)
    assert ep_gen.thinking_mode == "enabled"
    assert ep_gen.thinking_budget_tokens == 2048
    assert ep_gen.transport_mode == "single_user_blob"
    assert ep_gen.max_tokens == 1000  # from global
    assert ep_gen.max_retries == 1  # from global

    # 2. Target custom budget overrides endpoint
    t1 = resolve_model_target(config, "target-custom-budget")
    assert t1 is not None
    t1_gen = resolve_target_generation(config, t1)
    assert t1_gen.thinking_mode == "enabled"  # from endpoint
    assert t1_gen.thinking_budget_tokens == 4096  # from target override
    assert t1_gen.transport_mode == "single_user_blob"  # from endpoint
    assert t1_gen.max_tokens == 1000  # from global

    # 3. Target disabling thinking overrides endpoint
    t2 = resolve_model_target(config, "target-disable-thinking")
    assert t2 is not None
    t2_gen = resolve_target_generation(config, t2)
    assert t2_gen.thinking_mode == "disabled"  # from target override
    assert t2_gen.thinking_budget_tokens == 0  # from target override
    assert t2_gen.transport_mode == "single_user_blob"  # from endpoint


def test_target_without_endpoint_falls_back_to_global():
    config = OperatorConfig(
        generation=GenerationPolicy(thinking_mode="disabled", max_tokens=1024),
        llm=LLMPolicy(
            targets=(
                TargetCatalogEntry(
                    id="standalone-target",
                    generation=TargetGenerationOverrides(
                        thinking_mode="enabled", thinking_budget_tokens=1024
                    ),
                ),
            ),
        ),
    )
    t = resolve_model_target(config, "standalone-target")
    assert t is not None
    gen = resolve_target_generation(config, t)
    assert gen.thinking_mode == "enabled"
    assert gen.thinking_budget_tokens == 1024
    assert gen.max_tokens == 1024


# ---------------------------------------------------------------------------
# 2. Seamless Switching & Automatic Profile Flipping
# ---------------------------------------------------------------------------


def test_resolve_target_invocation_adjusts_payload_and_extra_body():
    config = OperatorConfig(
        generation=GenerationPolicy(thinking_mode="disabled", thinking_budget_tokens=0),
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="ep1",
                    base_url="http://ep1/v1",
                    generation=TargetGenerationOverrides(thinking_mode="disabled"),
                ),
            ),
            targets=(
                TargetCatalogEntry(
                    id="fast",
                    endpoint="ep1",
                    model="model-fast",
                    generation=TargetGenerationOverrides(thinking_mode="disabled"),
                ),
                TargetCatalogEntry(
                    id="reasoning",
                    endpoint="ep1",
                    model="model-reasoning",
                    generation=TargetGenerationOverrides(
                        thinking_mode="enabled", thinking_budget_tokens=4096
                    ),
                ),
            ),
        ),
    )
    base_settings = Settings(llm_base_url="http://base", llm_api_key="k", llm_model="m")

    # Fast target -> NO_THINKING in extra_body
    inv_fast = resolve_target_invocation(
        config, resolve_model_target(config, "fast"), base_settings
    )
    assert inv_fast is not None
    assert inv_fast.generation.extra_body == NO_THINKING

    # Reasoning target -> thinking budget in extra_body
    inv_reasoning = resolve_target_invocation(
        config, resolve_model_target(config, "reasoning"), base_settings
    )
    assert inv_reasoning is not None
    assert inv_reasoning.generation.extra_body == {"thinking": {"budget_tokens": 4096}}

    # Switching back to fast -> NO_THINKING
    inv_fast_again = resolve_target_invocation(
        config, resolve_model_target(config, "fast"), base_settings
    )
    assert inv_fast_again is not None
    assert inv_fast_again.generation.extra_body == NO_THINKING


def test_resolve_model_invocation_inherits_endpoint_rate_limit(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="rate-limited-ep",
                    base_url="http://rl:8000/v1",
                    rate_limit=EndpointRateLimitPolicy(min_interval_s=2.5, requests_per_minute=30),
                ),
            ),
            targets=(
                TargetCatalogEntry(
                    id="my-target",
                    endpoint="rate-limited-ep",
                    model="test-m",
                ),
            ),
        ),
    )
    base_settings = Settings()

    # Target-based invocation inherits endpoint rate limit
    inv = resolve_model_invocation(
        working=[{"role": "user", "content": "hi"}],
        operator_config=replace(config, llm=replace(config.llm, target="my-target")),
        base_settings=base_settings,
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=default_backend_policy(),
        events_path=events_path,
        project_messages=lambda w: w,
        selected_endpoint=lambda w: None,
        selected_model=lambda w: None,
        secret_resolver=lambda **kw: "k",
    )
    assert inv.endpoint_id == "rate-limited-ep"
    assert inv.rate_limit.min_interval_s == 2.5
    assert inv.rate_limit.requests_per_minute == 30

    # Direct endpoint selection without target also inherits rate limit
    inv_ep = resolve_model_invocation(
        working=[{"role": "user", "content": "hi"}],
        operator_config=config,
        base_settings=base_settings,
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=default_backend_policy(),
        events_path=events_path,
        project_messages=lambda w: w,
        selected_endpoint=lambda w: "rate-limited-ep",
        selected_model=lambda w: None,
        secret_resolver=lambda **kw: "k",
    )
    assert inv_ep.endpoint_id == "rate-limited-ep"
    assert inv_ep.rate_limit.min_interval_s == 2.5
    assert inv_ep.rate_limit.requests_per_minute == 30


# ---------------------------------------------------------------------------
# 3. Client-Side Throttling & Pacing Logic
# ---------------------------------------------------------------------------


def test_endpoint_throttler_min_interval_pacing():
    EndpointThrottler.reset_all()
    throttler = EndpointThrottler.get("test-ep-interval")
    policy = EndpointRateLimitPolicy(min_interval_s=1.0)

    simulated_time = 100.0
    sleeps: list[float] = []

    def fake_time():
        return simulated_time

    def fake_sleep(dur):
        nonlocal simulated_time
        sleeps.append(dur)
        simulated_time += dur

    # First call: no wait
    w1 = throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
    assert w1 == 0.0
    assert len(sleeps) == 0

    # Call 0.3s later: must wait 0.7s
    simulated_time += 0.3
    w2 = throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
    assert pytest.approx(w2, 0.001) == 0.7
    assert len(sleeps) == 1
    assert pytest.approx(sleeps[0], 0.001) == 0.7

    # Call 1.5s later: already exceeded min_interval, no wait
    simulated_time += 1.5
    w3 = throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
    assert w3 == 0.0
    assert len(sleeps) == 1


def test_endpoint_throttler_requests_per_minute_ceiling():
    EndpointThrottler.reset_all()
    throttler = EndpointThrottler.get("test-ep-rpm")
    policy = EndpointRateLimitPolicy(requests_per_minute=3)

    simulated_time = 1000.0
    sleeps: list[float] = []

    def fake_time():
        return simulated_time

    def fake_sleep(dur):
        nonlocal simulated_time
        sleeps.append(dur)
        simulated_time += dur

    # Issue 3 requests within 5 seconds
    for _ in range(3):
        w = throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
        assert w == 0.0
        simulated_time += 1.0

    # 4th request at t=1003.0: 3 calls were made at 1000.0, 1001.0, 1002.0.
    # Must wait until 1000.0 + 60.0 = 1060.0, which is 57.0s.
    w4 = throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
    assert pytest.approx(w4, 0.001) == 57.0
    assert len(sleeps) == 1
    assert pytest.approx(sleeps[0], 0.001) == 57.0


def test_endpoint_throttler_reset():
    EndpointThrottler.reset_all()
    t = EndpointThrottler.get("resettable")
    t.last_call_time = 100.0
    t.call_history.append(100.0)
    t.reset()
    assert t.last_call_time is None
    assert len(t.call_history) == 0


def test_client_side_pacing_in_bounded_step_multi_turn(monkeypatch, tmp_path):
    EndpointThrottler.reset_all()
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir(parents=True, exist_ok=True)
    session_file = toas_dir / "session.md"
    session_file.write_text("## TOAS:USER\n\nRun loop\n", encoding="utf-8")
    config_file = tmp_path / "toas.toml"
    config_file.write_text(
        "[llm]\n"
        'target = "paced-target"\n'
        "[[llm.endpoints]]\n"
        'id = "paced-ep"\n'
        'base_url = "http://paced:8000/v1"\n'
        "rate_limit = { min_interval_s = 1.0 }\n"
        "[[llm.targets]]\n"
        'id = "paced-target"\n'
        'endpoint = "paced-ep"\n'
        'model = "m1"\n'
        "[shell]\n"
        'allowed_commands = ["echo"]\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    call_times: list[float] = []
    call_count = 0

    def fake_generate(messages, **kwargs):
        nonlocal call_count
        call_count += 1
        call_times.append(time.monotonic())
        if call_count == 1:
            content = "```yaml\n- tool_name: echo\n  args:\n    text: turn1\n```"
        else:
            content = "Done."
        return {
            "role": "assistant",
            "content": content,
            "response": {"content": content, "model": "m1"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    # Mock time.sleep inside throttler to avoid real sleep delay while measuring intervals
    throttler_sleeps: list[float] = []
    orig_acquire = EndpointThrottler.acquire

    def tracking_acquire(self, policy, **kw):
        def recording_sleep(d):
            throttler_sleeps.append(d)

        return orig_acquire(self, policy, sleep_fn=recording_sleep)

    monkeypatch.setattr(EndpointThrottler, "acquire", tracking_acquire)

    outcome = cli.run_step(max_turns=3)
    assert outcome.completed is True
    assert call_count == 2
    # Turn 2 must have waited because turn 1 was called virtually immediately before it
    assert len(throttler_sleeps) >= 1
    assert throttler_sleeps[0] > 0.0
    assert throttler_sleeps[0] <= 1.0


def test_endpoint_throttler_history_purging():
    EndpointThrottler.reset_all()
    throttler = EndpointThrottler.get("purge-test")
    policy = EndpointRateLimitPolicy(requests_per_minute=2)

    simulated_time = 100.0
    sleeps: list[float] = []

    def fake_time():
        return simulated_time

    def fake_sleep(dur):
        nonlocal simulated_time
        sleeps.append(dur)
        simulated_time += dur

    throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
    assert len(throttler.call_history) == 1

    # Advance beyond 60s
    simulated_time = 170.0
    # Next call purges the first call before checking ceiling (covers line 66)
    throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
    assert len(throttler.call_history) == 1

    # Second call within window
    simulated_time = 180.0
    throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
    assert len(throttler.call_history) == 2

    # Third call within window triggers wait; after sleep, old calls purge (covers line 78)
    simulated_time = 185.0
    throttler.acquire(policy, time_fn=fake_time, sleep_fn=fake_sleep)
    assert len(sleeps) == 1


# ---------------------------------------------------------------------------
# 4. Interactive Configuration & Inspection Surface (/config)
# ---------------------------------------------------------------------------


def test_config_target_set_and_show():
    config = OperatorConfig(
        generation=GenerationPolicy(thinking_mode="disabled", max_tokens=1000),
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="local",
                    base_url="http://localhost:8000/v1",
                    generation=TargetGenerationOverrides(transport_mode="chat_messages"),
                    rate_limit=EndpointRateLimitPolicy(min_interval_s=0.5, requests_per_minute=60),
                ),
            ),
            targets=(
                TargetCatalogEntry(
                    id="my-target",
                    endpoint="local",
                    model="model-a",
                ),
            ),
        ),
    )
    ctx = _make_context(config)
    step_mod = MagicMock()
    step_mod.flatten_config = lambda c: {}

    # 1. Update target with /config target <id> set ...
    res = _handle_config_command(
        ["target", "my-target", "set", "generation.thinking_budget_tokens", "4096"],
        step_mod=step_mod,
        context=ctx,
    )
    assert len(res) == 1
    assert "updated model target my-target.generation.thinking_budget_tokens" in res[0]["content"]
    assert res[0]["config_update"] == {
        "llm": {"targets": {"my-target": {"generation": {"thinking_budget_tokens": 4096}}}}
    }

    # 2. Update target with alternative syntax: /config target set <id> ...
    res_alt = _handle_config_command(
        ["target", "set", "my-target", "generation.max_tokens", "2048"],
        step_mod=step_mod,
        context=ctx,
    )
    assert len(res_alt) == 1
    assert "updated model target my-target.generation.max_tokens" in res_alt[0]["content"]

    # 3. Inspect target with /config show target <id>
    # Simulate config with the override applied
    updated_target = TargetCatalogEntry(
        id="my-target",
        endpoint="local",
        model="model-a",
        generation=TargetGenerationOverrides(thinking_budget_tokens=4096, max_tokens=2048),
    )
    ctx_updated = _make_context(replace(config, llm=replace(config.llm, targets=(updated_target,))))

    show_res = _handle_config_command(
        ["show", "target", "my-target"], step_mod=step_mod, context=ctx_updated
    )
    assert len(show_res) == 1
    content = show_res[0]["content"]
    assert "target: my-target" in content
    assert "endpoint: local (http://localhost:8000/v1)" in content
    assert "thinking budget: 4096" in content
    assert "max tokens: 2048" in content
    assert "transport: chat_messages" in content  # inherited from endpoint
    assert "min interval: 0.5s" in content  # inherited from endpoint
    assert "requests per minute: 60" in content  # inherited from endpoint

    # 4. Unknown target raises ValueError
    with pytest.raises(ValueError, match="unknown model target: non-existent"):
        _handle_config_command(["show", "target", "non-existent"], step_mod=step_mod, context=ctx)


def test_config_endpoint_set_generation_and_rate_limit():
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(EndpointCatalogEntry(id="vllm", base_url="http://localhost:8000/v1"),),
        ),
    )
    ctx = _make_context(config)
    step_mod = MagicMock()

    # 1. /config endpoint <id> set generation.transport_mode <mode>
    r1 = _handle_config_command(
        ["endpoint", "vllm", "set", "generation.transport_mode", "single_user_blob"],
        step_mod=step_mod,
        context=ctx,
    )
    assert "updated endpoint vllm.generation.transport_mode" in r1[0]["content"]
    assert (
        r1[0]["config_update"]["llm"]["endpoints"]["vllm"]["generation"]["transport_mode"]
        == "single_user_blob"
    )

    # 2. /config endpoint <id> set rate_limit.min_interval_s <seconds>
    r2 = _handle_config_command(
        ["endpoint", "vllm", "set", "rate_limit.min_interval_s", "1.5"],
        step_mod=step_mod,
        context=ctx,
    )
    assert "updated endpoint vllm.rate_limit.min_interval_s" in r2[0]["content"]
    assert r2[0]["config_update"]["llm"]["endpoints"]["vllm"]["rate_limit"]["min_interval_s"] == 1.5

    # 3. /config endpoint <id> set rate_limit.requests_per_minute <rpm>
    r3 = _handle_config_command(
        ["endpoint", "vllm", "set", "rate_limit.requests_per_minute", "120"],
        step_mod=step_mod,
        context=ctx,
    )
    assert "updated endpoint vllm.rate_limit.requests_per_minute" in r3[0]["content"]
    assert (
        r3[0]["config_update"]["llm"]["endpoints"]["vllm"]["rate_limit"]["requests_per_minute"]
        == 120
    )

    # 4. Alternative syntax: /config endpoint set <id>.<field> <val>
    r4 = _handle_config_command(
        ["endpoint", "set", "vllm.rate_limit.min_interval_s", "2.0"],
        step_mod=step_mod,
        context=ctx,
    )
    assert "updated endpoint vllm.rate_limit.min_interval_s" in r4[0]["content"]
    assert r4[0]["config_update"]["llm"]["endpoints"]["vllm"]["rate_limit"]["min_interval_s"] == 2.0


def test_endpoint_and_target_toml_roundtrip(tmp_path):
    p = tmp_path / "toas.toml"
    p.write_text(
        "[llm]\n"
        'target = "t1"\n'
        "[[llm.endpoints]]\n"
        'id = "ep-test"\n'
        'base_url = "http://test:8080/v1"\n'
        'generation = { thinking_mode = "enabled", transport_mode = "single_user_blob" }\n'
        "rate_limit = { min_interval_s = 1.25, requests_per_minute = 45 }\n"
        "[[llm.targets]]\n"
        'id = "t1"\n'
        'endpoint = "ep-test"\n'
        'model = "model-1"\n'
        "generation = { thinking_budget_tokens = 2048 }\n",
        encoding="utf-8",
    )
    cfg = config_from_file(p)
    assert len(cfg.llm.endpoints) == 1
    ep = cfg.llm.endpoints[0]
    assert ep.id == "ep-test"
    assert ep.generation.thinking_mode == "enabled"
    assert ep.generation.transport_mode == "single_user_blob"
    assert ep.rate_limit.min_interval_s == 1.25
    assert ep.rate_limit.requests_per_minute == 45

    assert len(cfg.llm.targets) == 1
    t = cfg.llm.targets[0]
    assert t.id == "t1"
    assert t.generation.thinking_budget_tokens == 2048

    # Serialize back and confirm toml serialization contains the structures
    toml_str = serialize_operator_config_toml(cfg)
    assert "min_interval_s = 1.25" in toml_str
    assert "requests_per_minute = 45" in toml_str
    assert "thinking_budget_tokens = 2048" in toml_str


def test_endpoint_set_validation_errors():
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(EndpointCatalogEntry(id="ep1", base_url="http://ep1:8000/v1"),),
        ),
    )
    ctx = _make_context(config)
    step_mod = MagicMock()

    # thinking_budget_tokens validation
    res_tb = _handle_config_command(
        ["endpoint", "set", "ep1", "generation.thinking_budget_tokens", "100"],
        step_mod=step_mod,
        context=ctx,
    )
    assert (
        res_tb[0]["config_update"]["llm"]["endpoints"]["ep1"]["generation"][
            "thinking_budget_tokens"
        ]
        == 100
    )
    with pytest.raises(ValueError, match="generation.thinking_budget_tokens: expected int"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "generation.thinking_budget_tokens", "bad"],
            step_mod=step_mod,
            context=ctx,
        )
    with pytest.raises(ValueError, match="generation.thinking_budget_tokens: expected >= 0"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "generation.thinking_budget_tokens", "-1"],
            step_mod=step_mod,
            context=ctx,
        )

    # retry_delay_s validation
    res_rd = _handle_config_command(
        ["endpoint", "ep1", "set", "generation.retry_delay_s", "0.5"],
        step_mod=step_mod,
        context=ctx,
    )
    assert (
        res_rd[0]["config_update"]["llm"]["endpoints"]["ep1"]["generation"]["retry_delay_s"] == 0.5
    )
    with pytest.raises(ValueError, match="generation.retry_delay_s: expected float"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "generation.retry_delay_s", "bad"],
            step_mod=step_mod,
            context=ctx,
        )
    with pytest.raises(ValueError, match="generation.retry_delay_s: expected >= 0"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "generation.retry_delay_s", "-0.5"],
            step_mod=step_mod,
            context=ctx,
        )

    # avoid_terms
    res_avoid = _handle_config_command(
        ["endpoint", "ep1", "set", "generation.avoid_terms", "foo, bar"],
        step_mod=step_mod,
        context=ctx,
    )
    assert res_avoid[0]["config_update"]["llm"]["endpoints"]["ep1"]["generation"][
        "avoid_terms"
    ] == ["foo", "bar"]

    # id_slot & cache_prompt on endpoint
    res_slot = _handle_config_command(
        ["endpoint", "ep1", "set", "generation.id_slot", "3"], step_mod=step_mod, context=ctx
    )
    assert res_slot[0]["config_update"]["llm"]["endpoints"]["ep1"]["generation"]["id_slot"] == 3
    res_cache = _handle_config_command(
        ["endpoint", "ep1", "set", "generation.cache_prompt", "true"],
        step_mod=step_mod,
        context=ctx,
    )
    assert (
        res_cache[0]["config_update"]["llm"]["endpoints"]["ep1"]["generation"]["cache_prompt"]
        is True
    )

    # id_slot & cache_prompt on target
    target_cfg = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(EndpointCatalogEntry(id="ep1", base_url="http://ep1:8000/v1"),),
            targets=(TargetCatalogEntry(id="t1", endpoint="ep1", model="m1"),),
        )
    )
    target_res_slot = _handle_config_command(
        ["target", "set", "t1", "generation.id_slot", "2"],
        step_mod=step_mod,
        context=_make_context(target_cfg),
    )
    assert target_res_slot[0]["config_update"]["llm"]["targets"]["t1"]["generation"]["id_slot"] == 2
    target_res_cache = _handle_config_command(
        ["target", "set", "t1", "generation.cache_prompt", "false"],
        step_mod=step_mod,
        context=_make_context(target_cfg),
    )
    assert (
        target_res_cache[0]["config_update"]["llm"]["targets"]["t1"]["generation"]["cache_prompt"]
        is False
    )

    # min_interval_s validation
    with pytest.raises(ValueError, match="rate_limit.min_interval_s: expected float"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "rate_limit.min_interval_s", "bad"],
            step_mod=step_mod,
            context=ctx,
        )
    with pytest.raises(ValueError, match="rate_limit.min_interval_s: expected >= 0"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "rate_limit.min_interval_s", "-1.0"],
            step_mod=step_mod,
            context=ctx,
        )

    # requests_per_minute validation
    with pytest.raises(ValueError, match="rate_limit.requests_per_minute: expected int"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "rate_limit.requests_per_minute", "bad"],
            step_mod=step_mod,
            context=ctx,
        )
    with pytest.raises(ValueError, match="rate_limit.requests_per_minute: expected > 0"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "rate_limit.requests_per_minute", "0"],
            step_mod=step_mod,
            context=ctx,
        )
    with pytest.raises(ValueError, match="rate_limit.requests_per_minute: expected > 0"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "rate_limit.requests_per_minute", "-5"],
            step_mod=step_mod,
            context=ctx,
        )

    # requests_per_minute unset / none
    res_none = _handle_config_command(
        ["endpoint", "ep1", "set", "rate_limit.requests_per_minute", "none"],
        step_mod=step_mod,
        context=ctx,
    )
    assert (
        res_none[0]["config_update"]["llm"]["endpoints"]["ep1"]["rate_limit"]["requests_per_minute"]
        is None
    )

    # unknown field
    with pytest.raises(ValueError, match="endpoint field must be one of"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "unknown_field", "val"], step_mod=step_mod, context=ctx
        )

    # unknown endpoint id
    with pytest.raises(ValueError, match="unknown endpoint id: nonexistent"):
        _handle_config_command(
            ["endpoint", "nonexistent", "set", "rate_limit.min_interval_s", "1.0"],
            step_mod=step_mod,
            context=ctx,
        )

    # invalid usages
    with pytest.raises(ValueError, match="usage: /config endpoint"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "rate_limit.min_interval_s"], step_mod=step_mod, context=ctx
        )
    with pytest.raises(ValueError, match="usage: /config endpoint"):
        _handle_config_command(
            ["endpoint", "set", "bad_target_no_dot", "1.0"], step_mod=step_mod, context=ctx
        )


def test_endpoint_declaration_update():
    from toas.runtime.operator_config_endpoint_ops import endpoint_declaration_update

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(EndpointCatalogEntry(id="ep1", base_url="http://ep1:8000/v1"),),
        ),
    )
    up1 = endpoint_declaration_update(
        ["endpoint", "ep1", "set", "rate_limit.min_interval_s", "2.5"], config=config
    )
    assert up1["llm"]["endpoints"]["ep1"]["rate_limit"]["min_interval_s"] == 2.5

    up2 = endpoint_declaration_update(
        ["endpoint", "set", "ep1.rate_limit.min_interval_s", "3.0"], config=config
    )
    assert up2["llm"]["endpoints"]["ep1"]["rate_limit"]["min_interval_s"] == 3.0


def test_config_target_show_and_set_variants_and_errors():
    config = OperatorConfig(
        generation=GenerationPolicy(thinking_mode="disabled", max_tokens=1000),
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="local",
                    base_url="http://localhost:8000/v1",
                    generation=TargetGenerationOverrides(transport_mode="chat_messages"),
                    rate_limit=EndpointRateLimitPolicy(min_interval_s=0.5, requests_per_minute=60),
                ),
            ),
            targets=(
                TargetCatalogEntry(
                    id="my-target",
                    endpoint="local",
                    model="model-a",
                    tags=("tag1", "tag2"),
                    notes="important target notes",
                ),
            ),
        ),
    )
    ctx = _make_context(config)
    step_mod = MagicMock()

    # 1. /config target <id> show
    r1 = _handle_config_command(["target", "my-target", "show"], step_mod=step_mod, context=ctx)
    assert "target: my-target" in r1[0]["content"]
    assert "tags: tag1, tag2" in r1[0]["content"]
    assert "notes: important target notes" in r1[0]["content"]

    # 2. /config target show <id>
    r2 = _handle_config_command(["target", "show", "my-target"], step_mod=step_mod, context=ctx)
    assert "target: my-target" in r2[0]["content"]

    # 3. /config target <id> (shorthand target inspection)
    r3 = _handle_config_command(["target", "my-target"], step_mod=step_mod, context=ctx)
    assert "target: my-target" in r3[0]["content"]

    # 4. /config show target (no target id -> render list)
    r4 = _handle_config_command(["show", "target"], step_mod=step_mod, context=ctx)
    assert "- my-target:" in r4[0]["content"]

    # 5. /config target show with missing target id
    with pytest.raises(ValueError, match="usage: /config target show NAME"):
        _handle_config_command(["target", "show"], step_mod=step_mod, context=ctx)

    # 6. /config target <id> set with invalid args
    with pytest.raises(ValueError, match="usage: /config target <NAME> set FIELD VALUE"):
        _handle_config_command(
            ["target", "my-target", "set", "generation.max_tokens"], step_mod=step_mod, context=ctx
        )

    # 7. /config target <id> set on unknown target
    with pytest.raises(ValueError, match="unknown model target: missing"):
        _handle_config_command(
            ["target", "missing", "set", "generation.max_tokens", "100"],
            step_mod=step_mod,
            context=ctx,
        )


def test_config_overrides_endpoint_coercions():
    from toas.config import apply_overrides

    base_cfg = OperatorConfig()

    # Pass pre-instantiated classes
    overrides_obj = {
        "llm": {
            "endpoints": [
                EndpointCatalogEntry(
                    id="ep-obj",
                    base_url="http://ep-obj:8000/v1",
                    generation=TargetGenerationOverrides(thinking_mode="disabled"),
                    rate_limit=EndpointRateLimitPolicy(min_interval_s=1.0),
                ),
            ]
        }
    }
    cfg1 = apply_overrides(base_cfg, overrides_obj)
    assert cfg1.llm.endpoints[0].id == "ep-obj"
    assert cfg1.llm.endpoints[0].rate_limit.min_interval_s == 1.0

    # Pass dict with invalid string for min_interval and requests_per_minute, and avoid_terms list
    overrides_dict = {
        "llm": {
            "endpoints": [
                {
                    "id": "ep-dict",
                    "base_url": "http://ep-dict:8000/v1",
                    "generation": {
                        "avoid_terms": ["term1", "term2"],
                    },
                    "rate_limit": {
                        "min_interval_s": "not-a-float",
                        "requests_per_minute": "not-an-int",
                    },
                }
            ]
        }
    }
    cfg2 = apply_overrides(base_cfg, overrides_dict)
    assert cfg2.llm.endpoints[0].id == "ep-dict"
    assert cfg2.llm.endpoints[0].rate_limit.min_interval_s == 0.0
    assert cfg2.llm.endpoints[0].rate_limit.requests_per_minute is None
    assert cfg2.llm.endpoints[0].generation.avoid_terms == ("term1", "term2")

    # Non-dict fallback
    overrides_non_dict = {
        "llm": {
            "endpoints": [
                {
                    "id": "bad-ep",
                    "base_url": "http://bad-ep:8000/v1",
                    "generation": "not-a-dict",
                    "rate_limit": 12345,
                }
            ]
        }
    }
    cfg3 = apply_overrides(base_cfg, overrides_non_dict)
    assert cfg3.llm.endpoints[0].id == "bad-ep"
    assert cfg3.llm.endpoints[0].generation.thinking_mode is None
    assert cfg3.llm.endpoints[0].rate_limit.min_interval_s == 0.0


def test_effort_overrides_inherit_then_explicit_unset_suppresses():
    config = OperatorConfig(
        generation=GenerationPolicy(thinking_mode="enabled", effort="high"),
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="ep-suppresses",
                    base_url="http://suppresses:8000/v1",
                    generation=TargetGenerationOverrides(effort="unset"),
                ),
                EndpointCatalogEntry(
                    id="ep-lowers",
                    base_url="http://lowers:8000/v1",
                    generation=TargetGenerationOverrides(effort="low"),
                ),
            ),
            targets=(
                # Inherits the endpoint's explicit suppression, not the global high
                TargetCatalogEntry(id="t-inherit-suppressed", endpoint="ep-suppresses"),
                # Inherits the endpoint's low over the global high
                TargetCatalogEntry(id="t-inherit-lowered", endpoint="ep-lowers"),
            ),
        ),
    )

    suppressed = resolve_endpoint_generation(config, config.llm.endpoints[0])
    lowered = resolve_endpoint_generation(config, config.llm.endpoints[1])
    assert suppressed.effort == "unset"
    assert lowered.effort == "low"

    t1 = resolve_model_target(config, "t-inherit-suppressed")
    t2 = resolve_model_target(config, "t-inherit-lowered")
    assert resolve_target_generation(config, t1).effort == "unset"
    assert resolve_target_generation(config, t2).effort == "low"


def test_target_explicit_unset_beats_endpoint_effort():
    config = OperatorConfig(
        generation=GenerationPolicy(thinking_mode="enabled"),
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="ep-high",
                    base_url="http://high:8000/v1",
                    generation=TargetGenerationOverrides(effort="high"),
                ),
            ),
            targets=(
                TargetCatalogEntry(
                    id="t-unsets",
                    endpoint="ep-high",
                    generation=TargetGenerationOverrides(effort="unset"),
                ),
            ),
        ),
    )

    target = resolve_model_target(config, "t-unsets")
    assert resolve_target_generation(config, target).effort == "unset"


def test_empty_effort_from_toml_sends_no_effort_field(tmp_path):
    config_path = tmp_path / "toas.toml"
    config_path.write_text(
        '[generation]\nthinking_mode = "enabled"\neffort = ""\n',
        encoding="utf-8",
    )

    config = config_from_file(config_path)
    assert config.generation.effort == ""
    assert generation_policy_from_config(config).extra_body is None


def test_effort_renders_in_target_list_and_models_overview():
    """Effort appears in operator-facing rendering, resolved per target.

    The list assertions use full lines rather than the `endpoint=..., model=...`
    substring the older tests match, so appending a field cannot pass them
    silently.
    """
    from toas.runtime.operator_command_config_help import (
        _config_models_overview,
        handle_config_help_commands,
    )

    config = OperatorConfig(
        generation=GenerationPolicy(effort="high"),
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="ep-suppresses",
                    base_url="http://suppresses:8000/v1",
                    generation=TargetGenerationOverrides(effort="unset"),
                ),
                EndpointCatalogEntry(
                    id="ep-lowers",
                    base_url="http://lowers:8000/v1",
                    generation=TargetGenerationOverrides(effort="low"),
                ),
            ),
            targets=(
                TargetCatalogEntry(id="t-suppressed", endpoint="ep-suppresses", model="m1"),
                TargetCatalogEntry(id="t-lowered", endpoint="ep-lowers", model="m2"),
            ),
        ),
    )
    step_mod = MagicMock()

    listed = handle_config_help_commands(
        "config", ["target", "list"], step_mod=step_mod, context=_make_context(config)
    )
    content = listed[0]["content"]
    assert "- t-suppressed: endpoint=ep-suppresses, model=m1, effort=unset" in content
    assert "- t-lowered: endpoint=ep-lowers, model=m2, effort=low" in content

    overview = _config_models_overview(step_mod=step_mod, context=_make_context(config))
    assert "generation: thinking=disabled, effort=high, max_tokens=0" in overview


def test_effort_is_settable_per_endpoint_and_per_target_with_validation():
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(EndpointCatalogEntry(id="ep1", base_url="http://ep1:8000/v1"),),
            targets=(TargetCatalogEntry(id="t1", endpoint="ep1", model="m1"),),
        ),
    )
    ctx = _make_context(config)
    step_mod = MagicMock()

    ep = _handle_config_command(
        ["endpoint", "ep1", "set", "generation.effort", "high"], step_mod=step_mod, context=ctx
    )
    assert "updated endpoint ep1.generation.effort" in ep[0]["content"]
    assert ep[0]["config_update"]["llm"]["endpoints"]["ep1"]["generation"]["effort"] == "high"

    with pytest.raises(ValueError, match="expected unset|low|medium|high"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "generation.effort", "bogus"], step_mod=step_mod, context=ctx
        )

    tgt = _handle_config_command(
        ["target", "set", "t1", "generation.effort", "low"], step_mod=step_mod, context=ctx
    )
    content, update = (
        tgt if isinstance(tgt, tuple) else (tgt[0]["content"], tgt[0]["config_update"])
    )
    assert "updated model target t1.generation.effort" in content
    assert update["llm"]["targets"]["t1"]["generation"]["effort"] == "low"

    with pytest.raises(ValueError, match="expected unset|low|medium|high"):
        _handle_config_command(
            ["target", "set", "t1", "generation.effort", "bogus"], step_mod=step_mod, context=ctx
        )
    with pytest.raises(ValueError, match="expected disabled|enabled"):
        _handle_config_command(
            ["endpoint", "ep1", "set", "generation.thinking_mode", "bogus"],
            step_mod=step_mod,
            context=ctx,
        )
    with pytest.raises(ValueError, match="expected chat_messages|single_user_blob"):
        _handle_config_command(
            ["target", "set", "t1", "generation.transport_mode", "bogus"],
            step_mod=step_mod,
            context=ctx,
        )


@pytest.mark.parametrize(
    ("model", "effort", "path", "values", "wire", "outcome"),
    [
        (
            "m.v2",
            "xhigh",
            "reasoning_effort",
            '{ xhigh = "xhigh" }',
            {"reasoning_effort": "xhigh"},
            "sent as reasoning_effort='xhigh'",
        ),
        (
            "m.v2",
            "off",
            "chat_template_kwargs.enable_thinking",
            "{ off = false }",
            NO_THINKING,
            "sent as chat_template_kwargs.enable_thinking=False",
        ),
        (
            "m.v2",
            "high",
            "thinking.effort",
            "{ high = 3 }",
            {"thinking": {"effort": 3}},
            "sent as thinking.effort=3",
        ),
        ("m.v2", "medium", "reasoning_effort", '{ off = "off" }', {}, "unsupported"),
        ("m.v2", "high", "", "{}", {}, "suppressed by target mapping"),
        ("m.v2", "unset", "reasoning_effort", "{ high = 3 }", {}, ""),
        (
            "other",
            "medium",
            "reasoning_effort",
            '{ low = "low" }',
            {"reasoning_effort": "medium"},
            "sent as reasoning_effort='medium'",
        ),
        ("other", "xhigh", "reasoning_effort", '{ xhigh = "xhigh" }', {}, "unsupported"),
    ],
)
def test_effort_mapping_uses_selected_endpoint_and_model(
    tmp_path,
    model,
    effort,
    path,
    values,
    wire,
    outcome,
):
    config_path = tmp_path / "toas.toml"
    config_path.write_text(f"""
[generation]
effort = "{effort}"
thinking_mode = "enabled"

[[llm.endpoints]]
id = "endpoint"
base_url = "http://127.0.0.1:8000/v1"
default_model = "other"
generation = {{ transport_mode = "single_user_blob" }}

[llm.targets.probe]
endpoint = "endpoint"
model = "{model}"

[llm.effort_mappings.endpoint."m.v2"]
path = "{path}"
values = {values}
""")
    config = config_from_file(config_path)
    config_path.write_text(serialize_operator_config_toml(config))
    assert config_from_file(config_path).llm.effort_mappings == config.llm.effort_mappings
    args = {
        "working": [{"role": "user", "content": "hello"}],
        "base_settings": Settings(),
        "settings_sources": {
            "model": "env",
            "endpoint": "env",
            "api_key": "env",
            "transport": "env",
        },
        "policy": generation_policy_from_config(config),
        "events_path": tmp_path / "events.jsonl",
        "project_messages": lambda w: w,
        "selected_endpoint": lambda w: "endpoint",
        "selected_model": lambda w: model,
        "secret_resolver": lambda **kw: "",
    }
    direct = resolve_model_invocation(operator_config=config, **args)
    named = resolve_model_invocation(
        operator_config=replace(config, llm=replace(config.llm, target="probe")), **args
    )
    assert named.generation == direct.generation
    assert direct.selected_settings.llm_transport_mode == "chat_messages"
    assert named.selected_settings.llm_transport_mode == "single_user_blob"
    assert (named.generation.extra_body or {}) == wire
    assert outcome in named.generation.effort_outcome
    assert bool(named.generation.effort_error) == (outcome == "unsupported")
    if (
        path
        and effort != "unset"
        and effort in config.llm.effort_mappings["endpoint"]["m.v2"].values
        and model == "m.v2"
    ):
        gemini = replace(config, llm=replace(config.llm, provider="gemini-rest"))
        args["base_settings"] = Settings(llm_provider="gemini-rest")
        rejected = resolve_model_invocation(operator_config=gemini, **args)
        assert "mapping unsupported for provider 'gemini-rest'" in rejected.generation.effort_error


def test_unsupported_mapped_effort_surfaces_without_model_dispatch(tmp_path, monkeypatch, capsys):
    root = tmp_path / ".toas"
    root.mkdir()
    session = root / "session.md"
    source = "## TOAS:USER\n\nTell me a story.\n"
    session.write_text(source)
    (tmp_path / "toas.toml").write_text("""
[generation]
effort = "medium"
[llm]
target = "probe"
[[llm.endpoints]]
id = "endpoint"
base_url = "http://127.0.0.1:8000/v1"
[llm.targets.probe]
endpoint = "endpoint"
model = "m"
[llm.effort_mappings.endpoint.m]
path = "reasoning_effort"
values = { high = "high" }
""")
    monkeypatch.chdir(tmp_path)
    generate = MagicMock()
    monkeypatch.setattr(sgr, "generate_assistant_message", generate)
    cli.run_step(preview=True)
    assert "effort_wire_outcome" in capsys.readouterr().out
    from toas.runtime.step_generation_runtime import TerminalGenerationFailure

    with pytest.raises(TerminalGenerationFailure, match="generation.effort 'medium' unsupported"):
        cli.run_step()
    generate.assert_not_called()
    assert session.read_text() == source


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"bad": {}},
        {"targets": []},
        {"targets": {"": {}}},
        {"targets": {"x": {"unknown": "value"}}},
        {"targets": {"x": {"lane": "invalid"}}},
        {"targets": {"x": {"model_tool_acceptance": "invalid"}}},
        {"targets": {"x": {"native_tools": "echo"}}},
    ],
)
def test_native_lane_profiles_reject_invalid_configuration(bad):
    with pytest.raises(ValueError, match="llm.wire.native_lanes"):
        apply_overrides(OperatorConfig(), {"llm": {"wire": {"native_lanes": bad}}})


def test_model_tool_acceptance_route_sources_and_preview(tmp_path, monkeypatch, capsys):
    import json

    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir()
    (state / "config.toml").write_text(
        """
[extraction]
model_tool_acceptance = "text"
[capability_advertisement]
profile = "full"
[llm]
target = "observe"
[llm.endpoints.local]
base_url = "http://localhost:8000/v1"
[llm.targets.observe]
endpoint = "local"
model = "local"
[llm.wire.native_lanes.endpoints.local]
lane = "native"
native_tools = ["echo"]
model_tool_acceptance = "native"
[llm.wire.native_lanes.targets.observe]
model_tool_acceptance = "none"
""",
        encoding="utf-8",
    )
    session = state / "session.md"
    session.write_text("## TOAS:USER\n\nCall echo.\n", encoding="utf-8")
    cli.run_step(preview=True)
    preview = json.loads(capsys.readouterr().out)
    source = "llm.wire.native_lanes.targets.observe.model_tool_acceptance"
    assert preview["tool_acceptance"] == {"mode": "none", "source": source}
    assert (
        preview["native_tool_advertisement"]["lane_source"]
        == "llm.wire.native_lanes.endpoints.local.lane"
    )
    assert preview["native_tool_advertisement"]["request_fields"]["tools"]
    from toas.runtime import step_generation_runtime

    raw = "```yaml\noperation: echo\nargs: {text: ignored}\n```"
    monkeypatch.setattr(
        step_generation_runtime,
        "generate_assistant_message",
        lambda *_a, **_kw: {"role": "assistant", "content": raw, "response": {}},
    )
    cli.run_step(preview_response=True)
    reply = json.loads(capsys.readouterr().out)
    assert reply["response"]["content"] == raw
    assert "[IGNORED]" in reply["projected_content"]
    assert not (state / "events.jsonl").exists()
    session.write_text(
        "## TOAS:USER\n\n/config show extraction.model_tool_acceptance --sources\n",
        encoding="utf-8",
    )
    cli.run_step()
    assert (
        f"extraction.model_tool_acceptance = none    [source={source}]" in capsys.readouterr().out
    )
    with pytest.raises(ValueError, match="extraction.model_tool_acceptance"):
        apply_overrides(OperatorConfig(), {"extraction": {"model_tool_acceptance": "invalid"}})


def test_sparse_native_lane_profiles_survive_layered_config_and_capture(tmp_path):
    config = apply_overrides(
        OperatorConfig(),
        {
            "llm": {
                "wire": {
                    "native_lanes": {
                        "endpoints": {
                            "ep.with.dot": {
                                "lane": "native",
                                "native_tools": ["echo"],
                                "ingress": "native",
                            }
                        },
                        "targets": {"plain": {"lane": "text-callable"}},
                    }
                }
            }
        },
    )
    effective = apply_overrides(
        config,
        {
            "llm": {
                "wire": {
                    "native_lanes": {
                        "targets": {"plain": {"native_tools": [], "native_call_view": "python"}}
                    }
                }
            }
        },
    )
    profile = effective.llm.wire.native_lanes
    assert profile["endpoints"]["ep.with.dot"]["native_tools"] == ("echo",)
    assert profile["targets"]["plain"] == {
        "native_tools": (),
        "native_call_view": "python",
        "lane": "text-callable",
    }
    assert flatten_config(effective)["llm.wire.native_lanes"] == profile
    with pytest.raises(ValueError, match="edit toas.toml"):
        parse_config_value("llm.wire.native_lanes", "value")
    path = tmp_path / "toas.toml"
    path.write_text(serialize_operator_config_toml(effective), encoding="utf-8")
    assert config_from_file(path).llm.wire.native_lanes == profile


@pytest.mark.slow
@pytest.mark.parametrize("stream", [False, True])
def test_thinking_budget_tokens_across_routes_fresh_cli_loopback(
    tmp_path, monkeypatch, capsys, stream: bool
) -> None:
    import json
    import os
    import subprocess
    import sys
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    captured_requests: list[dict] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            captured_requests.append({"path": self.path, "body": body})
            content_type = "application/json"
            if self.path == "/v1/chat/completions":
                if "thinking" in body and "budget_tokens" in (
                    body["thinking"] if isinstance(body["thinking"], dict) else {}
                ):
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(
                        json.dumps({"error": {"message": "unrecognizedProperty: thinking"}}).encode(
                            "utf-8"
                        )
                    )
                    return
                if body.get("stream"):
                    content_type = "text/event-stream"
                    chunk = {
                        "id": "c1",
                        "object": "chat.completion.chunk",
                        "created": 1,
                        "model": body["model"],
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": f"chat-ok:{body['model']}"},
                                "finish_reason": "stop",
                            }
                        ],
                    }
                    raw = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
                else:
                    payload = {
                        "id": "c1",
                        "object": "chat.completion",
                        "created": 1,
                        "model": body["model"],
                        "choices": [
                            {
                                "index": 0,
                                "finish_reason": "stop",
                                "message": {
                                    "role": "assistant",
                                    "content": f"chat-ok:{body['model']}",
                                },
                            }
                        ],
                    }
                    raw = json.dumps(payload).encode("utf-8")
            elif self.path == "/v1/responses":
                if body.get("stream"):
                    content_type = "text/event-stream"
                    events = [
                        {
                            "type": "response.output_text.delta",
                            "sequence_number": 0,
                            "item_id": "m1",
                            "output_index": 0,
                            "content_index": 0,
                            "delta": "responses-ok",
                            "logprobs": [],
                        },
                        {
                            "type": "response.completed",
                            "sequence_number": 1,
                            "response": {
                                "id": "r1",
                                "object": "response",
                                "created_at": 1,
                                "model": body["model"],
                                "status": "completed",
                                "output": [],
                                "parallel_tool_calls": True,
                                "temperature": 1.0,
                                "tool_choice": "auto",
                                "tools": [],
                                "top_p": 1.0,
                            },
                        },
                    ]
                    raw = "".join(
                        f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n" for ev in events
                    ).encode("utf-8")
                else:
                    payload = {
                        "id": "r1",
                        "object": "response",
                        "created_at": 1,
                        "model": body["model"],
                        "status": "completed",
                        "output": [
                            {
                                "id": "m1",
                                "type": "message",
                                "role": "assistant",
                                "status": "completed",
                                "content": [{"type": "output_text", "text": "responses-ok"}],
                            }
                        ],
                    }
                    raw = json.dumps(payload).encode("utf-8")
            elif self.path.startswith("/v1beta/models/"):
                payload = {
                    "modelVersion": "gemini-test",
                    "candidates": [
                        {"finishReason": "STOP", "content": {"parts": [{"text": "gemini-ok"}]}}
                    ],
                }
                if "alt=sse" in self.path:
                    content_type = "text/event-stream"
                    raw = f"data: {json.dumps(payload)}\n\n".encode()
                else:
                    raw = json.dumps(payload).encode("utf-8")
            else:  # pragma: no cover
                raise AssertionError(f"unexpected path: {self.path}")
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}/v1"
        (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
        toml_path = tmp_path / "toas.toml"
        toml_template = (
            "[runtime]\n"
            f'streaming_mode = "{"enabled" if stream else "disabled"}"\n'
            "[generation]\n"
            'thinking_mode = "enabled"\n'
            "thinking_budget_tokens = 1024\n"
            'effort = "unset"\n'
            "[llm]\n"
            'target = "__TARGET__"\n'
            "[llm.endpoints.oai_chat]\n"
            f'base_url = "{base_url}"\n'
            'provider = "openai"\n'
            "[llm.endpoints.oai_resp]\n"
            f'base_url = "{base_url}"\n'
            'provider = "openai-responses"\n'
            "[llm.endpoints.gem]\n"
            f'base_url = "http://127.0.0.1:{server.server_port}"\n'
            'provider = "gemini-rest"\n'
            "[llm.targets.chat_plain]\n"
            'endpoint = "oai_chat"\n'
            'model = "m-plain"\n'
            "[llm.targets.chat_mapped]\n"
            'endpoint = "oai_chat"\n'
            'model = "m-mapped"\n'
            'generation = { effort = "high" }\n'
            "[llm.targets.chat_disabled]\n"
            'endpoint = "oai_chat"\n'
            'model = "m-disabled"\n'
            'generation = { thinking_mode = "disabled" }\n'
            "[llm.targets.resp]\n"
            'endpoint = "oai_resp"\n'
            'model = "gpt-5"\n'
            'generation = { effort = "medium" }\n'
            "[llm.targets.gem_budget]\n"
            'endpoint = "gem"\n'
            'model = "gemini-2.5"\n'
            '[llm.effort_mappings.oai_chat."m-mapped"]\n'
            'path = "thinking.effort"\n'
            "values = { high = 3 }\n"
        )
        toml_path.write_text(toml_template.replace("__TARGET__", "chat_plain"), encoding="utf-8")
        session = tmp_path / ".toas" / "session.md"
        env = {k: v for k, v in os.environ.items() if not k.startswith("TOAS_LLM_")}
        env["TOAS_RPC_MODE"] = "off"
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["no_proxy"] = "127.0.0.1,localhost"

        def run_step_subprocess() -> str:
            proc = subprocess.run(
                [sys.executable, "-m", "toas", "step"],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
            return proc.stdout

        transcript = "## TOAS:USER\n\nTurn 1.\n"
        session.write_text(transcript, encoding="utf-8")

        monkeypatch.chdir(tmp_path)
        for key in list(os.environ):
            if key.startswith("TOAS_LLM_"):
                monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
        capsys.readouterr()

        if stream:
            # Keep one genuine fresh-process CLI smoke; run non-streaming variant in-process.
            prev_out = run_step_subprocess()
        else:
            monkeypatch.setattr(sys, "argv", ["toas", "step"])
            cli.main()
            prev_out = capsys.readouterr().out
        assert "chat-ok:m-plain" in prev_out

        for target, prompt, expected_out in [
            ("chat_mapped", "Turn 2.", "chat-ok:m-mapped"),
            ("chat_disabled", "Turn 3.", "chat-ok:m-disabled"),
            ("resp", "Turn 4.", "responses-ok"),
            ("gem_budget", "Turn 5.", "gemini-ok"),
        ]:
            toml_path.write_text(toml_template.replace("__TARGET__", target), encoding="utf-8")
            transcript += f"\n{prev_out}\n## TOAS:USER\n\n{prompt}\n"
            session.write_text(transcript, encoding="utf-8")
            cli.run_step()
            prev_out = capsys.readouterr().out
            assert expected_out in prev_out

        assert len(captured_requests) == 5
        assert captured_requests[0]["path"] == "/v1/chat/completions"
        assert "thinking" not in captured_requests[0]["body"]
        assert captured_requests[1]["path"] == "/v1/chat/completions"
        assert captured_requests[1]["body"]["thinking"] == {"effort": 3}
        assert captured_requests[2]["path"] == "/v1/chat/completions"
        assert captured_requests[2]["body"]["chat_template_kwargs"] == {"enable_thinking": False}
        assert "thinking" not in captured_requests[2]["body"]
        assert captured_requests[3]["path"] == "/v1/responses"
        assert "thinking" not in captured_requests[3]["body"]
        assert captured_requests[3]["body"]["reasoning"] == {"effort": "medium"}
        gem_suffix = "streamGenerateContent?alt=sse" if stream else "generateContent"
        assert captured_requests[4]["path"] == f"/v1beta/models/gemini-2.5:{gem_suffix}"
        assert "thinking" not in captured_requests[4]["body"]
        assert captured_requests[4]["body"]["generationConfig"]["thinkingConfig"] == {
            "thinkingBudget": 1024
        }
    finally:
        server.shutdown()
        server.server_close()
