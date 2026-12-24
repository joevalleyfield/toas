from __future__ import annotations

import sys
from dataclasses import fields
from pathlib import Path

import pytest

from toas.cli import main as cli_main
from toas.config import (
    EndpointCatalogEntry,
    OperatorConfig,
    apply_overrides,
    config_from_discovered_paths,
    config_from_file,
    flatten_config,
)
from toas.config_assets import load_provider_profiles
from toas.runtime.continuation_affinity import resolve_continuation_affinity
from toas.runtime.policy_edges import build_config_sources
from toas.runtime.step_context_runtime import flatten_nested_config


def test_packaged_provider_profiles_cover_verified_wire_knowledge():
    profiles = load_provider_profiles()
    expected = {
        "openai": ("openai", ("body:prompt_cache_key",), "", {}),
        "azure-openai": ("openai", ("body:prompt_cache_key",), "", {}),
        "opencode-go": ("openai", ("header:x-opencode-session",), "toas/0.1.0", {}),
        "opencode-zen": ("openai", ("header:x-opencode-session",), "", {}),
        "openrouter": ("openai", ("header:x-session-id",), "", {}),
        "fireworks": ("openai", ("header:x-session-affinity",), "", {}),
        "xai": ("openai", ("header:x-grok-conv-id",), "", {}),
        "vllm": ("openai", ("header:x-session-id",), "", {}),
        "sglang": ("openai", ("body:session_id",), "", {}),
        "llama-cpp": ("openai", (), "", {"cache_prompt": True}),
        "gemini-direct": ("gemini-rest", (), "", {}),
        "gemini-proxy": ("gemini-rest", ("header:x-session-affinity",), "", {}),
    }
    assert set(profiles) == set(expected)
    for name, (provider, carriers, user_agent, generation) in expected.items():
        prof = profiles[name]
        assert prof.name == name
        assert prof.provider == provider
        assert prof.continuation_carriers == carriers
        assert prof.user_agent == user_agent
        assert prof.generation == generation
        assert prof.notes


def test_endpoint_catalog_entry_respects_r0902_attribute_ceiling():
    assert len(fields(EndpointCatalogEntry)) <= 13


def test_unprofiled_custom_endpoint_is_never_mutated(tmp_path):
    cfg_path = tmp_path / "toas.toml"
    cfg_path.write_text(
        '[[llm.endpoints]]\nid = "strict"\nbase_url = "https://strict.example/v1"\n',
        encoding="utf-8",
    )
    cfg = config_from_file(cfg_path)
    assert len(cfg.llm.endpoints) == 1
    ep = cfg.llm.endpoints[0]
    assert ep.provider == ""
    assert ep.generation.cache_prompt is None
    assert cfg.llm.continuation.carriers == {}
    assert cfg.llm.wire.endpoint_profiles == {}
    flat = flatten_config(cfg)
    assert "llm.endpoints.strict.profile" not in flat


def test_unknown_provider_profile_raises_clear_error(tmp_path):
    cfg_path = tmp_path / "toas.toml"
    cfg_path.write_text(
        '[[llm.endpoints]]\nid = "bad"\nbase_url = "https://bad.example/v1"\nprofile = "no-such-provider"\n',
        encoding="utf-8",
    )
    with pytest.raises(
        ValueError,
        match=r"llm\.endpoints\.bad\.profile: unknown provider profile 'no-such-provider'",
    ):
        config_from_file(cfg_path)


def test_opt_in_profile_populates_wire_defaults_and_allows_explicit_overrides(tmp_path):
    cfg_path = tmp_path / "toas.toml"
    cfg_path.write_text(
        """
[[llm.endpoints]]
id = "or"
base_url = "https://openrouter.ai/api/v1"
profile = "openrouter"

[[llm.endpoints]]
id = "local"
base_url = "http://127.0.0.1:8080/v1"
profile = "llama-cpp"

[[llm.endpoints]]
id = "local-nocache"
base_url = "http://127.0.0.1:8081/v1"
profile = "llama-cpp"
provider = "openai"
[llm.endpoints.generation]
cache_prompt = false

[[llm.endpoints]]
id = "gproxy"
base_url = "https://gateway.example/v1beta"
profile = "gemini-proxy"

[[llm.endpoints]]
id = "or-suppressed"
base_url = "https://openrouter.ai/api/v1"
profile = "openrouter"

[llm.wire.continuation.carriers]
or-suppressed = "off"
""",
        encoding="utf-8",
    )
    cfg = config_from_file(cfg_path)
    by_id = {ep.id: ep for ep in cfg.llm.endpoints}

    assert by_id["or"].provider == "openai"
    assert cfg.llm.continuation.carriers["or"] == ("header:x-session-id",)

    assert by_id["local"].provider == "openai"
    assert by_id["local"].generation.cache_prompt is True

    assert by_id["local-nocache"].provider == "openai"
    assert by_id["local-nocache"].generation.cache_prompt is False

    assert by_id["gproxy"].provider == "gemini-rest"
    assert cfg.llm.continuation.carriers["gproxy"] == ("header:x-session-affinity",)

    assert "or-suppressed" not in cfg.llm.continuation.carriers
    assert cfg.llm.wire.endpoint_profiles == {
        "or": "openrouter",
        "local": "llama-cpp",
        "local-nocache": "llama-cpp",
        "gproxy": "gemini-proxy",
        "or-suppressed": "openrouter",
    }

    # Verify Gemini proxy carrier works cleanly with gemini-rest provider (header-only, no body error).
    affinity = resolve_continuation_affinity(
        strategy="session",
        carriers=cfg.llm.continuation.carriers["gproxy"],
        provider=by_id["gproxy"].provider,
        working=[{"id": "m1", "role": "user", "content": "hi"}],
        events=[],
        events_path=Path(tmp_path / "events.jsonl"),
    )
    assert affinity is not None
    assert affinity.error == ""
    assert list(affinity.headers) == ["x-session-affinity"]
    assert affinity.body_fields == {}


def test_multilayer_profile_preservation_and_replacement(tmp_path):
    home = tmp_path / "home"
    user_cfg = home / ".config" / "toas" / "config.toml"
    user_cfg.parent.mkdir(parents=True)
    user_cfg.write_text(
        '[[llm.endpoints]]\nid = "gw"\nbase_url = "https://openrouter.ai/api/v1"\nprofile = "openrouter"\n',
        encoding="utf-8",
    )
    workdir = tmp_path / "work"
    workdir.mkdir()
    (workdir / "toas.toml").write_text(
        '[llm.wire.continuation]\nstrategy = "session"\n',
        encoding="utf-8",
    )

    cfg = config_from_discovered_paths(workdir=workdir, home=home)
    assert cfg.llm.continuation.strategy == "session"
    assert cfg.llm.continuation.carriers == {"gw": ("header:x-session-id",)}
    assert cfg.llm.wire.endpoint_profiles == {"gw": "openrouter"}

    # Switching profile in a higher-precedence layer replaces the old profile's carrier.
    switched = apply_overrides(
        cfg,
        {
            "llm": {
                "endpoints": [
                    {"id": "gw", "base_url": "https://api.fireworks.ai/v1", "profile": "fireworks"}
                ]
            }
        },
    )
    assert switched.llm.continuation.carriers == {"gw": ("header:x-session-affinity",)}
    assert switched.llm.wire.endpoint_profiles == {"gw": "fireworks"}

    # Clearing profile drops the old profile's carrier.
    cleared = apply_overrides(
        switched,
        {"llm": {"endpoints": [{"id": "gw", "base_url": "https://custom.example/v1"}]}},
    )
    assert cleared.llm.continuation.carriers == {}
    assert cleared.llm.wire.endpoint_profiles == {}


def test_build_config_sources_attributes_profile_vs_explicit_overrides():
    file_nested = {
        "llm": {
            "endpoints": [
                {"id": "or", "base_url": "https://openrouter.ai/api/v1", "profile": "openrouter"},
                {"id": "x", "base_url": "https://api.x.ai/v1", "profile": "xai"},
                {"id": "local", "base_url": "http://127.0.0.1:8080/v1", "profile": "llama-cpp"},
                {
                    "id": "override-ep",
                    "base_url": "http://127.0.0.1:8081/v1",
                    "profile": "llama-cpp",
                    "provider": "openai",
                    "generation": {"cache_prompt": False},
                },
            ],
        }
    }
    cfg = apply_overrides(OperatorConfig(), file_nested)
    file_key_sources = dict.fromkeys(flatten_nested_config(file_nested), "/tmp/toas.toml")
    sources = build_config_sources(
        file_nested=file_nested,
        session_overrides={},
        operator_config=cfg,
        file_key_sources=file_key_sources,
    )

    assert sources["llm.endpoints.or.profile"] == "/tmp/toas.toml"
    assert sources["llm.endpoints.or.provider"] == "asset:provider_profiles.toml:openrouter"
    assert sources["llm.wire.continuation.carriers.or"] == "asset:provider_profiles.toml:openrouter"
    assert sources["llm.wire.continuation.carriers.x"] == "asset:provider_profiles.toml:xai"
    assert sources["llm.wire.continuation.carriers"] == (
        "asset:provider_profiles.toml:openrouter, asset:provider_profiles.toml:xai"
    )
    assert sources["llm.endpoints.local.provider"] == "asset:provider_profiles.toml:llama-cpp"
    assert (
        sources["llm.endpoints.local.generation.cache_prompt"]
        == "asset:provider_profiles.toml:llama-cpp"
    )
    assert sources["llm.endpoints.override-ep.provider"] == "/tmp/toas.toml"
    assert sources["llm.endpoints.override-ep.generation.cache_prompt"] == "/tmp/toas.toml"


def test_build_config_sources_explicit_carrier_override_precedence():
    file_nested = {
        "llm": {
            "endpoints": [
                {"id": "or", "base_url": "https://openrouter.ai/api/v1", "profile": "openrouter"},
                {"id": "x", "base_url": "https://api.x.ai/v1", "profile": "xai"},
            ],
            "wire": {"continuation": {"carriers": {"or": ["body:session_id"]}}},
        }
    }
    cfg = apply_overrides(OperatorConfig(), file_nested)

    # 1. File-key source override
    file_key_sources = dict.fromkeys(flatten_nested_config(file_nested), "/tmp/toas.toml")
    sources = build_config_sources(
        file_nested=file_nested,
        session_overrides={},
        operator_config=cfg,
        file_key_sources=file_key_sources,
    )
    assert sources["llm.wire.continuation.carriers.or"] == "/tmp/toas.toml"
    assert sources["llm.wire.continuation.carriers.x"] == "asset:provider_profiles.toml:xai"

    # 2. Fallback config_file without file_key_sources
    sources_plain = build_config_sources(
        file_nested=file_nested,
        session_overrides={},
        operator_config=cfg,
    )
    assert sources_plain["llm.wire.continuation.carriers.or"] == "config_file"

    # 3. Session override and policy source
    sources_session = build_config_sources(
        file_nested={},
        session_overrides={
            "llm": {
                "endpoints": [
                    {
                        "id": "or",
                        "base_url": "https://openrouter.ai/api/v1",
                        "profile": "openrouter",
                    }
                ],
                "wire": {"continuation": {"carriers": {"or": ["body:prompt_cache_key"]}}},
            }
        },
        operator_config=cfg,
        policy_sources={
            "llm.wire.continuation.carriers.x": {"scope": "session", "source_id": "m5"}
        },
    )
    assert sources_session["llm.endpoints.or.profile"] == "session_override"
    assert sources_session["llm.wire.continuation.carriers.or"] == "session_override"
    assert sources_session["llm.wire.continuation.carriers.x"] == "session (m5)"

    # 4. Missing raw endpoint in file_nested/session_overrides still falls back cleanly
    sources_missing_raw = build_config_sources(
        file_nested={"llm": {"endpoints": "not-a-list"}},
        session_overrides={},
        operator_config=cfg,
    )
    assert sources_missing_raw["llm.endpoints.or.profile"] == "config_file"


def test_config_show_sources_renders_provider_profile_attribution_end_to_end(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(tmp_path / "no-system.toml"))
    monkeypatch.delenv("TOAS_CONFIG_OVERRIDE", raising=False)
    monkeypatch.chdir(tmp_path)

    cfg_path = tmp_path / "toas.toml"
    cfg_path.write_text(
        """
[[llm.endpoints]]
id = "or"
base_url = "https://openrouter.ai/api/v1"
profile = "openrouter"

[[llm.endpoints]]
id = "local"
base_url = "http://127.0.0.1:8080/v1"
profile = "llama-cpp"
""",
        encoding="utf-8",
    )
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir(parents=True)
    session.write_text("## TOAS:USER\n/config show llm --sources\n", encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["toas", "step"])
    cli_main()
    rendered = capsys.readouterr().out
    resolved_cfg = cfg_path.resolve()
    assert f"llm.endpoints.or.profile = openrouter    [source={resolved_cfg}]" in rendered
    assert (
        "llm.endpoints.or.provider = openai    [source=asset:provider_profiles.toml:openrouter]"
        in rendered
    )
    assert (
        "llm.wire.continuation.carriers = {'or': ('header:x-session-id',)}    "
        "[source=asset:provider_profiles.toml:openrouter]"
    ) in rendered
    assert (
        "llm.wire.continuation.carriers.or = ('header:x-session-id',)    "
        "[source=asset:provider_profiles.toml:openrouter]"
    ) in rendered
    assert (
        "llm.endpoints.local.provider = openai    [source=asset:provider_profiles.toml:llama-cpp]"
        in rendered
    )
    assert (
        "llm.endpoints.local.generation.cache_prompt = True    "
        "[source=asset:provider_profiles.toml:llama-cpp]"
    ) in rendered


def test_opencode_go_profile_user_agent_precedence_and_sources(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(tmp_path / "no-system.toml"))
    monkeypatch.delenv("TOAS_CONFIG_OVERRIDE", raising=False)
    monkeypatch.delenv("TOAS_LLM_USER_AGENT", raising=False)
    monkeypatch.chdir(tmp_path)

    cfg_path = tmp_path / "toas.toml"
    cfg_path.write_text(
        """
[llm.wire]
user_agent = "global-agent/1.0"

[[llm.endpoints]]
id = "go"
base_url = "https://opencode.ai/inference/go/openai/v1"
profile = "opencode-go"

[[llm.endpoints]]
id = "go-inline"
base_url = "https://opencode.ai/inference/go/openai/v1"
profile = "opencode-go"
user_agent = "custom-harness/2.0"

[[llm.endpoints]]
id = "go-suppressed"
base_url = "https://opencode.ai/inference/go/openai/v1"
profile = "opencode-go"
user_agent = "off"

[[llm.endpoints]]
id = "plain"
base_url = "https://plain.example/v1"
""",
        encoding="utf-8",
    )
    cfg = config_from_file(cfg_path)
    assert cfg.llm.resolve_user_agent("go") == "toas/0.1.0"
    assert cfg.llm.resolve_user_agent("go-inline") == "custom-harness/2.0"
    assert cfg.llm.resolve_user_agent("go-suppressed") == ""
    assert cfg.llm.resolve_user_agent("plain") == "global-agent/1.0"
    assert cfg.llm.continuation.carriers["go"] == ("header:x-opencode-session",)

    # Switching away from opencode-go drops its stale profile user_agent cleanly.
    switched = apply_overrides(
        cfg,
        {
            "llm": {
                "endpoints": [
                    {"id": "go", "base_url": "https://api.fireworks.ai/v1", "profile": "fireworks"}
                ]
            }
        },
    )
    assert "go" not in switched.llm.wire.user_agents
    assert switched.llm.resolve_user_agent("go") == "global-agent/1.0"

    # End-to-end `/config show llm --sources` attribution.
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir(parents=True)
    session.write_text("## TOAS:USER\n/config show llm --sources\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["toas", "step"])
    cli_main()
    rendered = capsys.readouterr().out
    resolved_cfg = cfg_path.resolve()
    assert f"llm.wire.user_agent = global-agent/1.0    [source={resolved_cfg}]" in rendered
    assert (
        "llm.wire.user_agents.go = toas/0.1.0    [source=asset:provider_profiles.toml:opencode-go]"
        in rendered
    )
    assert (
        f"llm.wire.user_agents.go-inline = custom-harness/2.0    [source={resolved_cfg}]"
        in rendered
    )
    assert f"llm.wire.user_agents.go-suppressed =     [source={resolved_cfg}]" in rendered
    assert "llm.wire.user_agents = " in rendered
    assert "[source=asset:provider_profiles.toml:opencode-go]" in rendered
