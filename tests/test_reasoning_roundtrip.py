from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from toas import cli
from toas.config import (
    EndpointCatalogEntry,
    LLMPolicy,
    OperatorConfig,
    TargetCatalogEntry,
    apply_dotted_override,
    apply_overrides,
    config_from_file,
    config_value_choices,
    flatten_config,
    parse_config_value,
)
from toas.graph import (
    read_log,
    write_config_override_record,
    write_llm_call_record,
    write_message_events,
)
from toas.llm import Settings
from toas.operator_api import llm_input_messages
from toas.runtime.model_invocation_contracts import default_model_invocation_port
from toas.runtime.policy_edges import serialize_operator_config_toml
from toas.runtime.session_step_edges import persist_messages_and_llm_calls
from toas.runtime.step_generation_cli_edges import build_step_cli_deps
from toas.runtime.step_generation_runtime import GenerationRunner


def _make_route_config(
    *,
    base_url: str = "http://127.0.0.1:8081/v1",
    model: str = "qwen4-35b-a3b",
    provider: str = "openai",
    reasoning_roundtrip: str = "same_route",
) -> OperatorConfig:
    return OperatorConfig(
        llm=LLMPolicy(
            target="qwen4",
            reasoning_roundtrip=reasoning_roundtrip,
            endpoints=(
                EndpointCatalogEntry(
                    id="qwen-ep",
                    base_url=base_url,
                    default_model=model,
                    provider=provider,
                ),
            ),
            targets=(TargetCatalogEntry(id="qwen4", endpoint="qwen-ep", model=model),),
        ),
    )


def _generate_turn(
    *,
    events_path: Path,
    working: list[dict],
    config: OperatorConfig,
    assistant_content: str,
    reasoning_content: str | None = "step-by-step chain",
    content_origin: str = "answer",
) -> dict:
    deps = build_step_cli_deps()
    base_port = default_model_invocation_port()
    port = type(base_port)(
        generate=lambda *_args, **_kwargs: {
            "role": "assistant",
            "content": assistant_content,
            "response": {
                "model": "Qwen 4",
                "reasoning_content": reasoning_content,
                "content_origin": content_origin,
            },
        },
        classify_error=base_port.classify_error,
        model_name=base_port.model_name,
        transient_error=base_port.transient_error,
        permanent_error=base_port.permanent_error,
        stream_presenter=base_port.stream_presenter,
        write_audit=base_port.write_audit,
    )
    runner = GenerationRunner(
        deps=deps,
        events_path=events_path,
        operator_config=config,
        base_settings=Settings(
            llm_base_url="http://127.0.0.1:8080/v1", llm_api_key="k", llm_model="fallback"
        ),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=deps.generation_policy_from_config(config),
        stream_state={},
        invocation_port=port,
    )
    node = runner.generate(working)
    return persist_messages_and_llm_calls(events_path, [node])[0]


def test_reasoning_roundtrip_config_knob_choices_and_validation() -> None:
    assert OperatorConfig().llm.reasoning_roundtrip == "off"
    assert config_value_choices("llm.reasoning_roundtrip") == ("off", "same_route", "cross_route")
    assert parse_config_value("llm.reasoning_roundtrip", "SAME_ROUTE") == "same_route"
    updated = apply_dotted_override(OperatorConfig(), "llm.reasoning_roundtrip", "same_route")
    assert updated.llm.reasoning_roundtrip == "same_route"
    with pytest.raises(ValueError, match="llm.reasoning_roundtrip"):
        apply_overrides(OperatorConfig(), {"llm": {"reasoning_roundtrip": "all_routes"}})
    with pytest.raises(ValueError, match="edit toas.toml"):
        parse_config_value("llm.wire.reasoning_roundtrip_destinations", "[]")


@pytest.mark.parametrize(
    "destinations",
    [
        {"base_url": "http://localhost:8081/v1", "model": "qwen"},
        [{"base_url": "http://localhost:8081/v1"}],
        [{"base_url": 8081, "model": "qwen"}],
        [{"base_url": "/", "model": "qwen"}],
        [{"base_url": "http://localhost:8081/v1", "model": 1}],
        [{"base_url": "http://localhost:8081/v1", "model": ""}],
    ],
)
def test_cross_route_destination_requires_url_and_exact_model(destinations: object) -> None:
    with pytest.raises(ValueError, match="llm.wire.reasoning_roundtrip_destinations"):
        apply_overrides(
            OperatorConfig(), {"llm": {"wire": {"reasoning_roundtrip_destinations": destinations}}}
        )


def test_cross_route_destination_list_survives_export_and_can_be_cleared(tmp_path: Path) -> None:
    key = "reasoning_roundtrip_destinations"
    entries = [{"base_url": "http://localhost:8081/v1/", "model": "qwen"}]
    cfg = apply_overrides(OperatorConfig(), {"llm": {"wire": {key: entries}}})
    assert flatten_config(cfg)[f"llm.wire.{key}"] == (
        {"base_url": "http://localhost:8081/v1", "model": "qwen"},
    )
    saved = tmp_path / "toas.toml"
    saved.write_text(serialize_operator_config_toml(cfg), encoding="utf-8")
    loaded = config_from_file(saved)
    assert (
        loaded.llm.wire.reasoning_roundtrip_destinations
        == cfg.llm.wire.reasoning_roundtrip_destinations
    )
    cleared = apply_overrides(loaded, {"llm": {"wire": {key: []}}})
    assert flatten_config(cleared)[f"llm.wire.{key}"] == ()


def test_reasoning_roundtrip_default_off_vs_same_route_and_cli_agreement(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    events_path = tmp_path / ".toas" / "events.jsonl"
    (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".toas" / "config.toml").write_text(
        '[llm]\ntarget = "qwen4"\n\n'
        '[[llm.endpoints]]\nid = "qwen-ep"\nbase_url = "http://127.0.0.1:8081/v1/"\n'
        'default_model = "qwen4-35b-a3b"\nprovider = "openai"\n\n'
        '[llm.targets.qwen4]\nendpoint = "qwen-ep"\nmodel = "qwen4-35b-a3b"\n',
        encoding="utf-8",
    )

    user1 = write_message_events(str(events_path), [{"role": "user", "content": "First prompt"}])
    route_cfg = _make_route_config(base_url="http://127.0.0.1:8081/v1", reasoning_roundtrip="off")
    asst1 = _generate_turn(
        events_path=events_path,
        working=user1,
        config=route_cfg,
        assistant_content="<think>inline draft</think>\nFinal answer",
        reasoning_content="structured reasoning 1",
    )
    user2 = write_message_events(
        str(events_path),
        [{"role": "user", "content": "Follow up", "parent": asst1["id"]}],
    )

    # Default off omits reasoning_content and strips inline <think>
    default_env = llm_input_messages(events_path=events_path, envelope=True).messages
    assert default_env == [
        {"role": "user", "content": "First prompt"},
        {"role": "assistant", "content": "Final answer"},
        {"role": "user", "content": "Follow up"},
    ]

    # Opt in via session config override
    write_config_override_record(str(events_path), {"llm": {"reasoning_roundtrip": "same_route"}})
    core_only = llm_input_messages(events_path=events_path, envelope=False).messages
    assert core_only == default_env

    opt_in_env = llm_input_messages(events_path=events_path, envelope=True).messages
    assert opt_in_env == [
        {"role": "user", "content": "First prompt"},
        {
            "role": "assistant",
            "content": "Final answer",
            "reasoning_content": "structured reasoning 1",
        },
        {"role": "user", "content": "Follow up"},
    ]

    # CLI `toas llm-input --envelope` renders carried reasoning cleanly
    monkeypatch.setattr(sys, "argv", ["toas", "llm-input", "--envelope"])
    cli.main()
    cli_out = capsys.readouterr().out
    assert "## TOAS:THINKING\nstructured reasoning 1\n## /TOAS:THINKING\n\nFinal answer" in cli_out

    # Live generation preparation agrees 1:1 with `toas llm-input --envelope`
    deps = build_step_cli_deps()
    opt_cfg = _make_route_config(
        base_url="http://127.0.0.1:8081/v1/", reasoning_roundtrip="same_route"
    )
    runner = GenerationRunner(
        deps=deps,
        events_path=events_path,
        operator_config=opt_cfg,
        base_settings=Settings(
            llm_base_url="http://127.0.0.1:8080/v1", llm_api_key="k", llm_model="fallback"
        ),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=deps.generation_policy_from_config(opt_cfg),
        stream_state={},
    )
    plan = runner.prepare_request([*user1, asst1, *user2])
    assert plan.messages == opt_in_env


@pytest.mark.parametrize(
    ("mode", "destination_url", "destination_model", "expected_cross_route"),
    [
        ("off", "http://127.0.0.1:8081/v1", "qwen4-35b-a3b", False),
        ("same_route", "http://127.0.0.1:8081/v1", "qwen4-35b-a3b", False),
        ("cross_route", "http://127.0.0.1:8081/v1/", "qwen4-35b-a3b", True),
        ("cross_route", "http://127.0.0.1:8082/v1", "qwen4-35b-a3b", False),
        ("cross_route", "http://127.0.0.1:8081/v1", "qwen4-other", False),
    ],
)
def test_reasoning_roundtrip_eligibility_after_resolving_destination(
    tmp_path: Path,
    monkeypatch,
    mode: str,
    destination_url: str,
    destination_model: str,
    expected_cross_route: bool,
) -> None:
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".toas" / "config.toml").write_text(
        f'[llm]\ntarget = "qwen4"\nreasoning_roundtrip = "{mode}"\n'
        "[llm.wire]\n"
        "reasoning_roundtrip_destinations = ["
        f'{{base_url = "{destination_url}", model = "{destination_model}"}}]\n\n'
        '[[llm.endpoints]]\nid = "qwen-ep"\nbase_url = "http://127.0.0.1:8081/v1"\n'
        'default_model = "qwen4-35b-a3b"\nprovider = "openai"\n\n'
        '[llm.targets.qwen4]\nendpoint = "qwen-ep"\nmodel = "qwen4-35b-a3b"\n',
        encoding="utf-8",
    )
    cfg = _make_route_config(reasoning_roundtrip="same_route")

    # 1. Eligible turn
    u1 = write_message_events(str(events_path), [{"role": "user", "content": "u1"}])
    a1_ok = _generate_turn(
        events_path=events_path,
        working=u1,
        config=cfg,
        assistant_content="ok answer",
        reasoning_content="valid thought",
    )
    # 2. Fallback origin turn
    u2 = write_message_events(
        str(events_path), [{"role": "user", "content": "u2", "parent": a1_ok["id"]}]
    )
    a2_fb = _generate_turn(
        events_path=events_path,
        working=[*u1, a1_ok, *u2],
        config=cfg,
        assistant_content="fallback text",
        reasoning_content="fallback text",
        content_origin="reasoning_fallback",
    )
    # 3. Absent/blank reasoning turn
    u3 = write_message_events(
        str(events_path), [{"role": "user", "content": "u3", "parent": a2_fb["id"]}]
    )
    a3_empty = _generate_turn(
        events_path=events_path,
        working=[*u1, a1_ok, *u2, a2_fb, *u3],
        config=cfg,
        assistant_content="no reasoning",
        reasoning_content="   ",
    )
    # 4. Authored/edited turn (no linked llm_call)
    a4_authored = write_message_events(
        str(events_path),
        [{"role": "assistant", "content": "operator edited reply", "parent": a3_empty["id"]}],
    )[0]
    # 5. Ambiguous attribution (two llm_calls linked to same canonical message_id)
    a5_ambig = _generate_turn(
        events_path=events_path,
        working=[*u1, a1_ok, *u2, a2_fb, *u3, a3_empty, a4_authored],
        config=cfg,
        assistant_content="dup reply",
        reasoning_content="first call thought",
    )
    write_llm_call_record(
        str(events_path),
        request_messages=[],
        requested_model="qwen4-35b-a3b",
        response_content="dup reply",
        reasoning_content="second call thought",
        endpoint_base_url="http://127.0.0.1:8081/v1",
        api_protocol="openai",
        message_id=a5_ambig["id"],
    )
    # 6. Endpoint URL mismatch
    other_ep_cfg = _make_route_config(
        base_url="http://127.0.0.1:8082/v1", reasoning_roundtrip="same_route"
    )
    a6_bad_url = _generate_turn(
        events_path=events_path,
        working=[a5_ambig],
        config=other_ep_cfg,
        assistant_content="other endpoint",
        reasoning_content="other ep thought",
    )
    # 7. Protocol mismatch
    other_proto_cfg = _make_route_config(provider="gemini-rest", reasoning_roundtrip="same_route")
    a7_bad_proto = _generate_turn(
        events_path=events_path,
        working=[a6_bad_url],
        config=other_proto_cfg,
        assistant_content="other proto",
        reasoning_content="other proto thought",
    )
    # 8. Requested model mismatch
    other_model_cfg = _make_route_config(model="qwen4-other", reasoning_roundtrip="same_route")
    a8_bad_model = _generate_turn(
        events_path=events_path,
        working=[a7_bad_proto],
        config=other_model_cfg,
        assistant_content="other model",
        reasoning_content="other model thought",
    )
    # 9. Missing or invalid provenance of an otherwise ordinary answer.
    last = a8_bad_model
    for title, url in (("legacy call", None), ("invalid route", "/")):
        last = write_message_events(
            str(events_path),
            [{"role": "assistant", "content": title, "parent": last["id"]}],
        )[0]
        write_llm_call_record(
            str(events_path),
            request_messages=[],
            requested_model="qwen4-35b-a3b",
            response_content=title,
            reasoning_content="missing url thought",
            endpoint_base_url=url,
            api_protocol="openai",
            message_id=last["id"],
        )
    a10_error = write_message_events(
        str(events_path),
        [{"role": "assistant", "content": "error call", "parent": last["id"]}],
    )[0]
    write_llm_call_record(
        str(events_path),
        request_messages=[],
        requested_model="qwen4-35b-a3b",
        error="boom",
        error_class="transient",
        endpoint_base_url="http://127.0.0.1:8081/v1",
        api_protocol="openai",
        message_id=a10_error["id"],
    )

    envelope = llm_input_messages(events_path=events_path, envelope=True).messages
    by_content = {msg["content"]: msg for msg in envelope if msg["role"] == "assistant"}
    expected = {"ok answer": "valid thought"} if mode != "off" else {}
    if expected_cross_route:
        expected.update(
            {
                "other endpoint": "other ep thought",
                "other proto": "other proto thought",
                "other model": "other model thought",
            }
        )
    assert {
        content: msg["reasoning_content"]
        for content, msg in by_content.items()
        if "reasoning_content" in msg
    } == expected
    assert {
        "fallback text",
        "no reasoning",
        "operator edited reply",
        "dup reply",
        "legacy call",
        "invalid route",
        "error call",
    } <= by_content.keys()


def test_reasoning_roundtrip_skips_incomplete_route_and_legacy_ids(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hi","metadata":{}}\n'
        '{"id":"n2","parent":"n1","role":"assistant","content":"hello","metadata":{}}\n'
        '{"kind":"llm_call","payload":{"requested_model":"m","endpoint_base_url":"http://127.0.0.1:8081/v1",'
        '"api_protocol":"openai","response":{"content":"hello","reasoning_content":"r"},"message_id":"n2"}}\n',
        encoding="utf-8",
    )
    (tmp_path / ".toas" / "config.toml").write_text(
        '[llm]\nreasoning_roundtrip = "same_route"\nbase_url = ""\nmodel = ""\n',
        encoding="utf-8",
    )
    # Legacy n2 id is ineligible
    assert llm_input_messages(events_path=events_path, envelope=True).messages == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]
    # Incomplete route (empty model) returns empty reasoning map cleanly
    monkeypatch.setenv("HOME", str(tmp_path / "empty_home"))
    monkeypatch.setenv("TOAS_LLM_MODEL", "")
    events2_path = tmp_path / ".toas" / "events2.jsonl"
    m_nodes = write_message_events(str(events2_path), [{"role": "user", "content": "u"}])
    a_node = write_message_events(
        str(events2_path), [{"role": "assistant", "content": "a", "parent": m_nodes[0]["id"]}]
    )[0]
    write_llm_call_record(
        str(events2_path),
        request_messages=[],
        requested_model="",
        response_content="a",
        reasoning_content="r",
        endpoint_base_url="http://127.0.0.1:8081/v1",
        api_protocol="openai",
        message_id=a_node["id"],
    )
    out = llm_input_messages(events_path=events2_path, head_id=a_node["id"], envelope=True).messages
    assert out == [{"role": "user", "content": "u"}, {"role": "assistant", "content": "a"}]


@pytest.mark.parametrize(
    ("provider", "transport", "switch_route"),
    [
        ("openai", "chat_messages", False),
        ("openai", "single_user_blob", False),
        ("gemini-rest", "chat_messages", False),
        ("openai", "chat_messages", True),
        ("openai", "single_user_blob", True),
        ("gemini-rest", "chat_messages", True),
    ],
)
def test_live_http_step_serializes_reasoning_content_and_matches_envelope(
    tmp_path: Path,
    monkeypatch,
    capsys,
    provider: str,
    transport: str,
    switch_route: bool,
) -> None:
    import toas.llm as llm_module

    monkeypatch.setattr(llm_module, "_client", None)
    monkeypatch.setattr(llm_module, "_client_key", None)
    seen_requests: list[dict] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            seen_requests.append(json.loads(self.rfile.read(length).decode("utf-8")))
            idx = len(seen_requests)
            payload = {
                "id": f"chatcmpl-{idx}",
                "object": "chat.completion",
                "model": "qwen4-test",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": f"Answer {idx}",
                            "reasoning_content": f"Reasoning {idx}",
                        },
                        "finish_reason": "stop",
                    }
                ],
            }
            if provider == "gemini-rest":
                payload = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": f"Reasoning {idx}", "thought": True},
                                    {"text": f"Answer {idx}", "thought": False},
                                ]
                            },
                            "finishReason": "STOP",
                        }
                    ],
                }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
        base_url = f"http://127.0.0.1:{port}/v1"
        mode = "cross_route" if switch_route else "same_route"
        (tmp_path / ".toas" / "config.toml").write_text(
            "[llm]\n"
            f'base_url = "{base_url}"\n'
            'model = "qwen4-test"\n'
            f'provider = "{provider}"\n'
            f'reasoning_roundtrip = "{mode}"\n'
            "[llm.wire]\n"
            f'reasoning_roundtrip_destinations = [{{base_url = "{base_url}", model = "destination-model"}}]\n'
            "[llm.endpoints.local]\n"
            f'base_url = "{base_url}"\nprovider = "{provider}"\n'
            '[llm.targets.destination]\nendpoint = "local"\nmodel = "destination-model"\n'
            '[llm.targets.unapproved]\nendpoint = "local"\nmodel = "unapproved-model"\n'
            f'[generation]\ntransport_mode = "{transport}"\n'
            '[runtime]\nstreaming_mode = "disabled"\n',
            encoding="utf-8",
        )
        session_path = tmp_path / ".toas" / "session.md"
        session_path.write_text("## TOAS:USER\n\nFirst question\n", encoding="utf-8")
        cli.run_step()
        first_stdout = capsys.readouterr().out
        assert len(seen_requests) == 1
        assert "Answer 1" in first_stdout
        assert "Reasoning 1" not in first_stdout
        if provider == "openai" and transport == "chat_messages":
            assert seen_requests[0]["messages"] == [{"role": "user", "content": "First question"}]

        def select(target: str) -> None:
            with session_path.open("a", encoding="utf-8") as session:
                session.write(f"\n## TOAS:CONTROL\n\n/model select {target}\n")
            cli.run_step()
            selection = capsys.readouterr().out
            assert f"Model selection: target={target}" in selection
            with session_path.open("a", encoding="utf-8") as session:
                session.write(selection)

        with session_path.open("a", encoding="utf-8") as session:
            session.write("\n" + first_stdout)
        if switch_route:
            select("destination")
        with session_path.open("a", encoding="utf-8") as session:
            session.write("\n## TOAS:USER\n\nSecond question\n")
        events_path = tmp_path / ".toas" / "events.jsonl"
        events_before = read_log(str(events_path))
        assert any(
            e.get("payload", {}).get("response", {}).get("reasoning_content") == "Reasoning 1"
            for e in events_before
            if e.get("kind") == "llm_call"
        )
        journal_prefix = events_path.read_bytes()
        authored_transcript = session_path.read_bytes()
        cli.run_step()
        second_stdout = capsys.readouterr().out

        assert len(seen_requests) == 2
        assert events_path.read_bytes().startswith(journal_prefix)
        assert session_path.read_bytes() == authored_transcript
        expected = [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "Answer 1"},
            {"role": "user", "content": "Second question"},
        ]
        if provider == "openai" and transport == "chat_messages":
            expected[1]["reasoning_content"] = "Reasoning 1"
            assert seen_requests[1]["messages"] == expected
        elif provider == "gemini-rest":
            assert seen_requests[1]["contents"] == [
                {"role": "user", "parts": [{"text": "First question"}]},
                {"role": "model", "parts": [{"text": "Answer 1"}]},
                {"role": "user", "parts": [{"text": "Second question"}]},
            ]
        else:
            assert "Reasoning 1" not in seen_requests[1]["messages"][0]["content"]
            assert "Answer 1" in seen_requests[1]["messages"][0]["content"]

        # Envelope for the pre-second-step user turn agrees with the outgoing request messages
        user2_id = next(
            e["id"]
            for e in read_log(str(events_path))
            if e.get("role") == "user" and e.get("content") == "Second question"
        )
        envelope = llm_input_messages(
            events_path=events_path, head_id=user2_id, envelope=True
        ).messages
        assert envelope == expected

        if switch_route and provider == "openai" and transport == "chat_messages":
            assert seen_requests[1]["model"] == "destination-model"
            with session_path.open("a", encoding="utf-8") as session:
                session.write("\n" + second_stdout)
            select("unapproved")
            with session_path.open("a", encoding="utf-8") as session:
                session.write("\n## TOAS:USER\n\nThird question\n")
            cli.run_step()
            assert "Answer 3" in capsys.readouterr().out
            assert seen_requests[2]["model"] == "unapproved-model"
            assert not any("reasoning_content" in item for item in seen_requests[2]["messages"])
    finally:
        server.shutdown()
        server.server_close()


def test_cli_llm_input_envelope_unavailable_target_exits_cleanly(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n0","parent":null,"role":"user","content":"hi","metadata":{}}\n'
        '{"kind":"target_selection","payload":{"action":"set","target_id":"missing"}}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["toas", "llm-input", "--envelope"])
    with pytest.raises(SystemExit, match="llm-input: active model target unavailable: missing"):
        cli.main()


def test_llm_input_envelope_unknown_endpoint_directive_falls_back_cleanly(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "empty_home"))
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    write_message_events(
        str(events_path), [{"role": "user", "content": "Hello\n/endpoint unknown-ep"}]
    )
    out = llm_input_messages(events_path=events_path, envelope=True).messages
    assert out == [{"role": "user", "content": "Hello\n/endpoint unknown-ep"}]
