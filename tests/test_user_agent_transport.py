from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    import httpx

from toas.backend_policy import generation_policy_from_config
from toas.config import (
    OperatorConfig,
    apply_dotted_override,
    apply_overrides,
    config_from_file,
    parse_config_value,
)
from toas.llm import Settings, call_backend
from toas.runtime.model_invocation_contracts import resolve_model_invocation
from toas.runtime.model_targets import resolve_model_target, resolve_target_invocation
from toas.runtime.policy import PolicyResolver
from toas.runtime.policy_edges import build_config_sources
from toas.runtime.step_generation_runtime import _settings_with_stream_mode


def test_user_agent_validation_and_dotted_override():
    cfg = apply_dotted_override(
        OperatorConfig(),
        "llm.wire.user_agent",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) CustomAgent/3.1",
    )
    assert (
        cfg.llm.wire.user_agent == "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) CustomAgent/3.1"
    )

    reset = apply_dotted_override(cfg, "llm.wire.user_agent", "off")
    assert reset.llm.wire.user_agent == ""

    with pytest.raises(ValueError, match="edit toas.toml"):
        parse_config_value("llm.wire.user_agents", "{}")

    with pytest.raises(ValueError, match="expected a string"):
        apply_overrides(OperatorConfig(), {"llm": {"wire": {"user_agent": 123}}})

    with pytest.raises(ValueError, match="control characters"):
        apply_overrides(OperatorConfig(), {"llm": {"wire": {"user_agent": "bad\r\nX-Injected: 1"}}})

    with pytest.raises(ValueError, match="expected a table keyed by endpoint id"):
        apply_overrides(OperatorConfig(), {"llm": {"wire": {"user_agents": ["not-a-table"]}}})

    # Empty endpoint keys in user_agents table are ignored; None suppresses cleanly.
    merged = apply_overrides(
        OperatorConfig(),
        {"llm": {"wire": {"user_agents": {"": "ignored", "ep": None}}}},
    )
    assert merged.llm.wire.user_agents == {"ep": ""}


def test_user_agent_resolution_across_env_target_and_endpoint_routes(tmp_path, monkeypatch):
    cfg_path = tmp_path / "toas.toml"
    cfg_path.write_text(
        """
[[llm.endpoints]]
id = "go"
base_url = "https://opencode.ai/inference/go/openai/v1"
default_model = "kimi-k2.5"
profile = "opencode-go"

[[llm.endpoints]]
id = "plain"
base_url = "https://plain.example/v1"
default_model = "plain-model"

[[llm.endpoints]]
id = "muted"
base_url = "https://muted.example/v1"
default_model = "muted-model"

[llm.wire.user_agents]
muted = "off"

[llm.targets.go-target]
endpoint = "go"
model = "kimi-k2.5"

[llm.targets.muted-target]
endpoint = "muted"
""",
        encoding="utf-8",
    )
    cfg = config_from_file(cfg_path)

    # Env fallback when global llm.wire.user_agent is unset.
    monkeypatch.setenv("TOAS_LLM_USER_AGENT", "env-agent/0.9")
    sources = build_config_sources(file_nested={}, session_overrides={}, operator_config=cfg)
    assert sources["llm.wire.user_agent"] == "env"

    resolved = PolicyResolver().resolve_settings(cfg)
    assert resolved.settings.llm_user_agent == "env-agent/0.9"

    # Target routing: opencode-go uses profile UA; muted suppresses env UA; stream mode copy preserves UA.
    go_target = resolve_model_target(cfg, "go-target")
    assert go_target is not None
    go_inv = resolve_target_invocation(cfg, go_target, resolved.settings)
    assert go_inv is not None
    assert go_inv.settings.llm_user_agent == "toas/0.1.0"
    assert _settings_with_stream_mode(go_inv.settings, "enabled").llm_user_agent == "toas/0.1.0"

    muted_target = resolve_model_target(cfg, "muted-target")
    assert muted_target is not None
    muted_inv = resolve_target_invocation(cfg, muted_target, resolved.settings)
    assert muted_inv is not None
    assert muted_inv.settings.llm_user_agent == ""

    # Endpoint routing via resolve_model_invocation (`/endpoint go` vs `/endpoint plain`).
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    plan_go = resolve_model_invocation(
        working=[{"role": "user", "content": "hi"}],
        operator_config=cfg,
        base_settings=resolved.settings,
        settings_sources=resolved.sources,
        policy=generation_policy_from_config(cfg),
        events_path=events_path,
        project_messages=lambda msgs: msgs,
        selected_endpoint=lambda _w: "go",
        selected_model=lambda _w: None,
    )
    assert plan_go.selected_settings.llm_user_agent == "toas/0.1.0"

    plan_plain = resolve_model_invocation(
        working=[{"role": "user", "content": "hi"}],
        operator_config=cfg,
        base_settings=resolved.settings,
        settings_sources=resolved.sources,
        policy=generation_policy_from_config(cfg),
        events_path=events_path,
        project_messages=lambda msgs: msgs,
        selected_endpoint=lambda _w: "plain",
        selected_model=lambda _w: None,
    )
    assert plan_plain.selected_settings.llm_user_agent == "env-agent/0.9"


def test_openai_driver_sends_configured_or_default_user_agent_on_wire():
    import httpx
    from openai import OpenAI

    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.headers))
        payload = json.loads(request.content.decode("utf-8"))
        if payload.get("stream"):
            chunk = json.dumps(
                {
                    "id": "chatcmpl-1",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "m",
                    "choices": [
                        {"index": 0, "delta": {"content": "streamed"}, "finish_reason": "stop"}
                    ],
                }
            )
            return httpx.Response(
                200,
                content=f"data: {chunk}\n\ndata: [DONE]\n\n".encode(),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 0,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    client = OpenAI(
        api_key="oc_sk_test",
        base_url="http://127.0.0.1/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    # 1. Unset -> preserves OpenAI SDK default User-Agent.
    call_backend(
        [{"role": "user", "content": "hi"}],
        settings=Settings(llm_model="m", llm_api_key="oc_sk_test", llm_stream_mode="disabled"),
        client=client,
    )
    assert captured[-1]["user-agent"].startswith("OpenAI/Python")

    # 2. OpenCode Go good-citizen contract: product User-Agent + x-opencode-session + Bearer auth.
    call_backend(
        [{"role": "user", "content": "hi"}],
        settings=Settings(
            llm_model="m",
            llm_api_key="oc_sk_test",
            llm_stream_mode="disabled",
            llm_user_agent="toas/0.1.0",
            extra_headers=(("x-opencode-session", "toas_0123456789abcdef"),),
        ),
        client=client,
    )
    assert captured[-1]["user-agent"] == "toas/0.1.0"
    assert captured[-1]["x-opencode-session"] == "toas_0123456789abcdef"
    assert captured[-1]["authorization"] == "Bearer oc_sk_test"

    # 3. Streaming with full spoofed User-Agent.
    spoof = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) SpoofedAgent/9.9"
    resp = call_backend(
        [{"role": "user", "content": "hi"}],
        settings=Settings(
            llm_model="m", llm_api_key="oc_sk_test", llm_stream_mode="enabled", llm_user_agent=spoof
        ),
        client=client,
    )
    assert resp.content == "streamed"
    assert captured[-1]["user-agent"] == spoof


def test_gemini_rest_driver_sends_configured_or_default_user_agent_on_loopback():
    captured_uas: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            captured_uas.append(self.headers.get("User-Agent", ""))
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            if "streamGenerateContent" in self.path:
                body = b'data: {"candidates":[{"content":{"parts":[{"text":"hi-stream"}]},"finishReason":"STOP"}]}\n\n'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                body = json.dumps(
                    {
                        "candidates": [
                            {"content": {"parts": [{"text": "hi-rest"}]}, "finishReason": "STOP"}
                        ]
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"

        # 1. Unset -> preserves urllib default User-Agent.
        r1 = call_backend(
            [{"role": "user", "content": "hi"}],
            settings=Settings(
                llm_provider="gemini-rest",
                llm_base_url=base_url,
                llm_api_key="gk",
                llm_model="gemini-2.5-flash",
                llm_stream_mode="disabled",
            ),
        )
        assert r1.content == "hi-rest"
        assert captured_uas[-1].startswith("Python-urllib/")

        # 2. Configured UA on non-streaming Gemini REST.
        r2 = call_backend(
            [{"role": "user", "content": "hi"}],
            settings=Settings(
                llm_provider="gemini-rest",
                llm_base_url=base_url,
                llm_api_key="gk",
                llm_model="gemini-2.5-flash",
                llm_stream_mode="disabled",
                llm_user_agent="my-gemini-agent/2.0",
            ),
        )
        assert r2.content == "hi-rest"
        assert captured_uas[-1] == "my-gemini-agent/2.0"

        # 3. Configured UA on streaming Gemini REST.
        r3 = call_backend(
            [{"role": "user", "content": "hi"}],
            settings=Settings(
                llm_provider="gemini-rest",
                llm_base_url=base_url,
                llm_api_key="gk",
                llm_model="gemini-2.5-flash",
                llm_stream_mode="enabled",
                llm_user_agent="my-gemini-stream/3.0",
            ),
        )
        assert r3.content == "hi-stream"
        assert captured_uas[-1] == "my-gemini-stream/3.0"
    finally:
        server.shutdown()
        server.server_close()
