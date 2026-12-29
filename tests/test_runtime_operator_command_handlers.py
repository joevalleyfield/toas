from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any

import pytest

from toas.config import (
    EndpointCatalogEntry,
    LLMPolicy,
    OperatorConfig,
    PromptPolicy,
    TargetCatalogEntry,
)
from toas.runtime.operator_command_config_help import (
    _config_secret_result,
    _resolve_config_path,
    _validate_known_config_key,
    handle_config_help_commands,
)
from toas.runtime.operator_command_context import OperatorCommandContext
from toas.runtime.operator_command_lens import (
    _extract_lens_fenced_distillation,
    _frontier_user_content,
    _lens_doctor_suggestions,
    _parse_lens_packet_args,
    _parse_lens_set_args,
    _parse_lens_source_ids,
    _render_lens_packet_summary,
    _validate_lens_source_ids,
)
from toas.runtime.operator_command_registry import get_default_operator_command_registry
from toas.runtime.operator_command_replay import (
    _apply_queue_skip,
    _cancel_queue_remaining,
    _coalescible_yaml_sources,
    _collect_replay_candidates,
    _iter_queue_payloads,
    _latest_assistant_target,
    _parse_coalesce_source_token,
    _parse_extract_selection,
    _parse_heal_args,
    _parse_queue_args,
    _parse_replay_args,
    _parse_salvage_source_token,
    _queue_step_outcome,
    _render_queue_boundary_message,
    _render_replay_candidates,
    _repair_unindented_yaml_literal,
    _validate_queue_plan_state,
    _validated_plan_from_yaml,
)
from toas.runtime.operator_command_transcript import (
    _parse_abridge_args,
)


def handle_extract_replay_commands(
    command: str,
    args: list[str],
    *,
    step_mod: Any,
    context: OperatorCommandContext,
) -> list[dict] | None:
    return get_default_operator_command_registry().dispatch(
        command, args, context=context, step_mod=step_mod
    )


def handle_prompt_workspace_commands(
    command: str,
    args: list[str],
    *,
    step_mod: Any,
    context: OperatorCommandContext,
) -> list[dict] | None:
    return get_default_operator_command_registry().dispatch(
        command, args, context=context, step_mod=step_mod
    )


from toas.runtime.operator_command_shell import (
    _handle_shell_config,
    _parse_scope,
    _validate_env_key,
)
from toas.runtime.operator_command_workspace import (
    _resolve_cd_target,
    _resolve_workspace_arg,
)
from toas.runtime.operator_config_endpoint_ops import (
    _endpoint_add_result,
    _endpoint_capture_result,
    _endpoint_list_result,
    _endpoint_remove_result,
    _endpoint_set_result,
    config_endpoint_result,
    normalize_endpoint_set_value,
)
from toas.runtime.replay_queue_edges import (
    entry_for_call,
    is_shell_authorization_block,
    latest_queue_state,
    latest_queue_states_by_id,
    next_queue_id,
    queue_summary,
)


def _ctx(**overrides):
    base = OperatorCommandContext(
        execute=lambda _working, _plan: [],
        events=[],
        working=[],
        frontier_role="user",
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(Path(".").resolve())],
        config=OperatorConfig(),
        config_sources=None,
        already_executed_indices=None,
    )
    data = base.__dict__.copy()
    data.update(overrides)
    return OperatorCommandContext(**data)


def _assert_slash_result(node: dict, content: str, **extra) -> None:
    assert node["role"] == "result"
    assert node["content"] == content
    assert node["origin_role"] == "user"
    assert node["origin_kind"] == "slash_command"
    assert node["projection_lane"] == "user"
    for key, value in extra.items():
        assert node[key] == value


def test_prompt_workspace_handler_prompts(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod, "_render_prompt_browse_commands", lambda prefix: f"rendered:{prefix}"
    )
    out = handle_prompt_workspace_commands("prompts", ["x"], step_mod=step_mod, context=_ctx())
    _assert_slash_result(out[0], "rendered:x", transcript_inert=False)


def test_prompt_workspace_handler_graph(tmp_path):
    events_dir = tmp_path / ".toas"
    events_dir.mkdir()
    (events_dir / "events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hello"}\n',
        encoding="utf-8",
    )
    out = handle_prompt_workspace_commands(
        "graph",
        ["--projection", "consequence"],
        step_mod=object(),
        context=_ctx(command_cwd=str(tmp_path)),
    )

    _assert_slash_result(
        out[0],
        "graph: selected history graph (consequence projection)\n"
        "scope: topology view across hot history; use `--sources` to select broader history\n"
        "\n"
        "○ n1 u hello",
    )


def test_prompt_workspace_concept_graph_generates_transcript_projection(monkeypatch):
    import toas.step as step_mod

    seen = {}

    def load_prompt_ref(ref):
        seen["prompt_ref"] = ref
        return "concept prompt"

    monkeypatch.setattr(step_mod, "load_prompt_ref", load_prompt_ref)

    def generate(working):
        seen["working"] = working
        return {"role": "assistant", "content": "- Concept\n  - observed: fact"}

    out = handle_prompt_workspace_commands(
        "concept-graph",
        [],
        step_mod=step_mod,
        context=_ctx(
            working=[
                {"id": "n1", "role": "user", "content": "source"},
                {"role": "user", "content": "/concept-graph"},
            ],
            generate=generate,
        ),
    )

    assert out[0]["content"] == "- Concept\n  - observed: fact"
    assert out[0]["transcript_render"] == "assistant_message"
    assert out[0]["concept_graph_update"] == {
        "content": "- Concept\n  - observed: fact",
        "source_message_ids": ["n1"],
        "source_head_id": "n1",
        "prompt_ref": "concept-graph/projection_v1",
        "model_call": None,
    }
    assert seen["prompt_ref"] == "concept-graph/projection_v1"
    assert [node["content"] for node in seen["working"]] == ["source", "concept prompt"]


@pytest.mark.parametrize(
    ("args", "context", "message"),
    [
        (["--bad"], _ctx(), "usage: /concept-graph"),
        ([], _ctx(), "LLM generation is unavailable"),
        ([], _ctx(generate=lambda _working: []), "expected one assistant message"),
        ([], _ctx(generate=lambda _working: {"content": None}), "content must be string"),
        (
            [],
            _ctx(generate=lambda _working: (_ for _ in ()).throw(SystemExit("transport failed"))),
            "transport failed",
        ),
    ],
)
def test_prompt_workspace_concept_graph_error_paths(args, context, message):
    import toas.step as step_mod

    if args or not callable(context.generate):
        with pytest.raises((ValueError, RuntimeError)) as exc_info:
            handle_prompt_workspace_commands(
                "concept-graph", args, step_mod=step_mod, context=context
            )
        assert message in str(exc_info.value)
    else:
        out = handle_prompt_workspace_commands(
            "concept-graph", args, step_mod=step_mod, context=context
        )
        assert message in out[0]["content"]


def test_prompt_workspace_compact_verbose_exposes_prompt_without_changing_request(monkeypatch):
    import toas.step as step_mod

    seen = {}

    def load_prompt_ref(ref):
        seen["prompt_ref"] = ref
        return "compact prompt"

    monkeypatch.setattr(step_mod, "load_prompt_ref", load_prompt_ref)

    def generate(working):
        seen["working"] = working
        return {"role": "assistant", "content": "handoff"}

    out = handle_prompt_workspace_commands(
        "compact",
        ["--verbose"],
        step_mod=step_mod,
        context=_ctx(
            working=[
                {"id": "n1", "role": "user", "content": "source"},
                {"role": "user", "content": "/compact"},
            ],
            generate=generate,
        ),
    )

    assert len(out) == 2
    assert out[0]["content"] == "compact prompt"
    assert out[0]["transcript_render"] == "user_message"
    assert out[0]["visible_prompt_update"] == {
        "content": "compact prompt",
        "prompt_ref": "compaction/handoff_v2",
    }
    assert out[1]["content"] == "handoff"
    assert [node["content"] for node in seen["working"]] == ["source", "compact prompt"]
    from toas.runtime.rendering_edges import render_transcript_blocks

    assert (
        render_transcript_blocks(out)
        == "## TOAS:USER\n\ncompact prompt\n\n## TOAS:ASSISTANT\n\nhandoff\n\n"
    )


def test_prompt_workspace_prompts_and_prompt_usage_errors(monkeypatch):
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /prompts"):
        handle_prompt_workspace_commands("prompts", ["a", "b"], step_mod=step_mod, context=_ctx())
    with pytest.raises(ValueError, match="usage: /prompt"):
        handle_prompt_workspace_commands(
            "prompt", ["x", "--mode"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /prompt"):
        handle_prompt_workspace_commands(
            "prompt", ["x", "--constraint"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /prompt"):
        handle_prompt_workspace_commands(
            "prompt", ["x", "--wat"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /graph"):
        handle_prompt_workspace_commands(
            "graph", ["--projection"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /graph"):
        handle_prompt_workspace_commands(
            "graph", ["--projection", "wat"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /graph"):
        handle_prompt_workspace_commands(
            "graph", ["--unknown-flag"], step_mod=step_mod, context=_ctx()
        )


def test_prompt_workspace_prompt_honors_config_defaults_and_inline_overrides(monkeypatch):
    import toas.step as step_mod

    seen = {}

    def _fake_load_prompt_ref(ref, **kwargs):
        seen["ref"] = ref
        seen.update(kwargs)
        return "rendered-prompt"

    monkeypatch.setattr(step_mod, "load_prompt_ref", _fake_load_prompt_ref)
    monkeypatch.setattr(
        step_mod, "_render_prompt_browse_commands", lambda prefix: f"browse:{prefix}"
    )
    monkeypatch.setattr(step_mod, "generation_policy_from_config", lambda _cfg: object())
    cfg = OperatorConfig(prompt=PromptPolicy(mode="mimic", constraints=("tools-guidance-core",)))
    out = handle_prompt_workspace_commands(
        "prompt", ["role/pragmatic-engineer_v1"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    _assert_slash_result(
        out[0],
        "rendered-prompt\n\n## TOAS:USER\n\n",
        transcript_render="raw",
        transcript_inert=False,
    )
    assert seen["mode"] == "mimic"
    assert seen["constraints"] == ["tools-guidance-core"]

    seen.clear()
    out = handle_prompt_workspace_commands(
        "prompt",
        ["role/pragmatic-engineer_v1", "--mode", "direct", "--constraint", "no-chatty"],
        step_mod=step_mod,
        context=_ctx(config=cfg),
    )
    _assert_slash_result(
        out[0],
        "rendered-prompt\n\n## TOAS:USER\n\n",
        transcript_render="raw",
        transcript_inert=False,
    )
    assert seen["mode"] == "direct"
    assert seen["constraints"] == ["tools-guidance-core", "no-chatty"]


def test_prompt_workspace_prompt_renders_added_and_removed_shell_grants():
    import toas.step as step_mod

    events = [
        {"id": "n1", "parent": None, "role": "control", "content": "/shell allow git"},
        {
            "kind": "shell_scope_grant",
            "related_to": "n1",
            "payload": {"scope": "session", "action": "add", "grant": "git"},
        },
        {"id": "n2", "parent": "n1", "role": "control", "content": "/shell remove cat"},
        {
            "kind": "shell_scope_grant",
            "related_to": "n2",
            "payload": {"scope": "session", "action": "remove", "grant": "cat"},
        },
    ]
    out = handle_prompt_workspace_commands(
        "prompt",
        ["code-fences"],
        step_mod=step_mod,
        context=_ctx(events=events),
    )
    from toas.tools import SHELL_ALLOWED

    expected_grants = ", ".join(sorted((SHELL_ALLOWED | {"git"}) - {"cat"}))
    assert f"allowed commands (shell.allowed_commands): {expected_grants}" in out[0]["content"]


def test_prompt_workspace_prompt_prefix_fallback_and_unknown(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod,
        "load_prompt_ref",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("missing")),
    )
    monkeypatch.setattr(
        step_mod, "_render_prompt_browse_commands", lambda prefix: f"browse:{prefix}"
    )
    out = handle_prompt_workspace_commands(
        "prompt", ["session-start"], step_mod=step_mod, context=_ctx()
    )
    assert out[0]["content"] == "browse:session-start"

    monkeypatch.setattr(step_mod, "_render_prompt_browse_commands", lambda _prefix: "")
    with pytest.raises(ValueError, match="unknown prompt ref or prefix"):
        handle_prompt_workspace_commands("prompt", ["missing"], step_mod=step_mod, context=_ctx())


def test_prompt_workspace_endpoint_and_model_usage_and_unavailable_paths(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "_available_endpoints", lambda _cfg: ["b1"])
    with pytest.raises(ValueError, match="usage: /endpoint"):
        handle_prompt_workspace_commands("endpoint", ["a", "b"], step_mod=step_mod, context=_ctx())
    out = handle_prompt_workspace_commands(
        "endpoint", ["missing"], step_mod=step_mod, context=_ctx()
    )
    assert "chosen endpoint unavailable" in out[0]["content"]

    monkeypatch.setattr(step_mod, "resolve_selected_endpoint", lambda _w: "b1")
    with pytest.raises(ValueError, match="usage: /model"):
        handle_prompt_workspace_commands("model", ["a", "b"], step_mod=step_mod, context=_ctx())
    with pytest.raises(ValueError, match="usage: /model"):
        handle_prompt_workspace_commands("model", ["missing"], step_mod=step_mod, context=_ctx())


def test_prompt_workspace_endpoint_and_model_empty_catalog_paths(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "_available_endpoints", lambda _cfg: [])
    out = handle_prompt_workspace_commands("endpoint", [], step_mod=step_mod, context=_ctx())
    assert "no endpoints available" in out[0]["content"]

    monkeypatch.setattr(step_mod, "resolve_selected_endpoint", lambda _w: None)
    out = handle_prompt_workspace_commands("model", [], step_mod=step_mod, context=_ctx())
    assert "active model target: (none)" in out[0]["content"]
    assert "/model select <target>" in out[0]["content"]


def test_prompt_workspace_models_reports_endpoint_observation(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (
            harness.Settings(llm_base_url="http://endpoint/v1", llm_model="requested"),
            {},
        ),
    )
    monkeypatch.setattr(harness, "fetch_models", lambda _settings: {"data": [{"id": "served"}]})

    config = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="local", base_url="http://endpoint/v1"),))
    )
    out = handle_prompt_workspace_commands(
        "models", ["live", "local"], step_mod=step_mod, context=_ctx(config=config)
    )

    assert "endpoint model observation:" in out[0]["content"]
    assert "protocol: openai-compatible" in out[0]["content"]
    assert "requested model:" not in out[0]["content"]
    assert "reported models: served" in out[0]["content"]


def test_prompt_workspace_models_resolves_and_passes_api_key_ref(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    monkeypatch.setenv("TEST_ENDPOINT_KEY", "secret-test-token")
    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (harness.Settings(llm_base_url="http://endpoint/v1"), {}),
    )
    captured_settings = []
    monkeypatch.setattr(
        harness,
        "fetch_models",
        lambda settings, **_kwargs: (
            captured_settings.append(settings) or {"data": [{"id": "served"}]}
        ),
    )

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="remote",
                    base_url="http://endpoint/v1",
                    api_key_source="env",
                    api_key_ref="TEST_ENDPOINT_KEY",
                ),
            )
        )
    )
    handle_prompt_workspace_commands(
        "models", ["refresh", "remote"], step_mod=step_mod, context=_ctx(config=config)
    )

    assert len(captured_settings) == 1
    assert captured_settings[0].llm_api_key == "secret-test-token"


def test_prompt_workspace_models_reports_bounded_failure(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (
            harness.Settings(llm_base_url="http://endpoint/v1", llm_model="requested"),
            {},
        ),
    )
    monkeypatch.setattr(harness, "fetch_models", lambda _settings: {"error": "connection refused"})

    config = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="local", base_url="http://endpoint/v1"),))
    )
    out = handle_prompt_workspace_commands(
        "models", ["live", "local"], step_mod=step_mod, context=_ctx(config=config)
    )

    assert "status: unavailable" in out[0]["content"]
    assert "error: connection refused" in out[0]["content"]


def test_prompt_workspace_models_live_raw_and_details(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (harness.Settings(llm_base_url="http://endpoint/v1"), {}),
    )

    def fetch(_settings, *, include_raw=False):
        payload = {"data": [{"id": "/models/Qwen/model.gguf"}]}
        return (
            {**payload, "_raw_response": '{"data":[{"id":"/models/Qwen/model.gguf"}]}'}
            if include_raw
            else payload
        )

    monkeypatch.setattr(harness, "fetch_models", fetch)
    config = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="local", base_url="http://endpoint/v1"),))
    )

    out = handle_prompt_workspace_commands(
        "models",
        ["live", "local", "--details", "--raw"],
        step_mod=step_mod,
        context=_ctx(config=config),
    )
    content = out[0]["content"]
    assert "protocol: openai-compatible" in content
    assert "reported models: model.gguf" in content
    assert "details: normalized model metadata is not available yet" in content
    assert '{"data":[{"id":"/models/Qwen/model.gguf"}]}' in content

    with pytest.raises(ValueError, match="known does not support --raw"):
        handle_prompt_workspace_commands(
            "models", ["known", "local", "--raw"], step_mod=step_mod, context=_ctx(config=config)
        )

    known = handle_prompt_workspace_commands(
        "models", ["known", "local", "--details"], step_mod=step_mod, context=_ctx(config=config)
    )
    assert "details: normalized endpoint metadata is not available yet" in known[0]["content"]

    with pytest.raises(ValueError, match="usage: /models live"):
        handle_prompt_workspace_commands(
            "models", ["unknown", "local"], step_mod=step_mod, context=_ctx(config=config)
        )


def test_prompt_workspace_models_rejects_arguments():
    import toas.step as step_mod

    out = handle_prompt_workspace_commands("models", [], step_mod=step_mod, context=_ctx())
    assert out[0]["content"] == (
        "/models live [ENDPOINT]    query a configured endpoint (network, no write)\n"
        "/models known [ENDPOINT]   read its durable model catalog (no network)\n"
        "/models refresh [ENDPOINT] query and merge its catalog (network + config write)\n"
        "  ENDPOINT may be omitted when exactly one endpoint is configured\n"
        "  add --details for normalized metadata (initially limited)\n"
        "  add --raw to live or refresh for the exact endpoint response\n"
        "\nENDPOINT is a configured endpoint name, not a URL."
    )

    with pytest.raises(ValueError, match="no configured endpoints"):
        handle_prompt_workspace_commands("models", ["live"], step_mod=step_mod, context=_ctx())


def test_prompt_workspace_models_known_reads_catalog_without_probe():
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(id="local", base_url="http://endpoint/v1", models=("qwen",)),
            )
        )
    )
    out = handle_prompt_workspace_commands(
        "models", ["known", "local"], step_mod=step_mod, context=_ctx(config=config)
    )

    assert (
        out[0]["content"]
        == "known endpoint model catalog:\n  endpoint: local\n  models: qwen\n  last refresh: (never)\n  not seen in latest: (none)\n\nselect a model:\n/model select local qwen"
    )

    with pytest.raises(ValueError, match="unknown endpoint"):
        handle_prompt_workspace_commands(
            "models", ["known", "missing"], step_mod=step_mod, context=_ctx(config=config)
        )


def test_prompt_workspace_models_inferrs_the_only_endpoint(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(id="only", base_url="http://endpoint/v1", models=("known",)),
            )
        )
    )
    monkeypatch.setattr(
        policy_edges, "settings_for_runtime", lambda _config: (harness.Settings(), {})
    )
    monkeypatch.setattr(harness, "fetch_models", lambda _settings: {"data": [{"id": "live"}]})

    live = handle_prompt_workspace_commands(
        "models", ["live"], step_mod=step_mod, context=_ctx(config=config)
    )
    assert "endpoint: http://endpoint/v1" in live[0]["content"]
    known = handle_prompt_workspace_commands(
        "models", ["known"], step_mod=step_mod, context=_ctx(config=config)
    )
    assert "models: known" in known[0]["content"]
    refresh = handle_prompt_workspace_commands(
        "models", ["refresh"], step_mod=step_mod, context=_ctx(config=config)
    )
    assert "model catalog refreshed for only" in refresh[0]["content"]


def test_prompt_workspace_models_requires_endpoint_when_not_unambiguous():
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    empty = _ctx(config=OperatorConfig())
    with pytest.raises(ValueError, match="no configured endpoints"):
        handle_prompt_workspace_commands("models", ["known"], step_mod=step_mod, context=empty)

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(id="one", base_url="http://one"),
                EndpointCatalogEntry(id="two", base_url="http://two"),
            )
        )
    )
    with pytest.raises(ValueError, match="multiple endpoints.*one, two"):
        handle_prompt_workspace_commands(
            "models", ["known"], step_mod=step_mod, context=_ctx(config=config)
        )


def test_prompt_workspace_models_refresh_merges_endpoint_catalog(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(id="local", base_url="http://endpoint/v1", models=("old",)),
            )
        )
    )
    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (harness.Settings(llm_base_url="http://endpoint/v1"), {}),
    )
    monkeypatch.setattr(
        harness, "fetch_models", lambda _settings: {"data": [{"id": "new"}, {"id": "old"}]}
    )

    out = handle_prompt_workspace_commands(
        "models", ["refresh", "local"], step_mod=step_mod, context=_ctx(config=config)
    )

    assert "added new (1 added), 2 known" in out[0]["content"]
    assert out[0]["config_update"]["llm"]["endpoints"]["local"]["models"] == ["old", "new"]
    assert out[0]["config_update"]["llm"]["endpoints"]["local"]["models_last_refreshed_at"]
    assert out[0]["config_update"]["llm"]["endpoints"]["local"]["model_observations"]


def test_prompt_workspace_models_refresh_reports_empty_delta(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(id="local", base_url="http://endpoint/v1", models=("old",)),
            )
        )
    )
    monkeypatch.setattr(
        policy_edges, "settings_for_runtime", lambda _config: (harness.Settings(), {})
    )
    monkeypatch.setattr(harness, "fetch_models", lambda _settings: {"data": [{"id": "old"}]})

    out = handle_prompt_workspace_commands(
        "models", ["refresh", "local"], step_mod=step_mod, context=_ctx(config=config)
    )

    assert "added (none) (0 added), 1 known" in out[0]["content"]


def test_target_promotion_uses_model_basename_but_preserves_raw_id():
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="local-llama",
                    base_url="http://endpoint/v1",
                    models=("/models/Qwen/model.gguf",),
                ),
            )
        )
    )
    out = handle_config_help_commands(
        "config",
        ["target", "add", "--all-known", "local-llama"],
        step_mod=step_mod,
        context=_ctx(config=config),
    )

    assert "local-llama-model.gguf" in out[0]["content"]
    assert out[0]["config_update"]["llm"]["targets"] == {
        "local-llama-model.gguf": {"endpoint": "local-llama", "model": "/models/Qwen/model.gguf"}
    }


def test_prompt_workspace_models_refresh_details_and_raw_failure(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    config = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="local", base_url="http://endpoint/v1"),))
    )
    monkeypatch.setattr(
        policy_edges, "settings_for_runtime", lambda _config: (harness.Settings(), {})
    )
    monkeypatch.setattr(
        harness,
        "fetch_models",
        lambda _settings, **_kwargs: {
            "data": [{"id": "new"}],
            "_raw_response": '{"data":[{"id":"new"}]}',
        },
    )
    out = handle_prompt_workspace_commands(
        "models",
        ["refresh", "local", "--details", "--raw"],
        step_mod=step_mod,
        context=_ctx(config=config),
    )
    assert "details: normalized model metadata is not available yet" in out[0]["content"]
    assert '{"data":[{"id":"new"}]}' in out[0]["content"]

    monkeypatch.setattr(
        harness,
        "fetch_models",
        lambda _settings, **_kwargs: {"error": "offline", "_raw_response": "busy"},
    )
    failed = handle_prompt_workspace_commands(
        "models", ["refresh", "local", "--raw"], step_mod=step_mod, context=_ctx(config=config)
    )
    assert "raw response:\nbusy" in failed[0]["content"]

    with pytest.raises(ValueError, match="usage: /models"):
        handle_prompt_workspace_commands(
            "models",
            ["live", "local", "--raw", "--raw"],
            step_mod=step_mod,
            context=_ctx(config=config),
        )
    with pytest.raises(ValueError, match="usage: /models"):
        handle_prompt_workspace_commands(
            "models",
            ["live", "local", "--details", "--details"],
            step_mod=step_mod,
            context=_ctx(config=config),
        )
    with pytest.raises(ValueError, match="usage: /models"):
        handle_prompt_workspace_commands(
            "models", ["live", "local", "extra"], step_mod=step_mod, context=_ctx(config=config)
        )


def test_prompt_workspace_models_refresh_failure_does_not_write(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    config = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="local", base_url="http://endpoint/v1"),))
    )
    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (harness.Settings(llm_base_url="http://endpoint/v1"), {}),
    )
    monkeypatch.setattr(harness, "fetch_models", lambda _settings: {"error": "offline"})

    out = handle_prompt_workspace_commands(
        "models", ["refresh", "local"], step_mod=step_mod, context=_ctx(config=config)
    )

    assert "model catalog refresh failed" in out[0]["content"]
    assert "config_update" not in out[0]


def test_prompt_workspace_models_refresh_validates_endpoint_argument():
    import toas.step as step_mod

    with pytest.raises(ValueError, match="no configured endpoints"):
        handle_prompt_workspace_commands("models", ["refresh"], step_mod=step_mod, context=_ctx())
    with pytest.raises(ValueError, match="unknown endpoint"):
        handle_prompt_workspace_commands(
            "models", ["refresh", "missing"], step_mod=step_mod, context=_ctx()
        )


def test_prompt_workspace_model_targets_lists_resolution_and_active_selection():
    import toas.step as step_mod
    from toas.config import LLMPolicy, OperatorConfig, TargetCatalogEntry

    config = OperatorConfig(llm=LLMPolicy(targets=(TargetCatalogEntry(id="local", model="qwen"),)))
    context = _ctx(
        config=config,
        events=[{"kind": "target_selection", "payload": {"action": "set", "target_id": "local"}}],
    )

    out = handle_prompt_workspace_commands("model", ["targets"], step_mod=step_mod, context=context)

    assert "configured model targets:" in out[0]["content"]
    assert "- local *: endpoint=(default), model=qwen, status=ready" in out[0]["content"]
    assert "active target: local" in out[0]["content"]

    with pytest.raises(ValueError, match="usage: /model targets"):
        handle_prompt_workspace_commands(
            "model", ["targets", "extra"], step_mod=step_mod, context=context
        )

    empty = handle_prompt_workspace_commands(
        "model", ["targets"], step_mod=step_mod, context=_ctx()
    )
    assert empty[0]["content"] == "no configured model targets"


def test_prompt_workspace_endpoints_lists_non_secret_configuration():
    import toas.step as step_mod
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="local",
                    base_url="http://localhost:8080/v1",
                    provider="openai-compatible",
                    default_model="qwen",
                    models=("qwen", "llama"),
                    api_key_source="env",
                    api_key_ref="TOAS_LLM_API_KEY",
                ),
            )
        )
    )
    out = handle_prompt_workspace_commands(
        "endpoints", [], step_mod=step_mod, context=_ctx(config=config)
    )

    assert out[0]["content"] == (
        "configured endpoints:\n"
        "- local: provider=openai-compatible, base_url=http://localhost:8080/v1, "
        "default_model=qwen, known_models=qwen, llama, last_refresh=(never), "
        "not_seen_latest=(none)"
    )
    assert "TOAS_LLM_API_KEY" not in out[0]["content"]

    with pytest.raises(ValueError, match="usage: /endpoints"):
        handle_prompt_workspace_commands(
            "endpoints", ["models"], step_mod=step_mod, context=_ctx(config=config)
        )


def test_prompt_workspace_endpoints_reports_empty_configuration():
    import toas.step as step_mod

    out = handle_prompt_workspace_commands("endpoints", [], step_mod=step_mod, context=_ctx())
    assert out[0]["content"] == "no configured endpoints"


def test_prompt_workspace_model_overview_is_compact_and_navigable():
    import toas.step as step_mod
    from toas.config import LLMPolicy, OperatorConfig, TargetCatalogEntry

    config = OperatorConfig(llm=LLMPolicy(targets=(TargetCatalogEntry(id="local", model="qwen"),)))
    context = _ctx(
        config=config,
        events=[{"kind": "target_selection", "payload": {"action": "set", "target_id": "local"}}],
    )
    out = handle_prompt_workspace_commands("model", [], step_mod=step_mod, context=context)

    assert out[0]["content"] == (
        "active model target: local\n"
        "  endpoint: (default)\n"
        "  requested model: qwen\n"
        "\n"
        "next:\n"
        "  /model targets\n"
        "  /model select <target>\n"
        "  /models"
    )

    no_selection = handle_prompt_workspace_commands(
        "model", [], step_mod=step_mod, context=_ctx(config=config)
    )
    assert "active model target: (none)" in no_selection[0]["content"]


def test_prompt_workspace_model_select_records_session_target():
    import toas.step as step_mod
    from toas.config import LLMPolicy, OperatorConfig, TargetCatalogEntry

    config = OperatorConfig(llm=LLMPolicy(targets=(TargetCatalogEntry(id="local", model="qwen"),)))
    out = handle_prompt_workspace_commands(
        "model", ["select", "local"], step_mod=step_mod, context=_ctx(config=config)
    )
    assert out[0]["policy_update"] == {
        "key": "llm.target",
        "scope": "session",
        "action": "set",
        "value": "local",
    }
    assert "Model selection: target=local" in out[0]["content"]

    with pytest.raises(ValueError, match="unknown model target"):
        handle_prompt_workspace_commands(
            "model", ["select", "missing"], step_mod=step_mod, context=_ctx(config=config)
        )
    with pytest.raises(ValueError, match="usage: /model select"):
        handle_prompt_workspace_commands(
            "model", ["select"], step_mod=step_mod, context=_ctx(config=config)
        )

    broken = OperatorConfig(
        llm=LLMPolicy(targets=(TargetCatalogEntry(id="broken", endpoint="missing", model="qwen"),))
    )
    with pytest.raises(ValueError, match="endpoint is not configured"):
        handle_prompt_workspace_commands(
            "model", ["select", "broken"], step_mod=step_mod, context=_ctx(config=broken)
        )

    cfg_ep = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="ep1", base_url="http://localhost:8080", models=("new_model",)
                ),
            ),
        )
    )
    res_sel_ep = handle_prompt_workspace_commands(
        "model", ["select", "ep1", "new_model"], step_mod=step_mod, context=_ctx(config=cfg_ep)
    )
    assert len(res_sel_ep) == 1


def test_extract_replay_handler_replay_dry_run(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod,
        "extract_plan_with_status",
        lambda _content, yaml_position="any": (
            [{"tool_name": "echo_block", "args": {"content": "x"}}],
            False,
        ),
    )

    working = [
        {"role": "user", "content": "hello"},
        {"role": "user", "content": "/replay --index 1 --dry-run"},
    ]
    out = handle_extract_replay_commands(
        "replay", ["--index", "1", "--dry-run"], step_mod=step_mod, context=_ctx(working=working)
    )
    assert out is not None
    assert "replay dry-run" in out[0]["content"]


def test_heal_reexecutes_latest_replace_block_with_search_indent(monkeypatch):
    import toas.step as step_mod

    original = {
        "tool_name": "replace_block",
        "args": {
            "path": "src/toas/step.py",
            "search_block": "for name in names:\n    use(name)\n",
            "replacement_block": "for name in names:\n    use_better(name)\n",
        },
    }
    seen = []
    monkeypatch.setattr(
        step_mod,
        "extract_plan_with_status",
        lambda _content, yaml_position="any": ([original], False),
    )
    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _working: {})
    monkeypatch.setattr(
        step_mod,
        "_execute_plan_user_context",
        lambda plan, **_kwargs: seen.extend(plan) or [{"role": "result", "content": "healed"}],
    )
    context = _ctx(
        working=[
            {"role": "assistant", "content": "original callable block"},
            {"role": "user", "content": "/heal search_indent=4"},
        ]
    )

    out = handle_extract_replay_commands(
        "heal", ["search_indent=4"], step_mod=step_mod, context=context
    )

    assert out == [{"role": "result", "content": "healed"}]
    assert seen == [{**original, "args": {**original["args"], "search_indent": 4}}]
    assert original["args"].get("search_indent") is None


def test_heal_reexecutes_selected_replace_blocks_from_multi_call_plan(monkeypatch):
    import toas.step as step_mod

    plan = [
        {"tool_name": "read_file", "args": {"path": "x"}},
        {
            "tool_name": "replace_block",
            "args": {"path": "a", "search_block": "a", "replacement_block": "A"},
        },
        {"tool_name": "search", "args": {"path": ".", "query": "x"}},
        {
            "tool_name": "replace_block",
            "args": {"path": "b", "search_block": "b", "replacement_block": "B"},
        },
    ]
    seen = []
    monkeypatch.setattr(
        step_mod, "extract_plan_with_status", lambda _content, yaml_position="any": (plan, False)
    )
    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _working: {})
    monkeypatch.setattr(
        step_mod, "_execute_plan_user_context", lambda healed, **_kwargs: seen.extend(healed) or []
    )
    context = _ctx(
        working=[{"role": "assistant", "content": "plan"}, {"role": "user", "content": "/heal"}]
    )

    handle_extract_replay_commands(
        "heal",
        ["2:search_indent=4", "4:search_indent=8"],
        step_mod=step_mod,
        context=context,
    )

    assert [(call["args"]["path"], call["args"]["search_indent"]) for call in seen] == [
        ("a", 4),
        ("b", 8),
    ]


@pytest.mark.parametrize("args", [[], ["search_indent=nope"], ["search_indent=-1"]])
def test_heal_rejects_invalid_indent(args):
    with pytest.raises(ValueError, match="usage: /heal"):
        handle_extract_replay_commands("heal", args, step_mod=object(), context=_ctx())


@pytest.mark.parametrize(
    "args",
    [
        ["x:search_indent=4"],
        ["0:search_indent=4"],
        ["2:other=4"],
        ["search_indent=4", "2:search_indent=4"],
        ["2:search_indent=4", "2:search_indent=8"],
    ],
)
def test_parse_heal_args_rejects_invalid_indexed_shapes(args):
    with pytest.raises(ValueError, match="usage: /heal"):
        _parse_heal_args(args)


@pytest.mark.parametrize(
    ("plan", "message"),
    [
        (None, "no prior callable frontier"),
        ([{"tool_name": "echo", "args": {}}], "operation 1 is not replace_block"),
        ([{"tool_name": "replace_block", "args": None}], "invalid arguments"),
    ],
)
def test_heal_rejects_missing_or_incompatible_frontier(monkeypatch, plan, message):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod, "extract_plan_with_status", lambda _content, yaml_position="any": (plan, False)
    )
    context = _ctx(
        working=[
            {"role": "assistant", "content": "prior"},
            {"role": "user", "content": "/heal search_indent=4"},
        ]
    )

    with pytest.raises(ValueError, match=message):
        handle_extract_replay_commands(
            "heal", ["search_indent=4"], step_mod=step_mod, context=context
        )


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["search_indent=4"], "multiple operations"),
        (["3:search_indent=4"], "outside the latest callable frontier"),
    ],
)
def test_heal_rejects_ambiguous_or_stale_plan_position(monkeypatch, args, message):
    import toas.step as step_mod

    plan = [
        {"tool_name": "replace_block", "args": {}},
        {"tool_name": "replace_block", "args": {}},
    ]
    monkeypatch.setattr(
        step_mod, "extract_plan_with_status", lambda _content, yaml_position="any": (plan, False)
    )
    context = _ctx(
        working=[{"role": "assistant", "content": "prior"}, {"role": "user", "content": "/heal"}]
    )

    with pytest.raises(ValueError, match=message):
        handle_extract_replay_commands("heal", args, step_mod=step_mod, context=context)


def test_config_help_handler_help(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "render_session_help", lambda: "help text")
    monkeypatch.setattr(step_mod, "render_help_commands_inert", lambda: "commands help text")
    monkeypatch.setattr(step_mod, "render_help_tools", lambda: "tools help text")
    monkeypatch.setattr(step_mod, "render_help_cli", lambda: "cli help text")
    monkeypatch.setattr(step_mod, "render_help_config", lambda: "config help text")
    out = handle_config_help_commands("help", [], step_mod=step_mod, context=_ctx())
    _assert_slash_result(out[0], "help text")
    out_commands = handle_config_help_commands(
        "help", ["commands"], step_mod=step_mod, context=_ctx()
    )
    _assert_slash_result(out_commands[0], "commands help text")
    out_tools = handle_config_help_commands("help", ["tools"], step_mod=step_mod, context=_ctx())
    _assert_slash_result(out_tools[0], "tools help text")
    out_cli = handle_config_help_commands("help", ["cli"], step_mod=step_mod, context=_ctx())
    _assert_slash_result(out_cli[0], "cli help text")
    out_config = handle_config_help_commands("help", ["config"], step_mod=step_mod, context=_ctx())
    _assert_slash_result(out_config[0], "config help text")
    with pytest.raises(ValueError, match="usage: /help"):
        handle_config_help_commands("help", ["bad"], step_mod=step_mod, context=_ctx())


def test_help_handler_resolves_topics_and_multiword_queries():
    import toas.step as step_mod

    out_precedence = handle_config_help_commands(
        "help", ["precedence"], step_mod=step_mod, context=_ctx()
    )
    assert out_precedence is not None
    assert "help: precedence" in out_precedence[0]["content"]
    assert "transient > session" in out_precedence[0]["content"]

    out_shell = handle_config_help_commands("help", ["shell"], step_mod=step_mod, context=_ctx())
    assert out_shell is not None
    assert "help: execution" in out_shell[0]["content"]
    assert "/shell list" in out_shell[0]["content"]

    out_multiword = handle_config_help_commands(
        "help", ["endpoint", "set"], step_mod=step_mod, context=_ctx()
    )
    assert out_multiword is not None
    assert "help: models" in out_multiword[0]["content"]

    out_config_shell = handle_config_help_commands(
        "help", ["config", "shell"], step_mod=step_mod, context=_ctx()
    )
    assert out_config_shell is not None
    assert "config help: execution" in out_config_shell[0]["content"]
    assert "shell.allowed" in out_config_shell[0]["content"]


def test_limits_help_and_config_navigation():
    import toas.step as step_mod

    context = _ctx()
    overview = handle_config_help_commands("config", ["show"], step_mod=step_mod, context=context)[
        0
    ]
    assert (
        "/config show models|generation|extraction|runtime|execution|spill" in overview["content"]
    )
    assert "/config show limits" in overview["content"]
    for topic in ("limits", "bounds"):
        for prefix in ([], ["config"]):
            result = handle_config_help_commands(
                "help", [*prefix, topic], step_mod=step_mod, context=context
            )[0]
            command = "/help config" if prefix else "/help"
            for related in ("generation", "execution", "spill"):
                assert f"{command} {related}" in result["content"]
        for flags in ([], ["--flat"], ["--sources"]):
            result = handle_config_help_commands(
                "config", ["show", topic, *flags], step_mod=step_mod, context=context
            )[0]
            assert "config show: limits" in result["content"]
            for related in ("generation", "execution", "spill"):
                assert " ".join(["/config show", related, *flags]) in result["content"]
            assert "spill.threshold_lines =" not in result["content"]
            assert "config_update" not in result
    for topic in ("generation", "execution", "spill"):
        for prefix in ([], ["config"]):
            result = handle_config_help_commands(
                "help", [*prefix, topic], step_mod=step_mod, context=context
            )[0]
            for related in {"limits", "generation", "execution", "spill"} - {topic}:
                assert " ".join(["/help", *prefix, related]) in result["content"]
    for topic in ("spill", "thresholds"):
        result = handle_config_help_commands(
            "config", ["show", topic], step_mod=step_mod, context=context
        )[0]
        assert "spill.threshold_lines =" in result["content"]


def test_config_help_handler_config_paths(tmp_path):
    import toas.step as step_mod

    cfg = tmp_path / ".toas" / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("[llm]\nmodel='x'\n", encoding="utf-8")
    out = handle_config_help_commands(
        "config", ["paths"], step_mod=step_mod, context=_ctx(command_cwd=str(tmp_path))
    )
    assert out is not None
    assert "discovered config paths" in out[0]["content"]
    assert str(cfg) in out[0]["content"]


def test_config_help_handler_config_show_sources(monkeypatch):
    import toas.step as step_mod
    from toas.config import OperatorConfig, apply_overrides
    from toas.runtime.policy_edges import build_config_sources as _build_config_sources

    # Test the source builder first
    file_nested = {"llm": {"model": "file-model"}}
    session_overrides = {"llm": {"base_url": "override-url"}}
    cfg = OperatorConfig()
    cfg = apply_overrides(cfg, file_nested)
    cfg = apply_overrides(cfg, session_overrides)

    file_key_sources = {"llm.model": "file.toml"}
    sources = _build_config_sources(
        file_nested=file_nested,
        session_overrides=session_overrides,
        operator_config=cfg,
        file_key_sources=file_key_sources,
    )
    assert sources["llm.base_url"] == "session_override"
    assert sources["llm.model"] == "file.toml"
    assert sources["generation.thinking_mode"] == "asset:defaults.toml"

    legacy_sources = _build_config_sources(
        file_nested={"llm": {"backends": [{"id": "local", "base_url": "http://localhost/v1"}]}},
        session_overrides={},
        operator_config=cfg,
        legacy_config_paths=("legacy.toml",),
    )
    assert legacy_sources["__migration__"] == "legacy llm.backends: legacy.toml"

    # Now verify the command view includes sources and precedence legend
    context = _ctx(config=cfg, config_sources=sources)
    out = handle_config_help_commands(
        "config", ["show", "--sources"], step_mod=step_mod, context=context
    )
    assert out is not None
    content = out[0]["content"]
    assert "llm.base_url = override-url    [source=session_override]" in content
    assert "llm.model = file-model    [source=file.toml]" in content
    assert "precedence stack (highest to lowest):" in content
    assert "1. transient" in content
    assert "2. session" in content
    assert "7. asset:defaults.toml" in content
    assert "8. built-in defaults" in content
    assert "timing semantics:" in content

    migration_context = _ctx(config=cfg, config_sources=legacy_sources)
    migration = handle_config_help_commands(
        "config", ["show"], step_mod=step_mod, context=migration_context
    )[0]["content"]
    assert "migration notice:" in migration
    assert "normalized into llm.endpoints" in migration
    migration_sources = handle_config_help_commands(
        "config", ["show", "--sources"], step_mod=step_mod, context=migration_context
    )[0]["content"]
    assert "migration notice:" in migration_sources


def test_config_show_supports_exact_prefix_and_token_filters():
    import toas.step as step_mod

    context = _ctx()
    exact = handle_config_help_commands(
        "config", ["show", "llm.model"], step_mod=step_mod, context=context
    )[0]["content"]
    prefix = handle_config_help_commands(
        "config", ["show", "llm"], step_mod=step_mod, context=context
    )[0]["content"]
    token = handle_config_help_commands(
        "config", ["show", "timeout"], step_mod=step_mod, context=context
    )[0]["content"]

    assert "llm.model =" in exact
    assert "llm.base_url =" not in exact
    assert "llm.base_url =" in prefix
    assert "llm.model =" in prefix
    assert "shell.assistant_timeout_s =" in token
    assert "llm.model =" not in token


def test_config_show_unfiltered_is_grouped_effective_overview():
    import toas.step as step_mod

    content = handle_config_help_commands("config", ["show"], step_mod=step_mod, context=_ctx())[0][
        "content"
    ]

    assert "effective configuration" in content
    assert "models:" in content
    assert "active target: (none)" in content
    assert "generation:" in content
    assert "extraction:" in content
    assert "runtime:" in content
    assert "execution:" in content
    assert "/config show --flat" in content
    assert "llm.model =" not in content
    assert "precedence stack" not in content
    assert "(" in content

    migration_context = _ctx(config_sources={"__migration__": "legacy llm.backends: old.toml"})
    migration = handle_config_help_commands(
        "config", ["show"], step_mod=step_mod, context=migration_context
    )[0]["content"]
    assert "migration notice:" in migration
    assert "normalized into llm.endpoints" in migration


def test_config_show_unfiltered_resolves_active_target_without_rendering_secret():
    import toas.step as step_mod
    from toas.config import (
        EndpointCatalogEntry,
        GenerationPolicy,
        LLMPolicy,
        OperatorConfig,
        TargetCatalogEntry,
        TargetGenerationOverrides,
    )

    config = OperatorConfig(
        generation=GenerationPolicy(thinking_mode="enabled", max_tokens=2048),
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="local",
                    base_url="http://localhost/v1",
                    api_key_source="env",
                    api_key_ref="SECRET_REF",
                ),
            ),
            targets=(
                TargetCatalogEntry(
                    id="local-fast",
                    endpoint="local",
                    model="qwen3.6",
                    generation=TargetGenerationOverrides(thinking_mode="disabled"),
                ),
            ),
        ),
    )
    context = _ctx(
        config=config,
        events=[
            {"kind": "target_selection", "payload": {"action": "set", "target_id": "local-fast"}}
        ],
    )
    content = handle_config_help_commands("config", ["show"], step_mod=step_mod, context=context)[
        0
    ]["content"]

    assert "active target: local-fast" in content
    assert "active endpoint: http://localhost/v1" in content
    assert "active model: qwen3.6" in content
    assert "thinking: disabled" in content
    assert "SECRET_REF" not in content


def test_config_show_models_structured_lists_catalog_endpoints_and_targets():
    import toas.step as step_mod
    from toas.config import (
        EndpointCatalogEntry,
        LLMPolicy,
        OperatorConfig,
        TargetCatalogEntry,
    )

    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="local",
                    base_url="http://localhost/v1",
                    default_model="served",
                    models=("served",),
                    models_last_refreshed_at="2026-09-12T12:00:00+00:00",
                ),
            ),
            targets=(
                TargetCatalogEntry(id="local-served", endpoint="local", model="served"),
                TargetCatalogEntry(id="fallback", model=""),
            ),
        )
    )
    context = _ctx(
        config=config,
        events=[
            {"kind": "target_selection", "payload": {"action": "set", "target_id": "local-served"}}
        ],
    )
    content = handle_config_help_commands(
        "config", ["show", "models"], step_mod=step_mod, context=context
    )[0]["content"]

    assert "active:\n  target: local-served" in content
    assert "local:\n    base URL: http://localhost/v1" in content
    assert "known models: served" in content
    assert "last refresh: 2026-09-12T12:00:00+00:00" in content
    assert "global catalog:" not in content
    assert "local-served: endpoint=local, model=served" in content
    assert "fallback: endpoint=(default), model=(inferred)" in content
    assert "SECRET" not in content


def test_config_show_models_structured_handles_unresolved_active_target():
    import toas.step as step_mod

    context = _ctx(
        events=[{"kind": "target_selection", "payload": {"action": "set", "target_id": "missing"}}]
    )
    content = handle_config_help_commands(
        "config", ["show", "models"], step_mod=step_mod, context=context
    )[0]["content"]

    assert "target: missing" in content
    assert "endpoints:\n  (none)" in content


def test_config_show_supports_curated_topic_filters_and_source_order():
    import toas.step as step_mod

    context = _ctx(config_sources={"llm.model": "env", "backend.mode": "config_file"})
    topic = handle_config_help_commands(
        "config", ["show", "models"], step_mod=step_mod, context=context
    )[0]
    topic_content = topic["content"]
    assert "model configuration" in topic_content
    assert "global fallback:" in topic_content
    assert "endpoints:" in topic_content
    assert "global catalog:" not in topic_content
    assert "targets:" in topic_content
    assert "config_update" not in topic

    flat = handle_config_help_commands(
        "config", ["show", "models", "--flat"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "llm.model =" in flat
    assert "llm.endpoints =" in flat
    assert "llm.base_url =" in flat
    assert "backend.mode =" in flat

    with_sources = handle_config_help_commands(
        "config", ["show", "models", "--sources"], step_mod=step_mod, context=context
    )[0]["content"]
    sources_first = handle_config_help_commands(
        "config", ["show", "--sources", "models"], step_mod=step_mod, context=context
    )[0]["content"]
    assert with_sources == sources_first
    assert "llm.model =" in with_sources and "[source=env]" in with_sources
    assert "backend.mode =" in with_sources and "[source=config_file]" in with_sources


def test_config_show_execution_structured_flat_and_sources():
    import toas.step as step_mod

    context = _ctx(
        config_sources={
            "shell.assistant_timeout_s": "env",
            "tool_writes.newline_style": "config_file",
        }
    )
    topic = handle_config_help_commands(
        "config", ["show", "execution"], step_mod=step_mod, context=context
    )[0]
    topic_content = topic["content"]
    assert "execution configuration" in topic_content
    assert "shell.assistant_timeout_s: 5s" in topic_content
    assert "shell.show_silent: false" in topic_content
    from toas.config import ShellPolicy

    assert (
        f"shell.allowed_commands: {len(ShellPolicy().allowed_commands)} commands" in topic_content
    )
    assert "tool_writes.newline_style: auto" in topic_content
    assert "backend.mode" not in topic_content
    assert "runtime.async_runs" not in topic_content

    flat = handle_config_help_commands(
        "config", ["show", "execution", "--flat"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "shell.assistant_timeout_s = 5" in flat
    assert "tool_writes.newline_style = auto" in flat
    from toas.config import ShellPolicy

    expected_allowed = f"shell.allowed_commands = {ShellPolicy().allowed_commands!r}"
    assert expected_allowed in flat
    assert "backend.mode" not in flat
    assert "runtime.async_runs" not in flat

    with_sources = handle_config_help_commands(
        "config", ["show", "execution", "--sources"], step_mod=step_mod, context=context
    )[0]["content"]
    sources_first = handle_config_help_commands(
        "config", ["show", "--sources", "execution"], step_mod=step_mod, context=context
    )[0]["content"]
    assert with_sources == sources_first
    assert "shell.assistant_timeout_s = 5    [source=env]" in with_sources
    assert "tool_writes.newline_style = auto    [source=config_file]" in with_sources
    assert f"{expected_allowed}    [source=default]" in with_sources
    assert "backend.mode" not in with_sources


def test_config_show_shell_and_models_with_unified_policy():
    import toas.step as step_mod

    events = [
        {
            "kind": "policy_override",
            "related_to": "n2",
            "payload": {
                "key": "llm.target",
                "scope": "session",
                "action": "set",
                "value": "sonnet",
            },
        },
        {
            "kind": "policy_override",
            "related_to": "n3",
            "payload": {
                "key": "shell.allowed",
                "scope": "session",
                "action": "add",
                "value": "pytest",
            },
        },
    ]
    sources = {
        "llm.target": "session (n2)",
        "shell.allowed_commands": "session (n3)",
        "shell.allowed": "session (n3)",
        "shell.assistant_timeout_s": "session (n2)",
        "generation.max_tokens": "/path/to/toas.toml",
    }
    context = _ctx(
        events=events,
        config_sources=sources,
    )

    # /config show shell renders overview with active shell commands
    shell_overview = handle_config_help_commands(
        "config", ["show", "shell"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "execution configuration" in shell_overview
    assert "shell:" in shell_overview
    from toas.config import ShellPolicy

    assert f"{len(ShellPolicy().allowed_commands) + 1} commands" in shell_overview

    # /config show shell --sources renders shell keys with provenance
    shell_sources = handle_config_help_commands(
        "config", ["show", "shell", "--sources"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "shell.allowed_commands =" in shell_sources
    assert "[source=session (n3)]" in shell_sources
    assert "shell.assistant_timeout_s = 5    [source=session (n2)]" in shell_sources

    # /config show models renders models overview with active target
    models_overview = handle_config_help_commands(
        "config", ["show", "models"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "model configuration" in models_overview
    assert "target: sonnet" in models_overview

    # /config show models --sources renders model keys including llm.target with provenance
    models_sources = handle_config_help_commands(
        "config", ["show", "models", "--sources"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "llm.target = sonnet    [source=session (n2)]" in models_sources

    no_events_ctx = _ctx(events=None)
    no_events_overview = handle_config_help_commands(
        "config", ["show", "execution"], step_mod=step_mod, context=no_events_ctx
    )[0]["content"]
    assert "execution configuration" in no_events_overview


def test_config_show_isolates_sibling_branch_policy_overrides():
    import toas.step as step_mod
    from toas.config import OperatorConfig
    from toas.graph import active_policy_state
    from toas.runtime.policy_edges import build_config_sources

    events = [
        {"id": "n765", "role": "user", "content": "initial", "parent": None},
        {"id": "n766", "role": "assistant", "content": "ok", "parent": "n765"},
        # Sibling branch that was abandoned / dead
        {"id": "n774", "role": "user", "content": "dead branch turn", "parent": "n766"},
        {
            "kind": "policy_override",
            "related_to": "n774",
            "payload": {
                "key": "session.telemetry_decorations",
                "scope": "session",
                "action": "set",
                "value": "compact",
            },
        },
        # Active branch diverged from n766
        {"id": "n807", "role": "user", "content": "active branch turn", "parent": "n766"},
    ]
    working = [
        {"id": "n765", "role": "user", "content": "initial"},
        {"id": "n766", "role": "assistant", "content": "ok"},
        {"id": "n807", "role": "user", "content": "active branch turn"},
    ]

    policy_state = active_policy_state(events, head_id="n807")
    assert "session.telemetry_decorations" not in policy_state["effective"]
    assert "session.telemetry_decorations" not in policy_state["sources"]

    sources = build_config_sources(
        file_nested={},
        session_overrides=policy_state["config_overrides"],
        operator_config=OperatorConfig(),
        policy_sources=policy_state.get("sources"),
    )
    context = _ctx(
        events=events,
        working=working,
        config_sources=sources,
    )
    res = handle_config_help_commands(
        "config", ["show", "session", "--sources"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "session.telemetry_decorations = off    [source=asset:defaults.toml]" in res
    assert "n774" not in res


def test_bare_config_is_compact_navigation_not_state_dump():
    import toas.step as step_mod

    out = handle_config_help_commands("config", [], step_mod=step_mod, context=_ctx())[0]
    content = out["content"]

    assert "config: inspect or change configuration" in content
    assert "/config show [FILTER] [--flat] [--sources]" in content
    assert "/config show --flat" in content
    assert "/config show --sources" in content
    assert "/config show <topic-or-key>" in content
    assert "/config values KEY" in content
    assert "/config endpoint ..." in content
    assert "/config target ..." in content
    assert "/help config" in content
    assert "/config --help" in content
    assert "llm.model =" not in content
    assert "precedence stack" not in content
    assert "Quick edits:" not in content
    assert "config_update" not in out


def test_config_overview_and_show_surfaces_diagnostic_notice():
    import toas.step as step_mod

    diag_text = "/path/to/toas.toml (line 2, col 25): Invalid value"
    context = _ctx(
        config_sources={"__diagnostics__": diag_text, "session.telemetry_decorations": "default"}
    )

    overview = handle_config_help_commands("config", [], step_mod=step_mod, context=context)[0][
        "content"
    ]
    assert "warning: configuration file parse error:" in overview
    assert diag_text in overview
    assert "file was ignored; using lower precedence or defaults." in overview

    show_flat = handle_config_help_commands(
        "config", ["show", "--flat"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "warning: configuration file parse error:" in show_flat
    assert diag_text in show_flat
    assert "file was ignored; using lower precedence or defaults." in show_flat

    show_curated = handle_config_help_commands(
        "config", ["show"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "warning: configuration file parse error:" in show_curated
    assert diag_text in show_curated
    assert "file was ignored; using lower precedence or defaults." in show_curated

    show_filtered = handle_config_help_commands(
        "config", ["show", "session"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "warning: configuration file parse error:" in show_filtered
    assert diag_text in show_filtered


def test_config_show_filter_sources_and_no_match_are_read_only():
    import toas.step as step_mod

    context = _ctx(config_sources={"llm.model": "env"})
    out = handle_config_help_commands(
        "config", ["show", "--sources", "llm.model"], step_mod=step_mod, context=context
    )
    content = out[0]["content"]
    assert "llm.model =" in content
    assert "[source=env]" in content
    assert "precedence stack" not in content
    assert "/config show llm.model --sources" in content
    assert "config_update" not in out[0]
    no_match = handle_config_help_commands(
        "config", ["show", "not-a-key"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "no matching keys" in no_match
    assert "/help config" in no_match


def test_config_show_sources_preserves_the_complete_key_discovery_surface():
    import toas.step as step_mod

    content = handle_config_help_commands(
        "config", ["show", "--sources"], step_mod=step_mod, context=_ctx()
    )[0]["content"]
    for key in step_mod.valid_config_keys():
        assert key in content
    assert "extraction.yaml_position" in content
    assert "llm.api_key_ref" in content


def test_config_show_filtered_projection_is_compact_and_uses_effective_llm_defaults(monkeypatch):
    import toas.step as step_mod

    monkeypatch.delenv("TOAS_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("TOAS_LLM_MODEL", raising=False)
    context = _ctx(config_sources={"llm.model": "default", "llm.base_url": "default"})
    out = handle_config_help_commands(
        "config", ["show", "models"], step_mod=step_mod, context=context
    )[0]
    content = out["content"]

    assert "requested model: qwen3.5-35b-a3b" in content
    assert "endpoint: http://localhost:8080/v1" in content
    assert "endpoints:\n  (none)" in content
    assert "global catalog:" not in content
    assert "precedence stack" not in content
    assert "Quick edits:" not in content
    assert "/config show models --flat" in content
    assert "config_update" not in out

    flat = handle_config_help_commands(
        "config", ["show", "models", "--flat"], step_mod=step_mod, context=context
    )[0]["content"]
    assert "llm.model = qwen3.5-35b-a3b" in flat
    assert "llm.base_url = http://localhost:8080/v1" in flat
    assert "llm.endpoints = ()" in flat


def test_config_show_models_flat_sources_preserves_provenance():
    import toas.step as step_mod

    context = _ctx(config_sources={"llm.model": "env"})
    flat = handle_config_help_commands(
        "config", ["show", "models", "--flat", "--sources"], step_mod=step_mod, context=context
    )[0]["content"]
    sources = handle_config_help_commands(
        "config", ["show", "--sources", "models"], step_mod=step_mod, context=context
    )[0]["content"]
    assert flat == sources
    assert "llm.model =" in flat
    assert "[source=env]" in flat


def test_config_show_rejects_multiple_filters():
    import toas.step as step_mod

    with pytest.raises(ValueError, match=r"usage: /config show \[filter\]"):
        handle_config_help_commands(
            "config", ["show", "llm", "runtime"], step_mod=step_mod, context=_ctx()
        )


def test_config_show_rejects_empty_filter():
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /config show"):
        handle_config_help_commands("config", ["show", ""], step_mod=step_mod, context=_ctx())


def test_handlers_return_none_for_non_matching_command():
    import toas.step as step_mod

    context = _ctx()
    assert handle_prompt_workspace_commands("nope", [], step_mod=step_mod, context=context) is None
    assert handle_extract_replay_commands("nope", [], step_mod=step_mod, context=context) is None
    assert handle_config_help_commands("nope", [], step_mod=step_mod, context=context) is None


def test_prompt_workspace_cd_strict_workspace_guard(tmp_path):
    import toas.step as step_mod

    outside = tmp_path / "outside"
    outside.mkdir()
    context = _ctx(
        command_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path / "inside")],
        workspace_mode="strict",
    )
    with pytest.raises(ValueError, match="cwd outside allowed workspace roots"):
        handle_prompt_workspace_commands("cd", [str(outside)], step_mod=step_mod, context=context)


def test_prompt_workspace_env_set_unset_and_usage(monkeypatch):
    import toas.step as step_mod

    out = handle_prompt_workspace_commands(
        "env", ["set", "ABC", "123"], step_mod=step_mod, context=_ctx()
    )
    _assert_slash_result(out[0], "env set: ABC")
    out = handle_prompt_workspace_commands(
        "env", ["unset", "ABC"], step_mod=step_mod, context=_ctx()
    )
    _assert_slash_result(out[0], "env unset: ABC")
    out = handle_prompt_workspace_commands("env", [], step_mod=step_mod, context=_ctx())
    assert "/env set <KEY> <VALUE>" in out[0]["content"]
    with pytest.raises(ValueError, match="usage: /env"):
        handle_prompt_workspace_commands("env", ["bad"], step_mod=step_mod, context=_ctx())


def test_prompt_workspace_shell_config_add_remove_reset_and_errors(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "normalize_shell_grants", lambda grants: tuple(grants))
    monkeypatch.setattr(step_mod, "parse_shell_grant", lambda s: type("P", (), {"raw": s})())
    cfg = OperatorConfig()
    out = handle_prompt_workspace_commands(
        "shell", ["config", "add", "jj"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert out[0]["config_update"]["shell"]["allowed_commands"]
    out = handle_prompt_workspace_commands(
        "shell", ["config", "remove", "jj"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert "config baseline" in out[0]["content"]
    out = handle_prompt_workspace_commands(
        "shell", ["config", "reset"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert "reset to defaults" in out[0]["content"]
    with pytest.raises(ValueError, match="usage:"):
        handle_prompt_workspace_commands(
            "shell", ["config", "add"], step_mod=step_mod, context=_ctx(config=cfg)
        )
    with pytest.raises(ValueError, match="bad grant"):
        monkeypatch.setattr(
            step_mod, "parse_shell_grant", lambda _s: (_ for _ in ()).throw(ValueError("bad grant"))
        )
        handle_prompt_workspace_commands(
            "shell", ["config", "add", "bad"], step_mod=step_mod, context=_ctx(config=cfg)
        )
    with pytest.raises(ValueError, match="usage:"):
        handle_prompt_workspace_commands(
            "shell", ["config", "wat", "x"], step_mod=step_mod, context=_ctx(config=cfg)
        )


def test_prompt_workspace_shell_list_and_reset(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod,
        "_resolve_shell_grants_with_sources",
        lambda _w, _c, _e=None: (("echo",), ("echo",), {"config": "default"}, (), ()),
    )
    monkeypatch.setattr(step_mod, "render_shell_policy_view", lambda *args: "policy-view")
    monkeypatch.setattr(
        step_mod, "resolve_effective_shell_allowed", lambda _w, _c, _e=None: ("echo",)
    )
    monkeypatch.setattr(step_mod, "parse_shell_grant", lambda s: type("P", (), {"raw": s})())
    out = handle_prompt_workspace_commands("shell", ["list"], step_mod=step_mod, context=_ctx())
    _assert_slash_result(out[0], "policy-view")
    out = handle_prompt_workspace_commands("shell", ["reset"], step_mod=step_mod, context=_ctx())
    assert "shell grants reset (scope=session)" in out[0]["content"]


def test_parse_scope_supports_explicit_scope_and_rejects_bad_shapes():
    assert _parse_scope(["add", "echo"]) == "session"
    assert _parse_scope(["add", "echo", "ls", "pwd"]) == "session"
    assert _parse_scope(["add", "echo", "--scope", "workspace"]) == "workspace"
    assert _parse_scope(["add", "echo", "ls", "pwd", "--scope", "workspace"]) == "workspace"
    with pytest.raises(ValueError, match="usage: /shell"):
        _parse_scope(["add", "echo", "--wat", "workspace"])
    with pytest.raises(ValueError, match="usage: /shell"):
        _parse_scope(["add", "echo", "--scope"])
    with pytest.raises(ValueError, match="usage: /shell"):
        _parse_scope(["add", "echo", "--scope", "workspace", "extra"])
    with pytest.raises(ValueError, match="invalid scope"):
        _parse_scope(["add", "echo", "--scope", "banana"])


def test_shell_runtime_mutation_multi_grant(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import toas.step as step_mod

    out = handle_prompt_workspace_commands(
        "shell", ["allow", "jj", "pytest", "uv"], step_mod=step_mod, context=_ctx()
    )
    assert "shell grants updated: add jj pytest uv (scope=session)" in out[0]["content"]
    assert "takes effect on the next step" in out[0]["content"]
    assert out[0]["policy_update"] == {
        "key": "shell.allowed",
        "scope": "session",
        "action": "add",
        "value": ("jj", "pytest", "uv"),
    }

    out_scoped = handle_prompt_workspace_commands(
        "shell", ["deny", "sed", "awk", "--scope", "workspace"], step_mod=step_mod, context=_ctx()
    )
    assert "scope=workspace" in out_scoped[0]["content"]
    assert "policy_update" not in out_scoped[0]
    from toas.config import config_from_discovered_paths

    config = config_from_discovered_paths(workdir=tmp_path)
    assert {"sed", "awk"}.isdisjoint(config.shell.allowed_commands)


def test_shell_reset_rejects_invalid_scope_shape(monkeypatch):
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /shell reset"):
        handle_prompt_workspace_commands(
            "shell", ["reset", "--wat", "session"], step_mod=step_mod, context=_ctx()
        )
    monkeypatch.setattr(
        step_mod, "parse_shell_grant", lambda _s: (_ for _ in ()).throw(ValueError("bad grant"))
    )
    with pytest.raises(ValueError, match="bad grant"):
        handle_prompt_workspace_commands(
            "shell", ["allow", "??"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage:"):
        handle_prompt_workspace_commands("shell", ["wat"], step_mod=step_mod, context=_ctx())


def test_shell_reset_accepts_explicit_scope(tmp_path, monkeypatch):
    import toas.step as step_mod

    monkeypatch.chdir(tmp_path)
    out = handle_prompt_workspace_commands(
        "shell",
        ["reset", "--scope", "workspace"],
        step_mod=step_mod,
        context=_ctx(),
    )[0]
    assert "shell grants reset in" in out["content"]
    assert "scope=workspace" in out["content"]
    assert "policy_update" not in out


def test_prompt_workspace_pwd_and_cd_usage_and_previous_dir_errors(tmp_path):
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /pwd"):
        handle_prompt_workspace_commands("pwd", ["extra"], step_mod=step_mod, context=_ctx())
    with pytest.raises(ValueError, match="usage: /cd <path>\\|\\-"):
        handle_prompt_workspace_commands("cd", [], step_mod=step_mod, context=_ctx())
    with pytest.raises(ValueError, match="no previous command cwd"):
        handle_prompt_workspace_commands(
            "cd", ["-"], step_mod=step_mod, context=_ctx(previous_command_cwd=None)
        )
    missing = tmp_path / "missing"
    with pytest.raises(ValueError, match="not a directory"):
        handle_prompt_workspace_commands(
            "cd", [str(missing)], step_mod=step_mod, context=_ctx(command_cwd=str(tmp_path))
        )
    out_pwd = handle_prompt_workspace_commands(
        "pwd", [], step_mod=step_mod, context=_ctx(command_cwd=str(tmp_path))
    )
    assert f"\n{tmp_path.resolve()}\n" in out_pwd[0]["content"]
    sub = tmp_path / "sub"
    sub.mkdir()
    out_cd = handle_prompt_workspace_commands(
        "cd",
        [str(sub)],
        step_mod=step_mod,
        context=_ctx(command_cwd=str(tmp_path), workspace_mode="unbounded"),
    )
    assert f"\n{sub.resolve()}\n" in out_cd[0]["content"]


def test_prompt_workspace_workspace_modes_and_abridge(monkeypatch, tmp_path):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod, "_render_workspace_commands", lambda mode, roots: f"{mode}:{len(roots)}"
    )
    monkeypatch.setattr(
        "toas.runtime.operator_command_transcript.compact_result_blocks",
        lambda transcript, threshold: ("x", [{"index": 1, "chars": 900}]),
    )
    cwd = tmp_path
    add_dir = tmp_path / "add"
    add_dir.mkdir()
    out = handle_prompt_workspace_commands(
        "workspace", [], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
    )
    _assert_slash_result(out[0], "strict:1")
    out = handle_prompt_workspace_commands(
        "workspace", ["add", str(add_dir)], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
    )
    assert "workspace_update" in out[0]
    out = handle_prompt_workspace_commands(
        "workspace", ["mode", "unbounded"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
    )
    assert out[0]["workspace_update"]["mode"] == "unbounded"
    out = handle_prompt_workspace_commands(
        "abridge",
        ["--dry-run", "--threshold", "10"],
        step_mod=step_mod,
        context=_ctx(transcript="t"),
    )
    assert "abridge dry-run" in out[0]["content"]


def test_prompt_workspace_abridge_noop_and_apply_branches(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(
        "toas.runtime.operator_command_transcript.compact_result_blocks",
        lambda transcript, threshold: (transcript, []),
    )
    out = handle_prompt_workspace_commands(
        "abridge", ["--dry-run"], step_mod=step_mod, context=_ctx(transcript="t")
    )
    assert "no RESULT blocks" in out[0]["content"]
    out = handle_prompt_workspace_commands(
        "abridge", [], step_mod=step_mod, context=_ctx(transcript="t")
    )
    assert "no RESULT blocks" in out[0]["content"]


def test_prompt_workspace_compact_guard_and_response_shape_errors():
    import toas.step as step_mod

    with pytest.raises(ValueError, match="mechanical options moved to /abridge"):
        handle_prompt_workspace_commands(
            "compact", ["--dry-run"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(RuntimeError, match="LLM generation is unavailable"):
        handle_prompt_workspace_commands("compact", [], step_mod=step_mod, context=_ctx())

    out = handle_prompt_workspace_commands(
        "compact",
        [],
        step_mod=step_mod,
        context=_ctx(generate=lambda _working: []),
    )
    assert (
        out[0]["content"]
        == "[ERROR] compact: invalid compaction response: expected one assistant message"
    )


def test_prompt_workspace_workspace_error_paths(tmp_path):
    import toas.step as step_mod
    from toas.runtime.operator_command_workspace import render_workspace_commands

    cwd = tmp_path
    rendered_ws = render_workspace_commands("strict", [str(cwd)])
    assert "/workspace mode strict" in rendered_ws
    with pytest.raises(ValueError, match="usage: /pwd"):
        handle_prompt_workspace_commands(
            "pwd", ["extra"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
        )
    with pytest.raises(ValueError, match="usage: /cd <path>\\|-"):
        handle_prompt_workspace_commands(
            "cd", ["a", "b"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
        )
    with pytest.raises(ValueError, match="usage: /workspace add <path>"):
        handle_prompt_workspace_commands(
            "workspace", ["add"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
        )
    with pytest.raises(ValueError, match="not a directory"):
        handle_prompt_workspace_commands(
            "workspace", ["add", "missing"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
        )
    with pytest.raises(ValueError, match="usage: /workspace remove <path>"):
        handle_prompt_workspace_commands(
            "workspace", ["remove"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
        )
    with pytest.raises(ValueError, match="usage: /workspace reset"):
        handle_prompt_workspace_commands(
            "workspace", ["reset", "extra"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
        )
    with pytest.raises(ValueError, match="usage: /workspace mode strict\\|unbounded"):
        handle_prompt_workspace_commands(
            "workspace", ["mode", "weird"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
        )
    with pytest.raises(ValueError, match="usage: /workspace \\[add\\|remove\\|reset\\|mode\\]"):
        handle_prompt_workspace_commands(
            "workspace", ["wat"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
        )


def test_prompt_workspace_workspace_remove_empty_and_reset_paths(tmp_path):
    import toas.step as step_mod

    cwd = tmp_path
    other = tmp_path / "other"
    other.mkdir()
    out = handle_prompt_workspace_commands(
        "workspace",
        ["remove", str(other)],
        step_mod=step_mod,
        context=_ctx(command_cwd=str(cwd), workspace_roots=[str(other.resolve())]),
    )
    assert out[0]["workspace_update"]["roots"]
    out = handle_prompt_workspace_commands(
        "workspace", ["reset"], step_mod=step_mod, context=_ctx(command_cwd=str(cwd))
    )
    assert out[0]["workspace_update"]["mode"] == "strict"


def test_prompt_workspace_session_show_slot_name_path():
    import toas.step as step_mod

    out = handle_prompt_workspace_commands("session", ["show"], step_mod=step_mod, context=_ctx())
    assert "session transcript path: .toas/session.md" in out[0]["content"]
    out = handle_prompt_workspace_commands(
        "session", ["slot", "2"], step_mod=step_mod, context=_ctx()
    )
    assert out[0]["config_update"]["session"]["transcript_path"] == ".toas/session2.md"
    out = handle_prompt_workspace_commands(
        "session", ["name", "triage-1"], step_mod=step_mod, context=_ctx()
    )
    assert out[0]["config_update"]["session"]["transcript_path"] == ".toas/session-triage-1.md"
    out = handle_prompt_workspace_commands(
        "session", ["path", ".toas/custom.md"], step_mod=step_mod, context=_ctx()
    )
    assert out[0]["config_update"]["session"]["transcript_path"] == ".toas/custom.md"
    with pytest.raises(ValueError, match="usage: /session"):
        handle_prompt_workspace_commands("session", ["slot"], step_mod=step_mod, context=_ctx())
    with pytest.raises(ValueError, match="integer >= 1"):
        handle_prompt_workspace_commands(
            "session", ["slot", "0"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="name must match"):
        handle_prompt_workspace_commands(
            "session", ["name", "bad/name"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="path must be non-empty"):
        handle_prompt_workspace_commands(
            "session", ["path", "   "], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /session"):
        handle_prompt_workspace_commands("session", ["wat"], step_mod=step_mod, context=_ctx())


def test_prompt_workspace_session_additional_error_paths():
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /session"):
        handle_prompt_workspace_commands(
            "session", ["show", "extra"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="slot must be integer >= 1"):
        handle_prompt_workspace_commands(
            "session", ["slot", "nope"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /session"):
        handle_prompt_workspace_commands("session", ["name"], step_mod=step_mod, context=_ctx())
    with pytest.raises(ValueError, match="usage: /session"):
        handle_prompt_workspace_commands("session", ["path"], step_mod=step_mod, context=_ctx())


def test_prompt_workspace_coordination_declare_and_show():
    import toas.step as step_mod

    out = handle_prompt_workspace_commands(
        "coordination",
        [
            "declare",
            "repair",
            "verify",
            "docs",
            "reached_barrier",
            "green",
            "--evidence",
            "report.md",
            "--evidence",
            "session.md#verify",
            "--cohort",
            "clean",
        ],
        step_mod=step_mod,
        context=_ctx(),
    )
    update = out[0]["coordination_state_update"]
    assert update["status"] == "reached_barrier"
    shown = handle_prompt_workspace_commands(
        "coordination",
        ["show"],
        step_mod=step_mod,
        context=_ctx(events=[{"kind": "coordination_state", "payload": update}]),
    )
    assert (
        "repair/verify docs [reached_barrier] cohort=clean: green\n  evidence: report.md\n  evidence: session.md#verify"
        in shown[0]["content"]
    )


def test_prompt_workspace_coordination_rejects_missing_status_evidence():
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /coordination"):
        handle_prompt_workspace_commands(
            "coordination",
            ["declare", "repair", "verify", "docs", "blocked", "wait"],
            step_mod=step_mod,
            context=_ctx(),
        )


def test_prompt_workspace_coordination_flags_filters_and_supersedes():
    import toas.step as step_mod

    first = {
        "id": "cs-1",
        "procedure_id": "repair",
        "step_id": "verify",
        "subject_surface_id": "docs",
        "status": "in_progress",
        "summary": "checking",
    }
    context = _ctx(events=[{"kind": "coordination_state", "payload": first}])
    second = handle_prompt_workspace_commands(
        "coordination",
        [
            "declare",
            "repair",
            "verify",
            "docs",
            "blocked",
            "waiting",
            "--needs",
            "fixture",
            "--blocked-by",
            "owner",
        ],
        step_mod=step_mod,
        context=context,
    )[0]["coordination_state_update"]
    assert second["supersedes"] == "cs-1"
    off_track = handle_prompt_workspace_commands(
        "coordination",
        ["declare", "repair", "verify", "api", "off_track", "broken", "--exception", "mismatch"],
        step_mod=step_mod,
        context=_ctx(),
    )[0]["coordination_state_update"]
    shown = handle_prompt_workspace_commands(
        "coordination",
        ["show", "repair"],
        step_mod=step_mod,
        context=_ctx(
            events=[
                {"kind": "coordination_state", "payload": second},
                {"kind": "coordination_state", "payload": off_track},
            ]
        ),
    )
    assert (
        "repair/verify docs [blocked] exception: waiting\n  needs: fixture\n  blocked by: owner"
        in shown[0]["content"]
    )
    assert "repair/verify api [off_track] exception: broken" in shown[0]["content"]
    assert (
        "coordination: (none)"
        in handle_prompt_workspace_commands(
            "coordination",
            ["show", "other"],
            step_mod=step_mod,
            context=_ctx(events=[{"kind": "coordination_state", "payload": second}]),
        )[0]["content"]
    )
    for args in (
        ["show", "p", "extra"],
        ["declare"],
        ["declare", " ", "s", "x", "in_progress", "ok"],
        ["declare", "p", "s", "x", "in_progress", "ok", "--wat", "x"],
        ["declare", "p", "s", "x", "in_progress", "ok", "--cohort", ""],
    ):
        with pytest.raises(ValueError, match="usage: /coordination"):
            handle_prompt_workspace_commands(
                "coordination", args, step_mod=step_mod, context=_ctx()
            )


def test_prompt_workspace_lens_list_set_remove_reset():
    import toas.step as step_mod

    context = _ctx(
        events=[
            {
                "kind": "lens_artifact",
                "payload": {
                    "action": "set",
                    "title": "repo-state",
                    "distillation": "tests green",
                    "source_pointers": ["n1", "n2"],
                    "use_when": "planning",
                },
            }
        ]
    )
    out = handle_prompt_workspace_commands("lens", ["list"], step_mod=step_mod, context=context)
    assert "lens artifacts:" in out[0]["content"]
    assert "repo-state" in out[0]["content"]

    out = handle_prompt_workspace_commands(
        "lens",
        ["set", "goal", "ship-next-slice", "n3,n4", "handoff"],
        step_mod=step_mod,
        context=_ctx(
            events=[
                {"id": "n3", "role": "user", "content": "a", "metadata": {}},
                {"id": "n4", "role": "assistant", "content": "b", "metadata": {}},
            ]
        ),
    )
    assert out[0]["lens_update"]["action"] == "set"
    assert out[0]["lens_update"]["source_pointers"] == ["n3", "n4"]

    out = handle_prompt_workspace_commands(
        "lens", ["remove", "goal"], step_mod=step_mod, context=_ctx()
    )
    assert out[0]["lens_update"] == {"action": "remove", "title": "goal"}

    out = handle_prompt_workspace_commands("lens", ["reset"], step_mod=step_mod, context=_ctx())
    assert out[0]["lens_update"] == {"action": "reset"}

    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["set", "only-title"], step_mod=step_mod, context=_ctx()
        )


def test_prompt_workspace_lens_set_supports_flag_form_and_multiline_fence():
    import toas.step as step_mod

    out = handle_prompt_workspace_commands(
        "lens",
        ["set", "--title", "goal", "--source", "n3,n4", "--distillation", "ship-next"],
        step_mod=step_mod,
        context=_ctx(
            events=[
                {"id": "n3", "role": "user", "content": "a", "metadata": {}},
                {"id": "n4", "role": "assistant", "content": "b", "metadata": {}},
            ]
        ),
    )
    assert out[0]["lens_update"]["title"] == "goal"
    assert out[0]["lens_update"]["distillation"] == "ship-next"
    assert out[0]["lens_update"]["source_pointers"] == ["n3", "n4"]

    frontier = {
        "role": "user",
        "content": "```lens\nline one\nline two\n```\n/lens set --title summary --source n9 --use-when planning",
    }
    out = handle_prompt_workspace_commands(
        "lens",
        ["set", "--title", "summary", "--source", "n9", "--use-when", "planning"],
        step_mod=step_mod,
        context=_ctx(
            events=[{"id": "n9", "role": "assistant", "content": "c", "metadata": {}}],
            working=[frontier],
        ),
    )
    assert out[0]["lens_update"]["title"] == "summary"
    assert out[0]["lens_update"]["distillation"] == "line one\nline two"
    assert out[0]["lens_update"]["source_pointers"] == ["n9"]
    assert out[0]["lens_update"]["use_when"] == "planning"
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["set", "--title", "x", "--bad"], step_mod=step_mod, context=_ctx()
        )


def test_prompt_workspace_lens_set_validates_source_ids_and_duplicate_title_note():
    import toas.step as step_mod

    context = _ctx(
        events=[
            {"id": "n1", "role": "user", "content": "u", "metadata": {}},
            {
                "kind": "lens_artifact",
                "payload": {
                    "action": "set",
                    "title": "goal",
                    "distillation": "old",
                    "source_pointers": ["n1"],
                    "use_when": "planning",
                },
            },
        ]
    )
    out = handle_prompt_workspace_commands(
        "lens",
        ["set", "--title", "goal", "--source", "n1", "--distillation", "new"],
        step_mod=step_mod,
        context=context,
    )
    assert "replacing existing title" in out[0]["content"]

    with pytest.raises(ValueError, match="unknown source pointer ids: n404"):
        handle_prompt_workspace_commands(
            "lens",
            ["set", "--title", "goal2", "--source", "n404", "--distillation", "x"],
            step_mod=step_mod,
            context=context,
        )


def test_prompt_workspace_lens_set_flag_value_usage_errors():
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["set", "--title"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["set", "--distillation"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["set", "--source"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["set", "--use-when"], step_mod=step_mod, context=_ctx()
        )


def test_prompt_workspace_lens_set_requires_title_distillation_and_sources():
    import toas.step as step_mod

    # empty source list
    with pytest.raises(ValueError, match="source_ids_csv must include at least one message id"):
        handle_prompt_workspace_commands(
            "lens",
            ["set", "--title", "goal", "--distillation", "d", "--source", " , "],
            step_mod=step_mod,
            context=_ctx(events=[{"id": "n1", "role": "user", "content": "u", "metadata": {}}]),
        )
    # title/distillation required in positional path
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["set", "goal", "", "n1"], step_mod=step_mod, context=_ctx()
        )


def test_prompt_workspace_lens_doctor_usage_and_unknown_subcommand():
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["doctor", "extra"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands("lens", ["wat"], step_mod=step_mod, context=_ctx())


def test_prompt_workspace_lens_remove_and_reset_usage_errors():
    import toas.step as step_mod

    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands("lens", ["remove"], step_mod=step_mod, context=_ctx())
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["remove", "   "], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["reset", "extra"], step_mod=step_mod, context=_ctx()
        )


def test_prompt_workspace_lens_list_empty_and_distillation_fallback_to_blank():
    import toas.step as step_mod

    out = handle_prompt_workspace_commands(
        "lens", ["list"], step_mod=step_mod, context=_ctx(events=[])
    )
    assert "lens artifacts: (none)" in out[0]["content"]
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens",
            ["set", "--title", "goal", "--source", "n1"],
            step_mod=step_mod,
            context=_ctx(
                events=[{"id": "n1", "role": "user", "content": "u", "metadata": {}}],
                working=[{"role": "assistant", "content": "no fence"}],
            ),
        )


def test_parse_abridge_args_invalid_threshold_value():
    with pytest.raises(ValueError, match="usage: /abridge"):
        _parse_abridge_args(["--threshold", "abc"])
    with pytest.raises(ValueError, match="usage: /abridge"):
        _parse_abridge_args(["--wat"])


def test_prompt_workspace_lens_packet_shows_summary_and_quality():
    import toas.step as step_mod

    context = _ctx(
        events=[
            {"id": "n1", "role": "user", "content": "goal line", "metadata": {}},
            {
                "kind": "lens_artifact",
                "payload": {
                    "action": "set",
                    "title": "repo-state",
                    "distillation": "tests green",
                    "source_pointers": ["n1"],
                    "use_when": "planning",
                },
            },
        ],
        working=[{"id": "n1", "role": "user", "content": "goal line"}],
    )
    out = handle_prompt_workspace_commands("lens", ["packet"], step_mod=step_mod, context=context)
    content = out[0]["content"]
    assert content.startswith("lens packet summary:")
    assert "- goal_cue: goal line" in content
    assert "- artifact_count: 1" in content
    assert "repo-state" in content
    assert "- quality: pass" in content

    bad_context = _ctx(
        events=[
            {
                "kind": "lens_artifact",
                "payload": {
                    "action": "set",
                    "title": "repo-state",
                    "distillation": "tests green",
                    "source_pointers": ["n-missing"],
                    "use_when": "planning",
                },
            }
        ],
        working=[{"role": "user", "content": "goal line"}],
    )
    out = handle_prompt_workspace_commands(
        "lens", ["packet"], step_mod=step_mod, context=bad_context
    )
    assert "- quality: fail (staleness)" in out[0]["content"]
    assert "n-missing" in out[0]["content"]


def test_prompt_workspace_lens_packet_folded_and_expand_modes():
    import toas.step as step_mod

    context = _ctx(
        events=[
            {"id": "n1", "role": "user", "content": "goal line", "metadata": {}},
            {
                "kind": "lens_artifact",
                "payload": {
                    "action": "set",
                    "title": "repo-state",
                    "distillation": "tests green",
                    "source_pointers": ["n1", "n2", "n3"],
                    "use_when": "planning",
                },
            },
        ],
        working=[{"id": "n1", "role": "user", "content": "goal line"}],
    )
    folded = handle_prompt_workspace_commands(
        "lens", ["packet", "--folded"], step_mod=step_mod, context=context
    )
    folded_content = folded[0]["content"]
    assert folded_content.startswith("lens folded outline:")
    assert "[hidden_refs=2]" in folded_content

    expanded = handle_prompt_workspace_commands(
        "lens",
        ["packet", "--expand", "n2,n3"],
        step_mod=step_mod,
        context=context,
    )
    expanded_content = expanded[0]["content"]
    assert "- expanded_refs: n2,n3" in expanded_content
    assert "[expand=explicit_ref]" in expanded_content

    auto = handle_prompt_workspace_commands(
        "lens",
        ["packet", "--mode", "auto_frontier"],
        step_mod=step_mod,
        context=context,
    )
    auto_content = auto[0]["content"]
    assert auto_content.startswith("lens folded outline:")
    assert "expansion_reasons: frontier_ref:1" in auto_content


def test_prompt_workspace_lens_packet_folded_usage_errors():
    import toas.step as step_mod

    context = _ctx(
        events=[{"id": "n1", "role": "user", "content": "goal line", "metadata": {}}],
        working=[{"id": "n1", "role": "user", "content": "goal line"}],
    )
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["packet", "--expand"], step_mod=step_mod, context=context
        )

    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["packet", "--nope"], step_mod=step_mod, context=context
        )

    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["packet", "--mode", "bad"], step_mod=step_mod, context=context
        )


def test_prompt_workspace_lens_packet_more_usage_errors():
    import toas.step as step_mod

    context = _ctx()
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["packet", "--mode"], step_mod=step_mod, context=context
        )
    with pytest.raises(ValueError, match="usage: /lens"):
        handle_prompt_workspace_commands(
            "lens", ["packet", "--expand"], step_mod=step_mod, context=context
        )


def test_parse_lens_packet_args_modes_and_auto_fold():
    usage = "usage: /lens ..."
    folded, expanded_refs, mode = _parse_lens_packet_args(["--mode", "auto_frontier"], usage=usage)
    assert (folded, expanded_refs, mode) == (True, set(), "auto_frontier")

    folded, expanded_refs, mode = _parse_lens_packet_args(["--expand", "n1,n2"], usage=usage)
    assert folded is True
    assert expanded_refs == {"n1", "n2"}
    assert mode == "manual"

    with pytest.raises(ValueError, match="usage: /lens"):
        _parse_lens_packet_args(["--mode"], usage=usage)


def test_lens_packet_summary_and_doctor_suggestion_helpers():
    packet = type(
        "Packet",
        (),
        {
            "goal_cue": "g",
            "messages": [{"role": "user", "content": "x"}],
            "artifacts": (),
        },
    )()
    summary = _render_lens_packet_summary(packet, None)
    assert summary.startswith("lens packet summary:")
    assert "- quality: pass" in summary
    assert _lens_doctor_suggestions("unknown") == ["/lens packet", "/lens list"]


def test_lens_set_helper_frontier_and_source_validation():
    assert _frontier_user_content([]) == ""
    assert _frontier_user_content([{"role": "assistant", "content": "x"}]) == ""
    assert _frontier_user_content([{"role": "user", "content": "x"}]) == "x"
    with pytest.raises(ValueError, match="unknown source pointer ids: n9"):
        _validate_lens_source_ids(["n1", "n9"], known_message_ids={"n1", "n2"})


def test_lens_set_parser_helpers():
    usage = "usage: /lens ..."
    assert (
        _extract_lens_fenced_distillation("x\n```text\nline one\nline two\n```\ny")
        == "line one\nline two"
    )
    assert _extract_lens_fenced_distillation("no fence") is None
    assert _parse_lens_source_ids("n1, n2,,n3") == ["n1", "n2", "n3"]

    title, distillation, source_ids, use_when = _parse_lens_set_args(
        ["goal", "ship", "n1,n2", "handoff"],
        frontier_content="",
        usage=usage,
    )
    assert (title, distillation, source_ids, use_when) == ("goal", "ship", ["n1", "n2"], "handoff")

    title, distillation, source_ids, use_when = _parse_lens_set_args(
        ["--title", "summary", "--source", "n9", "--use-when", "planning"],
        frontier_content="```lens\nfrom fence\n```",
        usage=usage,
    )
    assert (title, distillation, source_ids, use_when) == (
        "summary",
        "from fence",
        ["n9"],
        "planning",
    )

    with pytest.raises(ValueError, match="usage: /lens"):
        _parse_lens_set_args(["--title"], frontier_content="", usage=usage)


def test_prompt_workspace_lens_doctor_reports_recovery_commands():
    import toas.step as step_mod

    good = _ctx(
        events=[{"id": "n1", "role": "user", "content": "x", "metadata": {}}],
        working=[{"role": "user", "content": "goal"}],
    )
    out = handle_prompt_workspace_commands("lens", ["doctor"], step_mod=step_mod, context=good)
    _assert_slash_result(out[0], "lens doctor: no quality-gate issues detected")

    bad = _ctx(
        events=[
            {
                "kind": "lens_artifact",
                "payload": {
                    "action": "set",
                    "title": "repo-state",
                    "distillation": "tests green",
                    "source_pointers": ["n-stale"],
                    "use_when": "planning",
                },
            }
        ],
        working=[{"role": "user", "content": "goal"}],
    )
    out = handle_prompt_workspace_commands("lens", ["doctor"], step_mod=step_mod, context=bad)
    content = out[0]["content"]
    assert "lens doctor: quality failure (staleness)" in content
    assert "n-stale" in content
    assert "/lens remove <title>" in content


def test_prompt_workspace_helper_abridge_parse_and_cd_target(tmp_path):
    dry_run, threshold = _parse_abridge_args(["--dry-run", "--threshold", "12"])
    assert (dry_run, threshold) == (True, 12)
    with pytest.raises(ValueError, match="usage: /abridge"):
        _parse_abridge_args(["--threshold"])
    with pytest.raises(ValueError, match="threshold must be >= 0"):
        _parse_abridge_args(["--threshold", "-1"])

    prev = tmp_path / "prev"
    prev.mkdir()
    context = _ctx(command_cwd=str(tmp_path), previous_command_cwd=str(prev))
    assert _resolve_cd_target("-", context=context) == prev.resolve()
    rel = _resolve_cd_target("x", context=context)
    assert rel == (tmp_path / "x").resolve()


def test_extract_handler_errors_and_adopt(monkeypatch):
    import toas.step as step_mod

    with pytest.raises(ValueError, match="no prior assistant message"):
        handle_extract_replay_commands(
            "extract",
            [],
            step_mod=step_mod,
            context=_ctx(working=[{"role": "user", "content": "x"}]),
        )

    monkeypatch.setattr(
        step_mod, "_extract_frontier_assistant_candidates", lambda _c, **_kwargs: ([], ["1. bad"])
    )
    with pytest.raises(ValueError, match="skipped callable-looking blocks"):
        handle_extract_replay_commands(
            "extract",
            [],
            step_mod=step_mod,
            context=_ctx(
                working=[
                    {"role": "assistant", "content": "a"},
                    {"role": "user", "content": "/extract"},
                ]
            ),
        )

    monkeypatch.setattr(
        step_mod,
        "_extract_frontier_assistant_candidates",
        lambda _c, **_kwargs: ([{"kind": "tool_plan", "preview": "p", "adopt": "a"}], []),
    )
    out = handle_extract_replay_commands(
        "extract",
        ["1"],
        step_mod=step_mod,
        context=_ctx(
            working=[
                {"role": "assistant", "content": "a"},
                {"role": "user", "content": "/extract 1"},
            ]
        ),
    )
    assert out[0]["role"] == "user"
    with pytest.raises(ValueError, match="index out of range"):
        handle_extract_replay_commands(
            "extract",
            ["9"],
            step_mod=step_mod,
            context=_ctx(
                working=[
                    {"role": "assistant", "content": "a"},
                    {"role": "user", "content": "/extract 9"},
                ]
            ),
        )


def test_replay_errors_and_force_path(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod, "extract_plan_with_status", lambda _c, yaml_position="any": (None, False)
    )
    monkeypatch.setattr(step_mod, "_extract_loose_command", lambda _c: ("echo hi", False))
    monkeypatch.setattr(step_mod, "shlex", shlex)
    monkeypatch.setattr(step_mod, "_as_nodes", lambda nodes: nodes)

    working = [
        {"role": "assistant", "content": "$ echo hi"},
        {"role": "user", "content": "/replay"},
    ]
    out = handle_extract_replay_commands(
        "replay",
        ["--index", "1", "--force"],
        step_mod=step_mod,
        context=_ctx(
            working=working,
            already_executed_indices={1},
            execute=lambda _w, _p: [{"role": "result", "content": "ok"}],
        ),
    )
    assert out[0]["replay_execution"]["target_message_index"] == 1

    with pytest.raises(ValueError, match="usage: /replay"):
        handle_extract_replay_commands(
            "replay", ["--index"], step_mod=step_mod, context=_ctx(working=working)
        )
    with pytest.raises(ValueError, match="index out of range"):
        handle_extract_replay_commands(
            "replay", ["--index", "9"], step_mod=step_mod, context=_ctx(working=working)
        )


def test_extract_replay_helper_parsers():
    assert _parse_extract_selection([]) == (None, False, None)
    assert _parse_extract_selection(["2"]) == (2, False, None)
    assert _parse_extract_selection(["d2"]) == (2, False, None)
    assert _parse_extract_selection(["#d2"]) == (2, False, None)
    assert _parse_extract_selection(["--verbose"]) == (None, True, None)
    assert _parse_extract_selection(["--verbose", "2"]) == (2, True, None)
    assert _parse_extract_selection(["--shape", "yaml"]) == (None, False, "yaml")
    assert _parse_extract_selection(["--shape", "shell", "2"]) == (2, False, "shell")
    with pytest.raises(ValueError, match="usage: /extract"):
        _parse_extract_selection(["a"])
    with pytest.raises(ValueError, match="usage: /extract"):
        _parse_extract_selection(["1", "2"])
    with pytest.raises(ValueError, match="usage: /extract"):
        _parse_extract_selection(["--shape"])
    with pytest.raises(ValueError, match="usage: /extract"):
        _parse_extract_selection(["--shape", "bad"])

    assert _parse_salvage_source_token("#s2") == 2
    for invalid in ("s2", "#s0", "#d2"):
        with pytest.raises(ValueError, match="usage: /extract --salvage-indent"):
            _parse_salvage_source_token(invalid)

    assert _parse_coalesce_source_token("#c2") == 2
    for invalid in ("c2", "#c0", "#d2"):
        with pytest.raises(ValueError, match="usage: /extract --coalesce"):
            _parse_coalesce_source_token(invalid)

    assert _parse_replay_args(["--dry-run", "--index", "3", "--force"]) == (True, True, 3, None)
    assert _parse_replay_args(["--index", "r3"]) == (False, False, 3, None)
    assert _parse_replay_args(["--index", "#r3"]) == (False, False, 3, None)
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_args(["--index"])
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_args(["--index", "r"])
    assert _parse_replay_args(["--resume", "q2"]) == (False, False, None, ("resume", "q2"))
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_args(["--index", "1", "--resume", "q2"])


def test_yaml_literal_salvage_helpers_reject_non_callable_sources_and_repair_multiple_owners():
    assert _validated_plan_from_yaml("[") is None
    assert _validated_plan_from_yaml("not a plan") is None
    assert _validated_plan_from_yaml("- tool_name: unknown\n  args: {}\n") is None

    assert _repair_unindented_yaml_literal("search_block: |\nnext: [\n") is None
    assert (
        _repair_unindented_yaml_literal(
            "- tool_name: replace_block\n  args:\n    search_block: |\n      old\n    broken: [\n"
        )
        is None
    )
    repaired = _repair_unindented_yaml_literal(
        "- tool_name: replace_block\n"
        "  args:\n"
        "    path: note.txt\n"
        "    search_block: |\n"
        "old\n"
        "    replacement_block: |\n"
        "new\n"
    )
    assert repaired == (
        "- tool_name: replace_block\n"
        "  args:\n"
        "    path: note.txt\n"
        "    search_block: |\n"
        "      old\n"
        "    replacement_block: |\n"
        "      new\n",
        ("search_block", "replacement_block"),
    )
    assert (
        _repair_unindented_yaml_literal(
            "- tool_name: replace_block\n"
            "  args:\n"
            "    path: note.txt\n"
            "    search_block: |\n"
            "old\n"
            "    text: |\n"
            "unindented unsupported literal\n"
        )
        is None
    )


def test_coalescing_helper_ends_a_run_at_a_non_single_operation_fence():
    sources = _coalescible_yaml_sources(
        "```yaml\n"
        "- tool_name: echo\n"
        "  args:\n"
        "    text: alpha\n"
        "```\n"
        "```yaml\n"
        "- tool_name: echo\n"
        "  args:\n"
        "    text: beta\n"
        "```\n"
        "```yaml\n"
        "- tool_name: echo\n"
        "  args:\n"
        "    text: gamma\n"
        "- tool_name: echo\n"
        "  args:\n"
        "    text: delta\n"
        "```"
    )

    assert sources == [
        {
            "index": 1,
            "count": 2,
            "plan": [
                {"tool_name": "echo", "args": {"text": "alpha"}},
                {"tool_name": "echo", "args": {"text": "beta"}},
            ],
        }
    ]


def test_queue_parser_defaults_and_variants():
    context = _ctx(
        events=[{"kind": "execution_queue", "payload": {"id": "q7", "status": "blocked"}}]
    )
    assert _parse_queue_args([], context=context) == ("approve", "q7")
    assert _parse_queue_args(["resume"], context=context) == ("resume", "q7")
    assert _parse_queue_args(["q7"], context=context) == ("approve", "q7")
    assert _parse_queue_args(["q7", "skip"], context=context) == ("skip", "q7")
    assert _parse_queue_args(["cancel", "q7"], context=context) == ("cancel", "q7")


def test_queue_parser_errors_for_ambiguous_or_invalid_inputs():
    with pytest.raises(ValueError, match="no active replay queue"):
        _parse_queue_args([], context=_ctx(events=[]))
    with pytest.raises(ValueError, match="multiple active replay queues"):
        _parse_queue_args(
            [],
            context=_ctx(
                events=[
                    {"kind": "execution_queue", "payload": {"id": "q1", "status": "blocked"}},
                    {"kind": "execution_queue", "payload": {"id": "q2", "status": "running"}},
                ]
            ),
        )
    with pytest.raises(ValueError, match="usage: /queue"):
        _parse_queue_args(["bogus"], context=_ctx(events=[]))


def test_queue_payload_iterator_filters_non_queue_records():
    context = _ctx(
        events=[
            {"kind": "message", "payload": {"id": "n1"}},
            {"kind": "execution_queue", "payload": {"id": "q1", "status": "blocked"}},
            {"kind": "execution_queue", "payload": "bad"},
            {"kind": "execution_queue", "payload": {"id": "q2", "status": "running"}},
        ]
    )
    payloads = list(_iter_queue_payloads(context=context))
    assert payloads == [{"id": "q1", "status": "blocked"}, {"id": "q2", "status": "running"}]


def test_config_show_sources_and_secret_usage(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "flatten_config", lambda _c: {"llm.model": "x"})
    out = handle_config_help_commands(
        "config",
        ["show", "--sources"],
        step_mod=step_mod,
        context=_ctx(config_sources={"llm.model": "env"}),
    )
    assert "[source=env]" in out[0]["content"]
    with pytest.raises(ValueError, match="usage: /config secret"):
        handle_config_help_commands(
            "config", ["secret", "set", "llm_api_key"], step_mod=step_mod, context=_ctx()
        )


def test_config_set_unset_restore_load_save_backend(monkeypatch, tmp_path):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod,
        "valid_config_keys",
        lambda: ["llm.model", "generation.thinking_mode", "generation.transport_mode"],
    )
    monkeypatch.setattr(step_mod, "apply_dotted_override", lambda _c, _k, _v: OperatorConfig())
    monkeypatch.setattr(step_mod, "config_value_choices", lambda _k: ("enabled", "disabled"))
    monkeypatch.setattr(
        step_mod,
        "flatten_config",
        lambda _c: {"llm.model": "m", "generation.thinking_mode": "disabled"},
    )
    monkeypatch.setattr(step_mod, "load_file_config", lambda _p: {"llm": {"model": "m"}})
    monkeypatch.setattr(
        step_mod.Settings,
        "from_env",
        classmethod(lambda cls: type("S", (), {"llm_base_url": "u", "llm_model": "m"})()),
    )
    cfg = OperatorConfig()

    out = handle_config_help_commands(
        "config", ["set", "llm.model", "q"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert out[0]["policy_update"] == {
        "key": "llm.model",
        "scope": "session",
        "action": "set",
        "value": "m",
    }
    out = handle_config_help_commands(
        "config",
        ["values", "generation.thinking_mode"],
        step_mod=step_mod,
        context=_ctx(config=cfg),
    )
    assert "allowed values" in out[0]["content"]
    out = handle_config_help_commands(
        "config", ["unset", "llm.model"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert out[0]["policy_update"] == {"key": "llm.model", "scope": "session", "action": "unset"}
    out = handle_config_help_commands(
        "config", ["restore"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert out[0]["policy_update"] == {"key": "*", "scope": "session", "action": "restore"}

    cfg_path = tmp_path / "toas.toml"
    cfg_path.write_text("x=1", encoding="utf-8")
    out = handle_config_help_commands(
        "config",
        ["load", str(cfg_path)],
        step_mod=step_mod,
        context=_ctx(config=cfg, command_cwd=str(tmp_path)),
    )
    assert out[0]["config_update"]
    out = handle_config_help_commands(
        "config", ["save", "out.toml"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert out[0]["config_save"]["path"] == "out.toml"

    out = handle_config_help_commands(
        "config", ["endpoint", "add", "b1", "http://x"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert out[0]["config_update"]["llm"]["endpoints"]["b1"]["__op__"] == "replace"
    cfg_with_backend = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="b1", base_url="http://x"),))
    )
    out = handle_config_help_commands(
        "config",
        ["endpoint", "set", "b1.default_model", "m2"],
        step_mod=step_mod,
        context=_ctx(config=cfg_with_backend),
    )
    assert "updated endpoint" in out[0]["content"]
    out = handle_config_help_commands(
        "config",
        ["endpoint", "capture", "b2"],
        step_mod=step_mod,
        context=_ctx(config=cfg_with_backend),
    )
    assert "captured endpoint b2" in out[0]["content"]


def test_config_target_authoring_lists_and_emits_structured_updates():
    import toas.step as step_mod

    empty = handle_config_help_commands(
        "config", ["target", "list"], step_mod=step_mod, context=_ctx()
    )
    assert empty[0]["content"] == "no configured model targets"

    cfg = OperatorConfig(llm=LLMPolicy(targets=(TargetCatalogEntry(id="local"),)))
    listed = handle_config_help_commands(
        "config", ["target", "list"], step_mod=step_mod, context=_ctx(config=cfg)
    )
    assert "local: endpoint=(default), model=(inferred)" in listed[0]["content"]

    added = handle_config_help_commands(
        "config",
        ["target", "add", "remote", "openai", "gpt-5.6-sol"],
        step_mod=step_mod,
        context=_ctx(
            config=OperatorConfig(
                llm=LLMPolicy(
                    endpoints=(EndpointCatalogEntry(id="openai", base_url="http://openai"),)
                )
            )
        ),
    )[0]
    assert added["config_update"] == {
        "llm": {"targets": {"remote": {"endpoint": "openai", "model": "gpt-5.6-sol"}}}
    }

    endpoint_cfg = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="local",
                    base_url="http://localhost",
                    models=("qwen3.6", "llama/3", "qwen3.6"),
                ),
            ),
            targets=(TargetCatalogEntry(id="local-qwen3.6", endpoint="local", model="qwen3.6"),),
        )
    )
    derived_new = handle_config_help_commands(
        "config",
        ["target", "add", "local", "new/model"],
        step_mod=step_mod,
        context=_ctx(config=OperatorConfig(llm=LLMPolicy(endpoints=endpoint_cfg.llm.endpoints))),
    )[0]
    assert derived_new["config_update"] == {
        "llm": {"targets": {"local-model": {"endpoint": "local", "model": "new/model"}}}
    }
    with pytest.raises(ValueError, match="already exists: local-qwen3.6"):
        handle_config_help_commands(
            "config",
            ["target", "add", "local", "qwen3.6"],
            step_mod=step_mod,
            context=_ctx(config=endpoint_cfg),
        )
    with pytest.raises(ValueError, match="already exists: local"):
        handle_config_help_commands(
            "config",
            ["target", "add", "local", "openai", "qwen3.6"],
            step_mod=step_mod,
            context=_ctx(config=cfg),
        )
    with pytest.raises(ValueError, match="unknown endpoint: unknown_ep"):
        handle_config_help_commands(
            "config",
            ["target", "add", "newtarget", "unknown_ep", "m1"],
            step_mod=step_mod,
            context=_ctx(config=cfg),
        )
    preview = handle_config_help_commands(
        "config",
        ["target", "add", "--all-known", "local", "--preview"],
        step_mod=step_mod,
        context=_ctx(config=endpoint_cfg),
    )[0]
    assert "planned model targets for endpoint local" in preview["content"]
    assert "local-3" in preview["content"]
    assert "config_update" not in preview

    bulk = handle_config_help_commands(
        "config",
        ["target", "add", "--all-known", "local"],
        step_mod=step_mod,
        context=_ctx(config=endpoint_cfg),
    )[0]
    assert bulk["config_update"] == {
        "llm": {"targets": {"local-3": {"endpoint": "local", "model": "llama/3"}}}
    }
    no_new = handle_config_help_commands(
        "config",
        ["target", "add", "--all-known", "local"],
        step_mod=step_mod,
        context=_ctx(
            config=OperatorConfig(
                llm=LLMPolicy(
                    endpoints=endpoint_cfg.llm.endpoints,
                    targets=endpoint_cfg.llm.targets
                    + (TargetCatalogEntry(id="local-3", endpoint="local", model="llama/3"),),
                )
            )
        ),
    )[0]
    assert "(no new targets)" in no_new["content"]

    with pytest.raises(ValueError, match="unknown endpoint: missing"):
        handle_config_help_commands(
            "config", ["target", "add", "missing", "model"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="unknown endpoint: missing"):
        handle_config_help_commands(
            "config", ["target", "add", "--all-known", "missing"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /config target add ENDPOINT MODEL"):
        handle_config_help_commands(
            "config", ["target", "add", " ", "model"], step_mod=step_mod, context=_ctx()
        )
    punctuation_cfg = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="...", base_url="http://x"),))
    )
    with pytest.raises(ValueError, match="usage: /config target add ENDPOINT MODEL"):
        handle_config_help_commands(
            "config",
            ["target", "add", "...", "..."],
            step_mod=step_mod,
            context=_ctx(config=punctuation_cfg),
        )
    empty_catalog = handle_config_help_commands(
        "config",
        ["target", "add", "--all-known", "empty"],
        step_mod=step_mod,
        context=_ctx(
            config=OperatorConfig(
                llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="empty", base_url="http://x"),))
            )
        ),
    )[0]
    assert "no known models" in empty_catalog["content"]

    updated = handle_config_help_commands(
        "config",
        ["target", "set", "local", "generation.max_retries", "2"],
        step_mod=step_mod,
        context=_ctx(config=cfg),
    )[0]
    assert updated["config_update"] == {
        "llm": {"targets": {"local": {"generation": {"max_retries": 2}}}}
    }

    tagged = handle_config_help_commands(
        "config",
        ["target", "set", "local", "tags", "local, high"],
        step_mod=step_mod,
        context=_ctx(config=cfg),
    )[0]
    assert tagged["config_update"] == {"llm": {"targets": {"local": {"tags": ["local", "high"]}}}}

    endpoint = handle_config_help_commands(
        "config",
        ["target", "set", "local", "endpoint", "local"],
        step_mod=step_mod,
        context=_ctx(config=cfg),
    )[0]
    assert endpoint["config_update"] == {"llm": {"targets": {"local": {"endpoint": "local"}}}}
    delay = handle_config_help_commands(
        "config",
        ["target", "set", "local", "generation.retry_delay_s", "0.25"],
        step_mod=step_mod,
        context=_ctx(config=cfg),
    )[0]
    assert delay["config_update"] == {
        "llm": {"targets": {"local": {"generation": {"retry_delay_s": 0.25}}}}
    }
    avoid = handle_config_help_commands(
        "config",
        ["target", "set", "local", "generation.avoid_terms", "foo, bar"],
        step_mod=step_mod,
        context=_ctx(config=cfg),
    )[0]
    assert avoid["config_update"] == {
        "llm": {"targets": {"local": {"generation": {"avoid_terms": ["foo", "bar"]}}}}
    }

    removed = handle_config_help_commands(
        "config", ["target", "remove", "local"], step_mod=step_mod, context=_ctx(config=cfg)
    )[0]
    assert removed["config_update"] == {"llm": {"targets": {"local": {"__op__": "unset"}}}}


def test_config_endpoint_authoring_uses_endpoint_vocabulary_over_compat_storage():
    import toas.step as step_mod

    added = handle_config_help_commands(
        "config",
        ["endpoint", "add", "local", "http://localhost:8080/v1"],
        step_mod=step_mod,
        context=_ctx(),
    )[0]
    assert added["content"] == (
        "added endpoint local\n"
        "next: /models refresh local\n"
        "then: use a selection command from the discovered model list\n"
        "if authentication is required: /config endpoint set local.api_key_ref ENV_VAR_NAME (defaults to TOAS_LLM_API_KEY)"
    )
    assert added["config_update"]["llm"]["endpoints"]["local"]["base_url"]

    cfg = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(EndpointCatalogEntry(id="local", base_url="http://localhost:8080/v1"),)
        )
    )
    listed = handle_config_help_commands(
        "config", ["endpoint", "list"], step_mod=step_mod, context=_ctx(config=cfg)
    )[0]
    assert "configured endpoints:" in listed["content"]
    assert "local: http://localhost:8080/v1" in listed["content"]

    updated = handle_config_help_commands(
        "config",
        ["endpoint", "set", "local.default_model", "qwen3.6"],
        step_mod=step_mod,
        context=_ctx(config=cfg),
    )[0]
    assert updated["content"] == "updated endpoint local.default_model"
    assert updated["config_update"]["llm"]["endpoints"]["local"]["default_model"] == "qwen3.6"

    captured = handle_config_help_commands(
        "config", ["endpoint", "capture", "local"], step_mod=step_mod, context=_ctx(config=cfg)
    )[0]
    assert captured["content"] == "captured endpoint local from current runtime"
    removed = handle_config_help_commands(
        "config", ["endpoint", "remove", "local"], step_mod=step_mod, context=_ctx(config=cfg)
    )[0]
    assert removed["content"] == "removed endpoint local"

    with pytest.raises(ValueError, match="usage: /config endpoint add NAME BASE_URL"):
        handle_config_help_commands(
            "config", ["endpoint", "add"], step_mod=step_mod, context=_ctx()
        )
    with pytest.raises(ValueError, match="usage: /config endpoint"):
        handle_config_help_commands(
            "config", ["endpoint", "bogus"], step_mod=step_mod, context=_ctx()
        )


def test_config_endpoint_bootstrap_refreshes_promotes_and_selects(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod

    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (
            harness.Settings(llm_base_url="http://default/v1", llm_model="default"),
            {},
        ),
    )
    monkeypatch.setattr(
        harness,
        "fetch_models",
        lambda settings: {"data": [{"id": "qwen3.6"}, {"id": "llama/3"}]},
    )

    promoted = handle_config_help_commands(
        "config",
        ["endpoint", "bootstrap", "local", "http://localhost:8080/v1", "--refresh", "--targets"],
        step_mod=step_mod,
        context=_ctx(),
    )[0]
    assert "endpoint bootstrap complete" in promoted["content"]
    assert promoted["config_update"]["llm"]["endpoints"]["local"]["base_url"]
    assert promoted["config_update"]["llm"]["endpoints"]["local"]["models"] == [
        "qwen3.6",
        "llama/3",
    ]
    assert promoted["config_update"]["llm"]["targets"] == {
        "local-qwen3.6": {"endpoint": "local", "model": "qwen3.6"},
        "local-3": {"endpoint": "local", "model": "llama/3"},
    }
    assert "policy_update" not in promoted

    selected = handle_config_help_commands(
        "config",
        [
            "endpoint",
            "bootstrap",
            "remote",
            "http://remote/v1",
            "--refresh",
            "--target",
            "qwen3.6",
            "--select",
        ],
        step_mod=step_mod,
        context=_ctx(),
    )[0]
    assert selected["config_update"]["llm"]["targets"] == {
        "remote-qwen3.6": {"endpoint": "remote", "model": "qwen3.6"}
    }
    assert selected["config_update"]["llm"]["target"] == "remote-qwen3.6"


def test_config_endpoint_bootstrap_failure_is_atomic_and_requires_explicit_phases(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod

    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (harness.Settings(llm_base_url="http://default/v1"), {}),
    )
    monkeypatch.setattr(harness, "fetch_models", lambda _settings: {"error": "offline"})

    failed = handle_config_help_commands(
        "config",
        ["endpoint", "bootstrap", "local", "http://localhost:8080/v1", "--refresh", "--targets"],
        step_mod=step_mod,
        context=_ctx(),
    )[0]
    assert "no endpoint or target changes were written" in failed["content"]
    assert "config_update" not in failed

    with pytest.raises(ValueError, match="target promotion requires --refresh"):
        handle_config_help_commands(
            "config",
            ["endpoint", "bootstrap", "local", "http://localhost:8080/v1", "--targets"],
            step_mod=step_mod,
            context=_ctx(),
        )
    with pytest.raises(ValueError, match="requires --target MODEL"):
        handle_config_help_commands(
            "config",
            ["endpoint", "bootstrap", "local", "http://localhost:8080/v1", "--refresh", "--select"],
            step_mod=step_mod,
            context=_ctx(),
        )

    invalid_requests = [
        (["endpoint", "bootstrap"], "usage: /config endpoint bootstrap"),
        (
            ["endpoint", "bootstrap", "", "http://localhost:8080/v1"],
            "usage: /config endpoint bootstrap",
        ),
        (
            [
                "endpoint",
                "bootstrap",
                "local",
                "http://localhost:8080/v1",
                "--refresh",
                "--refresh",
            ],
            "usage: /config endpoint bootstrap",
        ),
        (
            [
                "endpoint",
                "bootstrap",
                "local",
                "http://localhost:8080/v1",
                "--targets",
                "--targets",
            ],
            "usage: /config endpoint bootstrap",
        ),
        (
            ["endpoint", "bootstrap", "local", "http://localhost:8080/v1", "--target"],
            "usage: /config endpoint bootstrap",
        ),
        (
            ["endpoint", "bootstrap", "local", "http://localhost:8080/v1", "--select", "--select"],
            "usage: /config endpoint bootstrap",
        ),
        (
            ["endpoint", "bootstrap", "local", "http://localhost:8080/v1", "--unknown"],
            "usage: /config endpoint bootstrap",
        ),
    ]
    for args, message in invalid_requests:
        with pytest.raises(ValueError, match=message):
            handle_config_help_commands("config", args, step_mod=step_mod, context=_ctx())


def test_config_endpoint_bootstrap_rejects_existing_endpoint_and_target(monkeypatch):
    import toas.llm_harness as harness
    import toas.runtime.policy_edges as policy_edges
    import toas.step as step_mod

    endpoint = EndpointCatalogEntry(id="local", base_url="http://existing/v1")
    with pytest.raises(ValueError, match="endpoint already exists: local"):
        handle_config_help_commands(
            "config",
            ["endpoint", "bootstrap", "local", "http://new/v1"],
            step_mod=step_mod,
            context=_ctx(config=OperatorConfig(llm=LLMPolicy(endpoints=(endpoint,)))),
        )

    monkeypatch.setattr(
        policy_edges,
        "settings_for_runtime",
        lambda _config: (harness.Settings(llm_base_url="http://default/v1"), {}),
    )
    monkeypatch.setattr(harness, "fetch_models", lambda _settings: {"data": [{"id": "qwen3.6"}]})
    config = OperatorConfig(llm=LLMPolicy(targets=(TargetCatalogEntry(id="remote-qwen3.6"),)))
    with pytest.raises(ValueError, match="model target already exists: remote-qwen3.6"):
        handle_config_help_commands(
            "config",
            [
                "endpoint",
                "bootstrap",
                "remote",
                "http://remote/v1",
                "--refresh",
                "--target",
                "qwen3.6",
            ],
            step_mod=step_mod,
            context=_ctx(config=config),
        )

    monkeypatch.setattr(harness, "fetch_models", lambda _settings: {"data": [{"id": "other"}]})
    missing = handle_config_help_commands(
        "config",
        [
            "endpoint",
            "bootstrap",
            "another",
            "http://another/v1",
            "--refresh",
            "--target",
            "qwen3.6",
        ],
        step_mod=step_mod,
        context=_ctx(),
    )[0]
    assert "could not find requested model" in missing["content"]
    assert "config_update" not in missing


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("target",), "usage: /config target"),
        (("target", "list", "extra"), "usage: /config target"),
        (("target", "add"), "usage: /config target add"),
        (("target", "add", "local"), "usage: /config target add NAME ENDPOINT MODEL"),
        (
            ("target", "add", "--all-known", "local", "bad"),
            "usage: /config target add --all-known ENDPOINT",
        ),
        (("target", "add", " "), "usage: /config target add"),
        (("target", "set", "local", "model"), "usage: /config target set"),
        (("target", "set", "missing", "model", "m"), "unknown model target"),
        (("target", "set", "local", "unknown", "x"), "target field must be one of"),
        (("target", "set", "local", "generation.max_retries", "many"), "expected int"),
        (("target", "set", "local", "generation.max_retries", "-1"), "expected >= 0"),
        (("target", "set", "local", "generation.retry_delay_s", "many"), "expected float"),
        (("target", "set", "local", "generation.retry_delay_s", "-0.1"), "expected >= 0"),
        (("target", "remove"), "usage: /config target remove"),
        (("target", "remove", "missing"), "unknown model target"),
        (("target", "bogus"), "usage: /config target"),
    ],
)
def test_config_target_authoring_rejects_invalid_requests(args, message):
    import toas.step as step_mod

    cfg = OperatorConfig(llm=LLMPolicy(targets=(TargetCatalogEntry(id="local"),)))
    with pytest.raises(ValueError, match=message):
        handle_config_help_commands(
            "config", list(args), step_mod=step_mod, context=_ctx(config=cfg)
        )


def test_config_help_alias_matches_help_topic_without_mutation():
    import toas.step as step_mod

    context = _ctx()
    topic = handle_config_help_commands("help", ["config"], step_mod=step_mod, context=context)
    alias = handle_config_help_commands("config", ["--help"], step_mod=step_mod, context=context)

    assert alias == topic
    assert "start here:" in alias[0]["content"]
    assert "config_update" not in alias[0]


def test_config_set_feedback_reports_only_effective_changes(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(
        step_mod, "valid_config_keys", lambda: ["llm.model", "runtime.streaming_mode"]
    )
    context = _ctx(config=OperatorConfig())
    updated_config = OperatorConfig()
    monkeypatch.setattr(
        step_mod, "apply_dotted_override", lambda config, key, value: updated_config
    )
    monkeypatch.setattr(
        step_mod,
        "flatten_config",
        lambda config: {
            "llm.model": "old" if config is context.config else "new",
            "runtime.streaming_mode": "enabled",
        },
    )
    out = handle_config_help_commands(
        "config", ["set", "llm.model", "new"], step_mod=step_mod, context=context
    )

    content = out[0]["content"]
    assert "effective changes (session scope):" in content
    assert "llm.model: old -> new" in content
    assert "runtime.streaming_mode" not in content


@pytest.mark.parametrize(
    ("key", "prior", "value", "revert"),
    [
        ("skill_allowlist", None, "workboard", "unset capability_advertisement.skill_allowlist"),
        ("skill_allowlist", "[]", "workboard", "set capability_advertisement.skill_allowlist []"),
        (
            "skill_denylist",
            "first,second",
            "workboard",
            "set capability_advertisement.skill_denylist first,second",
        ),
        ("lane", None, "native", "unset capability_advertisement.lane"),
        ("lane", "text-callable", "none", "set capability_advertisement.lane text-callable"),
    ],
)
def test_config_set_advertisement_revert_command(key, prior, value, revert):
    import toas.step as step_mod

    dotted_key = f"capability_advertisement.{key}"
    config = OperatorConfig()
    if prior is not None:
        config = step_mod.apply_dotted_override(config, dotted_key, prior)
    result = handle_config_help_commands(
        "config", ["set", dotted_key, value], step_mod=step_mod, context=_ctx(config=config)
    )
    assert f"Revert in-session with: /config {revert}" in result[0]["content"]


def test_config_set_feedback_reports_unchanged_effective_value(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "valid_config_keys", lambda: ["llm.model"])
    monkeypatch.setattr(step_mod, "apply_dotted_override", lambda config, key, value: config)
    monkeypatch.setattr(step_mod, "flatten_config", lambda _config: {"llm.model": "same"})

    out = handle_config_help_commands(
        "config", ["set", "llm.model", "same"], step_mod=step_mod, context=_ctx()
    )
    content = out[0]["content"]
    assert "no effective change for llm.model: already same" in content
    assert "session override recorded" in content
    assert out[0]["policy_update"] == {
        "key": "llm.model",
        "scope": "session",
        "action": "set",
        "value": "same",
    }


def test_config_values_non_categorical_branch(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "valid_config_keys", lambda: ["generation.max_retries"])
    monkeypatch.setattr(step_mod, "config_value_choices", lambda _k: None)
    monkeypatch.setattr(step_mod, "flatten_config", lambda _c: {"generation.max_retries": 2})
    out = handle_config_help_commands(
        "config", ["values", "generation.max_retries"], step_mod=step_mod, context=_ctx()
    )
    assert "no categorical value set" in out[0]["content"]


def test_config_helper_secret_and_path_and_usage(monkeypatch, tmp_path):
    import toas.step as step_mod

    out = _config_secret_result(["secret", "show"])
    assert "secret keys" in out[0]["content"]
    with pytest.raises(ValueError, match="usage: /config secret"):
        _config_secret_result(["secret", "set", "llm_api_key"])

    ctx = _ctx(command_cwd=str(tmp_path))
    resolved = _resolve_config_path("toas.toml", context=ctx)
    assert resolved == (tmp_path / "toas.toml").resolve()

    with pytest.raises(ValueError, match="usage: /config"):
        handle_config_help_commands("config", ["wat"], step_mod=step_mod, context=ctx)


def test_config_backend_validation_error_branches():
    import toas.step as step_mod

    cfg_with_backend = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="b1", base_url="http://x"),))
    )
    with pytest.raises(ValueError, match="endpoint field must be one of"):
        handle_config_help_commands(
            "config",
            ["endpoint", "set", "b1.nope", "x"],
            step_mod=step_mod,
            context=_ctx(config=cfg_with_backend),
        )
    with pytest.raises(ValueError, match="unknown endpoint id: missing"):
        handle_config_help_commands(
            "config",
            ["endpoint", "set", "missing.model", "x"],
            step_mod=step_mod,
            context=_ctx(config=cfg_with_backend),
        )
    with pytest.raises(ValueError, match="endpoint api_key_source must be env\\|keyring"):
        handle_config_help_commands(
            "config",
            ["endpoint", "set", "b1.api_key_source", "bad"],
            step_mod=step_mod,
            context=_ctx(config=cfg_with_backend),
        )

    with pytest.raises(ValueError, match="usage: /config"):
        handle_config_help_commands(
            "config", ["backend", "list"], step_mod=step_mod, context=_ctx(config=cfg_with_backend)
        )


def test_operator_config_endpoint_ops_helper_branches(monkeypatch):
    import toas.step as step_mod

    empty_ctx = _ctx(config=OperatorConfig())
    assert (
        _endpoint_list_result(["endpoint", "list"], context=empty_ctx)[0]["content"]
        == "no configured endpoints"
    )
    with pytest.raises(ValueError, match="usage: /config endpoint list"):
        _endpoint_list_result(["endpoint", "list", "extra"], context=empty_ctx)

    cfg = OperatorConfig(
        llm=LLMPolicy(endpoints=(EndpointCatalogEntry(id="b1", base_url="http://x"),))
    )
    ctx = _ctx(config=cfg)
    with pytest.raises(ValueError, match="endpoint NAME/BASE_URL must be non-empty"):
        _endpoint_add_result(["endpoint", "add", "  ", "http://x"], context=ctx)
    with pytest.raises(ValueError, match="usage: /config endpoint add"):
        _endpoint_add_result(["endpoint", "add", "b2"], context=ctx)
    with pytest.raises(ValueError, match="usage: /config endpoint remove"):
        _endpoint_remove_result(["endpoint", "remove"], context=ctx)
    with pytest.raises(ValueError, match="usage: /config endpoint set") as exc_info:
        _endpoint_set_result(["endpoint", "set", "b1model", "x"], context=ctx)
    assert (
        "fields: base_url, default_model, models, provider, api_key_source, api_key_ref, notes"
        in str(exc_info.value)
    )
    assert "api_key_ref defaults to TOAS_LLM_API_KEY" in str(exc_info.value)
    with pytest.raises(ValueError, match="usage: /config endpoint capture"):
        _endpoint_capture_result(["endpoint", "capture"], step_mod=step_mod, context=ctx)

    assert normalize_endpoint_set_value("models", "a, b , ,c") == ("models", ["a", "b", "c"])
    assert normalize_endpoint_set_value("api_key_source", "ENV") == ("api_key_source", "env")
    assert normalize_endpoint_set_value("notes", "x") == ("notes", "x")

    monkeypatch.setattr(
        step_mod,
        "Settings",
        type(
            "S",
            (),
            {
                "from_env": staticmethod(
                    lambda: type("SS", (), {"llm_base_url": "u", "llm_model": "m"})()
                )
            },
        ),
    )
    out = _endpoint_capture_result(["endpoint", "capture", "capt"], step_mod=step_mod, context=ctx)
    assert "captured endpoint capt" in out[0]["content"]
    listed = _endpoint_list_result(["endpoint", "list"], context=ctx)
    assert "configured endpoints:" in listed[0]["content"]
    assert "- b1: http://x (model=-)" in listed[0]["content"]

    with pytest.raises(ValueError, match="usage: /config endpoint set"):
        _endpoint_set_result(["endpoint", "set", "only3"], context=ctx)

    with pytest.raises(ValueError, match="usage: /config endpoint"):
        config_endpoint_result(["endpoint", "nope"], step_mod=step_mod, context=ctx)


def test_config_key_validator_branch():
    class _M:
        @staticmethod
        def valid_config_keys():
            return ["a.b"]

    _validate_known_config_key("a.b", step_mod=_M)
    with pytest.raises(ValueError, match="unknown config key"):
        _validate_known_config_key("x.y", step_mod=_M)


def test_prompt_workspace_helper_env_shell_and_workspace(tmp_path, monkeypatch):
    import toas.step as step_mod

    with pytest.raises(ValueError, match="invalid env key"):
        _validate_env_key("1BAD", step_mod=step_mod)

    monkeypatch.setattr(step_mod, "normalize_shell_grants", lambda grants: tuple(grants))
    cfg = OperatorConfig()
    out = _handle_shell_config(["config", "list"], step_mod=step_mod, context=_ctx(config=cfg))
    assert "config shell grants" in (out[0]["content"] if isinstance(out, list) else out)
    with pytest.raises(ValueError, match="usage:"):
        _handle_shell_config(
            ["config", "reset", "extra"], step_mod=step_mod, context=_ctx(config=cfg)
        )

    context = _ctx(command_cwd=str(tmp_path))
    assert _resolve_workspace_arg("x", context=context) == (tmp_path / "x").resolve()


def test_workspace_and_cd_resolve_msys_paths_on_windows(tmp_path, monkeypatch):
    import sys

    from toas.runtime import operator_command_workspace as ws_mod
    from toas.runtime.operator_command_workspace import _resolve_cd_target

    context = _ctx(command_cwd=str(tmp_path))
    if sys.platform == "win32":  # pragma: no cover - exercised on Windows CI
        drive_root = Path(f"{tmp_path.drive}\\")
        assert (
            _resolve_workspace_arg(f"/{tmp_path.drive[0].lower()}/", context=context)
            == drive_root.resolve()
        )
        msys_tmp = (
            f"/{tmp_path.drive[0].lower()}/{tmp_path.relative_to(tmp_path.anchor).as_posix()}"
        )
        assert _resolve_workspace_arg(msys_tmp, context=context) == tmp_path.resolve()
        assert _resolve_cd_target(msys_tmp, context=context) == tmp_path.resolve()
    else:
        win_dir = tmp_path / r"C:\Program Files\My Repo"
        win_dir.mkdir(parents=True)
        monkeypatch.setattr(ws_mod, "_WINDOWS", True)
        assert (
            _resolve_workspace_arg("/c/Program Files/My Repo", context=context) == win_dir.resolve()
        )
        assert _resolve_cd_target("/c/Program Files/My Repo", context=context) == win_dir.resolve()
        monkeypatch.setattr(ws_mod, "_WINDOWS", False)
        assert (
            _resolve_workspace_arg("/c/Program Files/My Repo", context=context)
            == Path("/c/Program Files/My Repo").resolve()
        )


def test_extract_replay_helper_branches(monkeypatch):
    import toas.step as step_mod

    with pytest.raises(ValueError, match="no prior assistant message"):
        _latest_assistant_target([{"role": "user", "content": "u"}])

    monkeypatch.setattr(
        step_mod, "extract_plan_with_status", lambda _c, yaml_position="any": (None, True)
    )
    monkeypatch.setattr(step_mod, "_extract_loose_command", lambda _c: (None, False))
    candidates = _collect_replay_candidates(
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "assistant", "content": "x"}, {"role": "user", "content": "/replay"}]
        ),
    )
    assert candidates == []

    rendered = _render_replay_candidates(
        [{"index": 1, "preview": "message #1 user: tool plan", "plan": []}],
        dry_run=False,
        context=_ctx(already_executed_indices={1}),
    )
    assert "already executed" in rendered[0]["content"]


def test_replay_queue_helpers_cover_state_transitions():
    plan = [{"tool_name": "echo"}, {"tool_name": "shell"}]
    queue = {"id": "q9", "plan": plan, "next_index": 1, "entries": []}
    resolved_plan, next_index = _validate_queue_plan_state(queue)
    assert resolved_plan is plan
    assert next_index == 1

    with pytest.raises(ValueError, match="missing plan payload"):
        _validate_queue_plan_state({"id": "q9", "next_index": 0})
    with pytest.raises(ValueError, match="invalid next_index"):
        _validate_queue_plan_state({"id": "q9", "plan": [], "next_index": -1})

    cancelled = _cancel_queue_remaining(dict(queue), plan=plan, entries=[], next_index=1)
    assert cancelled["status"] == "cancelled"
    assert cancelled["next_index"] == 2
    assert cancelled["entries"][-1]["status"] == "cancelled"

    with pytest.raises(ValueError, match="no pending operation to skip"):
        _apply_queue_skip({"id": "q7"}, plan=[{"tool_name": "echo"}], entries=[], next_index=1)


def test_replay_queue_helpers_cover_boundary_render_and_outcomes():
    queue = {"id": "q1"}
    plan = [{"tool_name": "shell"}]
    msg = _render_queue_boundary_message(queue=queue, plan=plan, call=plan[0], next_index=0)
    assert "queue id: q1" in msg
    assert "/queue [resume|approve*|skip|cancel]" in msg

    blocked_nodes = [
        {
            "payload": {
                "tool_name": "shell",
                "ok": False,
                "error": "tool shell disallows command: nope",
            },
        }
    ]
    assert _queue_step_outcome(blocked_nodes) == "blocked"

    failed_nodes = [{"payload": {"tool_name": "echo", "ok": False, "error": "boom"}}]
    assert _queue_step_outcome(failed_nodes) == "failed"

    ran_nodes = [{"payload": {"tool_name": "echo", "ok": True}}]
    assert _queue_step_outcome(ran_nodes) == "ran"


def test_replay_queue_edges_helpers_cover_branches():
    assert is_shell_authorization_block(
        {"payload": {"tool_name": "shell", "ok": False, "error": "tool shell disallows command: x"}}
    )
    assert is_shell_authorization_block(
        {
            "payload": {
                "tool_name": "shell_script",
                "ok": False,
                "error": "tool shell_script disallows cwd: x",
            }
        }
    )
    assert is_shell_authorization_block({"content": "tool shell disallows command: x"})
    assert is_shell_authorization_block({"content": "tool shell_script disallows cwd: x"})
    assert not is_shell_authorization_block(
        {"payload": {"tool_name": "echo", "ok": False, "error": "boom"}}
    )

    context = _ctx(
        events=[
            {
                "kind": "execution_queue",
                "payload": {"id": "q1", "status": "blocked", "entries": "bad"},
            },
            {"kind": "execution_queue", "payload": {"id": "qx", "status": "running"}},
            {
                "kind": "execution_queue",
                "payload": {"id": "q2", "status": "running", "next_index": 3},
            },
        ]
    )
    assert next_queue_id(context=context) == "q3"
    assert latest_queue_state("q2", context=context)["next_index"] == 3
    assert latest_queue_state("missing", context=context) is None
    by_id = latest_queue_states_by_id(context=context)
    assert set(by_id) == {"q1", "qx", "q2"}
    assert "unknown=1" in queue_summary(
        {
            "id": "q1",
            "status": "blocked",
            "next_index": 0,
            "entries": [{"status": "unknown"}, "bad"],
        }
    )
    assert entry_for_call(1, {"tool_name": "echo"}, status="ran", note="ok")["note"] == "ok"
    assert "note" not in entry_for_call(1, {"tool_name": "echo"}, status="ran")


def test_replay_queue_edges_additional_guard_branches():
    context = _ctx(
        events=[
            {"kind": "other", "payload": {"id": "q99"}},
            {"kind": "execution_queue", "payload": None},
            {"kind": "execution_queue", "payload": {"id": 1, "status": "x"}},
            {"kind": "execution_queue", "payload": {"id": "", "status": "x"}},
        ]
    )
    assert next_queue_id(context=context) == "q1"
    assert latest_queue_states_by_id(context=context) == {}
    assert "status=None next_index=0" in queue_summary({"id": "q0", "entries": "bad"})


def test_replay_queue_resume_action_unknown_id(monkeypatch):
    import toas.step as step_mod

    with pytest.raises(ValueError, match="unknown replay queue id"):
        handle_extract_replay_commands(
            "replay",
            ["--resume", "q9"],
            step_mod=step_mod,
            context=_ctx(events=[]),
        )


def test_replay_queue_block_and_approve_flow(monkeypatch):
    import toas.step as step_mod

    plan = [
        {"tool_name": "echo", "args": {"text": "ok"}},
        {"tool_name": "shell", "args": {"argv": ["blocked"]}},
        {"tool_name": "echo", "args": {"text": "tail"}},
    ]
    monkeypatch.setattr(
        step_mod, "extract_plan_with_status", lambda _c, yaml_position="any": (plan, False)
    )
    monkeypatch.setattr(step_mod, "_extract_loose_command", lambda _c: (None, False))
    monkeypatch.setattr(step_mod, "_as_nodes", lambda nodes: nodes)
    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _w: {})
    monkeypatch.setattr(
        step_mod, "resolve_effective_shell_allowed", lambda _w, _c, _e=None: ("echo",)
    )

    def _execute_plan(single_plan, **_kwargs):
        call = single_plan[0]
        if call["tool_name"] == "shell":
            return [
                {
                    "role": "result",
                    "content": "[ERROR] shell: tool shell disallows command: blocked",
                    "payload": {
                        "tool_name": "shell",
                        "ok": False,
                        "error": "tool shell disallows command: blocked",
                        "summary": "tool shell disallows command: blocked",
                    },
                }
            ]
        return [
            {
                "role": "result",
                "content": "ok",
                "payload": {"tool_name": call["tool_name"], "ok": True},
            }
        ]

    def _execute_plan_user_context(single_plan, **_kwargs):
        call = single_plan[0]
        return [
            {
                "role": "result",
                "content": "approved",
                "payload": {"tool_name": call["tool_name"], "ok": True},
            }
        ]

    monkeypatch.setattr(step_mod, "_execute_plan", _execute_plan)
    monkeypatch.setattr(step_mod, "_execute_plan_user_context", _execute_plan_user_context)

    working = [
        {"role": "assistant", "content": "```yaml\n- tool_name: echo\n```"},
        {"role": "user", "content": "/replay --index 1"},
    ]
    out = handle_extract_replay_commands(
        "replay",
        ["--index", "1"],
        step_mod=step_mod,
        context=_ctx(working=working, execute=lambda _w, _p: []),
    )
    blocked_updates = [
        node["queue_update"]
        for node in out
        if isinstance(node, dict) and isinstance(node.get("queue_update"), dict)
    ]
    assert blocked_updates
    blocked = blocked_updates[-1]
    assert blocked["id"] == "q1"
    assert blocked["status"] == "blocked"
    assert blocked["next_index"] == 1
    blocked_messages = [
        node["content"]
        for node in out
        if isinstance(node, dict) and isinstance(node.get("content"), str)
    ]
    assert any(
        "queue controls:\n  /queue [resume|approve*|skip|cancel]" in message
        for message in blocked_messages
    )

    out2 = handle_extract_replay_commands(
        "replay",
        ["--approve", "q1"],
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "user", "content": "/replay --approve q1"}],
            events=[{"kind": "execution_queue", "payload": blocked}],
        ),
    )
    approved_updates = [
        node["queue_update"]
        for node in out2
        if isinstance(node, dict) and isinstance(node.get("queue_update"), dict)
    ]
    assert approved_updates
    assert approved_updates[-1]["status"] == "completed"


def test_replay_queue_skip_and_resume_flow(monkeypatch):
    import toas.step as step_mod

    plan = [
        {"tool_name": "echo", "args": {"text": "head"}},
        {"tool_name": "shell", "args": {"argv": ["blocked"]}},
        {"tool_name": "echo", "args": {"text": "tail"}},
    ]
    monkeypatch.setattr(
        step_mod, "extract_plan_with_status", lambda _c, yaml_position="any": (plan, False)
    )
    monkeypatch.setattr(step_mod, "_extract_loose_command", lambda _c: (None, False))
    monkeypatch.setattr(step_mod, "_as_nodes", lambda nodes: nodes)
    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _w: {})
    monkeypatch.setattr(
        step_mod, "resolve_effective_shell_allowed", lambda _w, _c, _e=None: ("echo",)
    )

    def _execute_plan(single_plan, **_kwargs):
        call = single_plan[0]
        if call["tool_name"] == "shell":
            return [
                {
                    "role": "result",
                    "content": "[ERROR] shell: tool shell disallows command: blocked",
                    "payload": {
                        "tool_name": "shell",
                        "ok": False,
                        "error": "tool shell disallows command: blocked",
                        "summary": "tool shell disallows command: blocked",
                    },
                }
            ]
        return [
            {
                "role": "result",
                "content": "ok",
                "payload": {"tool_name": call["tool_name"], "ok": True},
            }
        ]

    monkeypatch.setattr(step_mod, "_execute_plan", _execute_plan)
    monkeypatch.setattr(
        step_mod, "_execute_plan_user_context", lambda single_plan, **_kwargs: single_plan
    )

    out = handle_extract_replay_commands(
        "replay",
        ["--index", "1"],
        step_mod=step_mod,
        context=_ctx(
            working=[
                {"role": "assistant", "content": "```yaml\n- tool_name: echo\n```"},
                {"role": "user", "content": "/replay --index 1"},
            ],
            execute=lambda _w, _p: [],
        ),
    )
    blocked = [
        node["queue_update"]
        for node in out
        if isinstance(node, dict) and isinstance(node.get("queue_update"), dict)
    ][-1]
    assert blocked["status"] == "blocked"
    assert blocked["next_index"] == 1

    out2 = handle_extract_replay_commands(
        "replay",
        ["--skip", "q1"],
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "user", "content": "/replay --skip q1"}],
            events=[{"kind": "execution_queue", "payload": blocked}],
        ),
    )
    updates = [
        node["queue_update"]
        for node in out2
        if isinstance(node, dict) and isinstance(node.get("queue_update"), dict)
    ]
    assert updates
    assert updates[-1]["status"] == "completed"
    assert any(
        entry["status"] == "skipped" and entry["index"] == 1 for entry in updates[-1]["entries"]
    )
    assert any(entry["status"] == "ran" and entry["index"] == 2 for entry in updates[-1]["entries"])


def test_replay_queue_cancel_marks_remaining_and_is_terminal(monkeypatch):
    import toas.step as step_mod

    queue = {
        "id": "q3",
        "status": "blocked",
        "next_index": 1,
        "target_message_index": 2,
        "plan": [
            {"tool_name": "echo", "args": {"text": "head"}},
            {"tool_name": "shell", "args": {"argv": ["blocked"]}},
            {"tool_name": "echo", "args": {"text": "tail"}},
        ],
        "entries": [{"index": 0, "tool_name": "echo", "status": "ran"}],
    }
    monkeypatch.setattr(step_mod, "_as_nodes", lambda nodes: nodes)

    out = handle_extract_replay_commands(
        "replay",
        ["--cancel", "q3"],
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "user", "content": "/replay --cancel q3"}],
            events=[{"kind": "execution_queue", "payload": queue}],
        ),
    )
    updates = [
        node["queue_update"]
        for node in out
        if isinstance(node, dict) and isinstance(node.get("queue_update"), dict)
    ]
    assert updates
    cancelled = updates[-1]
    assert cancelled["status"] == "cancelled"
    assert cancelled["next_index"] == 3
    assert sum(1 for entry in cancelled["entries"] if entry["status"] == "cancelled") == 2

    out2 = handle_extract_replay_commands(
        "replay",
        ["--resume", "q3"],
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "user", "content": "/replay --resume q3"}],
            events=[{"kind": "execution_queue", "payload": cancelled}],
        ),
    )
    assert "already terminal" in out2[0]["content"]


def test_queue_command_alias_routes_to_replay_queue_action(monkeypatch):
    import toas.step as step_mod

    queue = {
        "id": "q1",
        "status": "blocked",
        "next_index": 0,
        "target_message_index": 1,
        "plan": [{"tool_name": "echo", "args": {"text": "x"}}],
        "entries": [],
    }
    monkeypatch.setattr(step_mod, "_as_nodes", lambda nodes: nodes)
    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _w: {})
    monkeypatch.setattr(
        step_mod, "resolve_effective_shell_allowed", lambda _w, _c, _e=None: ("echo",)
    )
    monkeypatch.setattr(
        step_mod,
        "_execute_plan_user_context",
        lambda single_plan, **_kwargs: [
            {
                "role": "result",
                "content": "approved",
                "payload": {"tool_name": single_plan[0]["tool_name"], "ok": True},
            }
        ],
    )
    monkeypatch.setattr(
        step_mod,
        "_execute_plan",
        lambda single_plan, **_kwargs: [
            {
                "role": "result",
                "content": "ran",
                "payload": {"tool_name": single_plan[0]["tool_name"], "ok": True},
            }
        ],
    )

    out = handle_extract_replay_commands(
        "queue",
        [],
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "user", "content": "/queue"}],
            events=[{"kind": "execution_queue", "payload": queue}],
        ),
    )
    updates = [
        node["queue_update"]
        for node in out
        if isinstance(node, dict) and isinstance(node.get("queue_update"), dict)
    ]
    assert updates
    assert updates[-1]["status"] == "completed"


def test_config_values_and_yaml_position_compat(monkeypatch, tmp_path):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "flatten_config", lambda c: {"extraction.yaml_position": "top"})
    monkeypatch.setattr(step_mod, "valid_config_keys", lambda: ["extraction.yaml_position"])

    ctx = _ctx()

    # /config values extraction.yaml_position (covers --sources and yaml_position compat)
    out = handle_config_help_commands(
        "config", ["values", "extraction.yaml_position"], step_mod=step_mod, context=ctx
    )
    assert out is not None
    assert "yaml_position" in out[0]["content"]

    # /config values wrong arg count
    with pytest.raises(ValueError, match="usage: /config values"):
        handle_config_help_commands("config", ["values"], step_mod=step_mod, context=ctx)

    # /config values unknown key
    monkeypatch.setattr(step_mod, "valid_config_keys", lambda: [])
    with pytest.raises(ValueError, match="unknown config key"):
        handle_config_help_commands("config", ["values", "bad.key"], step_mod=step_mod, context=ctx)


def test_config_secret_show(monkeypatch):
    import toas.step as step_mod

    out = handle_config_help_commands(
        "config", ["secret", "show"], step_mod=step_mod, context=_ctx()
    )
    assert out is not None
    assert "secret keys" in out[0]["content"]

    # /config secret wrong usage
    with pytest.raises(ValueError, match="usage: /config secret"):
        handle_config_help_commands("config", ["secret", "bad"], step_mod=step_mod, context=_ctx())


def test_config_unset_and_restore_errors(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "valid_config_keys", lambda: ["llm.model"])

    # /config unset wrong arg count
    with pytest.raises(ValueError, match="usage: /config unset"):
        handle_config_help_commands("config", ["unset"], step_mod=step_mod, context=_ctx())

    # /config unset unknown key
    with pytest.raises(ValueError, match="unknown config key"):
        handle_config_help_commands(
            "config", ["unset", "bad.key"], step_mod=step_mod, context=_ctx()
        )

    # /config restore wrong arg count
    with pytest.raises(ValueError, match="usage: /config restore"):
        handle_config_help_commands(
            "config", ["restore", "extra"], step_mod=step_mod, context=_ctx()
        )


def test_config_load_and_save_errors(monkeypatch, tmp_path):
    import toas.step as step_mod

    ctx = _ctx(command_cwd=str(tmp_path))

    # /config load too many args
    with pytest.raises(ValueError, match="usage: /config load"):
        handle_config_help_commands("config", ["load", "a", "b"], step_mod=step_mod, context=ctx)

    # /config load file not found
    with pytest.raises(ValueError, match="config file not found"):
        handle_config_help_commands(
            "config", ["load", "missing.toml"], step_mod=step_mod, context=ctx
        )

    # /config load failed to parse
    bad = tmp_path / "bad.toml"
    bad.write_text("not valid toml [[[", encoding="utf-8")
    monkeypatch.setattr(step_mod, "load_file_config", lambda p: None)
    with pytest.raises(ValueError, match="failed to load config"):
        handle_config_help_commands("config", ["load", str(bad)], step_mod=step_mod, context=ctx)

    # /config save too many args
    with pytest.raises(ValueError, match="usage: /config save"):
        handle_config_help_commands("config", ["save", "a", "b"], step_mod=step_mod, context=ctx)


def test_config_show_sources(monkeypatch):
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "flatten_config", lambda c: {"llm.model": "x"})

    # /config --sources
    out = handle_config_help_commands("config", ["--sources"], step_mod=step_mod, context=_ctx())
    assert out is not None
    assert "source" in out[0]["content"].lower()

    # /config show --sources
    out = handle_config_help_commands(
        "config", ["show", "--sources"], step_mod=step_mod, context=_ctx()
    )
    assert out is not None
    assert "source" in out[0]["content"].lower()

    # /config show filter
    out = handle_config_help_commands(
        "config", ["show", "extra"], step_mod=step_mod, context=_ctx()
    )
    assert "no matching keys" in out[0]["content"]

    # /config extra args
    with pytest.raises(ValueError, match="usage: /config"):
        handle_config_help_commands("config", ["extra"], step_mod=step_mod, context=_ctx())


def test_config_values_yaml_position_with_choices(monkeypatch):
    """Test /config values extraction.yaml_position with categorical choices,
    covering the compat note in the 'choices' branch (not the 'no choices' branch)."""
    import toas.step as step_mod

    monkeypatch.setattr(step_mod, "flatten_config", lambda c: {"extraction.yaml_position": "top"})
    monkeypatch.setattr(step_mod, "valid_config_keys", lambda: ["extraction.yaml_position"])
    monkeypatch.setattr(
        step_mod,
        "config_value_choices",
        lambda k: ("top", "bottom", "auto") if k == "extraction.yaml_position" else None,
    )

    ctx = _ctx()
    out = handle_config_help_commands(
        "config", ["values", "extraction.yaml_position"], step_mod=step_mod, context=ctx
    )
    assert out is not None
    assert "allowed values" in out[0]["content"]
    assert "yaml_position" in out[0]["content"].lower()
    # The compat note should appear in the choices branch
    assert "compatibility-only" in out[0]["content"]


def test_extract_replay_additional_coverage(monkeypatch):
    import toas.step as step_mod
    from toas.runtime.operator_command_replay import (
        _handle_replay_queue_action,
        _normalized_queue_entries,
        _parse_extract_index_token,
        _parse_replay_index_token,
        _render_extract_candidates,
        _run_queue_until_boundary,
    )

    # 1. _parse_extract_index_token raw is empty
    with pytest.raises(ValueError, match="usage: /extract"):
        _parse_extract_index_token("d")

    # 2. _parse_replay_index_token raw is not int
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_index_token("abc")

    # 3. _render_extract_candidates with skipped
    step_mod_dummy = object()
    out = _render_extract_candidates(
        candidates=[{"kind": "tool_plan", "preview": "p1"}],
        skipped=["skip1"],
        verbose=False,
        step_mod=step_mod_dummy,
        context=_ctx(),
    )
    assert "skipped callable-looking blocks" in out[0]["content"]

    # 4. _parse_replay_args errors
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_args(["--resume"])
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_args(["--resume", "q1", "--approve", "q2"])
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_args(["--resume", "  "])
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_args(["--unknown"])
    with pytest.raises(ValueError, match="usage: /replay"):
        _parse_replay_args(["--resume", "q1", "--dry-run"])

    # 5. _normalized_queue_entries non-list or list containing non-dict
    assert _normalized_queue_entries({"entries": None}) == []
    assert _normalized_queue_entries({"entries": [123, {"a": 1}]}) == [{"a": 1}]

    # 6. _run_queue_until_boundary failed outcome
    class DummyStepMod:
        @staticmethod
        def _as_nodes(nodes):
            return nodes

        @staticmethod
        def resolve_effective_env_modifiers(working):
            return {}

        @staticmethod
        def resolve_effective_shell_allowed(working, config):
            return []

        @staticmethod
        def _execute_plan(plan, **kwargs):
            return [{"role": "result", "payload": {"ok": False}}]

    queue = {
        "id": "q_fail",
        "status": "running",
        "next_index": 0,
        "plan": [{"tool_name": "echo", "args": {}}],
        "entries": [],
    }
    out_nodes, updated_queue = _run_queue_until_boundary(
        queue,
        step_mod=DummyStepMod,
        context=_ctx(),
        action="resume",
    )
    assert updated_queue["status"] == "failed"

    # 8. _render_replay_candidates with multiple candidates
    replay_candidates = [
        {"index": 1, "preview": "p1", "plan": []},
        {"index": 2, "preview": "p2", "plan": []},
    ]
    out_rendered = _render_replay_candidates(replay_candidates, dry_run=False, context=_ctx())
    assert "replay candidates:" in out_rendered[0]["content"]

    # 9. _handle_replay_queue_action invalid action
    context = _ctx(
        events=[{"kind": "execution_queue", "payload": {"id": "q1", "status": "blocked"}}]
    )
    with pytest.raises(ValueError, match="usage: /replay"):
        _handle_replay_queue_action(("bad_action", "q1"), step_mod=step_mod, context=context)

    # 10. _parse_queue_args errors
    with pytest.raises(ValueError, match="usage: /queue"):
        _parse_queue_args(["q1", "resume", "extra"], context=context)
    with pytest.raises(ValueError, match="usage: /queue"):
        _parse_queue_args(["resume", "skip"], context=context)

    # 11. _handle_replay no candidates found
    with pytest.raises(ValueError, match="no replayable callable messages found in history"):
        handle_extract_replay_commands("replay", [], step_mod=step_mod, context=_ctx(working=[]))

    # 12. /extract no candidates and empty skipped
    monkeypatch.setattr(
        step_mod, "_extract_frontier_assistant_candidates", lambda _c, **_kwargs: ([], [])
    )
    with pytest.raises(
        ValueError, match="latest assistant message has no extractable callable intent"
    ):
        handle_extract_replay_commands(
            "extract",
            [],
            step_mod=step_mod,
            context=_ctx(
                working=[
                    {"role": "assistant", "content": "a"},
                    {"role": "user", "content": "/extract"},
                ]
            ),
        )

    # 13. /extract with no selection index
    monkeypatch.setattr(
        step_mod,
        "_extract_frontier_assistant_candidates",
        lambda _c, **_kwargs: ([{"kind": "tool_plan", "preview": "p", "adopt": "a"}], []),
    )
    out_extract_no_idx = handle_extract_replay_commands(
        "extract",
        [],
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "assistant", "content": "a"}, {"role": "user", "content": "/extract"}]
        ),
    )
    assert "extract candidates" in out_extract_no_idx[0]["content"]

    # 14. /extract --verbose index
    monkeypatch.setattr(
        step_mod,
        "_extract_frontier_assistant_candidates",
        lambda _c, **_kwargs: (
            [{"kind": "tool_plan", "preview": "p", "adopt": "a", "adopt_verbose": "av"}],
            [],
        ),
    )
    out_extract_verbose = handle_extract_replay_commands(
        "extract",
        ["--verbose", "1"],
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "assistant", "content": "a"}, {"role": "user", "content": "/extract"}]
        ),
    )
    assert out_extract_verbose[0]["content"] == "av"

    # 15. /replay with no index specified
    monkeypatch.setattr(
        step_mod,
        "extract_plan_with_status",
        lambda _c, yaml_position="any": ([{"tool_name": "echo", "args": {}}], False),
    )
    out_replay_no_idx = handle_extract_replay_commands(
        "replay",
        [],
        step_mod=step_mod,
        context=_ctx(
            working=[
                {"role": "assistant", "content": "plan"},
                {"role": "user", "content": "/replay"},
            ]
        ),
    )
    assert "replay candidate" in out_replay_no_idx[0]["content"]

    # 16. /replay already executed index and no force
    with pytest.raises(
        ValueError, match="target already has tool_request records; rerun with --force"
    ):
        handle_extract_replay_commands(
            "replay",
            ["--index", "1"],
            step_mod=step_mod,
            context=_ctx(
                working=[
                    {"role": "assistant", "content": "plan"},
                    {"role": "user", "content": "/replay"},
                ],
                already_executed_indices={1},
            ),
        )

    # 17. shlex ValueError
    monkeypatch.setattr(
        step_mod, "extract_plan_with_status", lambda _c, yaml_position="any": (None, False)
    )
    orig_split = step_mod.shlex.split

    def fail_split(s):
        if s == "fail-me":
            raise ValueError("fail")
        return orig_split(s)

    monkeypatch.setattr(step_mod.shlex, "split", fail_split)
    working_shlex = [
        {"role": "assistant", "content": "```yaml\ncmd: fail-me\n```"},
        {"role": "user", "content": "/replay"},
    ]
    candidates_shlex = _collect_replay_candidates(
        step_mod=step_mod, context=_ctx(working=working_shlex)
    )
    assert candidates_shlex == []


def test_replay_dry_run_renders_operations_and_allows_executed_preview():
    import toas.step as step_mod

    working = [
        {
            "id": "m1",
            "role": "assistant",
            "content": (
                "```yaml\n"
                "- tool_name: read_file\n"
                "  args: {path: a.txt}\n"
                "- tool_name: exec\n"
                "  args: {argv: [git, status, --short, --branch]}\n"
                "- tool_name: search_files\n"
                "  args: {pattern: needle}\n"
                "- tool_name: echo_block\n"
                "  args: {content: hi}\n"
                "```"
            ),
        },
        {
            "id": "m2",
            "role": "assistant",
            "content": "```yaml\n- tool_name: echo\n  args: {}\n```",
        },
        {"role": "user", "content": "/replay"},
    ]
    events = [{"kind": "tool_request", "related_to": "m1", "payload": []}]

    # All-candidates dry-run derives executed status from events and shows concrete operations.
    out_all = handle_extract_replay_commands(
        "replay",
        ["--dry-run"],
        step_mod=step_mod,
        context=_ctx(working=working, events=events, already_executed_indices=None),
    )
    text_all = out_all[0]["content"]
    assert "replay dry-run: 2 candidate(s) (no execution)" in text_all
    assert (
        "4 ops: read_file(a.txt), exec(git status --short ...), search_files(needle), +1 more"
        in text_all
    )
    assert "[already executed; rerun requires --force]" in text_all
    assert "echo" in text_all
    assert "[not executed]" in text_all
    assert "confirm with: /replay --index <n|rN> [--force]" in text_all

    # Indexed dry-run on already-executed candidate succeeds without --force.
    out_one = handle_extract_replay_commands(
        "replay",
        ["--index", "#r1", "--dry-run"],
        step_mod=step_mod,
        context=_ctx(working=working, events=events, already_executed_indices=None),
    )
    text_one = out_one[0]["content"]
    assert "execution status: already executed (rerun requires --force)" in text_one
    assert "tool_name: read_file" in text_one
    assert "confirm with: /replay --index #r1 --force" in text_one

    # Single-candidate dry-run when already executed includes --force in confirmation hint.
    out_single_dry = handle_extract_replay_commands(
        "replay",
        ["--dry-run"],
        step_mod=step_mod,
        context=_ctx(
            working=[working[0], working[2]], events=events, already_executed_indices=None
        ),
    )
    assert "confirm with: /replay --index #r1 --force" in out_single_dry[0]["content"]

    # Empty plan candidate renders without failure.
    out_empty_plan = handle_extract_replay_commands(
        "replay",
        [],
        step_mod=step_mod,
        context=_ctx(
            working=[{"role": "assistant", "content": "```yaml\n[]\n```"}, working[2]],
            events=[],
            already_executed_indices=None,
        ),
    )
    assert "1. message #1 assistant: tool plan [#r1]" in out_empty_plan[0]["content"]
