from __future__ import annotations

import http.server
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from toas.cli import main as cli_main
from toas.config import OperatorConfig, apply_dotted_override, apply_overrides
from toas.graph import read_log
from toas.llm import Settings, call_backend
from toas.runtime.continuation_affinity import (
    derive_continuation_id,
    parse_continuation_carriers,
    resolve_continuation_affinity,
    validate_continuation_strategy,
)


def _start_capture_server(responses: list[tuple[int, dict[str, str], bytes]]):
    captured: list[dict] = []
    idx = 0

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal idx
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            captured.append(
                {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": json.loads(raw.decode("utf-8")) if raw else {},
                }
            )
            status, headers, body = responses[min(idx, len(responses) - 1)]
            idx += 1
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    return server, captured


def test_continuation_strategy_and_carrier_validation():
    assert validate_continuation_strategy("off") == "off"
    assert validate_continuation_strategy("SESSION") == "session"
    assert validate_continuation_strategy("branch") == "branch"
    assert validate_continuation_strategy("literal:ses_abc-123.v1") == "literal:ses_abc-123.v1"

    for bad in (123, "unknown", "literal:", "literal:has space", "literal:" + "a" * 65):
        with pytest.raises(ValueError):
            validate_continuation_strategy(bad)

    assert parse_continuation_carriers(None) == ()
    assert parse_continuation_carriers("") == ()
    assert parse_continuation_carriers("off") == ()
    assert parse_continuation_carriers("body:prompt_cache_key") == ("body:prompt_cache_key",)
    assert parse_continuation_carriers(
        [
            "header:x-opencode-session",
            "body:prompt_cache_key",
            "header:x-opencode-session",
            "off",
            "",
        ]
    ) == ("header:x-opencode-session", "body:prompt_cache_key")
    assert parse_continuation_carriers(["body:metadata.session_id"]) == (
        "body:metadata.session_id",
    )

    for bad_carrier in (
        42,
        [42],
        "prompt_cache_key",
        "query:session",
        "header:",
        "header:Authorization",
        "header:x-goog-api-key",
        "header:bad header",
        "body:bad-field",
        "body:123bad",
    ):
        with pytest.raises(ValueError):
            parse_continuation_carriers(bad_carrier)

    cfg = apply_dotted_override(OperatorConfig(), "llm.wire.continuation.strategy", "session")
    assert cfg.llm.continuation.strategy == "session"
    cfg_lit = apply_dotted_override(
        OperatorConfig(), "llm.wire.continuation.strategy", "literal:team-key"
    )
    assert cfg_lit.llm.continuation.strategy == "literal:team-key"
    with pytest.raises(ValueError, match="cannot be set via /config set"):
        apply_dotted_override(OperatorConfig(), "llm.wire.continuation.carriers", "x")


def test_continuation_id_derivation_session_branch_and_fallbacks(tmp_path: Path):
    events_path = tmp_path / "events.jsonl"
    assert (
        derive_continuation_id(strategy="off", working=[], events=[], events_path=events_path)
        is None
    )
    assert (
        derive_continuation_id(
            strategy="literal:pin-1", working=[], events=[], events_path=events_path
        )
        == "pin-1"
    )

    # Fallback order: events_path -> events root -> working root
    path_id = derive_continuation_id(
        strategy="session", working=[], events=[], events_path=events_path
    )
    assert path_id is not None and path_id.startswith("toas_") and len(path_id) <= 64

    events_only = [
        {"type": "control", "id": "c1"},
        {"type": "message", "id": "m_root", "parent": None},
    ]
    ev_id = derive_continuation_id(
        strategy="session",
        working=[{"role": "user", "content": "hi"}],
        events=events_only,
        events_path=events_path,
    )
    work_id = derive_continuation_id(
        strategy="session",
        working=[{"id": "m_root", "parent": None}],
        events=events_only,
        events_path=events_path,
    )
    assert ev_id == work_id

    # Linear turns keep the same session and branch ID
    linear_events = [
        {"type": "control", "id": "c0"},
        {"type": "message", "id": None, "parent": None},
        {"type": "message", "id": "m1", "parent": None},
        {"type": "message", "id": "m2", "parent": "m1"},
    ]
    w1 = [{"id": "m1", "parent": None}]
    w2 = [
        {"id": "m1", "parent": None},
        {"id": "m2", "parent": "m1"},
        {"role": "user", "content": "unsynced"},
    ]
    assert derive_continuation_id(
        strategy="session", working=w1, events=linear_events, events_path=events_path
    ) == (
        derive_continuation_id(
            strategy="session", working=w2, events=linear_events, events_path=events_path
        )
    )
    assert derive_continuation_id(
        strategy="branch", working=w1, events=linear_events, events_path=events_path
    ) == (
        derive_continuation_id(
            strategy="branch", working=w2, events=linear_events, events_path=events_path
        )
    )

    # Sibling branch under m1 shares session ID, diverges on branch ID
    branched_events = [
        *linear_events,
        {"type": "message", "id": "m2b", "parent": "m1"},
    ]
    branch_a = [{"id": "m1", "parent": None}, {"id": "m2", "parent": "m1"}]
    branch_b = [{"id": "m1", "parent": None}, {"id": "m2b", "parent": "m1"}]
    assert derive_continuation_id(
        strategy="session", working=branch_a, events=branched_events, events_path=events_path
    ) == (
        derive_continuation_id(
            strategy="session", working=branch_b, events=branched_events, events_path=events_path
        )
    )
    assert derive_continuation_id(
        strategy="branch", working=branch_a, events=branched_events, events_path=events_path
    ) != (
        derive_continuation_id(
            strategy="branch", working=branch_b, events=branched_events, events_path=events_path
        )
    )


def test_continuation_affinity_nested_body_and_gemini_body_guard(tmp_path: Path):
    events_path = tmp_path / "events.jsonl"
    assert (
        resolve_continuation_affinity(
            strategy="session",
            carriers=(),
            provider="openai",
            working=[],
            events=[],
            events_path=events_path,
        )
        is None
    )
    assert (
        resolve_continuation_affinity(
            strategy="off",
            carriers=("body:prompt_cache_key",),
            provider="openai",
            working=[],
            events=[],
            events_path=events_path,
        )
        is None
    )

    nested = resolve_continuation_affinity(
        strategy="literal:k1",
        carriers=("header:x-session-id", "body:metadata.session_id"),
        provider="openai",
        working=[],
        events=[],
        events_path=events_path,
    )
    assert nested is not None
    assert nested.headers == {"x-session-id": "k1"}
    assert nested.body_fields == {"metadata": {"session_id": "k1"}}
    assert nested.audit_dict() == {
        "strategy": "literal:k1",
        "value": "k1",
        "carriers": ["header:x-session-id", "body:metadata.session_id"],
    }

    gemini_err = resolve_continuation_affinity(
        strategy="literal:k1",
        carriers=("body:prompt_cache_key",),
        provider="gemini-rest",
        working=[],
        events=[],
        events_path=events_path,
    )
    assert gemini_err is not None
    assert "gemini-rest" in gemini_err.error
    assert "error" in gemini_err.audit_dict()


def test_openai_and_gemini_usage_cached_tokens_extraction():
    # OpenAI non-streaming: prompt_tokens_details, input_tokens_details, prompt_cache_hit_tokens, cache_read_input_tokens
    def _fake_client(usage_obj):
        msg = SimpleNamespace(content="ok", reasoning_content=None, tool_calls=None)
        resp = SimpleNamespace(
            choices=[SimpleNamespace(message=msg, finish_reason="stop")],
            model="m1",
            usage=usage_obj,
        )
        captured_kwargs: dict = {}

        def _create(**kwargs):
            captured_kwargs.update(kwargs)
            return resp

        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
        ), captured_kwargs

    for usage_obj, expected_cached in [
        (
            SimpleNamespace(
                prompt_tokens=100,
                completion_tokens=10,
                total_tokens=110,
                prompt_tokens_details=SimpleNamespace(cached_tokens=64),
            ),
            64,
        ),
        (
            {
                "prompt_tokens": 100,
                "completion_tokens": 10,
                "total_tokens": 110,
                "input_tokens_details": {"cached_tokens": 32},
            },
            32,
        ),
        (
            SimpleNamespace(
                prompt_tokens=100,
                completion_tokens=10,
                total_tokens=110,
                prompt_cache_hit_tokens=48,
            ),
            48,
        ),
        (
            SimpleNamespace(
                prompt_tokens=100,
                completion_tokens=10,
                total_tokens=110,
                cache_read_input_tokens=16,
            ),
            16,
        ),
    ]:
        client, kwargs = _fake_client(usage_obj)
        res = call_backend(
            [{"role": "user", "content": "hi"}],
            settings=Settings(
                llm_provider="openai",
                llm_stream_mode="disabled",
                extra_headers=(("x-opencode-session", "ses_1"),),
            ),
            client=client,
        )
        assert res.usage is not None and res.usage["cached_tokens"] == expected_cached
        assert kwargs["extra_headers"] == {"x-opencode-session": "ses_1"}

    # OpenAI streaming with extra_headers + cached_tokens
    stream_kwargs: dict = {}

    def _stream_create(**kwargs):
        stream_kwargs.update(kwargs)
        return iter(
            [
                SimpleNamespace(
                    model="m1",
                    choices=[
                        SimpleNamespace(delta=SimpleNamespace(content="hi"), finish_reason="stop")
                    ],
                    usage=SimpleNamespace(
                        prompt_tokens=200,
                        completion_tokens=5,
                        total_tokens=205,
                        prompt_tokens_details=SimpleNamespace(cached_tokens=128),
                    ),
                )
            ]
        )

    stream_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=_stream_create))
    )
    sres = call_backend(
        [{"role": "user", "content": "hi"}],
        settings=Settings(
            llm_provider="openai",
            llm_stream_mode="enabled",
            extra_headers=(("x-session-id", "ses_2"),),
        ),
        client=stream_client,
    )
    assert sres.usage is not None and sres.usage["cached_tokens"] == 128
    assert stream_kwargs["extra_headers"] == {"x-session-id": "ses_2"}


@pytest.mark.slow
def test_step_e2e_openai_and_gemini_continuation_carriers_and_cached_tokens(
    tmp_path: Path, monkeypatch, capsys
):
    # 1. OpenAI loopback server verifying both header + body carriers + cached_tokens in llm_call
    openai_body = json.dumps(
        {
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "model": "gpt-test",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Answer one."},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 10,
                "total_tokens": 130,
                "prompt_tokens_details": {"cached_tokens": 96},
            },
        }
    ).encode("utf-8")
    server, captured = _start_capture_server(
        [(200, {"Content-Type": "application/json"}, openai_body)]
    )
    try:
        base_url = f"http://127.0.0.1:{server.server_port}/v1"
        ws = tmp_path / "ws_openai"
        ws.mkdir()
        (ws / ".toas").mkdir()
        (ws / ".toas" / "config.toml").write_text(
            f"""
[runtime]
streaming_mode = "disabled"

[llm]
target = "gw"

[llm.continuation]
strategy = "session"

[llm.continuation.carriers]
gw = ["header:x-opencode-session", "body:prompt_cache_key"]

[[llm.endpoints]]
id = "gw"
base_url = "{base_url}"
default_model = "gpt-test"
provider = "openai"

[llm.targets.gw]
endpoint = "gw"
model = "gpt-test"
""".strip()
            + "\n",
            encoding="utf-8",
        )
        session = ws / "session.md"
        session.write_text("## TOAS:USER\nHello turn 1.\n", encoding="utf-8")
        monkeypatch.chdir(ws)
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        monkeypatch.setenv("TOAS_LLM_API_KEY", "test-key")

        def _run_cli(*args: str) -> None:
            monkeypatch.setattr(sys, "argv", ["toas", *args])
            cli_main()

        # Preview shows continuation metadata
        _run_cli("step", "--session", str(session), "--preview-request")
        preview_out = json.loads(capsys.readouterr().out)
        assert preview_out["continuation"]["strategy"] == "session"
        assert preview_out["continuation"]["carriers"] == [
            "header:x-opencode-session",
            "body:prompt_cache_key",
        ]
        assert not captured

        # Turn 1 step
        _run_cli("step", "--session", str(session))
        out1 = capsys.readouterr().out
        assert "Answer one." in out1
        assert len(captured) == 1
        key1 = captured[0]["headers"]["x-opencode-session"]
        assert key1.startswith("toas_")
        assert captured[0]["body"]["prompt_cache_key"] == key1

        # Turn 2 step preserves exact same session continuation ID
        session.write_text(
            session.read_text(encoding="utf-8") + "\n" + out1 + "\n## TOAS:USER\nTurn 2.\n",
            encoding="utf-8",
        )
        _run_cli("step", "--session", str(session))
        capsys.readouterr()
        assert len(captured) == 2
        assert captured[1]["headers"]["x-opencode-session"] == key1
        assert captured[1]["body"]["prompt_cache_key"] == key1

        llm_calls = [
            e for e in read_log(str(ws / ".toas" / "events.jsonl")) if e.get("kind") == "llm_call"
        ]
        assert len(llm_calls) == 2
        assert llm_calls[0]["payload"]["continuation"]["value"] == key1
        assert llm_calls[0]["payload"]["usage"]["cached_tokens"] == 96
    finally:
        server.shutdown()
        server.server_close()

    # 2. Gemini REST loopback server verifying header carrier + cachedContentTokenCount (JSON & SSE) and body:* refusal
    gemini_json = json.dumps(
        {
            "modelVersion": "gemini-4-hydrogen",
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": "Gemini ok."}]},
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 5000,
                "candidatesTokenCount": 12,
                "totalTokenCount": 5012,
                "cachedContentTokenCount": 4096,
            },
        }
    ).encode("utf-8")
    gemini_sse = (f"data: {gemini_json.decode('utf-8')}\n\n").encode()
    gserver, gcaptured = _start_capture_server(
        [
            (200, {"Content-Type": "application/json"}, gemini_json),
            (200, {"Content-Type": "text/event-stream"}, gemini_sse),
        ]
    )
    try:
        gurl = f"http://127.0.0.1:{gserver.server_port}"
        gws = tmp_path / "ws_gemini"
        gws.mkdir()
        (gws / ".toas").mkdir()
        (gws / ".toas" / "config.toml").write_text(
            f"""
[runtime]
streaming_mode = "disabled"

[llm]
target = "gem"

[llm.wire.continuation]
strategy = "literal:gem-pin-42"

[llm.wire.continuation.carriers]
gem = ["header:x-session-affinity"]
gem_bad = ["body:prompt_cache_key"]

[[llm.endpoints]]
id = "gem"
base_url = "{gurl}"
default_model = "gemini-4-hydrogen"
provider = "gemini-rest"

[[llm.endpoints]]
id = "gem_bad"
base_url = "{gurl}"
default_model = "gemini-4-hydrogen"
provider = "gemini-rest"

[llm.targets.gem]
endpoint = "gem"
model = "gemini-4-hydrogen"

[llm.targets.gem_bad]
endpoint = "gem_bad"
model = "gemini-4-hydrogen"
""".strip()
            + "\n",
            encoding="utf-8",
        )
        gsession = gws / "session.md"
        gsession.write_text("## TOAS:USER\nHello Gemini.\n", encoding="utf-8")
        monkeypatch.chdir(gws)

        # JSON mode
        _run_cli("step", "--session", str(gsession))
        gout1 = capsys.readouterr().out
        assert "Gemini ok." in gout1
        assert gcaptured[0]["headers"]["x-session-affinity"] == "gem-pin-42"
        assert gcaptured[0]["headers"]["x-goog-api-key"] == "test-key"
        assert "prompt_cache_key" not in gcaptured[0]["body"]

        # SSE mode
        (gws / ".toas" / "config.toml").write_text(
            (gws / ".toas" / "config.toml")
            .read_text(encoding="utf-8")
            .replace('streaming_mode = "disabled"', 'streaming_mode = "enabled"'),
            encoding="utf-8",
        )
        gsession.write_text(
            gsession.read_text(encoding="utf-8") + "\n" + gout1 + "\n## TOAS:USER\nAgain.\n",
            encoding="utf-8",
        )
        _run_cli("step", "--session", str(gsession))
        capsys.readouterr()
        assert gcaptured[1]["headers"]["x-session-affinity"] == "gem-pin-42"

        gcalls = [
            e for e in read_log(str(gws / ".toas" / "events.jsonl")) if e.get("kind") == "llm_call"
        ]
        assert len(gcalls) == 2
        assert gcalls[0]["payload"]["usage"]["cached_tokens"] == 4096
        assert gcalls[1]["payload"]["usage"]["cached_tokens"] == 4096
        assert gcalls[0]["payload"]["continuation"]["value"] == "gem-pin-42"

        # Gemini body:* carrier fails before HTTP and audits the error
        (gws / ".toas" / "config.toml").write_text(
            (gws / ".toas" / "config.toml")
            .read_text(encoding="utf-8")
            .replace('target = "gem"', 'target = "gem_bad"'),
            encoding="utf-8",
        )
        gsession.write_text(
            gsession.read_text(encoding="utf-8") + "\n## TOAS:USER\nShould fail.\n",
            encoding="utf-8",
        )
        with pytest.raises(SystemExit):
            _run_cli("step", "--session", str(gsession))
        assert len(gcaptured) == 2
        failed_calls = [
            e
            for e in read_log(str(gws / ".toas" / "events.jsonl"))
            if e.get("kind") == "llm_call" and e["payload"].get("error")
        ]
        assert len(failed_calls) == 1
        assert "gemini-rest" in failed_calls[0]["payload"]["continuation"]["error"]
    finally:
        gserver.shutdown()
        gserver.server_close()


def test_config_overrides_accepts_endpoint_continuation_carriers():
    cfg = apply_overrides(
        OperatorConfig(),
        {
            "llm": {
                "continuation": {
                    "strategy": "branch",
                    "carriers": {"ep1": "header:x-session-id", " ": "header:x-ignored"},
                }
            }
        },
    )
    assert cfg.llm.continuation.strategy == "branch"
    assert cfg.llm.continuation.carriers == {"ep1": ("header:x-session-id",)}
    cfg2 = apply_overrides(cfg, {"llm": {"wire": {"continuation": {"carriers": {"ep1": "off"}}}}})
    assert cfg2.llm.continuation.carriers == {}
    with pytest.raises(ValueError, match="expected a table keyed by endpoint id"):
        apply_overrides(cfg, {"llm": {"continuation": {"carriers": ["header:x-session-id"]}}})
