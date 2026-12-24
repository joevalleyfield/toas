import pytest

from toas.config import (
    CapabilityAdvertisementPolicy,
    EndpointCatalogEntry,
    LLMPolicy,
    OperatorConfig,
    TargetCatalogEntry,
)
from toas.llm import Settings
from toas.runtime.model_invocation_contracts import (
    ModelInvocationPort,
    ResolvedModelInvocation,
    build_native_tool_advertisement,
    default_model_invocation_port,
    resolve_model_invocation,
)


def test_resolve_model_invocation_is_independent_of_step_cli_deps(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    base_settings = Settings("http://model", "secret", "base", False, "chat_messages", True)

    invocation = resolve_model_invocation(
        working=[{"role": "user", "content": "hello"}],
        operator_config=OperatorConfig(),
        base_settings=base_settings,
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("Policy", (), {"extra_body": {}})(),
        events_path=events_path,
        project_messages=lambda _working: [{"role": "user", "content": "projected"}],
        selected_endpoint=lambda _working: None,
        selected_model=lambda _working: "transcript-model",
        secret_resolver=lambda **_kwargs: "resolved",
    )

    assert isinstance(invocation, ResolvedModelInvocation)
    assert invocation.messages[-1] == {"role": "user", "content": "projected"}
    assert invocation.selected_settings.llm_model == "transcript-model"
    assert invocation.selected_model_source == "transcript:/model"
    assert invocation.history == ({"role": "user", "content": "hello"},)


def test_model_invocation_port_is_an_explicit_provider_boundary():
    port = ModelInvocationPort(
        generate=lambda *_args, **_kwargs: {"content": "answer"},
        classify_error=lambda exc: exc,
        model_name=lambda settings: settings.llm_model,
        transient_error=RuntimeError,
        permanent_error=ValueError,
        stream_presenter=object,
        write_audit=lambda *_args, **_kwargs: None,
    )

    assert (
        port.generate(
            [], settings=Settings("", "", "m", False, "chat_messages", True), extra_body={}
        )["content"]
        == "answer"
    )


def test_selected_endpoint_provider_overrides_global_provider(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    config = OperatorConfig(
        llm=LLMPolicy(
            provider="openai",
            endpoints=(
                EndpointCatalogEntry(
                    id="gemini",
                    base_url="https://generativelanguage.googleapis.com",
                    provider="gemini-rest",
                    default_model="gemini-2.5-flash",
                ),
            ),
        )
    )
    base_settings = Settings(
        llm_base_url="http://default/v1",
        llm_model="default-model",
        llm_provider="openai",
    )

    invocation = resolve_model_invocation(
        working=[{"role": "user", "content": "/endpoint gemini"}],
        operator_config=config,
        base_settings=base_settings,
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=type("Policy", (), {"extra_body": {}})(),
        events_path=events_path,
        project_messages=lambda _working: [{"role": "user", "content": "projected"}],
    )

    assert invocation.selected_settings.llm_provider == "gemini-rest"


def test_active_target_overrides_legacy_fragments_and_generation(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"kind":"target_selection","payload":{"action":"set","target_id":"local"}}\n',
        encoding="utf-8",
    )
    config = OperatorConfig(
        llm=LLMPolicy(
            targets=(
                __import__("toas.config", fromlist=["TargetCatalogEntry"]).TargetCatalogEntry(
                    id="local", model="target-model"
                ),
            )
        ),
    )
    invocation = resolve_model_invocation(
        working=[{"role": "user", "content": "/endpoint legacy\n/model old"}],
        operator_config=config,
        base_settings=Settings(llm_base_url="http://default", llm_model="base"),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=type(
            "Policy",
            (),
            {"extra_body": {}, "max_tokens": None, "max_retries": 0, "retry_delay_s": 1.0},
        )(),
        events_path=events_path,
        project_messages=lambda _working: [{"role": "user", "content": "projected"}],
    )
    assert invocation.selected_settings.llm_model == "target-model"
    assert invocation.selected_model_source == "target:local"


def test_direct_target_selection_is_branch_visible_and_sibling_isolated(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"kind":"target_selection","payload":{"action":"set","target_id":"target-b"},"related_to":"off-branch-control"}\n',
        encoding="utf-8",
    )
    config = OperatorConfig(
        llm=LLMPolicy(
            targets=(
                TargetCatalogEntry(id="target-a", model="model-a"),
                TargetCatalogEntry(id="target-b", model="model-b"),
            ),
        ),
    )
    kwargs = {
        "operator_config": config,
        "base_settings": Settings(llm_base_url="http://default", llm_model="base"),
        "settings_sources": {
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        "policy": type(
            "Policy",
            (),
            {"extra_body": {}, "max_tokens": None, "max_retries": 0, "retry_delay_s": 1.0},
        )(),
        "events_path": events_path,
        "project_messages": lambda _working: [{"role": "user", "content": "projected"}],
    }

    selected = resolve_model_invocation(
        working=[
            {"id": "p0", "role": "user", "content": "P0"},
            {"id": "ignored", "role": "control", "content": None},
            {"id": "malformed", "role": "control", "content": "/model select 'unterminated"},
            {
                "id": "on-branch-control",
                "role": "control",
                "content": "Model selection: target=target-a",
            },
            {"id": "a2", "role": "assistant", "content": "restep"},
        ],
        llm_stream_mode="enabled",
        **kwargs,
    )
    sibling = resolve_model_invocation(
        working=[
            {"id": "p0", "role": "user", "content": "P0"},
            {"id": "sibling", "role": "assistant", "content": "restep"},
        ],
        **kwargs,
    )

    assert selected.selected_settings.llm_model == "model-a"
    assert selected.selected_model_source == "target:target-a"
    assert selected.selected_settings.llm_stream_mode == "enabled"
    assert sibling.selected_settings.llm_model == "base"


def test_unavailable_active_target_fails_closed(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"kind":"target_selection","payload":{"action":"set","target_id":"missing"}}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="active model target unavailable: missing"):
        resolve_model_invocation(
            working=[{"role": "user", "content": "/model old"}],
            operator_config=OperatorConfig(),
            base_settings=Settings(llm_base_url="http://default", llm_model="base"),
            settings_sources={
                "model": "default",
                "endpoint": "default",
                "api_key": "default",
                "transport": "default",
            },
            policy=type(
                "Policy",
                (),
                {"extra_body": {}, "max_tokens": None, "max_retries": 0, "retry_delay_s": 1.0},
            )(),
            events_path=events_path,
            project_messages=lambda _working: [{"role": "user", "content": "projected"}],
        )


def test_default_model_invocation_port_wires_default_runtime_dependencies():
    port = default_model_invocation_port()

    assert isinstance(port, ModelInvocationPort)
    assert port.generate.__name__ == "generate_assistant_message"
    assert port.classify_error.__name__ == "classify_generation_error"
    assert port.model_name.__name__ == "model_name"


def test_resolve_model_invocation_with_request_messages_and_discovered_select(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(EndpointCatalogEntry(id="ep1", base_url="http://ep1", models=("model-1",)),),
            targets=(TargetCatalogEntry(id="ep1-model-1", endpoint="ep1", model="model-1"),),
        ),
    )
    # 1. request_messages provided directly
    inv1 = resolve_model_invocation(
        working=[],
        request_messages=[{"role": "user", "content": "direct-request"}],
        operator_config=config,
        base_settings=Settings(llm_base_url="http://default", llm_model="base"),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=type(
            "Policy",
            (),
            {"extra_body": {}, "max_tokens": None, "max_retries": 0, "retry_delay_s": 1.0},
        )(),
        events_path=events_path,
        project_messages=lambda _w: [],
    )
    assert inv1.messages == [{"role": "user", "content": "direct-request"}]

    # 2. acknowledged /model select ENDPOINT MODEL in working; pending commands are inert
    inv2 = resolve_model_invocation(
        working=[
            {"role": "user", "content": "/model select ep1 model-1"},
            {
                "role": "user",
                "content": "### RESULT\n\nselected model: model-1\nendpoint: ep1\nselection takes effect on the next step",
            },
            {"role": "user", "content": "/model select ep1 unknown-model"},
            {"role": "user", "content": "/model select removed-endpoint model-1"},
        ],
        operator_config=config,
        base_settings=Settings(llm_base_url="http://default", llm_model="base"),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=type(
            "Policy",
            (),
            {"extra_body": {}, "max_tokens": None, "max_retries": 0, "retry_delay_s": 1.0},
        )(),
        events_path=events_path,
        project_messages=lambda _w: [{"role": "user", "content": "projected"}],
    )
    assert inv2.selected_settings.llm_model == "model-1"

    # 3. endpoint-only selection without active target
    inv3 = resolve_model_invocation(
        working=[
            {"role": "user", "content": "/endpoint ep1"},
        ],
        operator_config=OperatorConfig(
            llm=LLMPolicy(
                endpoints=(
                    EndpointCatalogEntry(id="ep1", base_url="http://ep1", models=("model-1",)),
                ),
            ),
        ),
        base_settings=Settings(llm_base_url="http://default", llm_model="base"),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=type(
            "Policy",
            (),
            {"extra_body": {}, "max_tokens": None, "max_retries": 0, "retry_delay_s": 1.0},
        )(),
        events_path=events_path,
        project_messages=lambda _w: [{"role": "user", "content": "projected"}],
    )
    assert inv3.endpoint_id == "ep1"
    assert inv3.selected_settings.llm_model == "model-1"


@pytest.mark.parametrize("provider", ["openai", "gemini-rest"])
def test_build_native_tool_advertisement_exposes_argument_enums(provider):
    config = OperatorConfig(
        capability_advertisement=CapabilityAdvertisementPolicy(
            profile="full",
            lane="native",
            native_tools=("find", "replace_block", "claim", "write_file"),
        ),
    )
    settings = Settings(
        llm_base_url="http://model",
        llm_model="test-model",
        llm_provider=provider,
        llm_transport_mode="chat_messages",
    )
    adv, advertised = build_native_tool_advertisement(
        selected_settings=settings,
        operator_config=config,
        settings_sources={"capability_advertisement.lane": "operator_config"},
    )
    assert adv is not None
    assert advertised == ["find", "replace_block", "claim", "write_file"]
    if provider == "gemini-rest":
        schemas = {
            decl["name"]: decl["parametersJsonSchema"]["properties"]
            for decl in adv["request_fields"]["tools"][0]["functionDeclarations"]
        }
    else:
        schemas = {
            tool["function"]["name"]: tool["function"]["parameters"]["properties"]
            for tool in adv["request_fields"]["tools"]
        }

    assert schemas["find"]["kind"] == {"type": "string", "enum": ["file", "dir", "any"]}
    assert schemas["replace_block"]["match_mode"] == {
        "type": "string",
        "enum": ["strict", "default", "lax"],
    }
    assert schemas["claim"]["action"] == {"type": "string", "enum": ["set", "retire"]}
    expected_spill_enum = ["head", "tail", "head_tail", "error_focus", "head_shuf_tail"]
    assert schemas["find"]["spill_mode"] == {"type": "string", "enum": expected_spill_enum}
    assert schemas["replace_block"]["spill_mode"] == {"type": "string", "enum": expected_spill_enum}
    assert "spill_mode" not in schemas["claim"]
    assert "spill_mode" not in schemas["write_file"]


@pytest.mark.parametrize(
    "role,content",
    [
        ("assistant", "Model selection: target=target-a"),
        ("user", "```text\nModel selection: target=target-a\n```"),
        ("user", "> Model selection: target=target-a"),
        ("user", "Model selection: target=target-b target=target-a"),
        ("user", "Model selection: target='unterminated"),
        ("user", "Model selection: target=target-a model=x"),
        ("user", "selected model target: target-a"),
        ("user", "### RESULT\n\nselected model target: target-a"),
        (
            "user",
            "### RESULT\n\nselected model: brand\nendpoint: ep\nselection takes effect on the next step",
        ),
    ],
)
def test_incidental_model_selection_text_is_inert(tmp_path, role, content):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    result = resolve_model_invocation(
        working=[
            {"role": "user", "content": "/model select target-b"},
            {"role": role, "content": content},
            {"role": "user", "content": "hello"},
        ],
        operator_config=OperatorConfig(
            llm=LLMPolicy(targets=(TargetCatalogEntry(id="target-a", model="model-a"),))
        ),
        base_settings=Settings(llm_base_url="http://default", llm_model="base"),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=type(
            "Policy",
            (),
            {"extra_body": {}, "max_tokens": None, "max_retries": 0, "retry_delay_s": 1.0},
        )(),
        events_path=events_path,
        project_messages=lambda _working: [{"role": "user", "content": "projected"}],
    )
    assert result.selected_settings.llm_model == "base"


@pytest.mark.parametrize(
    "resolution", ["created", "existing", "ambiguous", "missing", "full-id", "captured-source"]
)
def test_legacy_discovered_selection_uses_original_route(tmp_path, resolution):
    import json

    receipt = "selected model: brand\nendpoint: ep\nselection takes effect on the next step"
    args = ["ep", "org/old/brand" if resolution == "full-id" else "brand"]
    events = []
    if resolution in {"created", "existing", "ambiguous", "captured-source"}:
        events.extend(
            [
                {
                    "kind": "command_request",
                    "related_to": "n1",
                    "payload": {"id": "c1", "command": "model", "args": ["select", *args]},
                },
                {
                    "kind": "command_result",
                    "related_to": "c1",
                    "payload": {"ok": True, "content": receipt},
                },
            ]
        )
        if resolution == "existing":
            events.append(
                {
                    "kind": "policy_override",
                    "related_to": "n1",
                    "payload": {
                        "key": "llm.target",
                        "scope": "session",
                        "action": "set",
                        "value": "old",
                    },
                }
            )
        else:
            events.append(
                {
                    "kind": "config_override",
                    "related_to": "n1",
                    "payload": {
                        "llm": {
                            "target": "old",
                            "targets": {"old": {"endpoint": "ep", "model": "org/old/brand"}},
                        }
                    },
                }
            )
    if resolution in {"ambiguous", "captured-source"}:
        events.extend(
            [
                {
                    "kind": "command_request",
                    "related_to": "n2",
                    "payload": {"id": "c2", "command": "model", "args": ["select", *args]},
                },
                {
                    "kind": "command_result",
                    "related_to": "c2",
                    "payload": {"ok": True, "content": receipt},
                },
                {
                    "kind": "config_override",
                    "related_to": "n2",
                    "payload": {
                        "llm": {
                            "target": "new",
                            "targets": {"new": {"endpoint": "ep", "model": "org/new/brand"}},
                        }
                    },
                },
            ]
        )
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    command = {"role": "user", "content": "/model select " + " ".join(args)}
    if resolution == "captured-source":
        command["id"] = "n1"
    kwargs = {
        "working": [
            command,
            {"role": "user", "content": "### RESULT\n\n" + receipt},
            {"role": "user", "content": "hello"},
        ],
        "operator_config": OperatorConfig(
            llm=LLMPolicy(
                endpoints=(
                    EndpointCatalogEntry(id="ep", base_url="http://ep", models=("org/new/brand",)),
                ),
                targets=(TargetCatalogEntry(id="old", endpoint="ep", model="org/old/brand"),)
                if resolution == "existing"
                else (),
            )
        ),
        "base_settings": Settings(llm_base_url="http://default", llm_model="base"),
        "settings_sources": {
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        "policy": type(
            "Policy",
            (),
            {"extra_body": {}, "max_tokens": None, "max_retries": 0, "retry_delay_s": 1.0},
        )(),
        "events_path": events_path,
        "project_messages": lambda _working: [{"role": "user", "content": "projected"}],
    }
    if resolution in {"ambiguous", "missing"}:
        with pytest.raises(ValueError, match="repeat /model select"):
            resolve_model_invocation(**kwargs)
    else:
        assert resolve_model_invocation(**kwargs).selected_settings.llm_model == "org/old/brand"
