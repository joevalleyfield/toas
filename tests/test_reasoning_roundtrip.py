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
    config_value_choices,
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
            targets=(
                TargetCatalogEntry(id="qwen4", endpoint="qwen-ep", model=model),
            ),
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
        base_settings=Settings(llm_base_url="http://127.0.0.1:8080/v1", llm_api_key="k", llm_model="fallback"),
        settings_sources={"model": "default", "endpoint": "default", "api_key": "default", "transport": "default"},
        policy=deps.generation_policy_from_config(config),
        stream_state={},
        invocation_port=port,
    )
    node = runner.generate(working)
    return persist_messages_and_llm_calls(events_path, [node])[0]


def test_reasoning_roundtrip_config_knob_choices_and_validation() -> None:
    assert OperatorConfig().llm.reasoning_roundtrip == "off"
    assert config_value_choices("llm.reasoning_roundtrip") == ("off", "same_route")
    assert parse_config_value("llm.reasoning_roundtrip", "SAME_ROUTE") == "same_route"
    updated = apply_dotted_override(OperatorConfig(), "llm.reasoning_roundtrip", "same_route")
    assert updated.llm.reasoning_roundtrip == "same_route"
    with pytest.raises(ValueError, match="llm.reasoning_roundtrip"):
        apply_overrides(OperatorConfig(), {"llm": {"reasoning_roundtrip": "cross_route"}})


def test_reasoning_roundtrip_default_off_vs_same_route_and_cli_agreement(
    tmp_path: Path, monkeypatch, capsys,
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
        {"role": "assistant", "content": "Final answer", "reasoning_content": "structured reasoning 1"},
        {"role": "user", "content": "Follow up"},
    ]

    # CLI `toas llm-input --envelope` renders carried reasoning cleanly
    monkeypatch.setattr(sys, "argv", ["toas", "llm-input", "--envelope"])
    cli.main()
    cli_out = capsys.readouterr().out
    assert "## TOAS:THINKING\nstructured reasoning 1\n## /TOAS:THINKING\n\nFinal answer" in cli_out

    # Live generation preparation agrees 1:1 with `toas llm-input --envelope`
    deps = build_step_cli_deps()
    opt_cfg = _make_route_config(base_url="http://127.0.0.1:8081/v1/", reasoning_roundtrip="same_route")
    runner = GenerationRunner(
        deps=deps,
        events_path=events_path,
        operator_config=opt_cfg,
        base_settings=Settings(llm_base_url="http://127.0.0.1:8080/v1", llm_api_key="k", llm_model="fallback"),
        settings_sources={"model": "default", "endpoint": "default", "api_key": "default", "transport": "default"},
        policy=deps.generation_policy_from_config(opt_cfg),
        stream_state={},
    )
    plan = runner.prepare_request([*user1, asst1, *user2])
    assert plan.messages == opt_in_env


def test_reasoning_roundtrip_eligibility_excludes_edits_fallbacks_mismatches_and_ambiguity(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".toas" / "config.toml").write_text(
        '[llm]\ntarget = "qwen4"\nreasoning_roundtrip = "same_route"\n\n'
        '[[llm.endpoints]]\nid = "qwen-ep"\nbase_url = "http://127.0.0.1:8081/v1"\n'
        'default_model = "qwen4-35b-a3b"\nprovider = "openai"\n\n'
        '[llm.targets.qwen4]\nendpoint = "qwen-ep"\nmodel = "qwen4-35b-a3b"\n',
        encoding="utf-8",
    )
    cfg = _make_route_config(reasoning_roundtrip="same_route")

    # 1. Eligible turn
    u1 = write_message_events(str(events_path), [{"role": "user", "content": "u1"}])
    a1_ok = _generate_turn(
        events_path=events_path, working=u1, config=cfg,
        assistant_content="ok answer", reasoning_content="valid thought",
    )
    # 2. Fallback origin turn
    u2 = write_message_events(str(events_path), [{"role": "user", "content": "u2", "parent": a1_ok["id"]}])
    a2_fb = _generate_turn(
        events_path=events_path, working=[*u1, a1_ok, *u2], config=cfg,
        assistant_content="fallback text", reasoning_content="fallback text", content_origin="reasoning_fallback",
    )
    # 3. Absent/blank reasoning turn
    u3 = write_message_events(str(events_path), [{"role": "user", "content": "u3", "parent": a2_fb["id"]}])
    a3_empty = _generate_turn(
        events_path=events_path, working=[*u1, a1_ok, *u2, a2_fb, *u3], config=cfg,
        assistant_content="no reasoning", reasoning_content="   ",
    )
    # 4. Authored/edited turn (no linked llm_call)
    a4_authored = write_message_events(
        str(events_path),
        [{"role": "assistant", "content": "operator edited reply", "parent": a3_empty["id"]}],
    )[0]
    # 5. Ambiguous attribution (two llm_calls linked to same canonical message_id)
    a5_ambig = _generate_turn(
        events_path=events_path, working=[*u1, a1_ok, *u2, a2_fb, *u3, a3_empty, a4_authored], config=cfg,
        assistant_content="dup reply", reasoning_content="first call thought",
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
    other_ep_cfg = _make_route_config(base_url="http://127.0.0.1:8082/v1", reasoning_roundtrip="same_route")
    a6_bad_url = _generate_turn(
        events_path=events_path, working=[a5_ambig], config=other_ep_cfg,
        assistant_content="other endpoint", reasoning_content="other ep thought",
    )
    # 7. Protocol mismatch
    other_proto_cfg = _make_route_config(provider="gemini-rest", reasoning_roundtrip="same_route")
    a7_bad_proto = _generate_turn(
        events_path=events_path, working=[a6_bad_url], config=other_proto_cfg,
        assistant_content="other proto", reasoning_content="other proto thought",
    )
    # 8. Requested model mismatch
    other_model_cfg = _make_route_config(model="qwen4-other", reasoning_roundtrip="same_route")
    a8_bad_model = _generate_turn(
        events_path=events_path, working=[a7_bad_proto], config=other_model_cfg,
        assistant_content="other model", reasoning_content="other model thought",
    )
    # 9. Missing provenance / failed call linked to turn
    a9_missing_prov = write_message_events(
        str(events_path),
        [{"role": "assistant", "content": "legacy call", "parent": a8_bad_model["id"]}],
    )[0]
    write_llm_call_record(
        str(events_path),
        request_messages=[],
        requested_model="qwen4-35b-a3b",
        response_content="legacy call",
        reasoning_content="missing url thought",
        api_protocol="openai",
        message_id=a9_missing_prov["id"],
    )
    a10_error = write_message_events(
        str(events_path),
        [{"role": "assistant", "content": "error call", "parent": a9_missing_prov["id"]}],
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
    assert by_content["ok answer"].get("reasoning_content") == "valid thought"
    for skipped in (
        "fallback text",
        "no reasoning",
        "operator edited reply",
        "dup reply",
        "other endpoint",
        "other proto",
        "other model",
        "legacy call",
        "error call",
    ):
        assert "reasoning_content" not in by_content[skipped]


def test_reasoning_roundtrip_skips_incomplete_route_and_legacy_ids(tmp_path: Path, monkeypatch) -> None:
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
    a_node = write_message_events(str(events2_path), [{"role": "assistant", "content": "a", "parent": m_nodes[0]["id"]}])[0]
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


@pytest.mark.parametrize(("provider", "transport"), [("openai", "chat_messages"), ("openai", "single_user_blob"), ("gemini-rest", "chat_messages")])
def test_live_http_step_serializes_reasoning_content_and_matches_envelope(
    tmp_path: Path, monkeypatch, capsys, provider: str, transport: str,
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
                    "candidates": [{"content": {"parts": [
                        {"text": f"Reasoning {idx}", "thought": True},
                        {"text": f"Answer {idx}", "thought": False},
                    ]}, "finishReason": "STOP"}],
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
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
        (tmp_path / ".toas" / "config.toml").write_text(
            '[llm]\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            'model = "qwen4-test"\n'
            f'provider = "{provider}"\n'
            'reasoning_roundtrip = "same_route"\n'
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

        session_path.write_text(
            session_path.read_text(encoding="utf-8") + "\n" + first_stdout + "\n## TOAS:USER\n\nSecond question\n",
            encoding="utf-8",
        )
        events_path = tmp_path / ".toas" / "events.jsonl"
        events_before = read_log(str(events_path))
        assert any(e.get("payload", {}).get("response", {}).get("reasoning_content") == "Reasoning 1"
                   for e in events_before if e.get("kind") == "llm_call")
        journal_prefix = events_path.read_bytes()
        authored_transcript = session_path.read_bytes()
        cli.run_step()
        capsys.readouterr()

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
        envelope = llm_input_messages(events_path=events_path, head_id=user2_id, envelope=True).messages
        assert envelope == expected
    finally:
        server.shutdown()
        server.server_close()


def test_cli_llm_input_envelope_unavailable_target_exits_cleanly(tmp_path: Path, monkeypatch) -> None:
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


def test_llm_input_envelope_unknown_endpoint_directive_falls_back_cleanly(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "empty_home"))
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    write_message_events(str(events_path), [{"role": "user", "content": "Hello\n/endpoint unknown-ep"}])
    out = llm_input_messages(events_path=events_path, envelope=True).messages
    assert out == [{"role": "user", "content": "Hello\n/endpoint unknown-ep"}]
