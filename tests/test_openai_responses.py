from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    import httpx
    from openai import OpenAI

from toas import cli, llm
from toas.backend_policy import apply_effort_mapping, generation_policy_from_config
from toas.config import OperatorConfig, config_from_file
from toas.graph import read_log, write_message_events
from toas.llm import (
    PermanentGenerationError,
    Settings,
    TransientGenerationError,
    call_backend,
    complete_chat_response,
)
from toas.llm_responses_wire import (
    as_dict,
    prepare_responses_request,
)
from toas.operator_api import llm_input_messages, reasoning_text
from toas.runtime.model_invocation_contracts import (
    default_model_invocation_port,
    resolve_model_invocation,
)
from toas.runtime.rendering_edges import render_llm_input_blocks
from toas.runtime.session_step_edges import persist_messages_and_llm_calls
from toas.runtime.settled_claims import project_settled_claims
from toas.runtime.step_generation_cli_edges import build_step_cli_deps
from toas.runtime.step_generation_runtime import GenerationRunner


def _httpx_response(*args, **kwargs):
    import httpx

    return httpx.Response(*args, **kwargs)


def _mock_responses_client(handler) -> OpenAI:
    import httpx
    from openai import OpenAI

    return OpenAI(
        base_url="http://127.0.0.1:8080/v1",
        api_key="test-key",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def test_direct_responses_driver_ignores_extra_keywords():
    response = SimpleNamespace(
        output=[{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}]
    )
    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: response))
    result = llm.OpenAIResponsesDriver().call([], settings=Settings(), client=client, unused=True)
    assert result.content == "ok"


def test_prepare_responses_request_maps_effort_tokens_include_and_strips_chat_flags() -> None:
    kwargs = prepare_responses_request(
        [
            {"role": "system", "content": "sys"},
            {"role": "assistant", "content": "prev", "reasoning_content": "strip-me"},
            {"role": "user", "content": "hi"},
            {"type": "reasoning", "id": "rs_0", "summary": [], "encrypted_content": "enc0"},
        ],
        model="gpt-5",
        max_tokens=321,
        extra_body={
            "reasoning_effort": "medium",
            "chat_template_kwargs": {"enable_thinking": False},
            "thinking": {"budget_tokens": 128},
            "id_slot": 1,
            "cache_prompt": True,
            "prompt_cache_key": "toas_abc",
            "include": ["message.output_text.logprobs"],
            "custom_gateway_flag": "yes",
        },
        stream=True,
    )
    assert kwargs["model"] == "gpt-5"
    assert kwargs["stream"] is True
    assert kwargs["max_output_tokens"] == 321
    assert kwargs["reasoning"] == {"effort": "medium"}
    assert kwargs["prompt_cache_key"] == "toas_abc"
    assert kwargs["include"] == ["message.output_text.logprobs", "reasoning.encrypted_content"]
    assert kwargs["extra_body"] == {"custom_gateway_flag": "yes"}
    assert kwargs["input"] == [
        {"role": "system", "content": "sys"},
        {"role": "assistant", "content": "prev"},
        {"role": "user", "content": "hi"},
        {"type": "reasoning", "id": "rs_0", "summary": [], "encrypted_content": "enc0"},
    ]

    stored_kwargs = prepare_responses_request(
        [{"role": "user", "content": "hi"}],
        model="gpt-5",
        extra_body={"store": True, "max_completion_tokens": 99, "reasoning": {"effort": "high"}},
    )
    assert stored_kwargs["store"] is True
    assert stored_kwargs["max_output_tokens"] == 99
    assert stored_kwargs["reasoning"] == {"effort": "high"}
    assert "include" not in stored_kwargs


def test_as_dict_fallback_paths() -> None:
    assert as_dict(None) == {}

    class _PlainObj:
        def __init__(self) -> None:
            self.type = "reasoning"
            self._priv = "skip"
            self.empty = None

    assert as_dict(_PlainObj()) == {"type": "reasoning"}

    class _BadDump:
        def model_dump(self, **_kw):
            raise RuntimeError("boom")

        def __init__(self) -> None:
            self.x = 1

    assert as_dict(_BadDump()) == {"x": 1}
    assert as_dict(42) == {}


def test_openai_responses_driver_non_streaming_harvests_opaque_reasoning_calls_and_usage() -> None:
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/v1/responses"
        seen.append(json.loads(req.content))
        return _httpx_response(
            200,
            json={
                "id": "resp_1",
                "object": "response",
                "created_at": 1,
                "model": "gpt-5-2026",
                "status": "completed",
                "output": [
                    {
                        "id": "rs_1",
                        "type": "reasoning",
                        "summary": [{"type": "summary_text", "text": "Checking file first."}],
                        "content": [{"type": "reasoning_text", "text": "Need echo."}],
                        "encrypted_content": "gAAAA_opaque_1",
                        "status": "completed",
                    },
                    {
                        "id": "fc_1",
                        "type": "function_call",
                        "call_id": "call_echo_1",
                        "name": "echo",
                        "arguments": '{"text":"hi"}',
                        "status": "completed",
                    },
                    {
                        "id": "msg_1",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": "Running echo now.", "annotations": []}
                        ],
                    },
                ],
                "usage": {
                    "input_tokens": 25,
                    "input_tokens_details": {"cached_tokens": 8},
                    "output_tokens": 12,
                    "total_tokens": 37,
                },
                "parallel_tool_calls": True,
                "temperature": 1.0,
                "tool_choice": "auto",
                "tools": [],
                "top_p": 1.0,
            },
        )

    client = _mock_responses_client(handler)
    resp = complete_chat_response(
        [{"role": "user", "content": "Say hi"}],
        settings=Settings(
            llm_provider="openai-responses", llm_model="gpt-5", llm_stream_mode="disabled"
        ),
        extra_body={"reasoning_effort": "medium"},
        max_tokens=200,
        client=client,
    )
    assert seen[0]["reasoning"] == {"effort": "medium"}
    assert seen[0]["max_output_tokens"] == 200
    assert seen[0]["include"] == ["reasoning.encrypted_content"]
    assert resp["content"] == "Running echo now."
    assert resp["model"] == "gpt-5-2026"
    assert resp["reasoning_content"] == "Checking file first.\n\nNeed echo."
    assert resp["usage"] == {
        "prompt_tokens": 25,
        "completion_tokens": 12,
        "total_tokens": 37,
        "cached_tokens": 8,
    }
    assert resp["tool_calls"] == [
        {
            "id": "call_echo_1",
            "item_id": "fc_1",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"text":"hi"}'},
        }
    ]
    assert resp["reasoning_items"] == [
        {
            "id": "rs_1",
            "type": "reasoning",
            "summary": [{"type": "summary_text", "text": "Checking file first."}],
            "content": [{"type": "reasoning_text", "text": "Need echo."}],
            "encrypted_content": "gAAAA_opaque_1",
            "status": "completed",
        }
    ]


def test_openai_responses_driver_streaming_deltas_overrun_fallback_and_errors() -> None:
    events_sse = [
        {
            "type": "response.created",
            "sequence_number": 0,
            "response": {
                "id": "r1",
                "object": "response",
                "created_at": 1,
                "model": "gpt-5",
                "output": [],
                "parallel_tool_calls": True,
                "temperature": 1.0,
                "tool_choice": "auto",
                "tools": [],
                "top_p": 1.0,
                "status": "in_progress",
            },
        },
        {
            "type": "response.output_item.added",
            "sequence_number": 1,
            "output_index": 0,
            "item": {"id": "rs_1", "type": "reasoning", "summary": [], "status": "in_progress"},
        },
        {
            "type": "response.reasoning_summary_text.delta",
            "sequence_number": 2,
            "item_id": "rs_1",
            "output_index": 0,
            "summary_index": 0,
            "delta": "think ",
        },
        {
            "type": "response.reasoning_text.delta",
            "sequence_number": 3,
            "item_id": "rs_1",
            "output_index": 0,
            "content_index": 0,
            "delta": "more",
        },
        {
            "type": "response.output_item.done",
            "sequence_number": 4,
            "output_index": 0,
            "item": {
                "id": "rs_1",
                "type": "reasoning",
                "summary": [{"type": "summary_text", "text": "think "}],
                "encrypted_content": "enc_stream",
                "status": "completed",
            },
        },
        {
            "type": "response.output_item.added",
            "sequence_number": 5,
            "output_index": 1,
            "item": {
                "id": "fc_1",
                "type": "function_call",
                "call_id": "call_s1",
                "name": "echo",
                "arguments": "",
                "status": "in_progress",
            },
        },
        {
            "type": "response.function_call_arguments.delta",
            "sequence_number": 6,
            "item_id": "fc_1",
            "output_index": 1,
            "delta": '{"text":',
        },
        {
            "type": "response.function_call_arguments.done",
            "sequence_number": 7,
            "item_id": "fc_1",
            "output_index": 1,
            "name": "echo",
            "arguments": '{"text":"ok"}',
        },
        {
            "type": "response.output_item.done",
            "sequence_number": 8,
            "output_index": 1,
            "item": {
                "id": "fc_1",
                "type": "function_call",
                "call_id": "call_s1",
                "name": "echo",
                "arguments": '{"text":"ok"}',
                "status": "completed",
            },
        },
        {
            "type": "response.output_item.added",
            "sequence_number": 9,
            "output_index": 2,
            "item": {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "status": "in_progress",
                "content": [],
            },
        },
        {
            "type": "response.output_text.delta",
            "sequence_number": 10,
            "item_id": "msg_1",
            "output_index": 2,
            "content_index": 0,
            "delta": "",
            "logprobs": [],
        },
        {
            "type": "response.output_text.delta",
            "sequence_number": 11,
            "item_id": "msg_1",
            "output_index": 2,
            "content_index": 0,
            "delta": "Done.\n## USER\nhijack",
            "logprobs": [],
        },
    ]
    sse_body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events_sse)
    client = _mock_responses_client(lambda _r: _httpx_response(200, text=sse_body))

    deltas: list[str] = []
    reasoning_deltas: list[str] = []
    opened: list[object] = []
    resp = call_backend(
        [{"role": "user", "content": "hi"}],
        settings=Settings(
            llm_provider="openai-responses",
            llm_model="gpt-5",
            llm_stream_mode="enabled",
            llm_transport_mode="single_user_blob",
        ),
        client=client,
        on_delta=deltas.append,
        on_reasoning_delta=reasoning_deltas.append,
        on_stream_open=opened.append,
    )
    assert len(opened) == 1
    assert "".join(deltas) == "Done.\n"
    assert "".join(reasoning_deltas) == "think more"
    assert resp.content == "Done.\n"
    assert resp.content_origin == "assistant_turn_overrun"
    assert resp.reasoning_items == [
        {
            "id": "rs_1",
            "type": "reasoning",
            "summary": [{"type": "summary_text", "text": "think "}],
            "encrypted_content": "enc_stream",
            "status": "completed",
        }
    ]
    assert resp.tool_calls == [
        {
            "id": "call_s1",
            "item_id": "fc_1",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"text":"ok"}'},
        }
    ]

    # Non-delta output_item.done + reasoning_fallback + completed envelope with output item
    fallback_sse = [
        {
            "type": "response.output_item.done",
            "sequence_number": 0,
            "output_index": 0,
            "item": {
                "id": "rs_fb",
                "type": "reasoning",
                "summary": [{"type": "summary_text", "text": "only reasoning"}],
                "status": "completed",
            },
        },
        {
            "type": "response.completed",
            "sequence_number": 1,
            "response": {
                "id": "r2",
                "object": "response",
                "created_at": 1,
                "model": "gpt-5",
                "status": "completed",
                "output": [
                    {
                        "id": "rs_fb",
                        "type": "reasoning",
                        "summary": [{"type": "summary_text", "text": "only reasoning"}],
                        "status": "completed",
                    }
                ],
                "parallel_tool_calls": True,
                "temperature": 1.0,
                "tool_choice": "auto",
                "tools": [],
                "top_p": 1.0,
                "usage": {"input_tokens": 5, "output_tokens": 3, "total_tokens": 8},
            },
        },
    ]
    fb_client = _mock_responses_client(
        lambda _r: _httpx_response(
            200,
            text="".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in fallback_sse),
        )
    )
    fb_reasoning: list[str] = []
    fb_resp = call_backend(
        [{"role": "user", "content": "hi"}],
        settings=Settings(
            llm_provider="openai-responses", llm_model="gpt-5", llm_stream_mode="enabled"
        ),
        client=fb_client,
        on_reasoning_delta=fb_reasoning.append,
    )
    assert fb_reasoning == ["only reasoning"]
    assert fb_resp.content == "only reasoning"
    assert fb_resp.content_origin == "reasoning_fallback"
    assert fb_resp.usage == {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}

    # Message delivered only via output_item.done (including overrun branch)
    done_msg_sse = [
        {
            "type": "response.output_item.done",
            "sequence_number": 0,
            "output_index": 0,
            "item": {
                "id": "m1",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "Hi\n## USER\nno"}],
            },
        },
    ]
    done_client = _mock_responses_client(
        lambda _r: _httpx_response(
            200,
            text="".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in done_msg_sse),
        )
    )
    done_resp = call_backend(
        [{"role": "user", "content": "hi"}],
        settings=Settings(
            llm_provider="openai-responses", llm_model="gpt-5", llm_stream_mode="enabled"
        ),
        client=done_client,
    )
    assert done_resp.content == "Hi\n"
    assert done_resp.content_origin == "assistant_turn_overrun"


def test_openai_responses_driver_error_and_incomplete_paths() -> None:
    settings = Settings(
        llm_provider="openai-responses", llm_model="gpt-5", llm_stream_mode="disabled"
    )

    # 1. Refusal content works as output; empty completion raises PermanentGenerationError
    refusal_client = _mock_responses_client(
        lambda _r: _httpx_response(
            200,
            json={
                "id": "r1",
                "object": "response",
                "created_at": 1,
                "model": "gpt-5",
                "status": "completed",
                "output": [
                    {
                        "id": "m1",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "refusal", "refusal": "Cannot comply."}],
                    }
                ],
                "parallel_tool_calls": True,
                "temperature": 1.0,
                "tool_choice": "auto",
                "tools": [],
                "top_p": 1.0,
            },
        )
    )
    assert (
        call_backend(
            [{"role": "user", "content": "x"}], settings=settings, client=refusal_client
        ).content
        == "Cannot comply."
    )

    empty_client = _mock_responses_client(
        lambda _r: _httpx_response(
            200,
            json={
                "id": "r1",
                "object": "response",
                "created_at": 1,
                "model": "gpt-5",
                "status": "completed",
                "output": [
                    {
                        "id": "rs_1",
                        "type": "reasoning",
                        "summary": [],
                        "encrypted_content": "enc_only",
                    }
                ],
                "parallel_tool_calls": True,
                "temperature": 1.0,
                "tool_choice": "auto",
                "tools": [],
                "top_p": 1.0,
            },
        )
    )
    with pytest.raises(PermanentGenerationError, match="empty responses completion content"):
        call_backend([{"role": "user", "content": "x"}], settings=settings, client=empty_client)

    # 2. Failed response transient vs permanent + incomplete tool call + missing output
    failed_transient = _mock_responses_client(
        lambda _r: _httpx_response(
            200,
            json={
                "id": "r1",
                "object": "response",
                "created_at": 1,
                "model": "gpt-5",
                "status": "failed",
                "error": {"code": "server_error", "message": "upstream overloaded"},
                "output": [],
                "parallel_tool_calls": True,
                "temperature": 1.0,
                "tool_choice": "auto",
                "tools": [],
                "top_p": 1.0,
            },
        )
    )
    with pytest.raises(TransientGenerationError, match="upstream overloaded"):
        call_backend([{"role": "user", "content": "x"}], settings=settings, client=failed_transient)

    incomplete_fc = _mock_responses_client(
        lambda _r: _httpx_response(
            200,
            json={
                "id": "r1",
                "object": "response",
                "created_at": 1,
                "model": "gpt-5",
                "status": "incomplete",
                "output": [
                    {
                        "id": "fc_1",
                        "type": "function_call",
                        "call_id": "c1",
                        "name": "echo",
                        "arguments": "{",
                        "status": "incomplete",
                    }
                ],
                "parallel_tool_calls": True,
                "temperature": 1.0,
                "tool_choice": "auto",
                "tools": [],
                "top_p": 1.0,
            },
        )
    )
    with pytest.raises(PermanentGenerationError, match="incomplete native tool call response"):
        call_backend([{"role": "user", "content": "x"}], settings=settings, client=incomplete_fc)

    bad_payload_client = SimpleNamespace(
        responses=SimpleNamespace(
            create=lambda **_kw: SimpleNamespace(
                output="not-a-list", error=None, status="completed"
            )
        )
    )
    with pytest.raises(PermanentGenerationError, match="missing output list"):
        call_backend(
            [{"role": "user", "content": "x"}], settings=settings, client=bad_payload_client
        )  # type: ignore[arg-type]

    # 3. HTTP error classification + BrokenPipeError + stream error events + unknown event
    err_400_client = _mock_responses_client(
        lambda _r: _httpx_response(400, json={"error": {"message": "bad param"}})
    )
    with pytest.raises(PermanentGenerationError):
        call_backend([{"role": "user", "content": "x"}], settings=settings, client=err_400_client)

    pipe_client = SimpleNamespace(
        responses=SimpleNamespace(
            create=lambda **_kw: (_ for _ in ()).throw(BrokenPipeError("broken"))
        )
    )
    with pytest.raises(BrokenPipeError):
        call_backend([{"role": "user", "content": "x"}], settings=settings, client=pipe_client)  # type: ignore[arg-type]

    stream_settings = Settings(
        llm_provider="openai-responses", llm_model="gpt-5", llm_stream_mode="enabled"
    )
    stream_err_sse = (
        'event: response.unknown\ndata: {"type":"response.unknown"}\n\n'
        'event: error\ndata: {"type":"error","code":"rate_limit_exceeded","message":"slow down"}\n\n'
    )
    stream_err_client = _mock_responses_client(lambda _r: _httpx_response(200, text=stream_err_sse))
    with pytest.raises(TransientGenerationError, match="slow down"):
        call_backend(
            [{"role": "user", "content": "x"}], settings=stream_settings, client=stream_err_client
        )

    stream_fail_sse = 'event: response.failed\ndata: {"type":"response.failed","sequence_number":0,"response":{"id":"r1","object":"response","created_at":1,"model":"gpt-5","status":"failed","error":{"code":"invalid_prompt","message":"bad prompt"},"output":[],"parallel_tool_calls":true,"temperature":1.0,"tool_choice":"auto","tools":[],"top_p":1.0}}\n\n'
    stream_fail_client = _mock_responses_client(
        lambda _r: _httpx_response(200, text=stream_fail_sse)
    )
    with pytest.raises(PermanentGenerationError, match="bad prompt"):
        call_backend(
            [{"role": "user", "content": "x"}], settings=stream_settings, client=stream_fail_client
        )

    stream_fail_no_err_sse = 'event: response.failed\ndata: {"type":"response.failed","sequence_number":0,"response":{"id":"r1","object":"response","created_at":1,"model":"gpt-5","status":"cancelled","output":[],"parallel_tool_calls":true,"temperature":1.0,"tool_choice":"auto","tools":[],"top_p":1.0}}\n\n'
    with pytest.raises(PermanentGenerationError, match="response.failed"):
        call_backend(
            [{"role": "user", "content": "x"}],
            settings=stream_settings,
            client=_mock_responses_client(
                lambda _r: _httpx_response(200, text=stream_fail_no_err_sse)
            ),
        )

    # 4. Incomplete call on item status even if response status absent
    incomplete_item_client = _mock_responses_client(
        lambda _r: _httpx_response(
            200,
            json={
                "id": "r1",
                "object": "response",
                "created_at": 1,
                "model": "gpt-5",
                "status": "completed",
                "output": [
                    {
                        "id": "fc_1",
                        "type": "function_call",
                        "call_id": "c1",
                        "name": "echo",
                        "arguments": "{}",
                        "status": "incomplete",
                    }
                ],
                "parallel_tool_calls": True,
                "temperature": 1.0,
                "tool_choice": "auto",
                "tools": [],
                "top_p": 1.0,
            },
        )
    )
    with pytest.raises(PermanentGenerationError, match="incomplete native tool call response"):
        call_backend(
            [{"role": "user", "content": "x"}], settings=settings, client=incomplete_item_client
        )


def test_effort_mapping_and_native_advertisement_for_openai_responses(tmp_path: Path) -> None:
    cfg_path = tmp_path / "toas.toml"
    cfg_path.write_text(
        """
[generation]
effort = "medium"

[capability_advertisement]
profile = "full"
lane = "native"
native_tools = ["echo", "read_file"]

[llm]
target = "gpt5"

[[llm.endpoints]]
id = "oai"
base_url = "https://api.openai.com/v1"
provider = "openai-responses"
default_model = "gpt-5"

[llm.targets.gpt5]
endpoint = "oai"
model = "gpt-5"

[llm.effort_mappings.oai.gpt-5-mapped]
path = "reasoning.effort"
values = { xhigh = "xhigh", off = "none" }
""",
        encoding="utf-8",
    )
    cfg = config_from_file(cfg_path)
    policy = generation_policy_from_config(cfg)
    resp_settings = Settings(llm_provider="openai-responses", llm_model="gpt-5")
    mapped = apply_effort_mapping(policy, cfg, "oai", resp_settings)
    assert "reasoning_effort" not in (mapped.extra_body or {})
    assert (mapped.extra_body or {})["reasoning"] == {"effort": "medium"}
    assert mapped.effort_outcome == "sent as reasoning.effort='medium'"

    # Dialect-only effort with explicit mapping on openai-responses
    xhigh_cfg = config_from_file(cfg_path)
    xhigh_policy = generation_policy_from_config(
        OperatorConfig(
            **{**xhigh_cfg.__dict__, "generation": type(xhigh_cfg.generation)(effort="xhigh")}
        )
    )
    xhigh_mapped = apply_effort_mapping(
        xhigh_policy,
        xhigh_cfg,
        "oai",
        Settings(llm_provider="openai-responses", llm_model="gpt-5-mapped"),
    )
    assert (xhigh_mapped.extra_body or {})["reasoning"] == {"effort": "xhigh"}
    assert not xhigh_mapped.effort_error

    # Native advertisement emits flat function schemas with strict=False
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    inv = resolve_model_invocation(
        working=[{"role": "user", "content": "hi"}],
        operator_config=cfg,
        base_settings=Settings(),
        settings_sources={
            "model": "config",
            "endpoint": "config",
            "api_key": "default",
            "transport": "default",
        },
        policy=policy,
        events_path=events_path,
        project_messages=lambda w: w,
    )
    assert inv.selected_settings.llm_provider == "openai-responses"
    assert inv.native_tool_advertisement is not None
    req_fields = inv.native_tool_advertisement["request_fields"]
    assert req_fields["tool_choice"] == "auto"
    assert [t["name"] for t in req_fields["tools"]] == ["echo", "read_file"]
    assert all(
        t["type"] == "function" and t["strict"] is False and "function" not in t
        for t in req_fields["tools"]
    )


@pytest.mark.parametrize("retention", ["full", "presence", "none"])
def test_reasoning_items_retention_and_same_route_ordinary_turn_exclusion(
    tmp_path: Path, retention: str
) -> None:
    events_path = tmp_path / ".toas" / "events.jsonl"
    (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".toas" / "config.toml").write_text(
        f'[storage]\nreasoning_retention = "{retention}"\n'
        '[llm]\ntarget = "resp"\nreasoning_roundtrip = "same_route"\n'
        '[[llm.endpoints]]\nid = "ep"\nbase_url = "http://127.0.0.1:8090/v1"\nprovider = "openai-responses"\ndefault_model = "gpt-5"\n'
        '[llm.targets.resp]\nendpoint = "ep"\nmodel = "gpt-5"\n',
        encoding="utf-8",
    )
    cfg = config_from_file(tmp_path / ".toas" / "config.toml")
    user1 = write_message_events(str(events_path), [{"role": "user", "content": "Hello"}])
    deps = build_step_cli_deps()
    base_port = default_model_invocation_port()
    opaque_item = {
        "id": "rs_opaque",
        "type": "reasoning",
        "summary": [],
        "encrypted_content": "gAAAA_secret",
    }
    port = type(base_port)(
        generate=lambda *_a, **_kw: {
            "role": "assistant",
            "content": "Ordinary reply",
            "response": {
                "model": "gpt-5",
                "reasoning_content": None,
                "reasoning_items": [opaque_item],
                "content_origin": "answer",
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
        operator_config=cfg,
        base_settings=Settings(),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=generation_policy_from_config(cfg),
        stream_state={},
        invocation_port=port,
    )
    asst1 = persist_messages_and_llm_calls(events_path, [runner.generate(user1)])[0]
    write_message_events(
        str(events_path), [{"role": "user", "content": "Next", "parent": asst1["id"]}]
    )

    (call_rec,) = (e["payload"] for e in read_log(str(events_path)) if e.get("kind") == "llm_call")
    if retention == "full":
        assert call_rec["response"]["reasoning_items"] == [opaque_item]
        assert call_rec["response_has_reasoning_content"] is True
        assert (
            "opaque provider reasoning items retained"
            in reasoning_text(events_path=events_path).text
        )
    elif retention == "presence":
        assert "reasoning_items" not in call_rec["response"]
        assert call_rec["response_has_reasoning_content"] is True
        assert "text was not retained" in reasoning_text(events_path=events_path).text
    else:
        assert "reasoning_items" not in call_rec["response"]
        assert "response_has_reasoning_content" not in call_rec
        assert "no reasoning recorded" in reasoning_text(events_path=events_path).text

    # Ordinary turns on openai-responses never inject reasoning_content onto EasyInputMessageParam
    env = llm_input_messages(events_path=events_path, envelope=True).messages
    assert env == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Ordinary reply"},
        {"role": "user", "content": "Next"},
    ]


def test_responses_settled_claims_and_render_llm_input_blocks() -> None:
    items = [
        {"role": "user", "content": "hi"},
        {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "enc"},
        {
            "type": "function_call",
            "id": "fc_1",
            "call_id": "c1",
            "name": "echo",
            "arguments": '{"text":"x"}',
        },
        {"type": "function_call_output", "call_id": "c1", "output": "[OK] echo: x"},
    ]
    with_claims = project_settled_claims(
        items,
        working=[{"id": "m1", "role": "user", "content": '/claim set a "val"'}],
        events=[
            {
                "kind": "claim_delta",
                "related_to": "m1",
                "payload": {
                    "action": "set",
                    "claim_id": "a",
                    "text": "val",
                    "authority": "operator",
                },
            }
        ],
        mode="operator",
    )
    assert with_claims[-1]["role"] == "user"
    assert "Operator-confirmed claims" in with_claims[-1]["content"]

    rendered = render_llm_input_blocks(
        [
            *items,
            {
                "role": "assistant",
                "content": "call",
                "tool_calls": [
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {"name": "echo", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c2", "content": "tool-out"},
        ]
    )
    assert "## TOAS:RESPONSES-ITEM reasoning" in rendered
    assert "## TOAS:RESPONSES-ITEM function_call (call_id=c1)" in rendered
    assert "## TOAS:RESPONSES-ITEM function_call_output (call_id=c1)" in rendered
    assert "## TOAS:TOOL (call_id=c2)" in rendered
    assert "```json native-calls" in rendered


def test_responses_cross_provider_switch_strips_item_id_and_reasoning_items(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_LLM_TRACE", "full")
    state = tmp_path / ".toas"
    state.mkdir()
    config = state / "config.toml"
    config.write_text(
        '[llm]\nprovider = "openai-responses"\n'
        '[runtime]\nstreaming_mode = "disabled"\n'
        '[capability_advertisement]\nprofile = "full"\nlane = "native"\nnative_tools = ["echo"]\n',
        encoding="utf-8",
    )
    session = state / "session.md"
    initial = "## TOAS:USER\n\nEcho cross.\n"
    session.write_text(initial, encoding="utf-8")

    seen: list[tuple[str, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append((req.url.path, body))
        if req.url.path.endswith("/responses"):
            return _httpx_response(
                200,
                json={
                    "id": "r1",
                    "object": "response",
                    "created_at": 1,
                    "model": "gpt-5",
                    "status": "completed",
                    "output": [
                        {
                            "id": "rs_1",
                            "type": "reasoning",
                            "summary": [],
                            "encrypted_content": "enc_1",
                        },
                        {
                            "id": "fc_1",
                            "type": "function_call",
                            "call_id": "call_r1",
                            "name": "echo",
                            "arguments": '{"text":"cross"}',
                            "status": "completed",
                        },
                    ],
                    "parallel_tool_calls": True,
                    "temperature": 1.0,
                    "tool_choice": "auto",
                    "tools": [],
                    "top_p": 1.0,
                },
            )
        return _httpx_response(
            200,
            json={
                "model": "chat-model",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Switched to chat."},
                    }
                ],
            },
        )

    monkeypatch.setattr(llm, "get_client", lambda _s: _mock_responses_client(handler))
    cli.run_step()
    staged = capsys.readouterr().out
    session.write_text(initial + "\n" + staged, encoding="utf-8")
    cli.run_step()
    result = capsys.readouterr().out

    # Switch to openai Chat Completions before step 3
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            'provider = "openai-responses"', 'provider = "openai"'
        ),
        encoding="utf-8",
    )
    session.write_text(
        initial + "\n" + staged + "\n" + result + "\n## TOAS:USER\n\nFinish.\n", encoding="utf-8"
    )
    cli.run_step()
    assert "Switched to chat." in capsys.readouterr().out
    assert seen[-1][0].endswith("/chat/completions")
    msgs = seen[-1][1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "tool", "user"]
    assert msgs[1]["tool_calls"] == [
        {
            "id": "call_r1",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"text":"cross"}'},
        }
    ]


@pytest.mark.slow
@pytest.mark.parametrize("stream", [False, True])
def test_e2e_cli_loopback_responses_native_roundtrip_and_edit_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stream: bool,
) -> None:
    captured_requests: list[dict] = []
    stream_flag = stream

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            captured_requests.append({"path": self.path, "body": payload})
            turn_idx = len(captured_requests)
            if not stream_flag:
                body = (
                    {
                        "id": "resp_1",
                        "object": "response",
                        "created_at": 1,
                        "model": "gpt-5",
                        "status": "completed",
                        "output": [
                            {
                                "id": "rs_e2e",
                                "type": "reasoning",
                                "summary": [{"type": "summary_text", "text": "Will call echo."}],
                                "encrypted_content": "gAAAA_e2e_opaque",
                                "status": "completed",
                            },
                            {
                                "id": "fc_e2e",
                                "type": "function_call",
                                "call_id": "call_e2e_1",
                                "name": "echo",
                                "arguments": '{"text":"e2e-token"}',
                                "status": "completed",
                            },
                            {
                                "id": "msg_e2e",
                                "type": "message",
                                "role": "assistant",
                                "status": "completed",
                                "content": [
                                    {
                                        "type": "output_text",
                                        "text": "Calling echo.",
                                        "annotations": [],
                                    }
                                ],
                            },
                        ],
                        "usage": {
                            "input_tokens": 20,
                            "input_tokens_details": {"cached_tokens": 5},
                            "output_tokens": 10,
                            "total_tokens": 30,
                        },
                        "parallel_tool_calls": True,
                        "temperature": 1.0,
                        "tool_choice": "auto",
                        "tools": [],
                        "top_p": 1.0,
                    }
                    if turn_idx == 1
                    else {
                        "id": f"resp_{turn_idx}",
                        "object": "response",
                        "created_at": 2,
                        "model": "gpt-5",
                        "status": "completed",
                        "output": [
                            {
                                "id": f"msg_{turn_idx}",
                                "type": "message",
                                "role": "assistant",
                                "status": "completed",
                                "content": [
                                    {
                                        "type": "output_text",
                                        "text": f"Ack turn {turn_idx}.",
                                        "annotations": [],
                                    }
                                ],
                            }
                        ],
                        "usage": {"input_tokens": 30, "output_tokens": 6, "total_tokens": 36},
                        "parallel_tool_calls": True,
                        "temperature": 1.0,
                        "tool_choice": "auto",
                        "tools": [],
                        "top_p": 1.0,
                    }
                )
                encoded = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                return

            events = (
                [
                    {
                        "type": "response.created",
                        "sequence_number": 0,
                        "response": {
                            "id": "resp_1",
                            "object": "response",
                            "created_at": 1,
                            "model": "gpt-5",
                            "output": [],
                            "parallel_tool_calls": True,
                            "temperature": 1.0,
                            "tool_choice": "auto",
                            "tools": [],
                            "top_p": 1.0,
                            "status": "in_progress",
                        },
                    },
                    {
                        "type": "response.reasoning_summary_text.delta",
                        "sequence_number": 1,
                        "item_id": "rs_e2e",
                        "output_index": 0,
                        "summary_index": 0,
                        "delta": "Will call echo.",
                    },
                    {
                        "type": "response.output_item.done",
                        "sequence_number": 2,
                        "output_index": 0,
                        "item": {
                            "id": "rs_e2e",
                            "type": "reasoning",
                            "summary": [{"type": "summary_text", "text": "Will call echo."}],
                            "encrypted_content": "gAAAA_e2e_opaque",
                            "status": "completed",
                        },
                    },
                    {
                        "type": "response.output_item.added",
                        "sequence_number": 3,
                        "output_index": 1,
                        "item": {
                            "id": "fc_e2e",
                            "type": "function_call",
                            "call_id": "call_e2e_1",
                            "name": "echo",
                            "arguments": "",
                            "status": "in_progress",
                        },
                    },
                    {
                        "type": "response.function_call_arguments.delta",
                        "sequence_number": 4,
                        "item_id": "fc_e2e",
                        "output_index": 1,
                        "delta": '{"text":"e2e-token"}',
                    },
                    {
                        "type": "response.output_item.done",
                        "sequence_number": 5,
                        "output_index": 1,
                        "item": {
                            "id": "fc_e2e",
                            "type": "function_call",
                            "call_id": "call_e2e_1",
                            "name": "echo",
                            "arguments": '{"text":"e2e-token"}',
                            "status": "completed",
                        },
                    },
                    {
                        "type": "response.output_text.delta",
                        "sequence_number": 6,
                        "item_id": "msg_e2e",
                        "output_index": 2,
                        "content_index": 0,
                        "delta": "Calling echo.",
                        "logprobs": [],
                    },
                    {
                        "type": "response.completed",
                        "sequence_number": 7,
                        "response": {
                            "id": "resp_1",
                            "object": "response",
                            "created_at": 1,
                            "model": "gpt-5",
                            "status": "completed",
                            "output": [],
                            "usage": {
                                "input_tokens": 20,
                                "input_tokens_details": {"cached_tokens": 5},
                                "output_tokens": 10,
                                "total_tokens": 30,
                            },
                            "parallel_tool_calls": True,
                            "temperature": 1.0,
                            "tool_choice": "auto",
                            "tools": [],
                            "top_p": 1.0,
                        },
                    },
                ]
                if turn_idx == 1
                else [
                    {
                        "type": "response.output_text.delta",
                        "sequence_number": 0,
                        "item_id": f"msg_{turn_idx}",
                        "output_index": 0,
                        "content_index": 0,
                        "delta": f"Ack turn {turn_idx}.",
                        "logprobs": [],
                    },
                    {
                        "type": "response.completed",
                        "sequence_number": 1,
                        "response": {
                            "id": f"resp_{turn_idx}",
                            "object": "response",
                            "created_at": 2,
                            "model": "gpt-5",
                            "status": "completed",
                            "output": [],
                            "usage": {"input_tokens": 30, "output_tokens": 6, "total_tokens": 36},
                            "parallel_tool_calls": True,
                            "temperature": 1.0,
                            "tool_choice": "auto",
                            "tools": [],
                            "top_p": 1.0,
                        },
                    },
                ]
            )
            sse_bytes = "".join(
                f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n" for ev in events
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(sse_bytes)))
            self.end_headers()
            self.wfile.write(sse_bytes)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        state = tmp_path / ".toas"
        state.mkdir()
        (state / "config.toml").write_text(
            f'[llm]\nprovider = "openai-responses"\ntarget = "native"\n'
            f'[llm.endpoints.local]\nbase_url = "http://127.0.0.1:{port}/v1"\nmodels = ["gpt-5"]\n'
            '[llm.targets.native]\nendpoint = "local"\nmodel = "gpt-5"\n'
            '[llm.targets.plain]\nendpoint = "local"\nmodel = "gpt-5"\n'
            '[llm.wire.native_lanes.endpoints.local]\nlane = "native"\nnative_tools = ["echo"]\ningress = "native"\n'
            '[llm.wire.native_lanes.targets.native]\nnative_call_view = "python"\n'
            '[llm.wire.native_lanes.targets.plain]\nlane = "text-callable"\nnative_tools = []\ningress = "text-callable"\n'
            f'[generation]\neffort = "medium"\nmax_tokens = 256\n'
            f'[runtime]\nstreaming_mode = "{"enabled" if stream else "disabled"}"\n'
            f'[capability_advertisement]\nprofile = "full"\nlane = "text-callable"\n',
            encoding="utf-8",
        )
        session = state / "session.md"
        events_path = state / "events.jsonl"
        monkeypatch.chdir(tmp_path)
        for key, value in {
            "TOAS_RPC_MODE": "off",
            "TOAS_LLM_API_KEY": "test-key",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
        }.items():
            monkeypatch.setenv(key, value)

        def run_cli(*args: str) -> str:
            capsys.readouterr()
            monkeypatch.setattr(sys, "argv", ["toas", *args])
            cli.main()
            return capsys.readouterr().out

        native_prompt = run_cli("prompt", "default")
        assert "TOAS NATIVE ACTION LANE" in native_prompt

        # Step 1: initial prompt -> /v1/responses harvests function_call + opaque reasoning item
        initial = "## TOAS:USER\n\nPlease echo e2e-token.\n"
        session.write_text(initial, encoding="utf-8")
        staged = run_cli("step")
        assert session.read_text(encoding="utf-8") == initial
        assert "[READY] native tool calls: 1" in staged
        assert "```python" in staged
        assert len(captured_requests) == 1
        req1 = captured_requests[0]
        assert req1["path"] == "/v1/responses"
        assert req1["body"]["reasoning"] == {"effort": "medium"}
        assert req1["body"]["max_output_tokens"] == 256
        assert req1["body"]["include"] == ["reasoning.encrypted_content"]
        assert req1["body"]["tools"][0]["type"] == "function"
        assert req1["body"]["tools"][0]["name"] == "echo"
        assert req1["body"]["tools"][0]["strict"] is False
        assert req1["body"]["tool_choice"] == "auto"

        # Step 2: adopt staged plan -> local tool execution, no LLM request
        after_step1_journal = events_path.read_text(encoding="utf-8")
        adopted_plan = initial + "\n" + staged
        session.write_text(adopted_plan, encoding="utf-8")
        result = run_cli("step")
        assert session.read_text(encoding="utf-8") == adopted_plan
        assert "[OK] echo: e2e-token" in result
        assert len(captured_requests) == 1
        after_step2_journal = events_path.read_text(encoding="utf-8")
        assert after_step2_journal.startswith(after_step1_journal)

        # Step 3: adopt result + follow-up user turn -> wire input carries opaque reasoning + function_call + function_call_output
        adopted_result = adopted_plan + "\n" + result + "\n## TOAS:USER\n\nConfirm.\n"
        session.write_text(adopted_result, encoding="utf-8")
        ack3 = run_cli("step")
        assert session.read_text(encoding="utf-8") == adopted_result
        assert "Ack turn 2." in ack3
        assert len(captured_requests) == 2
        after_step3_journal = events_path.read_text(encoding="utf-8")
        assert after_step3_journal.startswith(after_step2_journal)

        req2_input = captured_requests[1]["body"]["input"]
        assert [item.get("role") or item.get("type") for item in req2_input] == [
            "user",
            "reasoning",
            "assistant",
            "function_call",
            "function_call_output",
            "user",
        ]
        assert req2_input[1] == {
            "id": "rs_e2e",
            "type": "reasoning",
            "summary": [{"type": "summary_text", "text": "Will call echo."}],
            "encrypted_content": "gAAAA_e2e_opaque",
            "status": "completed",
        }
        assert req2_input[2] == {"role": "assistant", "content": "Calling echo."}
        assert req2_input[3] == {
            "type": "function_call",
            "id": "fc_e2e",
            "call_id": "call_e2e_1",
            "name": "echo",
            "arguments": '{"text":"e2e-token"}',
        }
        assert req2_input[4] == {
            "type": "function_call_output",
            "call_id": "call_e2e_1",
            "output": "[OK] echo: e2e-token",
        }
        assert req2_input[5] == {"role": "user", "content": "Confirm."}

        # `toas llm-input <confirm_msg_id> --envelope` matches wire input 1:1
        rows_after_step3 = read_log(str(events_path))
        confirm_msg_id = next(
            row["id"]
            for row in reversed(rows_after_step3)
            if row.get("role") == "user" and row.get("content") == "Confirm."
        )
        assert (
            llm_input_messages(
                events_path=events_path, head_id=confirm_msg_id, envelope=True
            ).messages
            == req2_input
        )
        env_cli_out = run_cli("llm-input", confirm_msg_id, "--envelope")
        assert "## TOAS:RESPONSES-ITEM reasoning" in env_cli_out
        assert "## TOAS:RESPONSES-ITEM function_call (call_id=call_e2e_1)" in env_cli_out
        assert "## TOAS:RESPONSES-ITEM function_call_output (call_id=call_e2e_1)" in env_cli_out

        # Step 4: edit the adopted ### RESULT -> branches and stays on the native Responses lane with the edited output
        edited_transcript = (
            adopted_plan
            + "\n"
            + result.replace("e2e-token", "edited-token")
            + "\n## TOAS:USER\n\nEdited follow-up.\n"
        )
        session.write_text(edited_transcript, encoding="utf-8")
        ack4 = run_cli("step")
        assert session.read_text(encoding="utf-8") == edited_transcript
        assert "Ack turn 3." in ack4
        assert len(captured_requests) == 3
        after_step4_journal = events_path.read_text(encoding="utf-8")
        assert after_step4_journal.startswith(after_step3_journal)

        req3_input = captured_requests[2]["body"]["input"]
        assert [item.get("role") or item.get("type") for item in req3_input] == [
            "user",
            "reasoning",
            "assistant",
            "function_call",
            "function_call_output",
            "user",
        ]
        assert req3_input[4] == {
            "type": "function_call_output",
            "call_id": "call_e2e_1",
            "output": "[OK] echo: edited-token",
        }

        switched = edited_transcript + "\n" + ack4 + "\n## TOAS:USER\n\n/model select plain\n"
        session.write_text(switched, encoding="utf-8")
        selection = run_cli("step")
        assert len(captured_requests) == 3
        plain_prompt = run_cli("prompt", "default")
        assert "issue TOAS-local YAML action blocks exclusively" in plain_prompt
        session.write_text(
            switched + "\n" + selection + "\n## TOAS:USER\n\nAnswer without tools.\n",
            encoding="utf-8",
        )
        plain_answer = run_cli("step")
        assert "Ack turn 4." in plain_answer
        assert not captured_requests[3]["body"].get("tools")
        assert "function_call_output" not in json.dumps(captured_requests[3]["body"]["input"])
        assert events_path.read_text(encoding="utf-8").startswith(after_step4_journal)
        after_plain_journal = events_path.read_text(encoding="utf-8")
        switch_back = (
            session.read_text(encoding="utf-8")
            + "\n"
            + plain_answer
            + "\n## TOAS:USER\n\n/model select native\n"
        )
        session.write_text(switch_back, encoding="utf-8")
        native_selection = run_cli("step")
        assert len(captured_requests) == 4
        assert "TOAS NATIVE ACTION LANE" in run_cli("prompt", "default")
        session.write_text(
            switch_back + "\n" + native_selection + "\n## TOAS:USER\n\nEcho again.\n",
            encoding="utf-8",
        )
        assert "Ack turn 5." in run_cli("step")
        assert [tool["name"] for tool in captured_requests[4]["body"]["tools"]] == ["echo"]
        assert events_path.read_text(encoding="utf-8").startswith(after_plain_journal)
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("ambiguous", [False, True], ids=["distinct", "ambiguous"])
def test_responses_native_repeated_attempts_correlate_adopted_or_stay_textual(
    tmp_path, monkeypatch, capsys, ambiguous
):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from toas import cli
    from toas.graph import read_log
    from toas.operator_api import llm_input_messages

    captured_requests: list[dict] = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            captured_requests.append(body)
            turn_idx = len(captured_requests)
            output = (
                [
                    {
                        "id": "rs_rep",
                        "type": "reasoning",
                        "summary": [{"type": "summary_text", "text": "Read sample."}],
                        "encrypted_content": "gAAAA_rep_opaque",
                        "status": "completed",
                    },
                    {
                        "type": "function_call",
                        "id": "fc_rep",
                        "call_id": "call_rep_1",
                        "name": "read_file",
                        "arguments": json.dumps({"path": "sample.txt", "start_line": 1}),
                    },
                ]
                if turn_idx == 1
                else [
                    {
                        "id": f"msg_{turn_idx}",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": f"Ack turn {turn_idx}."}],
                    }
                ]
            )
            payload = json.dumps(
                {
                    "id": f"resp_{turn_idx}",
                    "object": "response",
                    "created_at": turn_idx,
                    "model": "gpt-5",
                    "status": "completed",
                    "output": output,
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        port = server.server_address[1]
        (tmp_path / "sample.txt").write_text("older sample", encoding="utf-8")
        state = tmp_path / ".toas"
        state.mkdir()
        (state / "config.toml").write_text(
            f'[llm]\nprovider = "openai-responses"\ntarget = "native"\n'
            f'[llm.endpoints.local]\nbase_url = "http://127.0.0.1:{port}/v1"\nmodels = ["gpt-5"]\n'
            '[llm.targets.native]\nendpoint = "local"\nmodel = "gpt-5"\n'
            '[llm.wire.native_lanes.endpoints.local]\nlane = "native"\nnative_tools = ["read_file"]\ningress = "native"\n'
            '[runtime]\nstreaming_mode = "disabled"\n',
            encoding="utf-8",
        )
        session = state / "session.md"
        events_path = state / "events.jsonl"
        monkeypatch.chdir(tmp_path)
        for key, value in {
            "TOAS_RPC_MODE": "off",
            "TOAS_LLM_API_KEY": "test-key",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
        }.items():
            monkeypatch.setenv(key, value)

        def run_cli(*args: str) -> str:
            capsys.readouterr()
            monkeypatch.setattr(sys, "argv", ["toas", *args])
            cli.main()
            return capsys.readouterr().out

        initial = "## TOAS:USER\n\nRead sample.txt.\n"
        session.write_text(initial, encoding="utf-8")
        staged = run_cli("step")
        adopted_plan = initial + "\n" + staged
        session.write_text(adopted_plan, encoding="utf-8")
        older_result = run_cli("step")
        assert "older sample" in older_result

        if not ambiguous:
            (tmp_path / "sample.txt").write_text("newer sample", encoding="utf-8")
        newer_result = run_cli("step")
        assert ("older sample" if ambiguous else "newer sample") in newer_result
        assert len(captured_requests) == 1

        # Adopt older attempt
        session.write_text(
            adopted_plan + "\n" + older_result + "\n## TOAS:USER\n\nCheck older.\n",
            encoding="utf-8",
        )
        assert "Ack turn 2." in run_cli("step")
        req2_input = captured_requests[1]["input"]
        rows = read_log(str(events_path))
        older_msg_id = next(
            row["id"]
            for row in reversed(rows)
            if row.get("role") == "user" and row.get("content") == "Check older."
        )
        assert (
            llm_input_messages(
                events_path=events_path, head_id=older_msg_id, envelope=True
            ).messages
            == req2_input
        )
        assert [item.get("role") or item.get("type") for item in req2_input] == [
            "user",
            "reasoning",
            "function_call",
            "function_call_output",
            "user",
        ]
        assert req2_input[3]["call_id"] == "call_rep_1"
        assert "older sample" in req2_input[3]["output"]
        if ambiguous:
            # Keep a failed result and an independent read on their own lanes.
            session.write_text(
                adopted_plan
                + "\n## TOAS:USER\n\n### RESULT\n\n[ERROR] read_file: missing\n"
                + "\n## TOAS:USER\n\n```yaml\noperation: read_file\nargs: {path: sample.txt}\n```\n",
                encoding="utf-8",
            )
            separate = run_cli("step")
            assert "older sample" in separate
            session.write_text(
                session.read_text(encoding="utf-8")
                + "\n"
                + separate
                + "\n## TOAS:USER\n\nCheck.\n",
                encoding="utf-8",
            )
            assert "Ack turn 3." in run_cli("step")
            items = captured_requests[2]["input"]
            assert items[1:3] == req2_input[1:3]
            assert items[3] == {
                "type": "function_call_output",
                "call_id": "call_rep_1",
                "output": "[ERROR] read_file: missing",
            }
            assert "operation: read_file" in items[4]["content"]
            assert "older sample" in items[4]["content"]
            return
        assert "newer sample" not in req2_input[3]["output"]

        # Branch in session.md to adopt newer attempt
        session.write_text(
            adopted_plan + "\n" + newer_result + "\n## TOAS:USER\n\nCheck newer.\n",
            encoding="utf-8",
        )
        assert "Ack turn 3." in run_cli("step")
        req3_input = captured_requests[2]["input"]
        assert [item.get("role") or item.get("type") for item in req3_input] == [
            "user",
            "reasoning",
            "function_call",
            "function_call_output",
            "user",
        ]
        assert req3_input[3]["call_id"] == "call_rep_1"
        assert "newer sample" in req3_input[3]["output"]
        assert "older sample" not in req3_input[3]["output"]
        rows_after_newer = read_log(str(events_path))
        newer_msg_id = next(
            row["id"]
            for row in reversed(rows_after_newer)
            if row.get("role") == "user" and row.get("content") == "Check newer."
        )
        assert (
            llm_input_messages(
                events_path=events_path, head_id=newer_msg_id, envelope=True
            ).messages
            == req3_input
        )
    finally:
        server.shutdown()
        server.server_close()
