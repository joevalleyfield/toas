from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import toas.runtime.step_generation_runtime as sgr
from toas.capability_prompts import visible_tool_names
from toas.config import OperatorConfig
from toas.llm import PermanentGenerationError, Settings, TransientGenerationError
from toas.runtime.step_generation_runtime import GenerationRunner


@pytest.mark.parametrize(
    ("stream", "config", "transport", "status", "advertised"),
    [
        (False, "", "chat_messages", 200, ()),
        (False, "native_echo = true", "chat_messages", 200, ("echo",)),
        (True, 'native_tools = ["read_file", "echo"]', "chat_messages", 200, ("read_file", "echo")),
        (
            False,
            'native_tools = ["read_file", "echo", "read_file"]\nhidden_tools = ["echo"]',
            "chat_messages",
            200,
            ("read_file",),
        ),
        (False, 'native_tools = ["echo"]\nhidden_tools = ["echo"]', "chat_messages", 200, ()),
        (False, "native_echo = true\nnative_tools = []", "chat_messages", 200, ()),
        (False, 'native_tools = ["echo"]', "single_user_blob", 200, ()),
        (False, 'native_tools = ["echo"]', "chat_messages", 400, ("echo",)),
        (False, 'lane = "text-callable"\nnative_tools = ["echo"]', "chat_messages", 200, ()),
        (False, 'lane = "none"\nnative_tools = ["echo"]', "chat_messages", 200, ()),
        (True, 'lane = "native"\nnative_tools = ["echo"]', "chat_messages", 200, ("echo",)),
        (False, 'lane = "native"', "chat_messages", 200, visible_tool_names(profile="full")),
        (False, 'lane = "native"\nnative_echo = true\nnative_tools = []', "chat_messages", 0, ()),
        (False, 'lane = "native"\nnative_tools = ["echo"]', "single_user_blob", 0, ()),
    ],
)
def test_native_tool_advertisement_on_step_wire(
    tmp_path,
    monkeypatch,
    capsys,
    stream,
    config,
    transport,
    status,
    advertised,
):
    import httpx
    from openai import OpenAI

    from toas import cli, llm
    from toas.graph import read_log
    from toas.tools_cluster.registry import SPILL_MODES

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir()
    (state / "config.toml").write_text(
        f'[generation]\ntransport_mode = "{transport}"\n'
        f'[runtime]\nstreaming_mode = "{"enabled" if stream else "disabled"}"\n'
        f'[capability_advertisement]\nprofile = "full"\n{config}\n',
        encoding="utf-8",
    )
    session = state / "session.md"
    session.write_text("## TOAS:USER\n\nUse native echo to return test.\n", encoding="utf-8")
    requests = []
    native_call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "echo", "arguments": '{"text":"test"}'},
    }

    def reply(request):
        requests.append(json.loads(request.content))
        if status == 400:
            return httpx.Response(status, json={"error": {"message": "schema rejected"}})
        if stream:
            chunk = {
                "model": "local",
                "choices": [
                    {
                        "delta": {"tool_calls": [dict(native_call, index=0)]},
                        "finish_reason": "tool_calls",
                        "index": 0,
                    }
                ],
            }
            return httpx.Response(status, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        return httpx.Response(
            status,
            json={
                "model": "local",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [native_call],
                        },
                    }
                ],
            },
        )

    client = OpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(reply)),
    )
    monkeypatch.setattr(llm, "get_client", lambda _settings: client)
    if status != 200:
        error = "schema rejected" if status == 400 else "native advertisement unavailable"
        with pytest.raises(SystemExit, match=error):
            cli.run_step()
    else:
        cli.run_step()
        assert "[READY] native tool calls: 1" in capsys.readouterr().out

    journal = read_log(str(state / "events.jsonl"))
    call = next(node["payload"] for node in journal if node.get("kind") == "llm_call")
    assert not any(node.get("kind") == "tool_request" for node in journal)
    assert len(requests) == (0 if status == 0 else 1)
    request = requests[0] if requests else {}
    assert bool(request.get("stream")) is stream
    fields = {key: request[key] for key in ("tools", "tool_choice") if key in request}
    if advertised:
        assert fields["tool_choice"] == "auto"
        assert all(tool["type"] == "function" for tool in fields["tools"])
        functions = {tool["function"]["name"]: tool["function"] for tool in fields["tools"]}
        assert tuple(functions) == advertised
        assert len(fields["tools"]) == len(advertised)
        if "echo" in functions:
            assert functions["echo"]["parameters"] == {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            }
        if "read_file" in functions:
            assert functions["read_file"]["parameters"] == {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                    "max_lines": {"type": "integer"},
                    "show_line_numbers": {"type": "boolean"},
                    "max_bytes": {"type": "integer"},
                    "max_line_length": {"type": "integer"},
                    "spill_mode": {"type": "string", "enum": list(SPILL_MODES)},
                    "head_lines": {"type": "integer"},
                    "tail_lines": {"type": "integer"},
                },
                "required": ["path"],
                "additionalProperties": False,
            }
    else:
        assert fields == {}
    if config:
        audit = call["native_tool_advertisement"]
        assert audit["source"] == str(state / "config.toml")
        assert audit["request_fields"] == fields
        if config.startswith("lane = "):
            assert audit["lane"] == config.split('"')[1]
            assert audit["lane_source"] == str(state / "config.toml")
        else:
            assert "lane" not in audit
    else:
        assert call["native_tool_advertisement"]["request_fields"] == {}
        assert call["native_tool_advertisement"]["source"] == "default"
        assert call["native_tool_advertisement"]["text_lane"] == "text-callable"
    assert call["tool_acceptance"]["mode"] == "both"
    if status == 0:
        detail = (
            "no visible registry tools"
            if transport == "chat_messages"
            else "OpenAI-compatible chat_messages"
        )
        assert detail in audit["error"] and detail in call["error"]
        assert call["error_class"] == "permanent"
    elif status == 400:
        assert "schema rejected" in call["error"]
    else:
        assert call["response"]["tool_calls"] == [native_call]


@pytest.mark.parametrize(
    ("stream", "lane", "transport", "hide_echo", "advertises", "error"),
    [
        (False, "native", "chat_messages", False, True, None),
        (True, "native", "chat_messages", False, True, None),
        (False, None, "chat_messages", False, False, None),
        (True, "text-callable", "chat_messages", False, False, None),
        (False, "none", "chat_messages", False, False, None),
        (False, "native", "chat_messages", True, False, "no visible registry tools"),
        (False, "native", "single_user_blob", False, False, "Gemini REST chat_messages"),
    ],
)
def test_gemini_native_advertisement_on_step_wire(
    tmp_path,
    monkeypatch,
    capsys,
    stream,
    lane,
    transport,
    hide_echo,
    advertises,
    error,
):
    import io
    from urllib import request

    from toas import cli
    from toas.graph import read_log

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_LLM_PROVIDER", "gemini-rest")
    state = tmp_path / ".toas"
    state.mkdir()
    config = state / "config.toml"
    config.write_text(
        f'[generation]\ntransport_mode = "{transport}"\n'
        f'[runtime]\nstreaming_mode = "{"enabled" if stream else "disabled"}"\n'
        '[capability_advertisement]\nprofile = "full"\n'
        'native_tools = ["echo", "read_file", "echo"]\n'
        f"hidden_tools = {json.dumps(['read_file', 'echo'] if hide_echo else ['read_file'])}\n"
        + (f'lane = "{lane}"\n' if lane else ""),
        encoding="utf-8",
    )
    session = state / "session.md"
    initial = "## TOAS:USER\n\nCall echo with gemini-echo-token.\n"
    session.write_text(initial, encoding="utf-8")
    requests = []

    def reply(req):
        requests.append((req.full_url, json.loads(req.data)))
        part = (
            {
                "functionCall": {
                    "id": "call_gem_1",
                    "name": "echo",
                    "args": {"text": "gemini-echo-token"},
                },
                "thoughtSignature": "sig_gem_1",
            }
            if len(requests) == 1
            else {"text": "Received the result."}
        )
        body = json.dumps(
            {
                "modelVersion": "gemini-4-hydrogen-001",
                "candidates": [{"content": {"parts": [part]}, "finishReason": "STOP"}],
            }
        )
        return io.BytesIO((f"data: {body}\n\n" if stream else body).encode())

    monkeypatch.setattr(request, "urlopen", reply)
    if error:
        with pytest.raises(SystemExit, match=error):
            cli.run_step()
    else:
        cli.run_step()

    journal = state / "events.jsonl"
    rows = read_log(str(journal))
    (first_call,) = (row["payload"] for row in rows if row.get("kind") == "llm_call")
    audit = first_call["native_tool_advertisement"]
    assert audit["source"] == str(config)
    assert audit.get("lane") == lane
    assert not any(row.get("kind") in {"tool_request", "tool_result"} for row in rows)
    if error:
        assert requests == []
        assert audit["request_fields"] == {}
        assert audit["lane_source"] == str(config)
        assert error in audit["error"] and error in first_call["error"]
        assert first_call["error_class"] == "permanent"
        return

    ((url, wire),) = requests
    assert url.endswith(":streamGenerateContent?alt=sse" if stream else ":generateContent")
    tool_fields = {key: wire[key] for key in ("tools", "toolConfig") if key in wire}
    assert "tools" not in wire.get("generationConfig", {})
    assert "toolConfig" not in wire.get("generationConfig", {})
    if not advertises:
        assert (
            audit["request_fields"]
            == tool_fields
            == {"toolConfig": {"functionCallingConfig": {"mode": "NONE"}}}
        )
        return
    assert audit["request_fields"] == tool_fields

    assert audit["lane_source"] == str(config)
    assert tool_fields["toolConfig"] == {"functionCallingConfig": {"mode": "AUTO"}}
    (tool,) = tool_fields["tools"]
    (declaration,) = tool["functionDeclarations"]
    assert set(declaration) == {"name", "description", "parametersJsonSchema"}
    assert declaration["name"] == "echo"
    assert declaration["parametersJsonSchema"] == {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    }
    assert first_call["response_model"] == "gemini-4-hydrogen-001"
    assert first_call["response"]["tool_calls"] == [
        {
            "id": "call_gem_1",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"text": "gemini-echo-token"}'},
            "thought_signature": "sig_gem_1",
        }
    ]
    staged = capsys.readouterr().out
    assert "[READY] native tool calls: 1" in staged
    session.write_text(initial + "\n" + staged, encoding="utf-8")
    cli.run_step()
    result = capsys.readouterr().out
    assert len(requests) == 1
    assert "### RESULT" in result and "gemini-echo-token" in result
    after_execution = read_log(str(journal))
    assert after_execution[: len(rows)] == rows
    assert [
        row.get("kind")
        for row in after_execution
        if row.get("kind") in {"tool_request", "tool_result"}
    ] == [
        "tool_request",
        "tool_result",
    ]
    session.write_text(
        initial + "\n" + staged + "\n" + result + "\n## TOAS:USER\n\nWhat did echo return?\n",
        encoding="utf-8",
    )
    cli.run_step()
    assert "Received the result." in capsys.readouterr().out
    assert len(requests) == 2
    followup = requests[1][1]
    assert {key: followup[key] for key in tool_fields} == tool_fields
    assert followup["contents"][-2] == {
        "role": "model",
        "parts": [
            {
                "functionCall": {
                    "id": "call_gem_1",
                    "name": "echo",
                    "args": {"text": "gemini-echo-token"},
                },
                "thoughtSignature": "sig_gem_1",
            }
        ],
    }
    assert followup["contents"][-1] == {
        "role": "user",
        "parts": [
            {
                "functionResponse": {
                    "id": "call_gem_1",
                    "name": "echo",
                    "response": {"output": "[OK] echo: gemini-echo-token"},
                },
            },
            {"text": "What did echo return?"},
        ],
    }


@pytest.mark.parametrize(
    "scenario",
    [
        "multi_call",
        "lane_switch",
        "edited_result",
        "openai_switch",
        "independent_after_error",
        "repeated_older",
        "repeated_newer",
        "repeated_ambiguous",
    ],
)
def test_gemini_native_result_correlation_scenarios(tmp_path, monkeypatch, capsys, scenario):
    import io
    from urllib import request

    import httpx
    from openai import OpenAI

    from toas import cli, llm
    from toas.graph import read_log

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_LLM_PROVIDER", "gemini-rest")
    monkeypatch.setenv("TOAS_LLM_TRACE", "full")
    state = tmp_path / ".toas"
    state.mkdir()
    (tmp_path / "sample.txt").write_text("sample result", encoding="utf-8")
    config = state / "config.toml"
    config.write_text(
        '[generation]\ntransport_mode = "chat_messages"\n'
        '[runtime]\nstreaming_mode = "disabled"\n'
        '[capability_advertisement]\nprofile = "full"\nlane = "native"\nnative_tools = ["echo", "read_file"]\n',
        encoding="utf-8",
    )
    session = state / "session.md"
    initial = "## TOAS:USER\n\nUse both native tools.\n"
    session.write_text(initial, encoding="utf-8")
    gemini_requests = []

    def gemini_reply(req):
        gemini_requests.append(json.loads(req.data))
        parts = (
            [
                {
                    "functionCall": {
                        "id": "call_g1",
                        "name": "echo",
                        "args": {"text": "first-token"},
                    },
                    "thoughtSignature": "sig_first",
                },
                {
                    "functionCall": {
                        "id": "call_g2",
                        "name": "read_file",
                        "args": {"path": "sample.txt", "start_line": 1},
                    },
                },
            ]
            if len(gemini_requests) == 1
            else [{"text": "Done."}]
        )
        body = json.dumps(
            {
                "modelVersion": "gemini-4-hydrogen-001",
                "candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}],
            }
        )
        return io.BytesIO(body.encode("utf-8"))

    monkeypatch.setattr(request, "urlopen", gemini_reply)
    cli.run_step()
    staged = capsys.readouterr().out
    assert "[READY] native tool calls: 2" in staged
    session.write_text(initial + "\n" + staged, encoding="utf-8")
    cli.run_step()
    result = capsys.readouterr().out
    assert "[OK] echo: first-token" in result and "sample result" in result

    if scenario in {"repeated_older", "repeated_newer", "repeated_ambiguous"}:
        if scenario != "repeated_ambiguous":
            (tmp_path / "sample.txt").write_text("newer result", encoding="utf-8")
        cli.run_step()
        second_result = capsys.readouterr().out
        assert (
            "sample result" if scenario == "repeated_ambiguous" else "newer result"
        ) in second_result
        if scenario == "repeated_newer":
            result = second_result
    if scenario == "independent_after_error":
        result = (
            result.rsplit("### RESULT", 1)[0]
            + "### RESULT\n\n[ERROR] read_file: failed\n\n## TOAS:USER\n\n$ echo independent\n"
        )
        session.write_text(initial + "\n" + staged + "\n" + result, encoding="utf-8")
        cli.run_step()
        result += "\n" + capsys.readouterr().out
    if scenario == "edited_result":
        result = result.replace("first-token", "edited-token")
    if scenario == "lane_switch":
        config.write_text(
            config.read_text().replace('lane = "native"', 'lane = "text-callable"'),
            encoding="utf-8",
        )

    openai_requests = []
    if scenario == "openai_switch":
        monkeypatch.setenv("TOAS_LLM_PROVIDER", "openai")

        def openai_reply(req):
            openai_requests.append(json.loads(req.content))
            return httpx.Response(
                200,
                json={
                    "model": "local",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "Switched."},
                        }
                    ],
                },
            )

        client = OpenAI(
            api_key="test",
            max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(openai_reply)),
        )
        monkeypatch.setattr(llm, "get_client", lambda _settings: client)

    session.write_text(
        initial + "\n" + staged + "\n" + result + "\n## TOAS:USER\n\nSummarize.\n", encoding="utf-8"
    )
    cli.run_step()
    out = capsys.readouterr().out

    if scenario == "openai_switch":
        assert "Switched." in out
        messages = openai_requests[-1]["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant", "tool", "tool", "user"]
        assert all("thought_signature" not in call for call in messages[1]["tool_calls"])
        assert [call["id"] for call in messages[1]["tool_calls"]] == ["call_g1", "call_g2"]
        return

    assert "Done." in out
    followup = gemini_requests[-1]
    if scenario in {
        "multi_call",
        "independent_after_error",
        "edited_result",
        "repeated_older",
        "repeated_newer",
        "repeated_ambiguous",
    }:
        expected_echo_text = "edited-token" if scenario == "edited_result" else "first-token"
        expected_read_text = "newer result" if scenario == "repeated_newer" else "sample result"
        assert followup["contents"][-2] == {
            "role": "model",
            "parts": [
                {
                    "functionCall": {
                        "id": "call_g1",
                        "name": "echo",
                        "args": {"text": "first-token"},
                    },
                    "thoughtSignature": "sig_first",
                },
                {
                    "functionCall": {
                        "id": "call_g2",
                        "name": "read_file",
                        "args": {"path": "sample.txt", "start_line": 1},
                    },
                },
            ],
        }
        user_parts = followup["contents"][-1]["parts"]
        assert len(user_parts) == 3
        assert user_parts[0] == {
            "functionResponse": {
                "id": "call_g1",
                "name": "echo",
                "response": {"output": f"[OK] echo: {expected_echo_text}"},
            }
        }
        assert user_parts[1]["functionResponse"]["id"] == "call_g2"
        assert user_parts[1]["functionResponse"]["name"] == "read_file"
        if scenario == "independent_after_error":
            assert (
                user_parts[1]["functionResponse"]["response"]["output"]
                == "[ERROR] read_file: failed"
            )
            assert "$ echo independent" in user_parts[2]["text"]
            assert "### RESULT" in user_parts[2]["text"]
        else:
            assert expected_read_text in user_parts[1]["functionResponse"]["response"]["output"]
            assert user_parts[2] == {"text": "Summarize."}
        audit = [
            row["payload"]
            for row in read_log(str(state / "events.jsonl"))
            if row.get("kind") == "llm_call"
        ][-1]
        assert [m["role"] for m in audit["messages"]] == [
            "user",
            "assistant",
            "tool",
            "tool",
            "user",
        ]
    else:
        assert all(set(part) == {"text"} for item in followup["contents"] for part in item["parts"])
        if scenario == "lane_switch":
            assert "tools" not in followup
            assert followup.get("toolConfig") == {"functionCallingConfig": {"mode": "NONE"}}


def test_gemini_malformed_function_call_recovery_persists_raw_finish_message_in_llm_call(
    tmp_path, monkeypatch
):
    import io
    from urllib import request

    from toas import cli
    from toas.graph import read_log

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_LLM_PROVIDER", "gemini-rest")
    state = tmp_path / ".toas"
    state.mkdir()
    (state / "session.md").write_text("## TOAS:USER\n\nCheck pwd.\n", encoding="utf-8")
    raw_finish = (
        "Malformed function call: call:bash exec\npwd\n```\n"
        "Wait, emit a markdown fence. ```bash exec\npwd\n```"
    )
    body = json.dumps(
        {
            "modelVersion": "gemini-4-helium",
            "candidates": [
                {
                    "content": {"parts": []},
                    "finishReason": "MALFORMED_FUNCTION_CALL",
                    "finishMessage": raw_finish,
                }
            ],
        }
    )
    monkeypatch.setattr(request, "urlopen", lambda req: io.BytesIO(f"data: {body}\n\n".encode()))

    cli.run_step()

    rows = read_log(str(state / "events.jsonl"))
    (llm_call,) = (row["payload"] for row in rows if row.get("kind") == "llm_call")
    assert llm_call["response"]["content"] == "```bash exec\npwd\n```"
    assert llm_call["recovery"] == {
        "kind": "malformed_function_call_fence",
        "finish_reason": "MALFORMED_FUNCTION_CALL",
        "raw_finish_message": raw_finish,
    }


# Adopt the generated recovery unless a replacement action is specified.
# Each row gives the command and the expected evidence for the read and suffix.
_NATIVE_RECOVERY = {
    "independent": ("$ echo INDEPENDENT", "error", "unrun"),
    "separate_read": (
        "```yaml\noperation: read_file\nargs: {path: sample.txt}\n```",
        "error",
        "unrun",
    ),
    "invalid_selector": ("/run p2 --bounded", "error", "unrun"),
    "invalid_op": ("/run p1.o9", "error", "unrun"),
    "mixed_selector": ("/run p2 --bounded", "restored", "unrun"),
    "tagged_selector": ("/run p2 --bounded", "restored", "unrun"),
    "selected_tail": ("/run o2.. --bounded", "restored", "suffix"),
    "grant": ("/shell add uname\n/run p1.o2.. --bounded", "restored", "suffix"),
    "separate_grant": ("/shell add uname", "restored", "suffix"),
    "skipped_retry": ("/run p1.o3 --bounded", "error", "suffix"),
    "selected_retry": ("/run p1.o2.. --bounded", "error", "unrun"),
    "repeat_run": ("/run p-1..", "restored", "suffix"),
    "bare_run": ("/run", "restored", "suffix"),
    "unchanged_retry": ("", "restored", "suffix"),
    "python_retry": ("", "restored", "suffix"),
    "tagged_retry": ("", "restored", "suffix"),
    "edited_retry": ("", "sample result", "suffix"),
    "edited_remainder": ("", "restored", "changed"),
    "prose_retry": ("", "restored", "suffix"),
    "fenced_prose_retry": ("", "restored", "suffix"),
    "changed_selection": ("/run p1.o2.. --bounded", "restored", "native result"),
}


_NATIVE_SELECTIONS = {
    "selected_read": "bravo.p1.o2",
    "selected_failure": "bravo.p1.o2..",
    "selected_gap": "bravo.p1.o2..",
    "named_mixed_tail": "bravo.p2..",
    "relative_mixed_tail": "p2..",
    "comment_mixed_gap": "bravo.p2..",
    "named_grant": "bravo.p1.o2..",
    "relative_grant": "p1.o2..",
    "workspace_grant": "p1.o2..",
}


@pytest.mark.parametrize(
    "mode",
    [
        "json",
        "sse",
        "identical_calls",
        "matching_text",
        "edited_plan",
        "copied_plan",
        "omitted",
        "edited_result",
        "short_result",
        "conflicting_result_tag",
        "missing_middle",
        *_NATIVE_SELECTIONS,
        "reordered_results",
        "repeated",
        "repeated_newer",
        "repeated_sse",
        "repeated_ambiguous",
        "duplicate_ids",
        "partial",
        *_NATIVE_RECOVERY,
        "lane_switch",
        "not_advertised",
        "legacy",
        "wrong_occurrence",
        "wrong_operation",
        "wrong_types",
        "malformed",
        "invalid_result_marker",
        "wrong_tool",
        "wrong_payload_shape",
        "settled_claims",
    ],
)
def test_native_tool_result_round_trip_on_step_wire(tmp_path, monkeypatch, capsys, mode):
    import httpx
    from openai import OpenAI

    from toas import cli, llm
    from toas.graph import read_log
    from toas.transcript import parse_transcript, render_transcript

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_LLM_TRACE", "full")
    state = tmp_path / ".toas"
    state.mkdir()
    (tmp_path / "sample.txt").write_text("sample result", encoding="utf-8")
    stream = mode in {"sse", "repeated_sse"}
    config = state / "config.toml"
    recovery = _NATIVE_RECOVERY.get(mode)
    selection = _NATIVE_SELECTIONS.get(mode)
    extra = ""
    if mode in {
        "mixed_selector",
        "tagged_selector",
        "named_mixed_tail",
        "relative_mixed_tail",
        "comment_mixed_gap",
    }:
        extra += '[extraction]\nnative_call_view = "mixed"\n'
    if mode == "python_retry":
        extra += '[extraction]\nnative_call_view = "python"\n'
    if selection or mode in {
        "tagged_retry",
        "tagged_selector",
        "grant",
        "missing_middle",
        "conflicting_result_tag",
    }:
        style = "comment" if mode == "comment_mixed_gap" else "compact"
        extra += f'[session]\ntelemetry_decorations = "{style}"\n'
    if stream:
        monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    config.write_text(
        f'[runtime]\nstreaming_mode = "{"enabled" if stream else "disabled"}"\n'
        '[capability_advertisement]\nprofile = "full"\nlane = "native"\nnative_tools = ["echo", "read_file"]\n'
        + ('[extraction]\nmodel_tool_acceptance = "text"\n' if mode == "matching_text" else "")
        + extra,
        encoding="utf-8",
    )
    user_turn = "## TOAS:USER\n\nUse the native tools.\n\n"
    session = state / "session.md"
    if mode == "settled_claims":
        control = '## TOAS:CONTROL\n\n/claim set coords "Use longitude first."\n\n'
        session.write_text(control, encoding="utf-8")
        cli.run_step()
        assert "Settled claim pinned: coords" in capsys.readouterr().out
        user_turn = control + user_turn
    session.write_text(user_turn, encoding="utf-8")
    events = state / "events.jsonl"
    requests = []
    calls = [
        {
            "id": "first",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"text":"native result"}'},
        },
        {
            "id": "second",
            "type": "function",
            "function": {
                "name": "read_file",
                "arguments": json.dumps(
                    {
                        "path": "missing.txt"
                        if mode in {"partial", "selected_failure"} or recovery
                        else "sample.txt",
                        "start_line": 1,
                    }
                ),
            },
        },
    ]
    if mode == "duplicate_ids":
        calls[1]["id"] = "first"
    if mode == "identical_calls":
        calls[1]["function"] = calls[0]["function"]
    if mode in {"partial", "missing_middle"} or recovery or selection:
        calls.append(
            {
                "id": "third",
                "type": "function",
                "function": {"name": "echo", "arguments": '{"text":"suffix"}'},
            }
        )
    if mode == "malformed":
        calls[1]["function"]["arguments"] = "{malformed}"
    if mode == "invalid_result_marker":
        calls[0]["function"]["arguments"] = json.dumps(
            {"text": "native result\n## TOAS:UNKNOWN\nend"}
        )

    competing = "```yaml\noperation: echo\nargs: {text: native result}\n```"

    def reply(request):
        requests.append(json.loads(request.content))
        initial = len(requests) == 1
        if stream:
            delta = (
                {"tool_calls": [dict(call, index=i) for i, call in enumerate(calls)]}
                if initial
                else {"content": "Done."}
            )
            chunk = {
                "model": "local",
                "choices": [
                    {
                        "delta": delta,
                        "finish_reason": "tool_calls" if initial else "stop",
                        "index": 0,
                    }
                ],
            }
            prefix = ""
            if initial:
                preceding = {
                    "model": "local",
                    "choices": [{"index": 0, "delta": {"content": competing}}],
                }
                prefix = f"data: {json.dumps(preceding)}\n\n"
            return httpx.Response(
                200, text=f"{prefix}data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
            )
        message = (
            {
                "role": "assistant",
                "content": competing if mode == "matching_text" else None,
                "tool_calls": calls,
            }
            if initial
            else {
                "role": "assistant",
                "content": "Done.",
            }
        )
        return httpx.Response(
            200,
            json={
                "model": "local",
                "choices": [
                    {
                        "finish_reason": "tool_calls" if initial else "stop",
                        "message": message,
                    }
                ],
            },
        )

    client = OpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(reply)),
    )
    monkeypatch.setattr(llm, "get_client", lambda _settings: client)
    cli.run_step()
    staged = capsys.readouterr().out
    if mode == "matching_text":
        assert "[IGNORED] 2 native" in staged
    elif mode == "malformed":
        assert "[ERROR] native tool calls:" in staged
    else:
        assert f"[READY] native tool calls: {len(calls)}" in staged
    assert staged.startswith("## TOAS:ASSISTANT")
    journal_prefix = read_log(str(events))
    assert not any(event.get("kind") in {"tool_request", "tool_result"} for event in journal_prefix)
    if mode == "edited_plan":
        staged = staged.replace('"native result"', '"edited plan"')
    if mode == "copied_plan":
        user_turn = user_turn.replace("Use the native tools.", "Review this copied native plan.")
    if selection:
        grant = {
            "named_grant": "/shell add uname\n",
            "relative_grant": "/shell add uname\n",
            "workspace_grant": "/shell add uname --scope workspace\n",
        }.get(mode, "")
        staged += f"\n## TOAS:CONTROL\n\n{grant}/run {selection} --bounded\n"
    session.write_text(user_turn + staged, encoding="utf-8")
    output = ""
    if mode not in {"omitted", "malformed"}:
        cli.run_step()
        output = capsys.readouterr().out
        assert ("read_file:" if selection else "[OK] echo") in output
    if mode in {"repeated", "repeated_newer", "repeated_sse", "repeated_ambiguous"}:
        if mode != "repeated_ambiguous":
            (tmp_path / "sample.txt").write_text("newer result", encoding="utf-8")
        cli.run_step()
        second_output = capsys.readouterr().out
        assert (
            "sample result" if mode == "repeated_ambiguous" else "newer result"
        ) in second_output
        if mode == "repeated_newer":
            output = second_output
    assert len(requests) == 1
    records = read_log(str(events))
    assert records[: len(journal_prefix)] == journal_prefix
    recorded_results = [record for record in records if record.get("kind") == "tool_result"]
    if mode == "matching_text":
        assert [r["payload"]["text"] for r in recorded_results] == ["native result"]
        assert not any(
            record.get("metadata", {}).get("native_tool_round_trip") for record in records
        )
    if mode == "invalid_result_marker":
        assert recorded_results[0]["metadata"]["transcript_digest"] is None
        output = output.replace("## TOAS:UNKNOWN", "## UNKNOWN")
    if mode in {"json", "sse", "identical_calls", "settled_claims"}:
        (request,) = [record for record in records if record.get("kind") == "tool_request"]
        execution_id = request["metadata"]["execution_id"]
        assert [result["metadata"]["execution_id"] for result in recorded_results] == [
            execution_id
        ] * 2
        assert [result["metadata"]["operation_index"] for result in recorded_results] == [0, 1]
    if mode in {
        "legacy",
        "wrong_occurrence",
        "wrong_operation",
        "wrong_types",
        "wrong_tool",
        "wrong_payload_shape",
    }:
        if mode == "wrong_types":
            (request,) = [record for record in records if record.get("kind") == "tool_request"]
            request["payload"][1]["args"]["start_line"] = True
        elif mode == "wrong_payload_shape":
            (request,) = [record for record in records if record.get("kind") == "tool_request"]
            request["payload"] = {"legacy_plan": request["payload"]}
        elif mode == "legacy":
            for event in [
                *recorded_results,
                *[r for r in records if r.get("kind") == "tool_request"],
            ]:
                event.pop("metadata")
        elif mode == "wrong_occurrence":
            recorded_results[1]["metadata"]["execution_id"] = "other"
        elif mode == "wrong_tool":
            recorded_results[1]["payload"].pop("tool_name")
        else:
            recorded_results[1]["metadata"]["operation_index"] = 0
        # Import into a fresh session journal to exercise legacy/inconsistent facts.
        for path in state.glob("events.jsonl*"):
            path.unlink()
        events.write_text("".join(json.dumps(event) + "\n" for event in records), encoding="utf-8")
    if mode == "edited_result":
        output = output.replace("native result", "authored result")
    if mode == "conflicting_result_tag":
        output = output.replace("bravo.p1.o2", "bravo.p2.o1")
    if recovery:
        assert "[ERROR] read_file:" in output
        if mode not in {"selected_retry", "changed_selection"}:
            (tmp_path / "missing.txt").write_text("restored", encoding="utf-8")
        command, _, _ = recovery
        if command:
            output = output.split("Retry failed operation")[0] + command + "\n"
        elif mode == "prose_retry":
            output += "\nPlease keep the follow-up short.\n"
        elif mode == "fenced_prose_retry":
            output += "\n```text\nSave this detail.\n```\n"
        elif mode == "edited_remainder":
            output = output.replace("text: suffix", "text: changed")
        elif mode == "edited_retry":
            before, heading, retry = output.partition("Retry failed operation")
            output = before + heading + retry.replace("missing.txt", "sample.txt")
        session.write_text(user_turn + staged + output, encoding="utf-8")
        cli.run_step()
        result = capsys.readouterr().out
        if mode == "changed_selection":
            result = result.replace("/run p1.o3..", "/run p1.o1")
            (tmp_path / "missing.txt").write_text("restored", encoding="utf-8")
        if mode == "separate_grant":
            result += "\n## TOAS:USER\n\n/run p1.o2.. --bounded\n"
        output += "\n" + result
        if not command or mode in {"changed_selection", "separate_grant"}:
            session.write_text(user_turn + staged + output, encoding="utf-8")
            cli.run_step()
            output += "\n" + capsys.readouterr().out
        assert len(requests) == 1
    if mode in {"missing_middle", "selected_gap", "comment_mixed_gap"}:
        output = render_transcript(
            [block for block in parse_transcript(output) if "sample result" not in block["content"]]
        )
    if mode in {"short_result", "reordered_results", "partial"}:
        blocks = parse_transcript(output)
        selected = (
            blocks[:1]
            if mode == "short_result"
            else list(reversed(blocks[:2]))
            if mode == "reordered_results"
            else blocks[:2]
        )
        output = render_transcript(selected)
    if mode == "lane_switch":
        config.write_text(
            config.read_text().replace('lane = "native"', 'lane = "text-callable"'),
            encoding="utf-8",
        )
    if mode == "not_advertised":
        config.write_text(
            config.read_text().replace('["echo", "read_file"]', '["echo"]'), encoding="utf-8"
        )
    continuation = "" if mode == "settled_claims" else "\n## TOAS:USER\n\nSummarize.\n"
    session.write_text(user_turn + staged + output + continuation, encoding="utf-8")
    cli.run_step()
    assert "Done." in capsys.readouterr().out
    assert len(requests) == 2
    messages = requests[-1]["messages"]
    audit = [event for event in read_log(str(events)) if event.get("kind") == "llm_call"][-1]
    assert audit["payload"]["messages"] == messages
    if mode not in {
        "omitted",
        "edited_plan",
        "copied_plan",
        "duplicate_ids",
        "lane_switch",
        "not_advertised",
        "malformed",
        "matching_text",
    }:
        from toas.runtime.native_tool_results import UNRUN_NATIVE_TOOL_RESULT

        expected_roles = ["user", "assistant", *(["tool"] * len(calls)), "user"]
        assert [message["role"] for message in messages] == expected_roles
        assert messages[1] == {
            "role": "assistant",
            "content": competing if stream else None,
            "tool_calls": calls,
        }
        assert [m["tool_call_id"] for m in messages[2 : 2 + len(calls)]] == [
            call["id"] for call in calls
        ]
        if recovery:
            assert messages[2]["content"] == "[OK] echo: native result"
            command, read, tail = recovery
            assert "[ERROR] read_file:" in messages[3]["content"]
            assert messages[4]["content"] == UNRUN_NATIVE_TOOL_RESULT
            correction = messages[-1]["content"]
            assert (command or "Retry failed operation") in correction
            if read != "error":
                assert read in correction
            if tail != "unrun":
                assert f"[OK] echo: {tail}" in correction
            edited = {
                "edited_retry": "sample.txt",
                "prose_retry": "Please keep the follow-up short.",
                "edited_remainder": "text: changed",
                "fenced_prose_retry": "Save this detail.",
                "changed_selection": "/run p1.o1",
            }
            if mode in edited:
                assert edited[mode] in correction
            if mode in {"independent", "separate_read", "invalid_selector", "invalid_op"}:
                assert command in messages[-1]["content"]
                assert {
                    "independent": "INDEPENDENT",
                    "separate_read": "sample result",
                    "invalid_selector": "plan index out of range",
                    "invalid_op": "operation index out of range",
                }[mode] in messages[-1]["content"]
        elif mode == "edited_result":
            assert messages[2]["content"] == "[OK] echo: authored result"
        elif mode == "reordered_results":
            assert "sample result" in messages[2]["content"]
            assert messages[3]["content"] == "[OK] echo: native result"
        elif mode in {"short_result", "conflicting_result_tag"}:
            assert messages[2]["content"] == "[OK] echo: native result"
            assert messages[3]["content"] == "No result in the working transcript."
            if mode == "conflicting_result_tag":
                assert "bravo.p2.o1" in messages[-1]["content"]
                assert "sample result" in messages[-1]["content"]
        elif selection or mode == "missing_middle":
            assert messages[2]["content"] == (
                "Not selected for this run." if selection else "[OK] echo: native result"
            )
            if mode == "selected_failure":
                assert "[ERROR] read_file:" in messages[3]["content"]
            elif mode in {"missing_middle", "selected_gap", "comment_mixed_gap"}:
                assert messages[3]["content"] == "No result in the working transcript."
            else:
                assert "sample result" in messages[3]["content"]
            assert messages[4]["content"] == {
                "selected_read": "Not selected for this run.",
                "selected_failure": UNRUN_NATIVE_TOOL_RESULT,
            }.get(mode, "[OK] echo: suffix")
            assert "[OK] echo: suffix" not in messages[-1]["content"]
        elif mode == "partial":
            assert messages[2]["content"] == "[OK] echo: native result"
            assert "missing.txt" in messages[3]["content"]
            assert messages[4]["content"] == UNRUN_NATIVE_TOOL_RESULT
        elif mode == "invalid_result_marker":
            assert "## UNKNOWN" in messages[2]["content"]
        else:
            assert messages[2]["content"] == "[OK] echo: native result"
            expected_result = (
                "native result"
                if mode == "identical_calls"
                else "newer result"
                if mode == "repeated_newer"
                else "sample result"
            )
            assert expected_result in messages[3]["content"]
            if mode == "repeated_newer":
                assert "sample result" not in messages[3]["content"]
            elif mode in {"repeated", "repeated_sse"}:
                assert "newer result" not in messages[3]["content"]
        if mode in {"repeated", "repeated_newer", "repeated_sse", "repeated_ambiguous"}:
            exec_ids = [
                r["metadata"]["execution_id"] for r in records if r.get("kind") == "tool_request"
            ]
            assert len(exec_ids) == 2 and len(set(exec_ids)) == 2
        if mode == "settled_claims":
            assert "Operator-confirmed claims" in messages[-1]["content"]
            assert "Use longitude first." in messages[-1]["content"]
    else:
        assert [message["role"] for message in messages] == ["user", "assistant", "user"]
        assert "tool_calls" not in messages[1]


@pytest.fixture
def native_generation(tmp_path, monkeypatch):
    response = {
        "content": "",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "echo", "arguments": '{"text":"native"}'},
            }
        ],
    }

    def generate(_messages, **_kwargs):
        return {
            "role": "assistant",
            "content": response["content"],
            "response": copy.deepcopy(response),
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", generate)
    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=SimpleNamespace(extra_body={}),
        events_path=tmp_path / "events.jsonl",
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    return runner, response


@pytest.mark.parametrize(
    "text",
    [
        "",
        "I will echo it.",
        "```yaml\ncommand: echo competing\n```",
        "```yaml\noperation: echo\narguments: {text: competing}\n```",
        "```bash exec\nprintf competing\n```",
    ],
)
def test_native_generation_stages_once_then_uses_ordinary_assistant_execution(
    native_generation, text
):
    from toas.graph import read_log
    from toas.runtime.session_step_edges import persist_messages_and_llm_calls
    from toas.step import step
    from toas.transcript import render_transcript

    runner, response = native_generation
    response["content"] = text
    nodes, out = step("## TOAS:USER\necho please\n", [], generate=runner.generate)
    assert len(out) == 1
    assert "[READY] native tool calls: 1" in out[0]["content"]
    assert not any(node.get("kind") == "tool_result" for node in nodes)
    assert out[0]["_llm_call"]["response_content"] == text
    assert out[0]["_llm_call"]["response_tool_calls"] == response["tool_calls"]
    working = persist_messages_and_llm_calls(runner.events_path, nodes)
    audit = next(
        event for event in read_log(str(runner.events_path)) if event.get("kind") == "llm_call"
    )
    assert audit["payload"]["response"]["tool_calls"] == response["tool_calls"]
    assert audit["payload"]["response"]["content"] == text
    transcript = render_transcript(working)
    _, executed = step(transcript, working)
    results = [node for node in executed if node.get("payload", {}).get("tool_name") == "echo"]
    assert len(results) == 1
    assert results[0]["payload"]["text"] == "native"
    assert results[0]["origin_role"] == "assistant"


@pytest.mark.parametrize(
    ("mode", "text", "native", "expected"),
    [
        ("none", "", True, None),
        ("none", "operation: echo\nargs: {text: competing}", False, None),
        ("none", "```yaml\noperation: echo\nargs: {text: competing}\n```", True, None),
        (
            "native",
            '```json exec\n{"tool_name": "echo", "args": {"text": "competing"}}\n```',
            False,
            None,
        ),
        ("native", "```bash exec\nprintf competing\n```", False, None),
        ("native", '```python exec toolset=toas\ntoas.echo(text="competing")\n```', False, None),
        (
            "none",
            "<tool_call><function=echo><parameter=text>competing</parameter></function></tool_call>",
            False,
            None,
        ),
        (
            "none",
            "```yaml\n- operation: replace_block\narguments:\npath: foo.py\nsearch_block: |\n  line 1\nreplacement_block: |\n  line 2\n```",
            False,
            None,
        ),
        (
            "text",
            "```inert\n```yaml\noperation: echo\nargs: {text: competing}\n```\n```",
            True,
            None,
        ),
        ("native", "```yaml\ncommand: echo competing\n```", False, None),
        (
            "none",
            "<tool_call>\n<function=bash exec>\nprintf 'competing'\n</parameter>\n</function>\n</tool_call>",
            False,
            None,
        ),
        ("none", "I have no actions.", False, None),
        ("text", "operation: echo\nargs: {text: competing}", True, "competing"),
        ("text", "```yaml\noperation: echo\nargs: {text: competing}\n```", True, "competing"),
        ("text", "I have no actions.", True, None),
        ("native", "```yaml\noperation: echo\nargs: {text: competing}\n```", True, "native"),
    ],
)
def test_model_tool_acceptance_on_adopted_frontier(native_generation, mode, text, native, expected):
    from dataclasses import replace

    from toas.graph import read_log
    from toas.runtime.session_step_edges import persist_messages_and_llm_calls
    from toas.step import step
    from toas.transcript import render_transcript

    runner, response = native_generation
    runner.operator_config = replace(
        runner.operator_config,
        extraction=replace(runner.operator_config.extraction, model_tool_acceptance=mode),
    )
    response["content"] = text
    if not native:
        del response["tool_calls"]
    completions = []
    runner.on_llm_completion = completions.append
    nodes, out = step("## TOAS:USER\necho please\n", [], generate=runner.generate)
    working = persist_messages_and_llm_calls(runner.events_path, nodes)
    audit = next(
        e["payload"] for e in read_log(str(runner.events_path)) if e.get("kind") == "llm_call"
    )
    assert audit["tool_acceptance"]["mode"] == mode
    assert audit["response"]["content"] == text
    assert audit["response"].get("tool_calls") == response.get("tool_calls")
    assert not out[0].get("metadata", {}).get("native_tool_round_trip")
    if not native and text == "I have no actions.":
        assert out[0]["content"] == text
    else:
        assert "model_tool_acceptance" in out[0]["content"]
        assert completions[0].content == out[0]["content"]
    _, executed = step(render_transcript(working), working)
    if expected:
        [result] = [node for node in executed if node["role"] == "result"]
        assert result["payload"]["text"] == expected
    else:
        assert all(node["role"] == "user" and not node["content"] for node in executed)


@pytest.mark.parametrize("edited", [False, True], ids=["persisted-frontier", "edited-frontier"])
@pytest.mark.parametrize("legacy_yaml", [False, True])
def test_native_partial_failure_journals_attempt_on_executed_frontier(
    native_generation,
    tmp_path,
    monkeypatch,
    capsys,
    edited,
    legacy_yaml,
):
    from toas import cli
    from toas.graph import read_log

    if legacy_yaml:
        # Reproduce historical projection, before native messages used JSON exec.
        from toas.runtime import native_tool_ingress

        project = native_tool_ingress.project_native_tool_calls
        monkeypatch.setattr(
            native_tool_ingress,
            "project_native_tool_calls",
            lambda content, calls, **kwargs: project(content, calls, **kwargs).replace(
                "```json exec", "```yaml"
            ),
        )
    _, response = native_generation
    response["tool_calls"].extend(
        [
            {
                "id": "missing",
                "type": "function",
                "function": {"name": "read_file", "arguments": '{"path":"missing.txt"}'},
            },
            {
                "id": "remainder",
                "type": "function",
                "function": {"name": "echo", "arguments": '{"text":"later"}'},
            },
        ]
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir()
    user_turn = "## TOAS:USER\n\nRun the native plan.\n\n"
    session = state / "session.md"
    session.write_text(user_turn, encoding="utf-8")
    events = str(state / "events.jsonl")

    cli.run_step()
    staged = capsys.readouterr().out
    assert "[READY] native tool calls: 3" in staged
    before = read_log(events)
    model_call = next(node["payload"] for node in before if node.get("kind") == "llm_call")
    assert not any(node.get("kind") in {"tool_request", "tool_result"} for node in before)

    text = "edited" if edited else "native"
    if edited:
        staged = staged.replace('"text": "native"', '"text": "edited"')
    session.write_text(user_turn + staged, encoding="utf-8")
    cli.run_step()
    output = capsys.readouterr().out
    assert f"[OK] echo: {text}" in output
    assert "[ERROR] read_file:" in output
    assert "Retry failed operation" in output
    assert "Remaining forward plan (staged; not yet executable)" in output
    assert "[OK] echo: later" not in output
    after = read_log(events)
    assert after[: len(before)] == before
    attempt = [
        node for node in after[len(before) :] if node.get("kind") in {"tool_request", "tool_result"}
    ]
    assert [node["kind"] for node in attempt] == ["tool_request", "tool_result", "tool_result"]
    executed = next(node for node in reversed(after) if node.get("role") == "assistant")
    assert (executed["id"] != model_call["message_id"]) is edited
    assert {node["related_to"] for node in attempt} == {executed["id"]}
    assert [call["tool_name"] for call in attempt[0]["payload"]] == ["echo", "read_file", "echo"]
    assert [(node["payload"]["tool_name"], node["payload"]["ok"]) for node in attempt[1:]] == [
        ("echo", True),
        ("read_file", False),
    ]
    assert attempt[1]["payload"]["text"] == text
    assert sum(node.get("kind") == "llm_call" for node in after) == 1

    (tmp_path / "missing.txt").write_text("the missing file is ready\n", encoding="utf-8")
    retry_transcript = user_turn + staged + output
    session.write_text(retry_transcript, encoding="utf-8")
    cli.run_step()
    retried = capsys.readouterr().out
    assert "the missing file is ready" in retried
    assert "[OK] echo:" not in retried
    assert "later" in retried
    retried_log = read_log(events)
    assert retried_log[: len(after)] == after
    assert sum(node.get("kind") == "llm_call" for node in retried_log) == 1
    retry_results = [
        node["payload"] for node in retried_log[len(after) :] if node.get("kind") == "tool_result"
    ]
    assert [(result["tool_name"], result["ok"]) for result in retry_results] == [
        ("read_file", True)
    ]

    session.write_text(retry_transcript + retried, encoding="utf-8")
    cli.run_step()
    assert "[OK] echo: later" in capsys.readouterr().out
    assert sum(node.get("kind") == "llm_call" for node in read_log(events)) == 1


@pytest.mark.parametrize(
    "bad_call",
    [
        {"type": "custom"},
        {"type": "function"},
        {"type": "function", "function": {"name": "echo", "arguments": "{broken"}},
        {"type": "function", "function": {"name": "echo", "arguments": "[]"}},
        {"type": "function", "function": {"name": "", "arguments": "{}"}},
        {"type": "function", "function": {"name": "echo", "arguments": None}},
    ],
)
def test_malformed_native_batch_is_inspectable_and_never_stages_valid_prefix(
    native_generation, bad_call
):
    from toas.graph import extract_plan
    from toas.runtime.intent_arbitration_edges import select_user_intent_candidates

    runner, response = native_generation
    response["content"] = "```yaml\noperation: echo\narguments: {text: competing}\n```"
    response["tool_calls"].append(bad_call)
    node = runner.generate([{"role": "user", "content": "echo"}])
    assert "[ERROR] native tool calls:" in node["content"]
    assert "no requests staged" in node["content"]
    assert extract_plan(node["content"]) is None
    assert (
        select_user_intent_candidates(
            content=node["content"],
            plan=None,
            operator_command=None,
            shell_command=None,
            shell_argv=None,
            yaml_position="tail",
        )
        == []
    )
    assert node["_llm_call"]["response_tool_calls"] == response["tool_calls"]


def test_native_batch_preserves_multiple_requests_and_fence_bearing_arguments(native_generation):
    from toas.runtime.executable_fence_lanes import extract_all_fence_plans

    runner, response = native_generation
    text = "```\n```yaml\noperation: echo\narguments: {text: accidental}\n```\n[[/inert]]"
    response["tool_calls"][0]["function"]["arguments"] = json.dumps({"text": text})
    response["tool_calls"].append(
        {
            "id": "call_2",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"text":"second"}'},
        }
    )
    node = runner.generate([{"role": "user", "content": "echo"}])
    assert "````json exec\n" in node["content"]
    from toas.runtime.frontier_resolution import extract_frontier_assistant_candidates

    candidates, skipped = extract_frontier_assistant_candidates(node["content"])
    assert not skipped
    assert len(candidates) == 1
    assert candidates[0]["adopt"].startswith("````json exec\n")
    assert candidates[0]["adopt_verbose"] == candidates[0]["adopt"]
    assert extract_all_fence_plans(candidates[0]["adopt"].replace("json exec", "json")) == []
    assert extract_frontier_assistant_candidates(
        candidates[0]["adopt"].replace("json exec", "json")
    ) == ([], [])
    yaml_candidates, _ = extract_frontier_assistant_candidates(
        node["content"], projection_shape="yaml"
    )
    assert yaml_candidates[0]["adopt"].startswith("```yaml\n")
    [(plan, _, toolset)] = extract_all_fence_plans(node["content"])
    assert toolset == "toas"
    assert plan == [
        {"tool_name": "echo", "args": {"text": text}},
        {"tool_name": "echo", "args": {"text": "second"}},
    ]
    invalid = candidates[0]["adopt"].replace('"echo"', '"unknown_tool"')
    rejected, diagnostics = extract_frontier_assistant_candidates(invalid)
    assert not rejected
    assert diagnostics[0].startswith("json. invalid tool plan item:")


def test_native_call_view_python_extracts_tool_body_blocks_and_round_trips(native_generation):
    from dataclasses import replace

    from toas.runtime.executable_fence_lanes import extract_all_fence_plans
    from toas.runtime.native_tool_ingress import normalize_native_tool_calls
    from toas.runtime.native_tool_results import project_native_tool_results

    runner, response = native_generation
    runner.operator_config = replace(
        runner.operator_config,
        extraction=replace(runner.operator_config.extraction, native_call_view="python"),
    )
    md_content = "# Notes\n````text\nexample\n````\n"
    search_py = "def foo():\n    return 1\n"
    replacement_no_nl = "def foo():\n    return 2"
    script_sh = "echo one\necho two\n"
    patch_no_nl = (
        "*** Begin Patch\n*** Update File: notes.txt\n@@\n line 1\n-old\n+new\n*** End Patch"
    )
    response["tool_calls"] = [
        {
            "id": "c1",
            "type": "function",
            "function": {
                "name": "write_file",
                "arguments": json.dumps({"path": "docs/notes.md", "content": md_content}),
            },
        },
        {
            "id": "c2",
            "type": "function",
            "function": {
                "name": "replace_block",
                "arguments": json.dumps(
                    {
                        "path": "src/app.py",
                        "search_block": search_py,
                        "replacement_block": replacement_no_nl,
                        "expected_count": 1,
                        "match_mode": "strict",
                        "ensure_trailing_newline": True,
                    }
                ),
            },
        },
        {
            "id": "c3",
            "type": "function",
            "function": {"name": "shell_script", "arguments": json.dumps({"script": script_sh})},
        },
        {
            "id": "c4",
            "type": "function",
            "function": {"name": "apply_patch", "arguments": json.dumps({"patch": patch_no_nl})},
        },
        {
            "id": "c5",
            "type": "function",
            "function": {
                "name": "capture_task_thread",
                "arguments": json.dumps(
                    {
                        "title": "Check",
                        "kind": "note",
                        "blocks_progress": True,
                        "active_task_id": None,
                    }
                ),
            },
        },
    ]
    node = runner.generate([{"role": "user", "content": "update"}])
    content = node["content"]
    assert "`````markdown inert block_id=b1\n" in content
    assert "```diff inert preview=replace_block\n--- a/src/app.py\n+++ b/src/app.py\n" in content
    assert "```python inert block_id=b2\n" in content
    assert "```python inert block_id=b3 trailing_newline=false\n" in content
    assert "```bash inert block_id=b4\n" in content
    assert "```diff inert block_id=b5 trailing_newline=false\n" in content
    assert "```python exec toolset=toas\n" in content
    assert "toas.write_file(path='docs/notes.md', content=ref('b1'))" in content
    assert (
        "toas.replace_block(path='src/app.py', search_block=ref('b2'), replacement_block=ref('b3'), expected_count=1, match_mode='strict', ensure_trailing_newline=True)"
        in content
    )
    assert "toas.shell_script(script=ref('b4'))" in content
    assert "toas.apply_patch(patch=ref('b5'))" in content
    assert (
        "toas.capture_task_thread(title='Check', kind='note', blocks_progress=True, active_task_id=None)"
        in content
    )

    [(plan, _, toolset)] = extract_all_fence_plans(content)
    assert toolset == "toas"
    expected_plan = normalize_native_tool_calls(response["tool_calls"])
    assert json.dumps(plan, sort_keys=True) == json.dumps(expected_plan, sort_keys=True)

    # Confirm transcript-authoritative native result projection without tool_request/tool_result gating.
    events = [
        {
            "kind": "llm_call",
            "payload": {
                "message_id": "n2",
                "response": {"content": "", "tool_calls": response["tool_calls"]},
            },
        },
    ]
    working = [
        {"id": "n1", "role": "user", "content": "update"},
        {
            "id": "n2",
            "role": "assistant",
            "content": content,
            "metadata": {"native_tool_round_trip": True},
        },
        *[{"role": "user", "content": "### RESULT\n\nok"} for _ in plan],
    ]
    projected = project_native_tool_results(
        working,
        events=events,
        advertised_names={
            "write_file",
            "replace_block",
            "shell_script",
            "apply_patch",
            "capture_task_thread",
        },
        project_text=lambda msgs: msgs,
    )
    assert projected[1]["tool_calls"] == response["tool_calls"]
    assert [m["tool_call_id"] for m in projected[2:]] == ["c1", "c2", "c3", "c4", "c5"]
    assert [m["content"] for m in projected[2:]] == ["ok"] * 5


def test_project_native_tool_results_transcript_authoritative_recovery_and_fakes():
    from toas.runtime.native_tool_ingress import normalize_native_tool_calls, render_json_calls
    from toas.runtime.native_tool_results import (
        UNRUN_NATIVE_TOOL_RESULT,
        project_native_tool_results,
    )

    calls = [
        {
            "id": f"c{n}",
            "type": "function",
            "function": {"name": "echo", "arguments": json.dumps({"text": f"t{n}"})},
        }
        for n in range(1, 7)
    ]
    events = [
        {
            "kind": "llm_call",
            "payload": {"message_id": "m2", "response": {"content": "", "tool_calls": calls}},
        },
    ]
    base_working = [
        {"id": "m1", "role": "user", "content": "run 6"},
        {
            "id": "m2",
            "role": "assistant",
            "content": render_json_calls(normalize_native_tool_calls(calls)),
            "metadata": {"native_tool_round_trip": True},
        },
    ]
    project_text = lambda msgs: [{"role": m["role"], "content": m["content"]} for m in msgs]

    # First attempt selects just one operation. Later references remain user text.
    materialized = (
        "Editing /run bravo.p1.o2 (yaml)\n\n```yaml\n- tool_name: echo\n  args: {text: t2}\n```"
    )
    for reference in ("/run bravo.p1.o2 --bounded", materialized):
        selected = project_native_tool_results(
            [
                *base_working,
                {"role": "user", "content": reference},
                {"role": "user", "content": "### RESULT\n\nold"},
                {"role": "user", "content": "/run bravo.p1.o2"},
                {"role": "user", "content": "### RESULT\n\nfresh"},
            ],
            events=events,
            advertised_names={"echo"},
            project_text=project_text,
        )
        assert selected[2]["content"] == "Not selected for this run."
        assert selected[3]["content"] == "old"
        assert selected[4]["content"] == "Not selected for this run."
        assert selected[-1] == {"role": "user", "content": "### RESULT\n\nfresh"}
    for reference in ("/run alpha.p1", materialized.replace("t2", "edited")):
        ordinary = project_native_tool_results(
            [
                *base_working,
                {"role": "user", "content": reference},
                {"role": "user", "content": "### RESULT\n\nother"},
            ],
            events=events,
            advertised_names={"echo"},
            project_text=project_text,
        )
        assert ordinary[-1] == {"role": "user", "content": "### RESULT\n\nother"}
        assert all(row["role"] != "tool" for row in ordinary)
    earlier = {"role": "assistant", "content": base_working[1]["content"], "turn_id": "earlier"}
    unrelated = project_native_tool_results(
        [
            earlier,
            *base_working,
            {"role": "user", "content": "/run earlier.p1.o2"},
            {"role": "user", "content": "### RESULT\n\nother"},
        ],
        events=events,
        advertised_names={"echo"},
        project_text=project_text,
    )
    assert all(row["role"] != "tool" for row in unrelated)

    # 1. Mid-batch grant denial -> /shell add + /run p1.o2.. -> o2 ok, o3 ok, o4 error -> unrecovered tail o5..o6.
    mid_batch = project_native_tool_results(
        [
            *base_working,
            {"role": "user", "content": "### RESULT\n\n[OK] echo: t1"},
            {"role": "user", "content": "### RESULT\n\n[ERROR] shell_script: disallows foo"},
            {"role": "user", "content": "/shell add foo\n/run p1.o2.."},
            {"role": "user", "content": "Shell policy: add foo"},
            {"role": "user", "content": "### RESULT\n\n[OK] echo: t2-granted"},
            {"role": "user", "content": "### RESULT\n\n[OK] echo: t3"},
            {"role": "user", "content": "### RESULT\n\n[ERROR] read_file: missing"},
            {"role": "user", "content": "What happened?"},
        ],
        events=events,
        advertised_names={"echo"},
        project_text=project_text,
    )
    assert [m["role"] for m in mid_batch] == ["user", "assistant", *(["tool"] * 6), *(["user"] * 6)]
    assert [m["content"] for m in mid_batch[2:8]] == [
        "[OK] echo: t1",
        "[ERROR] shell_script: disallows foo",
        UNRUN_NATIVE_TOOL_RESULT,
        UNRUN_NATIVE_TOOL_RESULT,
        UNRUN_NATIVE_TOOL_RESULT,
        UNRUN_NATIVE_TOOL_RESULT,
    ]
    assert mid_batch[8]["content"] == "/shell add foo\n/run p1.o2.."
    assert [m["content"] for m in mid_batch[10:]] == [
        "### RESULT\n\n[OK] echo: t2-granted",
        "### RESULT\n\n[OK] echo: t3",
        "### RESULT\n\n[ERROR] read_file: missing",
        "What happened?",
    ]

    # 2. Hand-authored / faked results (including single-newline and ## RESULT) + independent user $ ls afterwards.
    two_calls = calls[:2]
    two_events = [
        {
            "kind": "llm_call",
            "payload": {"message_id": "m2", "response": {"content": "", "tool_calls": two_calls}},
        },
    ]
    faked = project_native_tool_results(
        [
            *base_working,
            {"role": "user", "content": "### RESULT\nThe sky is pink."},
            {"role": "user", "content": "## RESULT\n\nClouds are green."},
            {"role": "user", "content": "$ ls"},
            {"role": "user", "content": "### RESULT\n\nunrelated.txt"},
        ],
        events=two_events,
        advertised_names={"echo"},
        project_text=project_text,
    )
    assert [m["role"] for m in faked] == ["user", "assistant", "tool", "tool", "user", "user"]
    assert [m["content"] for m in faked[2:4]] == ["The sky is pink.", "Clouds are green."]
    assert faked[4:] == [
        {"role": "user", "content": "$ ls"},
        {"role": "user", "content": "### RESULT\n\nunrelated.txt"},
    ]

    # 3. A second result for the same call begins a separate attempt.
    tagged = project_native_tool_results(
        [
            base_working[0],
            {
                **base_working[1],
                "content": render_json_calls(normalize_native_tool_calls(two_calls)),
            },
            {"role": "user", "content": "/shell add foo"},
            {"role": "user", "content": "Shell policy: add foo"},
            {"role": "control", "content": "/run"},
            {"role": "user", "content": "### RESULT [m2.p1.o1 ERROR echo]\n\n[ERROR] first fail"},
            {"role": "user", "content": "### RESULT [m2.p1.o1 OK echo]\n\n[OK] first retried"},
            {"role": "user", "content": "### RESULT [m2.p1.o2 OK echo]\n\n[OK] second"},
            {"role": "user", "content": "### RESULT [m2.p1.o99 OK echo]\n\n[OK] out-of-range"},
        ],
        events=two_events,
        advertised_names={"echo"},
        project_text=project_text,
    )
    assert [m["role"] for m in tagged] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "user",
        "user",
        "user",
    ]
    assert [m["content"] for m in tagged[2:4]] == ["[ERROR] first fail", UNRUN_NATIVE_TOOL_RESULT]
    assert "first retried" in tagged[4]["content"]
    assert "second" in tagged[5]["content"]
    assert "out-of-range" in tagged[6]["content"]

    # A source reference to changed arguments cannot use the original envelope.
    changed = project_native_tool_results(
        [
            base_working[0],
            {
                **base_working[1],
                "content": render_json_calls(normalize_native_tool_calls(two_calls)).replace(
                    "t1", "changed"
                ),
            },
            {"role": "user", "content": "/run"},
            {"role": "user", "content": "### RESULT\n\n[OK] echo: changed"},
        ],
        events=two_events,
        advertised_names={"echo"},
        project_text=project_text,
    )
    assert [m["role"] for m in changed] == ["user", "assistant", "user", "user"]

    # 4. Non-user turn right after native assistant turn falls back to text.
    non_user = project_native_tool_results(
        [
            *base_working,
            {"role": "assistant", "content": "### RESULT\n\nout-a"},
            {"role": "user", "content": "### RESULT\n\nout-b"},
        ],
        events=two_events,
        advertised_names={"echo"},
        project_text=project_text,
    )
    assert [m["role"] for m in non_user] == ["user", "assistant", "assistant", "user"]


def test_native_call_view_mixed_chooses_exact_carriers(native_generation):
    from dataclasses import replace

    from toas.runtime.intent_arbitration_edges import select_user_intent_candidates
    from toas.runtime.native_tool_ingress import normalize_native_tool_calls
    from toas.transcript import parse_transcript, render_transcript

    runner, response = native_generation
    runner.operator_config = replace(
        runner.operator_config,
        extraction=replace(runner.operator_config.extraction, native_call_view="mixed"),
    )
    nested_yaml = "Example:\n```yaml\n- tool_name: echo\n  args: {text: accidental}\n```"
    response["content"] = "## TOAS:USER\n```yaml\n- operation: echo\n  args: {text: prose}\n```"
    response["tool_calls"] = [
        {
            "id": str(i),
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        for i, (name, args) in enumerate(
            [
                ("write_file", {"path": "blank.txt", "content": ""}),
                ("write_file", {"path": "quoted.md", "content": nested_yaml}),
                ("write_file", {"path": "crlf.txt", "content": "one\r\ntwo\u2028three"}),
                (
                    "write_file",
                    {"path": "directive.py", "content": "# toas: exec\nprint('hello')\n"},
                ),
                (
                    "replace_block",
                    {
                        "path": "app.py",
                        "search_block": "old",
                        "replacement_block": "new",
                        "search_indent": "    ",
                    },
                ),
                ("write_file", {"path": "newline\nfilename.txt", "content": "value"}),
                ("write_file", {"path": "invalid.txt"}),
                ("replace_block", {"path": "app.py", "replacement_block": "new"}),
                ("write_file", {"path": "flag.txt", "content": "value", "force": 1}),
                ("echo", {"text": "after"}),
            ],
            1,
        )
    ]
    node = runner.generate([{"role": "user", "content": "update"}])
    content = node["content"]
    assert "```text write path=blank.txt\n```" in content
    assert content.count("```json exec\n") == 9
    assert r"\u2028" in content
    [adopted] = parse_transcript(render_transcript([node]))
    candidates = select_user_intent_candidates(
        content=adopted["content"],
        plan=None,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position="tail",
        include_shell_candidates=False,
    )
    assert all(candidate["kind"] == "plan" for candidate in candidates)
    requests = [call for candidate in candidates for call in candidate["value"]]
    assert json.dumps(requests, sort_keys=True) == json.dumps(
        normalize_native_tool_calls(response["tool_calls"]), sort_keys=True
    )


@pytest.mark.parametrize("view", ["python", "mixed"])
def test_native_call_view_edit_review_cli_loopback_roundtrip_and_branch_edit(
    tmp_path, monkeypatch, capsys, view
):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from toas import cli
    from toas.graph import read_log

    captured_requests: list[dict] = []
    search_py = 'def render():\n    return "```text\\nold\\n```"\n'
    replacement_no_nl = 'def render():\n    return "```text\\nnew\\n```"'
    patch_no_nl = "*** Begin Patch\n*** Update File: notes.txt\n@@\n line 1\n-line 2\n+line 2 updated\n*** End Patch"
    write_body = "## TOAS:USER\n````text\nreview\n````"
    provider_prose = "## TOAS:USER\n```yaml\n- operation: echo\n  args: {text: inert prose}\n```"
    turn = 0

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            nonlocal turn
            turn += 1
            length = int(self.headers.get("Content-Length", "0"))
            captured_requests.append(json.loads(self.rfile.read(length).decode("utf-8")))
            if turn == 1:
                message = {
                    "role": "assistant",
                    "content": provider_prose,
                    "tool_calls": [
                        {
                            "id": "call_rb",
                            "type": "function",
                            "function": {
                                "name": "replace_block",
                                "arguments": json.dumps(
                                    {
                                        "path": "app.py",
                                        "search_block": search_py,
                                        "replacement_block": replacement_no_nl,
                                        "ensure_trailing_newline": True,
                                    }
                                ),
                            },
                        },
                        {
                            "id": "call_ap",
                            "type": "function",
                            "function": {
                                "name": "apply_patch",
                                "arguments": json.dumps({"patch": patch_no_nl}),
                            },
                        },
                        {
                            "id": "call_w",
                            "type": "function",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {
                                        "path": "review output.md",
                                        "content": write_body,
                                        "append": True,
                                    }
                                ),
                            },
                        },
                    ],
                }
            else:
                message = {"role": "assistant", "content": "Done."}
            payload = json.dumps(
                {
                    "id": f"resp_{turn}",
                    "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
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
        (tmp_path / "app.py").write_text(search_py, encoding="utf-8")
        (tmp_path / "notes.txt").write_text("line 1\nline 2\n", encoding="utf-8")
        state = tmp_path / ".toas"
        state.mkdir()
        (state / "config.toml").write_text(
            f'[llm]\nprovider = "openai"\ntarget = "native"\n'
            f'[llm.endpoints.local]\nbase_url = "http://127.0.0.1:{port}/v1"\nmodels = ["gpt-test"]\n'
            '[llm.targets.native]\nendpoint = "local"\nmodel = "gpt-test"\n'
            '[llm.wire.native_lanes.endpoints.local]\nlane = "native"\nnative_tools = ["replace_block", "apply_patch", "write_file"]\ningress = "native"\n'
            f'[llm.wire.native_lanes.targets.native]\nnative_call_view = "{view}"\n'
            '[capability_advertisement]\nlane = "native"\n'
            '[extraction]\nnative_call_view = "python"\n'
            '[runtime]\nstreaming_mode = "disabled"\n',
            encoding="utf-8",
        )
        session = state / "session.md"
        monkeypatch.chdir(tmp_path)
        for key, value in {
            "HOME": str(tmp_path),
            "USERPROFILE": str(tmp_path),
            "XDG_CONFIG_HOME": str(tmp_path / ".config"),
            "TOAS_RPC_MODE": "off",
            "TOAS_LLM_API_KEY": "k",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
        }.items():
            monkeypatch.setenv(key, value)

        def cli_run(*args: str) -> str:
            capsys.readouterr()
            monkeypatch.setattr(sys, "argv", ["toas", *args])
            cli.main()
            return capsys.readouterr().out

        t0 = "## TOAS:USER\n\nApply both edits.\n"
        session.write_text(t0, encoding="utf-8")
        staged = cli_run("step")
        if view == "python":
            assert "````diff inert preview=replace_block\n" in staged
            assert "````python inert block_id=b1\n" in staged
            assert "````python inert block_id=b2 trailing_newline=false\n" in staged
            assert "```diff inert block_id=b3 trailing_newline=false\n" in staged
            assert (
                "toas.replace_block(path='app.py', search_block=ref('b1'), replacement_block=ref('b2'), ensure_trailing_newline=True)"
                in staged
            )
            assert "toas.apply_patch(patch=ref('b3'))" in staged
            marker = "````python inert block_id=b2 trailing_newline=false\n"
        else:
            assert "````python inert block_id=native-search-1\n" in staged
            marker = "````python replace path=app.py ensure_trailing_newline=true search=native-search-1 trailing_newline=false\n"
            assert marker in staged
            assert '"tool_name": "apply_patch"' in staged
            assert (
                "`````markdown write path='review output.md' append=true trailing_newline=false\n"
                in staged
            )

        # Untouched adoption preserves GetPut and native_tool_results correlation.
        t1 = t0 + "\n" + staged
        session.write_text(t1, encoding="utf-8")
        events_path = state / "events.jsonl"
        old_journal = events_path.read_bytes()
        exec_out = cli_run("step")
        assert session.read_text(encoding="utf-8") == t1
        assert events_path.read_bytes().startswith(old_journal)
        assert "[OK] replace_block:" in exec_out
        assert "[OK] apply_patch:" in exec_out
        assert (tmp_path / "app.py").read_text(
            encoding="utf-8"
        ) == 'def render():\n    return "```text\\nnew\\n```"\n'
        assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "line 1\nline 2 updated\n"
        assert (tmp_path / "review output.md").read_bytes() == write_body.encode()
        records = read_log(str(events_path))
        (request,) = [record for record in records if record.get("kind") == "tool_request"]
        results = [record for record in records if record.get("kind") == "tool_result"]
        assert [result["metadata"]["operation_index"] for result in results] == [0, 1, 2]
        if view == "mixed":
            assert [entry["requests"][0]["tool_name"] for entry in request["payload"]["plans"]] == [
                "replace_block",
                "apply_patch",
                "write_file",
            ]
        else:
            assert [item["tool_name"] for item in request["payload"]] == [
                "replace_block",
                "apply_patch",
                "write_file",
            ]

        t2 = t1 + "\n" + exec_out
        session.write_text(t2, encoding="utf-8")
        assert "Done." in cli_run("step")
        envelope = cli_run("llm-input", "--envelope")
        assert "```json native-calls" in envelope
        assert "## TOAS:TOOL (call_id=call_rb)" in envelope
        assert "## TOAS:TOOL (call_id=call_ap)" in envelope
        assert [m["role"] for m in captured_requests[1]["messages"]] == [
            "user",
            "assistant",
            "tool",
            "tool",
            "tool",
        ]
        assert [m["tool_call_id"] for m in captured_requests[1]["messages"][2:]] == [
            "call_rb",
            "call_ap",
            "call_w",
        ]
        assert captured_requests[1]["messages"][1]["content"] == provider_prose

        # Editing only the replacement (leaving diff preview stale) uses edited content and falls back to text projection.
        (tmp_path / "app.py").write_text(search_py, encoding="utf-8")
        (tmp_path / "notes.txt").write_text("line 1\nline 2\n", encoding="utf-8")
        head, tail = t1.split(marker, 1)
        edited_t1 = (
            head
            + marker
            + tail.replace('return "```text\\nnew\\n```"', 'return "```text\\nedited\\n```"', 1)
        )
        session.write_text(edited_t1, encoding="utf-8")
        edited_out = cli_run("step")
        assert (tmp_path / "app.py").read_text(
            encoding="utf-8"
        ) == 'def render():\n    return "```text\\nedited\\n```"\n'
        assert (tmp_path / "review output.md").read_bytes() == (write_body * 2).encode()
        session.write_text(edited_t1 + "\n" + edited_out, encoding="utf-8")
        assert "Done." in cli_run("step")
        assert [m["role"] for m in captured_requests[2]["messages"]] == [
            "user",
            "assistant",
            "user",
        ]
        assert "tool_calls" not in captured_requests[2]["messages"][1]

        if view == "python":
            # Editing only the inert diff preview never overrides b1/b2, while branching back to text.
            (tmp_path / "app.py").write_text(search_py, encoding="utf-8")
            (tmp_path / "notes.txt").write_text("line 1\nline 2\n", encoding="utf-8")
            preview_edited_t1 = t1.replace(
                '+    return "```text\\nnew\\n```"', '+    return "```text\\npreview_only\\n```"', 1
            )
            session.write_text(preview_edited_t1, encoding="utf-8")
            preview_edited_out = cli_run("step")
            assert (tmp_path / "app.py").read_text(
                encoding="utf-8"
            ) == 'def render():\n    return "```text\\nnew\\n```"\n'
            session.write_text(preview_edited_t1 + "\n" + preview_edited_out, encoding="utf-8")
            assert "Done." in cli_run("step")
            assert [m["role"] for m in captured_requests[3]["messages"]] == [
                "user",
                "assistant",
                "user",
            ]
            assert "tool_calls" not in captured_requests[3]["messages"][1]
    finally:
        server.shutdown()
        server.server_close()


def test_merge_nested_dicts_recurses():
    import toas.runtime.step_context_runtime as mod

    merged = mod._merge_nested_dicts({"a": {"b": 1}, "x": 1}, {"a": {"c": 2}, "x": 3})
    assert merged == {"a": {"b": 1, "c": 2}, "x": 3}


def test_build_step_kwargs_threads_durable_events_when_step_accepts_them():
    from toas.runtime.step_result_runtime import build_step_kwargs

    durable_events = [
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "add", "grant": "jj"},
        }
    ]

    def fake_step(
        transcript,
        log,
        *,
        generate=None,
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=None,
        config=None,
        config_sources=None,
        events=None,
    ):
        return (
            transcript,
            log,
            generate,
            command_cwd,
            previous_command_cwd,
            workspace_mode,
            workspace_roots,
            config,
            config_sources,
            events,
        )

    kwargs = build_step_kwargs(
        deps=SimpleNamespace(step_fn=fake_step),
        runtime_ctx={
            "command_cwd": ".",
            "previous_command_cwd": None,
            "workspace_mode": "strict",
            "workspace_roots": ["."],
            "events": durable_events,
        },
        operator_config=OperatorConfig(),
        config_sources={},
        generation_fn=lambda _working: None,
    )

    assert kwargs["events"] is durable_events


def test_build_step_kwargs_threads_explicit_stream_stdout_when_step_accepts_it():
    from toas.runtime.step_options import StepRunOptions, StreamOptions
    from toas.runtime.step_result_runtime import build_step_kwargs

    def fake_step(
        transcript,
        log,
        *,
        generate=None,
        stream_stdout_enabled=None,
    ):
        return (transcript, log, generate, stream_stdout_enabled)

    kwargs = build_step_kwargs(
        deps=SimpleNamespace(step_fn=fake_step),
        runtime_ctx={"events": []},
        operator_config=OperatorConfig(),
        config_sources={},
        generation_fn=lambda _working: None,
        options=StepRunOptions(stream=StreamOptions(stream_stdout_enabled=False)),
    )

    assert kwargs["stream_stdout_enabled"] is False


def test_build_step_kwargs_does_not_pass_injected_control():
    from toas.runtime.step_result_runtime import build_step_kwargs

    def fake_step(transcript, log, *, generate=None, **kwargs):
        return (transcript, log, generate)

    kwargs = build_step_kwargs(
        deps=SimpleNamespace(step_fn=fake_step),
        runtime_ctx={"events": [], "injected_control": True},
        operator_config=OperatorConfig(),
        config_sources={},
        generation_fn=lambda _working: None,
    )

    assert "injected_control" not in kwargs


def test_build_step_kwargs_threads_preview_events_path_and_marker_callback(tmp_path):
    from toas.runtime.step_options import PreviewOptions, StepRunOptions, StreamCallbacks
    from toas.runtime.step_result_runtime import build_step_kwargs

    def fake_step(
        transcript,
        log,
        *,
        generate=None,
        events_path=None,
        preview=False,
        on_marker_decorations=None,
    ):
        return (transcript, log, generate, events_path, preview, on_marker_decorations)

    marker_cb = lambda _markers: None
    events_path = tmp_path / "events.jsonl"
    kwargs = build_step_kwargs(
        deps=SimpleNamespace(step_fn=fake_step, resolve_events_path=lambda: events_path),
        runtime_ctx={"events": []},
        operator_config=OperatorConfig(),
        config_sources={},
        generation_fn=lambda _working: None,
        options=StepRunOptions(
            preview=PreviewOptions(preview=True),
            callbacks=StreamCallbacks(on_marker_decorations=marker_cb),
        ),
    )

    assert kwargs["events_path"] == events_path
    assert kwargs["preview"] is True
    assert kwargs["on_marker_decorations"] is marker_cb


def test_settings_with_stream_mode_clones_settings_with_replaced_mode():
    settings = Settings("http://model", "secret", "model", False, "chat_messages", True)

    updated = sgr._settings_with_stream_mode(settings, "disabled")

    assert updated.llm_stream_mode == "disabled"
    assert updated.llm_base_url == settings.llm_base_url
    assert updated.llm_api_key == settings.llm_api_key
    assert updated.llm_model == settings.llm_model
    assert updated.llm_provider == settings.llm_provider


def test_generation_runner_prepare_request_uses_transcript_model(monkeypatch):

    monkeypatch.setattr(
        sgr, "project_llm_input_from_messages", lambda working: [{"role": "user", "content": "x"}]
    )
    monkeypatch.setattr(sgr, "resolve_selected_endpoint", lambda working: None)
    monkeypatch.setattr(sgr, "resolve_selected_model", lambda working: "picked-model")

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="base-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )

    plan = runner.prepare_request([{"role": "user", "content": "hi"}])

    assert plan.selected_settings.llm_model == "picked-model"
    assert plan.selected_model_source == "transcript:/model"
    assert plan.messages == [{"role": "user", "content": "x"}]


def test_generation_runner_prepare_request_shapes_messages_when_lens_artifacts_exist(
    monkeypatch, tmp_path
):

    monkeypatch.setattr(
        sgr, "project_llm_input_from_messages", lambda working: [{"role": "user", "content": "x"}]
    )
    monkeypatch.setattr(sgr, "resolve_selected_endpoint", lambda working: None)
    monkeypatch.setattr(sgr, "resolve_selected_model", lambda working: None)

    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"goal","metadata":{}}\n'
        '{"kind":"lens_artifact","payload":{"action":"set","title":"repo-state","distillation":"tests green","source_pointers":["n1"],"use_when":"planning"}}\n',
        encoding="utf-8",
    )

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="base-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=events_path,
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )

    plan = runner.prepare_request([{"role": "user", "content": "goal"}])

    assert plan.messages[0]["role"] == "system"
    assert "Context Assembly Packet" in plan.messages[0]["content"]
    assert "repo-state" in plan.messages[0]["content"]


def test_generation_runner_reports_typed_final_completion_before_building_artifacts(monkeypatch):
    completions = []
    runner = GenerationRunner(
        deps=SimpleNamespace(),
        operator_config=OperatorConfig(),
        base_settings=Settings(),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=SimpleNamespace(extra_body={}),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        on_llm_completion=completions.append,
    )
    plan = object()
    outcome = sgr.GenerationOutcome(
        node={
            "role": "assistant",
            "content": "thinking only",
            "response": {
                "reasoning_content": "thinking only",
                "content_origin": "reasoning_fallback",
            },
        },
        attempt=2,
        max_attempts=3,
    )
    monkeypatch.setattr(runner, "prepare_request", lambda _working: plan)
    monkeypatch.setattr(runner, "execute_with_retry", lambda _plan: outcome)
    monkeypatch.setattr(runner, "build_artifacts", lambda _plan, result: result.node)

    node = runner.generate([{"role": "user", "content": "hello"}])

    assert node["content"] == "thinking only"
    assert len(completions) == 1
    completion = completions[0]
    assert completion.content == "thinking only"
    assert completion.reasoning_content == "thinking only"
    assert completion.content_origin == "reasoning_fallback"
    assert (completion.attempt, completion.max_attempts) == (2, 3)

    completions.clear()
    outcome.node["response"] = None
    runner.generate([{"role": "user", "content": "hello"}])
    assert completions[0].reasoning_content is None
    assert completions[0].content_origin == "answer"

    completions.clear()
    outcome.node["content"] = None
    outcome.node["response"] = {"content_origin": 7}
    runner.generate([{"role": "user", "content": "hello"}])
    assert completions[0].content == ""
    assert completions[0].content_origin == ""


def test_generation_runner_build_artifacts_sets_provenance():
    runner = GenerationRunner(
        deps=SimpleNamespace(model_name=lambda _s: "base-model"),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="base-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )

    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "hi"}],
            "selected_settings": Settings(
                llm_base_url="http://localhost:8080/v1",
                llm_api_key="k",
                llm_model="base-model",
                llm_trace=False,
                llm_transport_mode="chat_messages",
                llm_stream_mode=True,
            ),
        },
    )()
    result = type(
        "R", (), {"node": {"content": "hello", "response": {}}, "attempt": 1, "max_attempts": 1}
    )()

    node = runner.build_artifacts(plan, result)

    assert node["provenance"] == {"source": "llm_generated"}
    assert node["_llm_call"]["request_messages"] == [{"role": "user", "content": "hi"}]


def test_generation_runner_build_artifacts_with_telemetry_decorations():
    from toas.config import SessionPolicy

    runner_inline = GenerationRunner(
        deps=SimpleNamespace(model_name=lambda _s: "base-model"),
        operator_config=OperatorConfig(session=SessionPolicy(telemetry_decorations="inline")),
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="base-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )

    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "hi"}],
            "selected_settings": Settings(
                llm_base_url="http://localhost:8080/v1",
                llm_api_key="k",
                llm_model="base-model",
                llm_trace=False,
                llm_transport_mode="chat_messages",
                llm_stream_mode=True,
            ),
        },
    )()
    result = type(
        "R",
        (),
        {
            "node": {"content": "hello", "response": {"model": "gpt-4o", "duration_ms": 1500}},
            "attempt": 1,
            "max_attempts": 1,
        },
    )()

    node_inline = runner_inline.build_artifacts(plan, result)
    assert "## TOAS:ASSISTANT [id=alpha target=gpt-4o" in node_inline["marker"]
    assert "duration=1.5s" in node_inline["marker"]

    runner_comment = GenerationRunner(
        deps=SimpleNamespace(model_name=lambda _s: "base-model"),
        operator_config=OperatorConfig(session=SessionPolicy(telemetry_decorations="comment")),
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="base-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    result_comment = type(
        "R",
        (),
        {
            "node": {"content": "hello", "response": {"model": "gpt-4o", "duration_ms": 1500}},
            "attempt": 1,
            "max_attempts": 1,
        },
    )()
    node_comment = runner_comment.build_artifacts(plan, result_comment)
    assert "<!-- toas: id=alpha target=gpt-4o" in node_comment["telemetry_comment"]
    assert "duration=1.5s" in node_comment["telemetry_comment"]

    runner_compact = GenerationRunner(
        deps=SimpleNamespace(model_name=lambda _s: "base-model"),
        operator_config=OperatorConfig(session=SessionPolicy(telemetry_decorations="compact")),
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="base-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    result_compact = type(
        "R",
        (),
        {
            "node": {"content": "hello", "response": {"model": "gpt-4o", "duration_ms": 1500}},
            "attempt": 1,
            "max_attempts": 1,
        },
    )()
    node_compact = runner_compact.build_artifacts(plan, result_compact)
    assert "## TOAS:ASSISTANT [alpha" in node_compact["marker"]
    assert "1.5s" in node_compact["marker"]
    assert node_compact["turn_id"] == "alpha"
    assert node_compact["tokens"] == 1
    assert "1 tok" in node_compact["marker"]

    # With exact usage in response
    result_with_usage = type(
        "R",
        (),
        {
            "node": {
                "content": "hello",
                "response": {
                    "model": "gpt-4o",
                    "duration_ms": 1500,
                    "usage": {"total_tokens": 1800},
                },
            },
            "attempt": 1,
            "max_attempts": 1,
        },
    )()
    node_usage = runner_compact.build_artifacts(plan, result_with_usage)
    assert "## TOAS:ASSISTANT [alpha" in node_usage["marker"]
    assert "1.8k" in node_usage["marker"]
    assert node_usage["tokens"] == 1800

    # With working history in plan (turn 1 assistant reply following 1 user turn)
    plan_with_history = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "hi"}],
            "selected_settings": plan.selected_settings,
            "history": [{"role": "user", "content": "hi"}],
        },
    )()
    node_bravo = runner_compact.build_artifacts(plan_with_history, result_compact)
    assert "## TOAS:ASSISTANT [bravo" in node_bravo["marker"]
    assert node_bravo["turn_id"] == "bravo"

    # With working history having 3 turns (turn 2 assistant reply)
    plan_with_3_turns = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "hi"}],
            "selected_settings": plan.selected_settings,
            "history": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "next"},
            ],
        },
    )()
    node_delta = runner_compact.build_artifacts(plan_with_3_turns, result_compact)
    assert "## TOAS:ASSISTANT [delta" in node_delta["marker"]
    assert node_delta["turn_id"] == "delta"


def test_generation_runner_execute_with_retry_transient_sleeps_and_retries(monkeypatch):

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    sleeps: list[float] = []
    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.time.sleep", lambda s: sleeps.append(s)
    )
    monkeypatch.setattr(
        sgr, "classify_generation_error", lambda exc: TransientGenerationError("tmp")
    )
    monkeypatch.setattr(sgr, "model_name", lambda _s: "m")
    monkeypatch.setattr(sgr, "write_llm_call_record", lambda *_a, **_k: None)
    calls = {"n": 0}

    def _call(_plan):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return {"content": "ok", "response": {}}

    monkeypatch.setattr(runner, "_call_model_once", _call)
    plan = type(
        "Plan",
        (),
        {
            "attempts": 2,
            "retry_delay_s": 0.01,
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
            "selected_endpoint_source": "env",
            "selected_model_source": "env",
            "selected_api_key_source": "env",
        },
    )()
    result = runner.execute_with_retry(plan)
    assert result.attempt == 2
    assert sleeps == [0.01]


def test_generation_runner_execute_with_retry_error_context_includes_transport(monkeypatch):
    import pytest

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "single_user_blob", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    monkeypatch.setattr(
        sgr, "classify_generation_error", lambda exc: PermanentGenerationError("perm")
    )
    monkeypatch.setattr(sgr, "model_name", lambda _s: "m")
    monkeypatch.setattr(sgr, "write_llm_call_record", lambda *_a, **_k: None)
    monkeypatch.setattr(
        runner, "_call_model_once", lambda _plan: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    plan = type(
        "Plan",
        (),
        {
            "attempts": 1,
            "retry_delay_s": 0.0,
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "single_user_blob", True
            ),
            "selected_endpoint_source": "env",
            "selected_model_source": "env",
            "selected_api_key_source": "env",
        },
    )()
    with pytest.raises(SystemExit, match="transport=single_user_blob"):
        runner.execute_with_retry(plan)


def test_generation_runner_execute_with_retry_unwinds_cancelled_active_run(monkeypatch, tmp_path):
    import pytest

    from toas.runtime.async_activity_store_api import AsyncRun
    from toas.runtime.shell_time_limit import ShellRunCancelled, active_shell_run

    audits: list[dict] = []
    monkeypatch.setattr(sgr, "model_name", lambda _s: "m")
    monkeypatch.setattr(sgr, "write_llm_call_record", lambda _p, **kw: audits.append(kw))
    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=tmp_path / "events.jsonl",
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    plan = type(
        "Plan",
        (),
        {
            "attempts": 2,
            "retry_delay_s": 0.0,
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
            "selected_endpoint_source": "env",
            "selected_model_source": "env",
            "selected_api_key_source": "env",
        },
    )()

    # 1) Pre-cancelled run (including mid-close cancel_closing state) exits immediately without auditing or calling the model.
    for pre_run in (
        AsyncRun(run_id="r-pre", workdir=str(tmp_path), process=None, cancel_requested=True),
        AsyncRun(
            run_id="r-pre-closing",
            workdir=str(tmp_path),
            process=None,
            meta={"cancel_closing": True},
        ),
    ):
        with (
            active_shell_run(pre_run),
            pytest.raises(ShellRunCancelled, match="run cancelled by user"),
        ):
            runner.execute_with_retry(plan)
    assert audits == []

    # 2) Run cancelled mid-call (returning partial node) records cancelled audit & unwinds.
    mid_run = AsyncRun(run_id="r-mid", workdir=str(tmp_path), process=None)

    def _return_after_cancel(_plan):
        mid_run.cancel_requested = True
        return {"role": "assistant", "content": "partial"}

    monkeypatch.setattr(runner, "_call_model_once", _return_after_cancel)
    with active_shell_run(mid_run), pytest.raises(ShellRunCancelled, match="run cancelled by user"):
        runner.execute_with_retry(plan)
    assert len(audits) == 1
    assert audits[0]["error_class"] == "cancelled"
    assert "run cancelled by user" in audits[0]["error"]

    # 3) Record failures False skips audit even when exception occurs on cancelled run.
    monkeypatch.setattr(
        runner, "_call_model_once", lambda _p: (_ for _ in ()).throw(RuntimeError("socket closed"))
    )
    with active_shell_run(mid_run), pytest.raises(ShellRunCancelled, match="run cancelled by user"):
        runner.execute_with_retry(plan, record_failures=False)
    assert len(audits) == 1


def test_generation_runner_call_model_once_debug_prompt_progress_swallow_write_errors(monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    class _Presenter:
        def __init__(self, **_kwargs):
            pass

        def on_delta(self, *_a, **_k):
            return None

        def on_reasoning_delta(self, *_a, **_k):
            return None

        def on_prompt_progress(self, *_a, **_k):
            return None

        def finalize(self):
            return None

        def prompt_progress_diag_line(self):
            return "diag"

    monkeypatch.setattr(sgr, "_StreamPresenter", _Presenter)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_a, **_k: {"content": "ok", "response": {}},
    )
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    monkeypatch.setenv("TOAS_DEBUG_PROMPT_PROGRESS", "1")
    monkeypatch.setenv("TOAS_DEBUG_PROMPT_PROGRESS_FILE", "/definitely/forbidden/path.log")
    monkeypatch.setattr(
        "toas.cli_session_commands.Path.open",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("nope")),
    )

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
        },
    )()
    node = runner._call_model_once(plan)
    assert node["content"] == "ok"


def test_generation_runner_call_model_once_prefers_explicit_semantic_callbacks_over_presenter(
    monkeypatch,
):

    seen: dict[str, object] = {}

    class _Presenter:
        def __init__(self, **_kwargs):
            pass

        def on_delta(self, *_a, **_k):
            seen["presenter_delta_called"] = True
            return None

        def on_reasoning_delta(self, *_a, **_k):
            seen["presenter_reasoning_called"] = True
            return None

        def on_prompt_progress(self, *_a, **_k):
            seen["presenter_progress_called"] = True
            return None

        def finalize(self):
            return None

    def _generate(_messages, **kwargs):  # noqa: ANN001
        seen["on_delta"] = kwargs.get("on_delta")
        seen["on_reasoning_delta"] = kwargs.get("on_reasoning_delta")
        seen["on_prompt_progress"] = kwargs.get("on_prompt_progress")
        return {"content": "ok", "response": {}}

    answer_cb = lambda _text: None
    reasoning_cb = lambda _text: None
    progress_cb = lambda _obj: None
    monkeypatch.setattr(sgr, "_StreamPresenter", _Presenter)
    monkeypatch.setattr(sgr, "generate_assistant_message", _generate)
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    monkeypatch.setenv("TOAS_STREAM_THINKING", "1")
    monkeypatch.setenv("TOAS_STREAM_PROMPT_PROGRESS", "1")

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        on_llm_answer_delta=answer_cb,
        on_llm_reasoning_delta=reasoning_cb,
        on_llm_prompt_progress=progress_cb,
    )
    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
        },
    )()

    node = runner._call_model_once(plan)

    assert node["content"] == "ok"
    assert seen["on_delta"] is answer_cb
    assert seen["on_reasoning_delta"] is reasoning_cb
    assert seen["on_prompt_progress"] is progress_cb
    assert "presenter_delta_called" not in seen
    assert "presenter_reasoning_called" not in seen
    assert "presenter_progress_called" not in seen


def test_generation_runner_explicit_stream_policy_beats_ambient_env(monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    seen: dict[str, object] = {}

    class _Presenter:
        def __init__(self, **kwargs):
            seen["stream_thinking"] = kwargs.get("stream_thinking")
            seen["stream_prompt_progress"] = kwargs.get("stream_prompt_progress")

        def on_delta(self, *_a, **_k):
            return None

        def on_reasoning_delta(self, *_a, **_k):
            return None

        def on_prompt_progress(self, *_a, **_k):
            return None

        def finalize(self):
            return None

    def _generate(_messages, **kwargs):  # noqa: ANN001
        seen["on_delta"] = kwargs.get("on_delta")
        seen["on_reasoning_delta"] = kwargs.get("on_reasoning_delta")
        seen["on_prompt_progress"] = kwargs.get("on_prompt_progress")
        return {"content": "ok", "response": {}}

    monkeypatch.setattr(sgr, "_StreamPresenter", _Presenter)
    monkeypatch.setattr(sgr, "generate_assistant_message", _generate)
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "0")
    monkeypatch.setenv("TOAS_STREAM_THINKING", "1")
    monkeypatch.setenv("TOAS_STREAM_PROMPT_PROGRESS", "1")

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        stream_stdout_enabled=True,
        stream_thinking_enabled=False,
        stream_prompt_progress_enabled=False,
    )
    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
        },
    )()

    runner._call_model_once(plan)

    assert callable(seen["on_delta"])
    assert seen["stream_thinking"] is False
    assert seen["stream_prompt_progress"] is False
    assert seen["on_reasoning_delta"] is None
    assert seen["on_prompt_progress"] is None


def test_generation_runner_explicit_llm_stream_mode_beats_base_settings_and_env(monkeypatch):

    seen: dict[str, object] = {}

    def _generate(_messages, **kwargs):  # noqa: ANN001
        seen["settings"] = kwargs.get("settings")
        return {"content": "ok", "response": {}}

    monkeypatch.setattr(sgr, "generate_assistant_message", _generate)
    monkeypatch.setenv("TOAS_LLM_STREAM_MODE", "disabled")

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1",
            "k",
            "base-model",
            False,
            "chat_messages",
            "disabled",
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        llm_stream_mode="enabled",
    )
    plan = runner.prepare_request([{"role": "user", "content": "x"}])

    runner._call_model_once(plan)

    assert seen["settings"].llm_stream_mode == "enabled"


def test_generation_runner_explicit_prompt_progress_debug_policy_beats_ambient_env(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    diag_path = tmp_path / "ambient-debug.log"

    class _Presenter:
        def __init__(self, **_kwargs):
            pass

        def on_delta(self, *_a, **_k):
            return None

        def on_reasoning_delta(self, *_a, **_k):
            return None

        def on_prompt_progress(self, *_a, **_k):
            return None

        def finalize(self):
            return None

        def prompt_progress_diag_line(self):
            return "[diag] prompt_progress: callbacks=0 rendered=0"

    def _generate(_messages, **_kwargs):  # noqa: ANN001
        return {"content": "ok", "response": {}}

    monkeypatch.setattr(sgr, "_StreamPresenter", _Presenter)
    monkeypatch.setattr(sgr, "generate_assistant_message", _generate)
    monkeypatch.setenv("TOAS_DEBUG_PROMPT_PROGRESS", "1")
    monkeypatch.setenv("TOAS_DEBUG_PROMPT_PROGRESS_FILE", str(diag_path))

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        stream_stdout_enabled=True,
        debug_prompt_progress_enabled=False,
        debug_prompt_progress_file=str(diag_path),
    )
    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
        },
    )()

    runner._call_model_once(plan)

    assert "[diag] prompt_progress" not in capsys.readouterr().out
    assert not diag_path.exists()


def test_generation_runner_writes_explicit_prompt_progress_debug_file(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    diag_path = tmp_path / "prompt-progress.log"

    class _Presenter:
        def __init__(self, **_kwargs):
            pass

        def on_delta(self, *_args):
            return None

        def on_reasoning_delta(self, *_args):
            return None

        def on_prompt_progress(self, *_args):
            return None

        def finalize(self):
            return None

        def prompt_progress_diag_line(self):
            return "[diag] prompt_progress: complete"

    monkeypatch.setattr(sgr, "_StreamPresenter", _Presenter)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"content": "ok", "response": {}},
    )
    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=SimpleNamespace(extra_body={}),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        stream_stdout_enabled=True,
        debug_prompt_progress_enabled=True,
        debug_prompt_progress_file=str(diag_path),
    )

    runner._call_model_once(
        SimpleNamespace(messages=[{"role": "user", "content": "x"}], selected_settings=Settings())
    )

    assert "[diag] prompt_progress: complete" in capsys.readouterr().out
    assert diag_path.read_text(encoding="utf-8") == "[diag] prompt_progress: complete\n"


def test_run_step_stdin_injection_adds_newline_separator(monkeypatch, tmp_path):
    import io

    import toas.cli_session_commands as mod
    import toas.runtime.step_context_runtime as scr

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas" / "events.jsonl").write_text("", encoding="utf-8")
    (tmp_path / ".toas" / "session.md").write_text(
        "## TOAS:USER\n\nexisting-without-trailing-newline", encoding="utf-8"
    )
    monkeypatch.setattr(scr.sys, "stdin", io.StringIO("## TOAS:USER\n\ninjected\n"))

    captured: dict[str, str] = {}

    def fake_step(transcript, _log, **_kwargs):  # noqa: ANN001
        captured["transcript"] = transcript
        return ([], [])

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    monkeypatch.setattr(mod, "write_text_with_newline_style", lambda *_a, **_k: None)

    mod.run_step(stdin_mode=True)

    assert "existing-without-trailing-newline\n## TOAS:USER\n\ninjected\n" in captured["transcript"]


def test_generation_runner_call_model_once_fallback_on_unexpected_keyword_arg(monkeypatch):

    call_args = []
    call_count = [0]

    def _generate(_messages, **kwargs):  # noqa: ANN001
        call_count[0] += 1
        has_reasoning = "on_reasoning_delta" in kwargs
        has_progress = "on_prompt_progress" in kwargs
        if has_reasoning or has_progress:
            raise TypeError("unexpected keyword argument 'on_reasoning_delta'")
        call_args.append({"messages": _messages, "settings": kwargs.get("settings")})
        return {"content": "ok", "response": {}}

    monkeypatch.setattr(sgr, "generate_assistant_message", _generate)

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        on_llm_answer_delta=lambda _text: None,
        on_llm_reasoning_delta=lambda _text: None,
        on_llm_prompt_progress=lambda _obj: None,
    )
    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
        },
    )()

    node = runner._call_model_once(plan)
    assert node["content"] == "ok"
    assert len(call_args) == 1
    # Fallback call omits on_reasoning_delta and on_prompt_progress
    assert "on_reasoning_delta" not in call_args[0]
    assert "on_prompt_progress" not in call_args[0]


def test_generation_runner_call_model_once_reraises_non_keyword_arg_typeerror(monkeypatch):

    def _generate(_messages, **kwargs):  # noqa: ANN001
        raise TypeError("some other type error")

    monkeypatch.setattr(sgr, "generate_assistant_message", _generate)

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        on_llm_answer_delta=lambda _text: None,
        on_llm_reasoning_delta=lambda _text: None,
        on_llm_prompt_progress=lambda _obj: None,
    )
    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
        },
    )()

    with pytest.raises(TypeError, match="some other type error"):
        runner._call_model_once(plan)


def test_generation_runner_call_model_once_reraises_unknown_unexpected_keyword_typeerror(
    monkeypatch,
):
    call_count = [0]

    def _generate(_messages, **kwargs):  # noqa: ANN001
        call_count[0] += 1
        raise TypeError("unexpected keyword argument 'bogus'")

    monkeypatch.setattr(sgr, "generate_assistant_message", _generate)

    runner = GenerationRunner(
        deps=sgr.build_step_cli_deps(),
        operator_config=OperatorConfig(),
        base_settings=Settings(
            "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=Path("events.jsonl"),
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
        on_llm_answer_delta=lambda _text: None,
        on_llm_reasoning_delta=lambda _text: None,
        on_llm_prompt_progress=lambda _obj: None,
    )
    plan = type(
        "Plan",
        (),
        {
            "messages": [{"role": "user", "content": "x"}],
            "selected_settings": Settings(
                "http://localhost:8080/v1", "k", "base-model", False, "chat_messages", True
            ),
        },
    )()

    with pytest.raises(TypeError, match="unexpected keyword argument 'bogus'"):
        runner._call_model_once(plan)
    assert call_count[0] == 3


def test_derive_best_prefix_head_id(monkeypatch):
    import toas.cli_session_commands as mod
    from toas.cli_session_commands import _derive_best_prefix_head_id

    # 1. empty transcript
    assert _derive_best_prefix_head_id(events=[], normalized_transcript="") is None
    assert _derive_best_prefix_head_id(events=[], normalized_transcript="   ") is None

    # 2. transcript that parses to empty nodes
    assert _derive_best_prefix_head_id(events=[], normalized_transcript="no turn headers") is None

    # 3. transcript with valid turns and events
    events = [
        {"id": "n1", "parent": None, "role": "user", "content": "hello"},
        {"id": "n2", "parent": "n1", "role": "assistant", "content": "world"},
    ]
    transcript = "## TOAS:USER\n\nhello\n\n## TOAS:ASSISTANT\n\nworld"

    # Mock list_heads and message_lineage to return deterministic head nodes and lineage logs

    def mock_lineage(evs, head_id=None):
        if head_id == "n2":
            return [
                {"id": "n1", "role": "user", "content": "hello"},
                {"id": "n2", "role": "assistant", "content": "world"},
            ]
        return []

    monkeypatch.setattr(mod, "message_lineage", mock_lineage)

    best = _derive_best_prefix_head_id(events=events, normalized_transcript=transcript)
    assert best == "n2"

    # 4. zero-match falls back to longest lineage head
    assert (
        _derive_best_prefix_head_id(
            events=events,
            normalized_transcript="## TOAS:USER\n\nunmatched",
        )
        == "n2"
    )

    # 5. shorter head is skipped when a longer match exists
    events.append({"id": "n4", "parent": None, "role": "assistant", "content": "other"})

    def mixed_lineage(evs, head_id=None):
        if head_id == "n2":
            return [
                {"id": "n1", "role": "user", "content": "hello"},
                {"id": "n2", "role": "assistant", "content": "world"},
            ]
        if head_id == "n4":
            return [
                {"id": "n3", "role": "user", "content": "hello"},
                {"id": "n4", "role": "assistant", "content": "other"},
            ]
        return []

    monkeypatch.setattr(mod, "message_lineage", mixed_lineage)
    assert _derive_best_prefix_head_id(events=events, normalized_transcript=transcript) == "n2"


def test_persist_step_outputs_trailing_newline(monkeypatch):
    import toas.runtime.step_result_runtime as srr
    from toas.runtime.step_options import (
        StateSessionFiles,
        StepOutputs,
        StepPersistRequest,
        StreamCallbacks,
    )

    class DummyPersistence:
        needs_trailing_newline = True
        projection_nodes = [{"content": "hello"}]

    monkeypatch.setattr(srr, "persist_step_outputs_runtime", lambda **kwargs: DummyPersistence())

    deltas = []

    def on_delta(text):
        deltas.append(text)

    deps = SimpleNamespace(
        render_blocks=lambda nodes: "blocks",
        apply_newline_style=lambda: None,
        render_output_with_newline_style=lambda rendered, newline, apply_newline_style_fn: (
            "rendered"
        ),
    )

    srr.persist_step_outputs(
        StepPersistRequest(
            deps=deps,
            files=StateSessionFiles(Path("dummy"), Path("dummy"), "dummy", "\n"),
            outputs=StepOutputs([], [], {}, StreamCallbacks(on_projection_delta=on_delta)),
            operator_config=None,
            materialized_head_id="n1",
            materialized_lineage=[],
        )
    )

    assert deltas == ["\n", "rendered"]


def test_run_step_debug_prompt_progress_file(monkeypatch, tmp_path):
    import toas.cli_session_commands as mod

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas" / "events.jsonl").write_text("", encoding="utf-8")
    (tmp_path / ".toas" / "session.md").write_text("## TOAS:USER\n\nhello", encoding="utf-8")

    class DummyRunner:
        debug_prompt_progress_file = None
        generate = lambda *args: {}

    runner = DummyRunner()

    def _resolve_context(**kwargs):
        return None, {}, runner, {"enabled": False, "emitted": False, "ends_with_newline": False}

    monkeypatch.setattr(mod, "_resolve_runtime_generation_context", _resolve_context)
    monkeypatch.setattr(sgr, "step_fn", lambda *args, **kwargs: ([], []))
    monkeypatch.setattr(mod, "write_text_with_newline_style", lambda *_a, **_k: None)

    mod.run_step(stdin_mode=False, debug_prompt_progress_file="/tmp/debug.log")

    assert runner.debug_prompt_progress_file == "/tmp/debug.log"


def test_offline_step_recovers_from_unknown_tool_in_text_callable_lane(
    tmp_path, monkeypatch, capsys
):
    import httpx
    from openai import OpenAI

    from toas import cli, llm
    from toas.graph import read_log

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir()
    (tmp_path / "hello.txt").write_text("hello from file\n", encoding="utf-8")
    (state / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[capability_advertisement]\nlane = "text-callable"\n',
        encoding="utf-8",
    )
    (state / "session.md").write_text(
        "## TOAS:USER\nRead hello.txt\n\n## TOAS:ASSISTANT\n```yaml\noperation: Read\narguments:\n  path: hello.txt\n```\n",
        encoding="utf-8",
    )
    seen_requests: list[dict] = []
    replies = iter(
        [
            "```yaml\noperation: read_file\narguments:\n  path: hello.txt\n```",
            "The file says: hello from file.",
        ]
    )

    def reply(req):
        seen_requests.append(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "model": "local",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": next(replies)},
                    }
                ],
            },
        )

    client = OpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(reply)),
    )
    monkeypatch.setattr(llm, "get_client", lambda _settings: client)

    cli.run_step(max_turns=4, offline=True)
    out = capsys.readouterr().out
    assert "did you mean: read_file" in out
    assert "[OK] read_file:" in out
    assert "hello from file" in out
    assert len(seen_requests) == 2
    first_prompt = seen_requests[0]["messages"][-1]["content"]
    assert "did you mean: read_file" in first_prompt
    assert "available tools: read_file," in first_prompt
    assert "capability_help" in first_prompt
    events = read_log(str(state / "events.jsonl"))
    tool_results = [e["payload"] for e in events if e.get("kind") == "tool_result"]
    assert tool_results[0]["error"] == "unknown tool: Read"
    assert tool_results[0]["failure_kind"] == "validation"
    assert tool_results[1]["ok"] is True


def test_cli_extract_parity_with_stage_and_self_contained_ref_adoption(
    tmp_path, monkeypatch, capsys
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir()
    session = state / "session.md"
    assistant = (
        "## TOAS:USER\n!inert\nStage options.\n\n"
        "## TOAS:ASSISTANT\n\n"
        "```text inert block_id=b1\n"
        "adopted-ref-payload\n"
        "```\n\n"
        "```python exec toolset=toas\n"
        "toas.echo(text=ref('b1'))\n"
        "```\n\n"
        "```yaml\n"
        "- tool_name: echo\n"
        "  args: {text: second-yaml}\n"
        "```\n"
    )
    session.write_text(f"{assistant}\n## TOAS:USER\n\n/extract\n", encoding="utf-8")
    cli.run_step()
    listed = capsys.readouterr().out
    assert "1. tool_plan [#d1]" in listed
    assert "2. tool_plan [#d2]" in listed
    assert listed.index("toas.echo(text=ref('b1'))") < listed.index("second-yaml")

    # /extract 1 adopts python exec toolset=toas with block_id=b1 and runs cleanly on next step.
    session.write_text(f"{assistant}\n## TOAS:USER\n\n/extract 1\n", encoding="utf-8")
    cli.run_step()
    adopted = capsys.readouterr().out
    assert "```text inert block_id=b1" in adopted
    assert "```python exec toolset=toas" in adopted

    session.write_text(f"{assistant}\n{adopted}\n", encoding="utf-8")
    cli.run_step()
    executed = capsys.readouterr().out
    assert "[OK] echo: adopted-ref-payload" in executed
