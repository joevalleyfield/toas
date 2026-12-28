from __future__ import annotations

import http.server
import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from toas.cli import main as cli_main
from toas.graph import read_log
from toas.llm import BackendResponse, Settings
from toas.runtime import delegated_skill_worker as dsw
from toas.tools import (
    execute_call,
    execute_plan,
    shape_result_content,
    workspace_policy,
)


def _write_skill(
    workspace: Path,
    name: str,
    *,
    frontmatter: str = "",
    body: str = "Inspect the requested files and summarize findings.",
) -> Path:
    skill_dir = workspace / ".agents" / "skills" / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    header = f"name: {name}\ndescription: Test skill {name}.\n"
    if frontmatter:
        header += frontmatter.rstrip("\n") + "\n"
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(f"---\n{header}---\n\n{body}\n", encoding="utf-8")
    return skill_file


def test_delegate_skill_isolation_and_curated_packet(tmp_path: Path):
    _write_skill(tmp_path, "inspector", frontmatter="allowed_tools: [read_file, search]")
    (tmp_path / "events.jsonl").write_text('{"secret": "PARENT_EVENTS_SECRET"}\n', encoding="utf-8")
    (tmp_path / "session.md").write_text("## USER\nPARENT_SESSION_SECRET\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("line1\nline2\nline3\nline4\n", encoding="utf-8")
    outside = tmp_path.parent / "outside_secret.txt"
    outside.write_text("OUTSIDE_SECRET", encoding="utf-8")

    seen_messages: list[list[dict[str, str]]] = []

    def stand_in(messages: list[dict[str, str]]) -> BackendResponse:
        seen_messages.append(messages)
        return BackendResponse(
            content=(
                "Analysis complete.\n"
                "```json\n"
                '{"status": "completed", "summary": "Inspected app.py", "outputs": {"lines_seen": 2}}\n'
                "```"
            ),
            reasoning_content=None,
            model="stand-in",
            usage=None,
            duration_ms=5,
        )

    with (
        workspace_policy(roots=[str(tmp_path)], mode="strict", base=str(tmp_path)),
        dsw.delegated_model_runner(stand_in),
    ):
        result = execute_call(
            {
                "tool_name": "delegate_skill",
                "args": {
                    "name": "inspector",
                    "task": "Review\x00 app.py\x07 lines",
                    "inputs": {"focus": "error-handling"},
                    "context_files": [
                        {"path": "app.py", "start_line": 2, "end_line": 3},
                        "events.jsonl",
                        "session.md",
                        str(outside),
                        "missing.py",
                    ],
                },
            }
        )

    assert result["ok"] is True
    assert result["status"] == "completed"
    assert result["skill"] == "inspector"
    assert result["turns_used"] == 1
    assert result["outputs"] == {"lines_seen": 2}
    assert result["run_id"].startswith("dsw_")
    assert result["allowed_tools"] == ["read_file", "search"]

    assert len(seen_messages) == 1
    system_msg, user_msg = seen_messages[0]
    assert system_msg["role"] == "system"
    assert user_msg["role"] == "user"
    combined = system_msg["content"] + "\n" + user_msg["content"]
    assert "PARENT_EVENTS_SECRET" not in combined
    assert "PARENT_SESSION_SECRET" not in combined
    assert "OUTSIDE_SECRET" not in combined
    assert "line2\nline3" in user_msg["content"]
    assert "app.py:2-3" in user_msg["content"]
    assert "focus: error-handling" in user_msg["content"]
    assert "\x00" not in user_msg["content"]

    diag_text = "\n".join(result["diagnostics"])
    assert "events.jsonl" in diag_text
    assert "session.md" in diag_text
    assert "outside workspace" in diag_text
    assert "missing.py" in diag_text

    rendered = shape_result_content(result)
    assert rendered.startswith("[OK] delegate_skill: inspector [completed]: Inspected app.py\n")
    assert "run_id:" in rendered
    assert "lines_seen: 2" in rendered


def test_delegate_skill_permission_narrowing_and_runtime_rejection(tmp_path: Path):
    _write_skill(
        tmp_path,
        "auditor",
        frontmatter="allowed_tools: [read_file, write_file, exec]\nmax_turns: 6",
    )
    (tmp_path / "target.txt").write_text("hello from target\n", encoding="utf-8")
    (tmp_path / "events.jsonl").write_text("TOP_SECRET\n", encoding="utf-8")

    responses = iter(
        [
            "```yaml\noperation: read_file\narguments:\n  path: target.txt\n```",
            "```yaml\noperation: write_file\narguments:\n  path: pwned.txt\n  content: nope\n```",
            "```yaml\noperation: read_file\narguments:\n  path: events.jsonl\n```",
            "```yaml\noperation: read_file\narguments:\n  path: does_not_exist.txt\n```",
            "All checks finished safely.",
        ]
    )
    observed_feedback: list[str] = []

    def stand_in(messages: list[dict[str, str]]) -> str:
        if len(messages) > 2:
            observed_feedback.append(messages[-1]["content"])
        return next(responses)

    result = dsw.run_delegate_skill_tool(
        {
            "name": "auditor",
            "task": "Audit target.txt",
            "allowed_tools": ["read_file", "apply_patch"],
        },
        workspace_root=tmp_path,
        parent_allowed_tools=["read_file", "search", "write_file"],
        model_runner=stand_in,
    )

    assert result["ok"] is True
    assert result["status"] == "completed"
    assert result["turns_used"] == 5
    assert result["allowed_tools"] == ["read_file"]
    assert not (tmp_path / "pwned.txt").exists()

    assert "hello from target" in observed_feedback[0]
    assert "tool not permitted for delegated worker" in observed_feedback[1]
    assert "parent history file is not accessible" in observed_feedback[2]
    assert "[ERROR] read_file:" in observed_feedback[3]

    diags = "\n".join(result["diagnostics"])
    assert "stripped disallowed tool 'write_file'" in diags
    assert "stripped disallowed tool 'exec'" in diags
    assert "stripped disallowed tool 'apply_patch'" in diags
    assert "rejected disallowed tool 'write_file'" in diags
    assert "blocked access to parent history path 'events.jsonl'" in diags


def test_delegate_skill_blocks_parent_history_in_multi_path_search(tmp_path: Path):
    _write_skill(tmp_path, "searcher", frontmatter="delegatable: true\nallowed_tools: [search]")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("ok\n", encoding="utf-8")

    responses = iter(
        [
            "```yaml\noperation: search\narguments:\n  query: secret\n  path: src .toas/events.jsonl\n```",
            "```yaml\noperation: search\narguments:\n  query: secret\n  path:\n    - src\n    - .toas/events.jsonl\n```",
            "All checks finished safely.",
        ]
    )
    observed_feedback: list[str] = []

    def stand_in(messages: list[dict[str, str]]) -> str:
        if len(messages) > 2:
            observed_feedback.append(messages[-1]["content"])
        return next(responses)

    result = dsw.run_delegate_skill_tool(
        {"name": "searcher", "task": "Search", "allowed_tools": ["search"]},
        workspace_root=tmp_path,
        parent_allowed_tools=["search"],
        model_runner=stand_in,
    )
    assert result["ok"] is True
    assert "parent history file is not accessible" in observed_feedback[0]
    assert "parent history file is not accessible" in observed_feedback[1]


def test_delegate_skill_not_delegatable_blocked(tmp_path: Path):
    _write_skill(tmp_path, "in-thread-only", frontmatter="delegatable: false")

    called = False

    def fail_if_called(_messages: list[dict[str, str]]) -> str:
        nonlocal called
        called = True
        return "should not run"

    result = dsw.run_delegate_skill_tool(
        {"name": "in-thread-only", "task": "Do work"},
        workspace_root=tmp_path,
        model_runner=fail_if_called,
    )

    assert called is False
    assert result["ok"] is False
    assert result["status"] == "blocked"
    assert result["turns_used"] == 0
    assert "delegatable=false" in "\n".join(result["diagnostics"])
    rendered = shape_result_content(result)
    assert rendered.startswith("[ERROR] delegate_skill:")


def test_delegate_skill_turn_budget_and_timeout_and_failure(tmp_path: Path):
    _write_skill(tmp_path, "looper")
    (tmp_path / "a.txt").write_text("alpha\n", encoding="utf-8")

    # 1. Turn budget exhaustion
    res_turns = dsw.run_delegate_skill_tool(
        {"name": "looper", "task": "Loop forever", "max_turns": 2},
        workspace_root=tmp_path,
        model_runner=lambda _m: "```yaml\noperation: read_file\narguments:\n  path: a.txt\n```",
    )
    assert res_turns["ok"] is False
    assert res_turns["status"] == "timed_out"
    assert res_turns["turns_used"] == 2
    assert "exceeded max_turns budget (2)" in res_turns["diagnostics"]

    # 2. Timeout before turn 1 (clock jumps immediately)
    ticks = iter([0.0, 10.0])
    res_before = dsw.run_delegate_skill_tool(
        {"name": "looper", "task": "Slow start", "timeout_s": 5.0},
        workspace_root=tmp_path,
        model_runner=lambda _m: "done",
        clock=lambda: next(ticks),
    )
    assert res_before["status"] == "timed_out"
    assert res_before["turns_used"] == 0

    # 3. Timeout right after model call
    ticks_after = iter([0.0, 1.0, 6.0])
    res_after = dsw.run_delegate_skill_tool(
        {"name": "looper", "task": "Slow call", "timeout_s": 5.0},
        workspace_root=tmp_path,
        model_runner=lambda _m: "done",
        clock=lambda: next(ticks_after),
    )
    assert res_after["status"] == "timed_out"
    assert res_after["turns_used"] == 1

    # 4. Model exception -> failed
    def boom(_messages: list[dict[str, str]]) -> str:
        raise RuntimeError("backend unreachable")

    res_fail = dsw.run_delegate_skill_tool(
        {"name": "looper", "task": "Fail"},
        workspace_root=tmp_path,
        model_runner=boom,
    )
    assert res_fail["ok"] is False
    assert res_fail["status"] == "failed"
    assert res_fail["turns_used"] == 1
    assert "backend unreachable" in res_fail["worker_summary"]


def test_delegate_skill_handoff_variants_and_default_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _write_skill(tmp_path, "reviewer")
    (tmp_path / "doc.txt").write_text("x" * 5000, encoding="utf-8")

    # Blocked handoff + invalid YAML fence skipped + non-dict YAML fence skipped
    res_blocked = dsw.run_delegate_skill_tool(
        {
            "name": "reviewer",
            "task": "Review doc",
            "context_files": ["doc.txt"],
        },
        workspace_root=tmp_path,
        model_runner=lambda _m: (
            "```yaml\nstatus: blocked\nsummary: Missing schema\noutputs:\n  needed: [schema.json]\n```\n"
            "```yaml\n- not-a-dict\n```\n"
            "```yaml\n: invalid: yaml:\n```"
        ),
    )
    assert res_blocked["ok"] is False
    assert res_blocked["status"] == "blocked"
    assert res_blocked["worker_summary"] == "Missing schema"
    assert res_blocked["outputs"] == {"needed": ["schema.json"]}

    # Default model runner calls toas.llm.call_backend with resolved Settings and max_tokens
    captured: list[tuple[list[dict[str, str]], Settings | None, int | None]] = []

    def fake_call_backend(
        messages: list[dict[str, str]],
        *,
        settings: Settings | None = None,
        max_tokens: int | None = None,
        on_delta=None,
        on_stream_open=None,
    ) -> BackendResponse:
        captured.append((messages, settings, max_tokens))
        if on_stream_open is not None:
            on_stream_open(lambda: None)
        if on_delta is not None:
            on_delta("Default runner succeeded.")
        return BackendResponse(
            content="Default runner succeeded.",
            reasoning_content=None,
            model="fake",
            usage=None,
            duration_ms=1,
        )

    monkeypatch.setattr(dsw, "call_backend", fake_call_backend)
    res_default = dsw.run_delegate_skill_tool(
        {"name": "reviewer", "task": "Run default", "max_tokens": 321},
        workspace_root=tmp_path,
    )
    assert res_default["ok"] is True
    assert res_default["max_tokens"] == 321
    assert res_default["worker_summary"] == "Default runner succeeded."
    assert len(captured) == 1
    assert captured[0][1] is not None
    assert captured[0][2] == 321
    assert "...[truncated]" not in captured[0][0][1]["content"]


@pytest.mark.parametrize(
    ("args", "match"),
    [
        ({"name": "", "task": "x"}, "name must be a non-empty string"),
        ({"name": "missing-skill", "task": "x"}, "skill not found: missing-skill"),
        ({"name": "v", "task": ""}, "task must be a non-empty string"),
        ({"name": "v", "task": "ok", "inputs": "bad"}, "inputs must be a mapping"),
        ({"name": "v", "task": "ok", "context_files": "bad"}, "context_files must be a list"),
        ({"name": "v", "task": "ok", "context_files": [123]}, "context_files items must be"),
        ({"name": "v", "task": "ok", "context_files": [{}]}, "context_files entry requires path"),
        (
            {"name": "v", "task": "ok", "context_files": [{"path": "a.txt", "start_line": 0}]},
            "start_line must be a positive int",
        ),
        (
            {"name": "v", "task": "ok", "context_files": [{"path": "a.txt", "end_line": True}]},
            "end_line must be a positive int",
        ),
        ({"name": "v", "task": "ok", "allowed_tools": "read_file"}, "allowed_tools must be a list"),
        ({"name": "v", "task": "ok", "max_turns": 0}, "max_turns must be a positive int"),
        ({"name": "v", "task": "ok", "max_tokens": True}, "max_tokens must be a positive int"),
        ({"name": "v", "task": "ok", "max_tokens": 0}, "max_tokens must be a positive int"),
        ({"name": "v", "task": "ok", "max_tokens": -5}, "max_tokens must be a positive int"),
        ({"name": "v", "task": "ok", "max_tokens": "100"}, "max_tokens must be a positive int"),
        ({"name": "v", "task": "ok", "timeout_s": 0}, "timeout_s must be a positive number"),
        ({"name": "v", "task": "ok", "persist_trace": "yes"}, "persist_trace must be a bool"),
    ],
)
def test_delegate_skill_argument_validation(tmp_path: Path, args: dict[str, Any], match: str):
    _write_skill(tmp_path, "v")
    with pytest.raises(RuntimeError, match=match):
        dsw.run_delegate_skill_tool(args, workspace_root=tmp_path, model_runner=lambda _m: "ok")


def test_delegate_skill_trace_persistence_multi_turn_and_parent_isolation(tmp_path: Path):
    _write_skill(
        tmp_path, "auditor", frontmatter="allowed_tools: [read_file, write_file]\nmax_turns: 6"
    )
    (tmp_path / ".toas").mkdir()
    parent_events = tmp_path / "events.jsonl"
    parent_session = tmp_path / "session.md"
    events_bytes = b'{"id": "n1", "content": "PARENT_EVENTS_ONLY"}\n'
    session_bytes = b"## USER\nPARENT_SESSION_ONLY\n"
    parent_events.write_bytes(events_bytes)
    parent_session.write_bytes(session_bytes)
    (tmp_path / "target.py").write_text("def ok():\n    return 1\n", encoding="utf-8")

    responses = iter(
        [
            "```yaml\noperation: read_file\narguments:\n  path: target.py\n```",
            "```yaml\noperation: write_file\narguments:\n  path: bad.py\n  content: x\n```",
            "```yaml\noperation: read_file\narguments:\n  path: events.jsonl\n```",
            "```yaml\noperation: read_file\narguments:\n  path: missing.py\n```",
            '```json\n{"status": "completed", "summary": "Audit done", "outputs": {"ok": true}}\n```',
        ]
    )

    with (
        workspace_policy(roots=[str(tmp_path)], mode="strict", base=str(tmp_path)),
        dsw.delegated_model_runner(lambda _m: next(responses)),
    ):
        result = execute_call(
            {
                "tool_name": "delegate_skill",
                "args": {
                    "name": "auditor",
                    "task": "Audit target.py",
                    "inputs": {"mode": "strict"},
                    "context_files": [{"path": "target.py", "start_line": 1, "end_line": 2}],
                },
            }
        )

    assert result["ok"] is True
    run_id = result["run_id"]
    expected_rel = f".toas/delegations/{run_id}.jsonl"
    assert result["trace_path"] == expected_rel
    rendered = shape_result_content(result)
    assert f"run_id: {run_id}" in rendered
    assert f"trace_path: {expected_rel}" in rendered

    # Parent history untouched
    assert parent_events.read_bytes() == events_bytes
    assert parent_session.read_bytes() == session_bytes

    trace_file = tmp_path / ".toas" / "delegations" / f"{run_id}.jsonl"
    raw = trace_file.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")
    text = raw.decode("utf-8")
    assert "PARENT_EVENTS_ONLY" not in text
    assert "PARENT_SESSION_ONLY" not in text

    records = [json.loads(line) for line in text.splitlines()]
    assert [rec["kind"] for rec in records] == [
        "start",
        "turn",
        "turn",
        "turn",
        "turn",
        "turn",
        "handoff",
    ]
    assert all(rec["run_id"] == run_id and rec["ts"].endswith("Z") for rec in records)

    start = records[0]
    assert start["skill"] == "auditor"
    assert start["task"] == "Audit target.py"
    assert start["inputs"] == {"mode": "strict"}
    assert start["context_files"] == [{"path": "target.py", "start_line": 1, "end_line": 2}]
    assert start["allowed_tools"] == ["read_file"]
    assert start["rejected_tools"] == ["write_file"]

    turns = records[1:6]
    assert [t["turn"] for t in turns] == [1, 2, 3, 4, 5]
    assert turns[0]["tool_outcomes"][0]["status"] == "ok"
    assert "def ok():" in turns[0]["tool_outcomes"][0]["output_preview"]
    assert turns[1]["tool_outcomes"][0]["status"] == "rejected"
    assert turns[2]["tool_outcomes"][0]["status"] == "blocked"
    assert turns[3]["tool_outcomes"][0]["status"] == "error"
    assert turns[4]["tool_outcomes"] == []

    handoff = records[-1]
    assert handoff["status"] == "completed"
    assert handoff["turns_used"] == 5
    assert handoff["outputs"] == {"ok": True}
    assert any("rejected disallowed tool 'write_file'" in d for d in handoff["diagnostics"])


def test_delegate_skill_trace_opt_in_opt_out_and_error_records(tmp_path: Path):
    _write_skill(tmp_path, "worker")
    _write_skill(tmp_path, "blocked-skill", frontmatter="delegatable: false")

    # 1. No .toas/ dir + default -> no trace created
    res_no_toas = dsw.run_delegate_skill_tool(
        {"name": "worker", "task": "Quick check"},
        workspace_root=tmp_path,
        model_runner=lambda _m: "done",
    )
    assert "trace_path" not in res_no_toas
    assert not (tmp_path / ".toas").exists()

    # 2. No .toas/ dir + explicit persist_trace=True -> creates trace
    res_opt_in = dsw.run_delegate_skill_tool(
        {"name": "worker", "task": "Opt-in trace", "persist_trace": True},
        workspace_root=tmp_path,
        model_runner=lambda _m: "done",
    )
    assert res_opt_in["trace_path"] == f".toas/delegations/{res_opt_in['run_id']}.jsonl"
    assert (tmp_path / res_opt_in["trace_path"]).is_file()

    # 3. .toas/ exists + explicit persist_trace=False -> suppressed
    res_opt_out = dsw.run_delegate_skill_tool(
        {"name": "worker", "task": "Opt-out trace", "persist_trace": False},
        workspace_root=tmp_path,
        model_runner=lambda _m: "done",
    )
    assert "trace_path" not in res_opt_out
    assert not (tmp_path / ".toas" / "delegations" / f"{res_opt_out['run_id']}.jsonl").exists()

    # 4. Blocked skill + model failure record start/turn/handoff traces
    res_blocked = dsw.run_delegate_skill_tool(
        {"name": "blocked-skill", "task": "Blocked"},
        workspace_root=tmp_path,
        model_runner=lambda _m: "unused",
    )
    blocked_lines = [
        json.loads(line)
        for line in (tmp_path / res_blocked["trace_path"]).read_text(encoding="utf-8").splitlines()
    ]
    assert [r["kind"] for r in blocked_lines] == ["start", "handoff"]
    assert blocked_lines[-1]["status"] == "blocked"

    def fail_model(_messages: list[dict[str, str]]) -> str:
        raise RuntimeError("offline")

    res_failed = dsw.run_delegate_skill_tool(
        {"name": "worker", "task": "Fail"},
        workspace_root=tmp_path,
        model_runner=fail_model,
    )
    failed_lines = [
        json.loads(line)
        for line in (tmp_path / res_failed["trace_path"]).read_text(encoding="utf-8").splitlines()
    ]
    assert [r["kind"] for r in failed_lines] == ["start", "turn", "handoff"]
    assert failed_lines[1]["error"] == "offline"
    assert failed_lines[1]["response"] is None
    assert failed_lines[2]["status"] == "failed"


def _start_openai_capture_server(responses: list[str]):
    captured: list[dict[str, Any]] = []
    idx = 0

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            nonlocal idx
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            captured.append(
                {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization", ""),
                    "body": json.loads(raw.decode("utf-8")) if raw else {},
                }
            )
            content = responses[min(idx, len(responses) - 1)]
            idx += 1
            payload = json.dumps(
                {
                    "id": f"chatcmpl-{idx}",
                    "object": "chat.completion",
                    "model": captured[-1]["body"].get("model", "stub"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": content},
                            "finish_reason": "stop",
                        }
                    ],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    return server, captured


def test_delegate_skill_step_and_execute_plan_use_configured_endpoint_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _write_skill(tmp_path, "inspector", frontmatter="allowed_tools: [read_file, search]")
    (tmp_path / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
    (tmp_path / ".toas").mkdir()
    session_file = tmp_path / ".toas" / "session.md"
    session_file.write_text(
        "## TOAS:USER\nPARENT_ONLY_PROMPT: please inspect app.py\n", encoding="utf-8"
    )

    server, captured = _start_openai_capture_server(
        [
            (
                "Delegating inspection.\n"
                "```yaml\n"
                "operation: delegate_skill\n"
                "arguments:\n"
                "  name: inspector\n"
                "  task: Read app.py and report VALUE\n"
                "  context_files:\n"
                "    - app.py\n"
                "```"
            ),
            "```yaml\noperation: read_file\narguments:\n  path: app.py\n```",
            '```json\n{"status": "completed", "summary": "VALUE is 42", "outputs": {"value": 42}}\n```',
            '```json\n{"status": "completed", "summary": "Direct plan OK", "outputs": {"ok": true}}\n```',
        ]
    )
    try:
        base_url = f"http://127.0.0.1:{server.server_port}/v1"
        (tmp_path / ".toas" / "config.toml").write_text(
            "[runtime]\n"
            'streaming_mode = "disabled"\n\n'
            "[llm]\n"
            'target = "worker-route"\n\n'
            "[[llm.endpoints]]\n"
            'id = "local_ep"\n'
            f'base_url = "{base_url}"\n'
            'default_model = "configured-worker-model"\n'
            'api_key_source = "env"\n'
            'api_key_ref = "DELEGATED_ENDPOINT_KEY"\n\n'
            "[llm.targets.worker-route]\n"
            'endpoint = "local_ep"\n'
            'model = "configured-worker-model"\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("DELEGATED_ENDPOINT_KEY", "cfg-secret-key")
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        monkeypatch.chdir(tmp_path)

        # Turn 1: user frontier -> parent LLM call -> emits delegate_skill plan.
        # Turn 2: assistant frontier -> executes delegate_skill -> worker calls loopback endpoint.
        monkeypatch.setattr(sys, "argv", ["toas", "step"])
        cli_main()
        out1 = capsys.readouterr().out
        session_file.write_text(
            session_file.read_text(encoding="utf-8") + "\n" + out1, encoding="utf-8"
        )
        cli_main()
        out2 = capsys.readouterr().out

        assert len(captured) == 3
        for req in captured:
            assert req["authorization"] == "Bearer cfg-secret-key"
            assert req["body"]["model"] == "configured-worker-model"

        # Worker requests are isolated from parent session text
        worker_first_messages = captured[1]["body"]["messages"]
        assert "PARENT_ONLY_PROMPT" not in json.dumps(worker_first_messages)
        assert "VALUE = 42" in captured[2]["body"]["messages"][-1]["content"]

        assert "[OK] delegate_skill: inspector [completed]: VALUE is 42" in out2

        events = read_log(str(tmp_path / ".toas" / "events.jsonl"))
        tool_results = [e for e in events if e.get("kind") == "tool_result"]
        assert len(tool_results) == 1
        run_id = tool_results[0]["payload"]["run_id"]
        trace_file = tmp_path / ".toas" / "delegations" / f"{run_id}.jsonl"
        assert trace_file.is_file()
        trace_kinds = [
            json.loads(line)["kind"] for line in trace_file.read_text(encoding="utf-8").splitlines()
        ]
        assert trace_kinds == ["start", "turn", "turn", "handoff"]

        # Direct execute_plan also resolves .toas/config.toml route without outer step_runtime
        [direct_result] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {"name": "inspector", "task": "Direct route check"},
                }
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(tmp_path)],
        )
        assert direct_result["ok"] is True
        assert direct_result["worker_summary"] == "Direct plan OK"
        assert len(captured) == 4
        assert captured[3]["authorization"] == "Bearer cfg-secret-key"
        assert captured[3]["body"]["model"] == "configured-worker-model"
    finally:
        server.shutdown()


def test_delegate_skill_capability_advertisement_hidden_tools(tmp_path: Path):
    _write_skill(tmp_path, "auditor", frontmatter="allowed_tools: [read_file, search]")
    _write_skill(tmp_path, "open-worker")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas" / "config.toml").write_text(
        '[capability_advertisement]\nhidden_tools = ["search", "write_file"]\n',
        encoding="utf-8",
    )

    responses = iter(
        [
            "```yaml\noperation: search\narguments:\n  query: x\n  path: .\n```",
            "Finished after rejection.",
        ]
    )
    observed_feedback: list[str] = []

    def stand_in(messages: list[dict[str, str]]) -> str:
        if len(messages) > 2:
            observed_feedback.append(messages[-1]["content"])
        return next(responses)

    with dsw.delegated_model_runner(stand_in):
        [res_explicit] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {
                        "name": "auditor",
                        "task": "Audit workspace",
                        "allowed_tools": ["read_file", "search"],
                    },
                }
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(tmp_path)],
        )
    assert res_explicit["ok"] is True
    assert res_explicit["allowed_tools"] == ["read_file"]
    assert "tool not permitted for delegated worker" in observed_feedback[0]
    diags = "\n".join(res_explicit["diagnostics"])
    assert "stripped disallowed tool 'search'" in diags
    assert "rejected disallowed tool 'search'" in diags

    with dsw.delegated_model_runner(lambda _m: "done"):
        [res_default] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {"name": "open-worker", "task": "Check defaults"},
                }
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(tmp_path)],
        )
    assert res_default["ok"] is True
    assert res_default["allowed_tools"] == ["code_survey", "find", "get_structure", "read_file"]


def test_delegate_skill_capability_advertisement_allowlist_and_denylist(tmp_path: Path):
    _write_skill(tmp_path, "allowed-one", frontmatter="aliases: [allowed-alias]")
    _write_skill(tmp_path, "denied-one")
    (tmp_path / ".toas").mkdir()

    called = 0

    def counting_runner(_messages: list[dict[str, str]]) -> str:
        nonlocal called
        called += 1
        return "Completed by worker."

    # 1. skill_denylist blocks delegation with blocked status + trace handoff
    (tmp_path / ".toas" / "config.toml").write_text(
        '[capability_advertisement]\nskill_denylist = ["denied-one"]\n',
        encoding="utf-8",
    )
    with dsw.delegated_model_runner(counting_runner):
        [res_denied] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {"name": "denied-one", "task": "Should be blocked"},
                }
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(tmp_path)],
        )
    assert called == 0
    assert res_denied["ok"] is False
    assert res_denied["status"] == "blocked"
    assert res_denied["turns_used"] == 0
    assert "skill_denylist" in res_denied["worker_summary"]
    assert any("skill_denylist" in d for d in res_denied["diagnostics"])
    denied_trace = [
        json.loads(line)
        for line in (tmp_path / res_denied["trace_path"]).read_text(encoding="utf-8").splitlines()
    ]
    assert [rec["kind"] for rec in denied_trace] == ["start", "handoff"]
    assert denied_trace[-1]["status"] == "blocked"

    # 2. skill_allowlist blocks unlisted skill and allows canonical/aliased listed skill
    (tmp_path / ".toas" / "config.toml").write_text(
        '[capability_advertisement]\nskill_allowlist = ["allowed-one"]\n',
        encoding="utf-8",
    )
    with dsw.delegated_model_runner(counting_runner):
        [res_unlisted] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {"name": "denied-one", "task": "Not in allowlist"},
                }
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(tmp_path)],
        )
        [res_alias] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {"name": "allowed-alias", "task": "Allowed via alias"},
                }
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(tmp_path)],
        )
    assert res_unlisted["ok"] is False
    assert res_unlisted["status"] == "blocked"
    assert "skill_allowlist" in res_unlisted["worker_summary"]
    unlisted_trace = [
        json.loads(line)
        for line in (tmp_path / res_unlisted["trace_path"]).read_text(encoding="utf-8").splitlines()
    ]
    assert [rec["kind"] for rec in unlisted_trace] == ["start", "handoff"]
    assert unlisted_trace[-1]["status"] == "blocked"

    assert called == 1
    assert res_alias["ok"] is True
    assert res_alias["skill"] == "allowed-one"


def test_delegate_skill_step_respects_transcript_endpoint_model_and_hidden_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _write_skill(tmp_path, "inspector", frontmatter="allowed_tools: [read_file, search]")
    (tmp_path / ".toas").mkdir()
    server, captured = _start_openai_capture_server(
        [
            '```json\n{"status": "completed", "summary": "Alt route ok", "outputs": {"ok": true}}\n```'
        ]
    )
    try:
        alt_url = f"http://127.0.0.1:{server.server_port}/v1"
        (tmp_path / ".toas" / "config.toml").write_text(
            "[runtime]\n"
            'streaming_mode = "disabled"\n\n'
            "[capability_advertisement]\n"
            'hidden_tools = ["search"]\n\n'
            "[llm]\n"
            'base_url = "http://127.0.0.1:1/v1"\n'
            'model = "unused-default"\n\n'
            "[[llm.endpoints]]\n"
            'id = "alt_ep"\n'
            f'base_url = "{alt_url}"\n'
            'default_model = "ep-default"\n'
            'api_key_source = "env"\n'
            'api_key_ref = "ALT_EP_KEY"\n',
            encoding="utf-8",
        )
        (tmp_path / ".toas" / "session.md").write_text(
            "## TOAS:USER\n/endpoint alt_ep\n\n"
            "## TOAS:USER\n/model alt-model\n\n"
            "## TOAS:USER\n"
            "```yaml\n"
            "operation: delegate_skill\n"
            "arguments:\n"
            "  name: inspector\n"
            "  task: Verify alt route\n"
            "```\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("ALT_EP_KEY", "alt-secret")
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["toas", "step"])

        cli_main()
        out = capsys.readouterr().out
        assert "[OK] delegate_skill: inspector [completed]: Alt route ok" in out
        assert "allowed_tools:\n- read_file" in out
        assert "stripped disallowed tool 'search'" in out
        assert len(captured) == 1
        assert captured[0]["authorization"] == "Bearer alt-secret"
        assert captured[0]["body"]["model"] == "alt-model"
    finally:
        server.shutdown()


@pytest.mark.parametrize("isolated", [False, True])
def test_write_delegation_cli_handoff(tmp_path: Path, monkeypatch, capsys, isolated):
    _write_skill(
        tmp_path, "recorder", frontmatter="allowed_tools: [write_file, exec, delegate_skill]"
    )
    (tmp_path / ".toas").mkdir()
    worker_root = tmp_path / "child" if isolated else tmp_path
    worker_root.mkdir(exist_ok=True)
    session = tmp_path / "active.md"
    session.write_text(
        "## TOAS:USER\nPRIVATE_PARENT_CANARY\n\n## TOAS:ASSISTANT\n```yaml\n"
        "operation: delegate_skill\narguments:\n  name: recorder\n  task: Record task\n"
        "  write_enabled: true\n  allowed_tools: [write_file, exec, delegate_skill]\n"
        + ("  workspace: child\n" if isolated else "")
        + "```\n",
        encoding="utf-8",
    )
    server, captured = _start_openai_capture_server(
        [
            "```yaml\noperation: write_file\narguments:\n  path: task.md\n  content: Task recorded\n```",
            f"```yaml\noperation: write_file\narguments:\n  path: {session.as_posix()}\n  content: corrupt\n  force: true\n```",
            "```yaml\noperation: delegate_skill\narguments:\n  name: recorder\n  task: recurse\n```",
            '```json\n{"status": "completed", "summary": "Recorded task"}\n```',
        ]
    )
    try:
        (tmp_path / ".toas/config.toml").write_text(
            f'[runtime]\nstreaming_mode = "disabled"\n[llm]\nbase_url = "http://127.0.0.1:{server.server_port}/v1"\nmodel = "test"\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["toas", "step", "--session", str(session)])
        cli_main()
        out = capsys.readouterr().out
        assert "[OK] delegate_skill: recorder [completed]: Recorded task" in out, out
        assert "artifacts:\n- task.md" in out
        assert (worker_root / "task.md").read_text(encoding="utf-8").strip() == "Task recorded"
        assert "PRIVATE_PARENT_CANARY" in session.read_text(encoding="utf-8")
        assert "PRIVATE_PARENT_CANARY" not in json.dumps(captured[0]["body"]["messages"])
        assert "[ERROR] write_file" in captured[2]["body"]["messages"][-1]["content"]
        assert (
            "tool not permitted for delegated worker"
            in captured[3]["body"]["messages"][-1]["content"]
        )
        events = read_log(str(tmp_path / ".toas/events.jsonl"))
        result = next(e["payload"] for e in events if e.get("kind") == "tool_result")
        assert result["artifacts"] == ["task.md"]
        assert Path(result["workspace"]) == worker_root
        trace = (tmp_path / result["trace_path"]).read_text(encoding="utf-8")
        assert "Recorded task" in trace and "task.md" in trace
        assert len([e for e in events if e.get("kind") == "tool_result"]) == 1
    finally:
        server.shutdown()


def test_delegation_shell_inherits_parent_grants_and_recursion_guard(tmp_path, monkeypatch):
    _write_skill(tmp_path, "worker")
    responses = iter(
        [
            "```yaml\noperation: exec\narguments:\n  argv: [echo, denied]\n```",
            f"```yaml\noperation: exec\narguments:\n  argv: [{json.dumps(sys.executable)}, -c, \"import os; print('DELEGATED=' + os.environ.get('TOAS_DELEGATED_WORKER', ''))\"]\n```",
            "Done.",
        ]
    )
    seen = []

    def runner(messages):
        seen.append(messages[-1]["content"])
        return next(responses)

    with dsw.delegated_model_runner(runner):
        [result] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {
                        "name": "worker",
                        "task": "Check",
                        "write_enabled": True,
                        "allowed_tools": ["exec"],
                    },
                },
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(tmp_path)],
            shell_allowed_commands=[sys.executable],
        )
    assert result["ok"]
    assert "disallows command: echo" in seen[1]
    assert "DELEGATED=1" in seen[2]
    monkeypatch.setenv("TOAS_DELEGATED_WORKER", "1")
    with pytest.raises(SystemExit, match="prohibited"):
        cli_main()


@pytest.mark.parametrize(
    "args, match",
    [
        ({"write_enabled": "true"}, "must be a bool"),
        ({"write_enabled": True}, "requires explicit allowed_tools"),
        ({"workspace": "missing"}, "existing authorized directory"),
        ({"workspace": ".."}, "outside workspace"),
    ],
)
def test_delegation_workspace_authority_validation(tmp_path, args, match):
    _write_skill(tmp_path, "worker")
    with (
        workspace_policy(roots=[str(tmp_path)], base=str(tmp_path)),
        pytest.raises(RuntimeError, match=match),
    ):
        execute_call(
            {"tool_name": "delegate_skill", "args": {"name": "worker", "task": "Record", **args}}
        )


def test_delegation_direct_nested_entry_is_guarded(tmp_path):
    _write_skill(tmp_path, "worker")
    args = {"name": "worker", "task": "Recurse"}

    def runner(_messages):
        return dsw.run_delegate_skill_tool(args, workspace_root=tmp_path)["summary"]

    result = dsw.run_delegate_skill_tool(args, workspace_root=tmp_path, model_runner=runner)
    assert result["status"] == "failed"
    assert "nested skill delegation is prohibited" in result["worker_summary"]


def test_write_enabled_worker_cannot_expand_hidden_tools_or_parent_path(tmp_path):
    _write_skill(tmp_path, "worker")
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas/config.toml").write_text(
        '[capability_advertisement]\nhidden_tools = ["write_file"]\n', encoding="utf-8"
    )
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    responses = iter(
        [
            "```yaml\noperation: write_file\narguments:\n  path: bad.txt\n  content: x\n```",
            "Done.",
        ]
    )
    with dsw.delegated_model_runner(lambda _m: next(responses)):
        [result] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {
                        "name": "worker",
                        "task": "Check",
                        "write_enabled": True,
                        "workspace": "allowed",
                        "allowed_tools": ["write_file"],
                    },
                },
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(allowed)],
        )
    assert result["allowed_tools"] == []
    assert "rejected disallowed tool 'write_file'" in result["diagnostics"][-1]
    assert not (allowed / "bad.txt").exists()


def test_delegation_exec_without_explicit_environment_policy(tmp_path):
    _write_skill(tmp_path, "worker")
    replies = iter(["```yaml\noperation: exec\narguments:\n  argv: [echo, ok]\n```", "Done."])
    with (
        workspace_policy(roots=[str(tmp_path)], base=str(tmp_path)),
        dsw.delegated_model_runner(lambda _m: next(replies)),
    ):
        result = execute_call(
            {
                "tool_name": "delegate_skill",
                "args": {
                    "name": "worker",
                    "task": "Check",
                    "write_enabled": True,
                    "allowed_tools": ["exec"],
                },
            }
        )
    assert result["ok"]


def test_delegate_skill_independent_max_tokens_budget_and_narrowing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _write_skill(tmp_path, "capped-skill", frontmatter="max_tokens: 400")
    _write_skill(tmp_path, "open-skill")
    (tmp_path / ".toas").mkdir()
    server, captured = _start_openai_capture_server(
        [
            (
                "```yaml\n"
                "operation: delegate_skill\n"
                "arguments:\n"
                "  name: open-skill\n"
                "  task: Use tighter worker budget\n"
                "  max_tokens: 128\n"
                "```"
            ),
            "Worker done.",
            "Parent resumed.",
        ]
    )
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        (tmp_path / ".toas" / "config.toml").write_text(
            '[runtime]\nstreaming_mode = "disabled"\n'
            "[generation]\nmax_tokens = 2000\n"
            f'[llm]\nbase_url = "{url}"\nmodel = "parent-model"\n'
            '[[llm.endpoints]]\nid = "ep1"\n'
            f'base_url = "{url}"\ndefault_model = "ep-model"\n'
            "[llm.endpoints.generation]\nmax_tokens = 600\n"
            '[llm.targets.t1]\nendpoint = "ep1"\n'
            "[llm.targets.t1.generation]\nmax_tokens = 350\n",
            encoding="utf-8",
        )
        session = tmp_path / ".toas" / "session.md"
        session.write_text("## TOAS:USER\nStart parent turn\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["toas", "step", "--max-turns", "3"])
        cli_main()
        out = capsys.readouterr().out
        assert "[OK] delegate_skill: open-skill [completed]: Worker done." in out
        assert "max_tokens: 128" in out
        assert len(captured) == 3
        assert captured[0]["body"]["max_tokens"] == 2000
        assert captured[1]["body"]["max_tokens"] == 128
        assert captured[2]["body"]["max_tokens"] == 2000

        # Parent cap + skill cap + target/endpoint cap cannot be escalated
        res_skill_cap = dsw.run_delegate_skill_tool(
            {"name": "capped-skill", "task": "Escalate", "max_tokens": 900},
            workspace_root=tmp_path,
            model_runner=lambda _m: "ok",
        )
        assert res_skill_cap["max_tokens"] == 400

        (tmp_path / ".toas" / "config.toml").write_text(
            "[generation]\nmax_tokens = 250\n",
            encoding="utf-8",
        )
        res_parent_cap = dsw.run_delegate_skill_tool(
            {"name": "capped-skill", "task": "Escalate past parent", "max_tokens": 900},
            workspace_root=tmp_path,
            model_runner=lambda _m: "ok",
        )
        assert res_parent_cap["max_tokens"] == 250

        # Target and /endpoint generation max_tokens resolve cleanly without secrets
        from toas.config import EndpointCatalogEntry, OperatorConfig, TargetCatalogEntry
        from toas.config_llm import LLMPolicy, TargetGenerationOverrides
        from toas.runtime.delegated_skill_policy import resolve_parent_max_tokens

        cfg_target = OperatorConfig(
            llm=LLMPolicy(
                target="t1",
                endpoints=(
                    EndpointCatalogEntry(
                        id="ep1",
                        base_url="http://127.0.0.1:1/v1",
                        generation=TargetGenerationOverrides(max_tokens=600),
                    ),
                ),
                targets=(
                    TargetCatalogEntry(
                        id="t1",
                        endpoint="ep1",
                        generation=TargetGenerationOverrides(max_tokens=333),
                    ),
                ),
            )
        )
        assert (
            resolve_parent_max_tokens(
                workspace_root=tmp_path, operator_config=cfg_target, working=[], events=[]
            )
            == 333
        )
        cfg_ep = OperatorConfig(
            llm=LLMPolicy(
                endpoints=(
                    EndpointCatalogEntry(
                        id="ep1",
                        base_url="http://127.0.0.1:1/v1",
                        generation=TargetGenerationOverrides(max_tokens=444),
                    ),
                ),
            )
        )
        assert (
            resolve_parent_max_tokens(
                workspace_root=tmp_path,
                operator_config=cfg_ep,
                working=[{"role": "user", "content": "/endpoint ep1"}],
                events=[],
            )
            == 444
        )
    finally:
        server.shutdown()


def _start_stalling_openai_server(
    *, streaming: bool, delay_s: float = 3.0
) -> tuple[http.server.ThreadingHTTPServer, threading.Event, threading.Event]:
    opened = threading.Event()
    release = threading.Event()

    class StallingServer(http.server.ThreadingHTTPServer):
        daemon_threads = True

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
            if streaming:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"partial "}}]}\n\n')
                self.wfile.flush()
                opened.set()
                release.wait(timeout=delay_s)
            else:
                opened.set()
                release.wait(timeout=delay_s)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = StallingServer(("127.0.0.1", 0), Handler)
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    return server, opened, release


@pytest.mark.parametrize("streaming", [True, False])
def test_delegate_skill_in_flight_http_timeout_aborts_promptly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, streaming: bool
):
    import time

    _write_skill(tmp_path, "inspector")
    (tmp_path / ".toas").mkdir()
    server, opened, release = _start_stalling_openai_server(streaming=streaming, delay_s=4.0)
    try:
        (tmp_path / ".toas" / "config.toml").write_text(
            f'[runtime]\nstreaming_mode = "{"enabled" if streaming else "disabled"}"\n'
            f'[llm]\nbase_url = "http://127.0.0.1:{server.server_port}/v1"\nmodel = "test"\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        started = time.monotonic()
        timeout_s = 0.8 if sys.platform == "win32" else 0.05
        result = dsw.run_delegate_skill_tool(
            {"name": "inspector", "task": "Read stalled endpoint", "timeout_s": timeout_s},
            workspace_root=tmp_path,
        )
        elapsed = time.monotonic() - started
        assert opened.is_set()
        assert elapsed < (2.5 if sys.platform == "win32" else 1.5)
        assert result["ok"] is False
        assert result["status"] == "timed_out"
        assert result["turns_used"] == 1
        assert any("timed out" in d or "timeout" in d for d in result["diagnostics"])
        trace_records = [
            json.loads(line)
            for line in (tmp_path / result["trace_path"]).read_text(encoding="utf-8").splitlines()
        ]
        assert [rec["kind"] for rec in trace_records] == ["start", "turn", "handoff"]
        assert trace_records[1]["error"] == "timed out on turn"
        assert trace_records[-1]["status"] == "timed_out"
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_delegate_skill_in_flight_async_run_cancellation_preserves_parent_and_trace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    import time

    from toas.runtime import async_activity_store_impl as store
    from toas.runtime.async_activity_store_api import AsyncRun, cancel_async_step
    from toas.runtime.shell_time_limit import active_shell_run

    _write_skill(tmp_path, "inspector")
    (tmp_path / ".toas").mkdir()
    session_file = tmp_path / ".toas" / "session.md"
    session_file.write_text(
        "## TOAS:USER\nKeep parent aligned.\n\n"
        "## TOAS:ASSISTANT\n```yaml\noperation: delegate_skill\narguments:\n  name: inspector\n  task: Stream until cancelled\n  timeout_s: 10\n```\n",
        encoding="utf-8",
    )
    server, opened, release = _start_stalling_openai_server(streaming=True, delay_s=4.0)
    run = AsyncRun(run_id="dsw-cancel-stream", workdir=str(tmp_path), process=None)
    store.register_run(run)
    try:
        (tmp_path / ".toas" / "config.toml").write_text(
            '[runtime]\nstreaming_mode = "enabled"\n'
            f'[llm]\nbase_url = "http://127.0.0.1:{server.server_port}/v1"\nmodel = "test"\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        monkeypatch.chdir(tmp_path)

        out_box: list[Any] = []

        def _run_step() -> None:
            with active_shell_run(run):
                from toas.operator_api import step_once

                out_box.append(
                    step_once(session_path=str(session_file), stream_stdout_enabled=False)
                )

        worker = threading.Thread(target=_run_step, daemon=True)
        worker.start()
        assert opened.wait(timeout=2.0)
        # Wait briefly so on_stream_open registers cancel_closer on AsyncRun
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not callable(run.meta.get("cancel_closer")):
            time.sleep(0.01)
        assert callable(run.meta.get("cancel_closer"))
        assert cancel_async_step({"run_id": run.run_id})["status"] == "cancelling"
        assert cancel_async_step({"run_id": run.run_id})["status"] == "cancelled"
        worker.join(timeout=2.0)
        assert not worker.is_alive()

        assert len(out_box) == 1
        assert "inspector [cancelled]" in out_box[0].rendered_text
        events = read_log(str(tmp_path / ".toas" / "events.jsonl"))
        tool_results = [e for e in events if e.get("kind") == "tool_result"]
        assert len(tool_results) == 1
        payload = tool_results[0]["payload"]
        assert payload["status"] == "cancelled"
        assert payload["ok"] is False
        trace_records = [
            json.loads(line)
            for line in (tmp_path / payload["trace_path"]).read_text(encoding="utf-8").splitlines()
        ]
        assert [rec["kind"] for rec in trace_records] == ["start", "turn", "handoff"]
        assert trace_records[-1]["status"] == "cancelled"
    finally:
        release.set()
        store._RUNS.pop(run.run_id, None)
        server.shutdown()
        server.server_close()


def test_delegate_skill_cancellation_and_timeout_variants(tmp_path: Path):
    import time

    _write_skill(tmp_path, "worker")
    (tmp_path / ".toas").mkdir()
    (tmp_path / "a.txt").write_text("alpha\n", encoding="utf-8")

    # 1. Pre-turn cancellation via delegation_runtime_context
    with dsw.delegation_runtime_context(is_cancelled=lambda: True):
        res_pre = dsw.run_delegate_skill_tool(
            {"name": "worker", "task": "Pre-cancelled"},
            workspace_root=tmp_path,
            model_runner=lambda _m: "should not run",
        )
    assert res_pre["status"] == "cancelled"
    assert res_pre["turns_used"] == 0

    # 2. In-flight slow custom runner cancelled via is_cancelled
    flag = {"cancelled": False}
    entered = threading.Event()
    cancelled_evt = threading.Event()

    def _slow_runner(_m: list[dict[str, str]]) -> str:
        entered.set()
        cancelled_evt.wait(timeout=1.0)
        return "late"

    def _trigger_cancel() -> None:
        entered.wait(timeout=1.0)
        flag["cancelled"] = True

    threading.Thread(target=_trigger_cancel, daemon=True).start()
    try:
        with dsw.delegation_runtime_context(is_cancelled=lambda: flag["cancelled"]):
            res_mid = dsw.run_delegate_skill_tool(
                {"name": "worker", "task": "Mid-cancelled", "timeout_s": 5.0},
                workspace_root=tmp_path,
                model_runner=_slow_runner,
            )
    finally:
        cancelled_evt.set()
    assert res_mid["status"] == "cancelled"
    assert res_mid["turns_used"] == 1

    # 3. Cancelled during active exec subprocess (ShellRunCancelled) -> kills child and stops plan
    from toas.runtime import async_activity_store_impl as store
    from toas.runtime.async_activity_store_api import AsyncRun, cancel_async_step
    from toas.runtime.shell_time_limit import active_shell_run

    exec_run = AsyncRun(run_id="dsw-exec-cancel", workdir=str(tmp_path), process=None)
    store.register_run(exec_run)
    if sys.platform != "win32":
        sleep_argv = '["sleep", "5"]'
        sleep_cmd = "sleep"
        cancel_delay = 0.015
        timeout_budget = 0.03
    else:
        sleep_argv = f'[{json.dumps(sys.executable)}, -c, "import time; time.sleep(5)"]'
        sleep_cmd = sys.executable
        cancel_delay = 0.25
        timeout_budget = 0.25
    try:
        exec_plan = (
            "```yaml\n"
            f"- operation: exec\n  arguments:\n    argv: {sleep_argv}\n"
            "- operation: write_file\n  arguments:\n    path: after_cancel.txt\n    content: nope\n"
            "```"
        )
        timer = threading.Timer(
            cancel_delay, lambda: cancel_async_step({"run_id": exec_run.run_id})
        )
        timer.start()
        with active_shell_run(exec_run), dsw.delegated_model_runner(lambda _m: exec_plan):
            [res_exec_cancel] = execute_plan(
                [
                    {
                        "tool_name": "delegate_skill",
                        "args": {
                            "name": "worker",
                            "task": "Run shell then write",
                            "write_enabled": True,
                            "allowed_tools": ["exec", "write_file"],
                            "timeout_s": 5.0,
                        },
                    }
                ],
                default_shell_cwd=str(tmp_path),
                workspace_roots=[str(tmp_path)],
                shell_allowed_commands=[sleep_cmd],
            )
        timer.cancel()
        assert res_exec_cancel["status"] == "cancelled"
        assert not (tmp_path / "after_cancel.txt").exists()
        trace = [
            json.loads(line)
            for line in (tmp_path / res_exec_cancel["trace_path"])
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        assert trace[1]["tool_outcomes"][0]["status"] == "cancelled"
    finally:
        store._RUNS.pop(exec_run.run_id, None)

    # 4. Timeout during active exec subprocess without AsyncRun (active_execution_limit)
    exec_to_plan = (
        "```yaml\n"
        f"- operation: exec\n  arguments:\n    argv: {sleep_argv}\n"
        "- operation: write_file\n  arguments:\n    path: after_timeout.txt\n    content: nope\n"
        "```"
    )
    with dsw.delegated_model_runner(lambda _m: exec_to_plan):
        [res_exec_to] = execute_plan(
            [
                {
                    "tool_name": "delegate_skill",
                    "args": {
                        "name": "worker",
                        "task": "Run slow shell",
                        "write_enabled": True,
                        "allowed_tools": ["exec", "write_file"],
                        "timeout_s": timeout_budget,
                    },
                }
            ],
            default_shell_cwd=str(tmp_path),
            workspace_roots=[str(tmp_path)],
            shell_allowed_commands=[sleep_cmd],
        )
    assert res_exec_to["status"] == "timed_out"
    assert not (tmp_path / "after_timeout.txt").exists()

    # 5. Timeout between tools in a multi-tool plan
    ticks = iter([0.0, 1.0, 2.0])
    with workspace_policy(roots=[str(tmp_path)], mode="strict", base=str(tmp_path)):
        res_between = dsw.run_delegate_skill_tool(
            {
                "name": "worker",
                "task": "Multi-tool timeout",
                "write_enabled": True,
                "allowed_tools": ["read_file", "write_file"],
                "timeout_s": 1.5,
            },
            workspace_root=tmp_path,
            model_runner=lambda _m: (
                "```yaml\n"
                "- operation: read_file\n  arguments:\n    path: a.txt\n"
                "- operation: write_file\n  arguments:\n    path: never.txt\n    content: nope\n"
                "```"
            ),
            clock=lambda: next(ticks),
        )
    assert res_between["status"] == "timed_out"
    assert not (tmp_path / "never.txt").exists()

    # 6. Timeout when custom model_runner sleeps past deadline or raises TimeoutError
    res_sleep_to = dsw.run_delegate_skill_tool(
        {"name": "worker", "task": "Slow runner timeout", "timeout_s": 0.01},
        workspace_root=tmp_path,
        model_runner=lambda _m: (time.sleep(0.03), "late")[1],
    )
    assert res_sleep_to["status"] == "timed_out"

    def _raise_timeout(_m: list[dict[str, str]]) -> str:
        raise TimeoutError("request timed out")

    res_exc_to = dsw.run_delegate_skill_tool(
        {"name": "worker", "task": "TimeoutError", "timeout_s": 5.0},
        workspace_root=tmp_path,
        model_runner=_raise_timeout,
    )
    assert res_exc_to["status"] == "timed_out"

    # 7. Default runner streaming delta check and pre-cancelled on_stream_open
    monkeypatch_ctx = pytest.MonkeyPatch()
    pre_run = AsyncRun(run_id="dsw-pre-open-cancel", workdir=str(tmp_path), process=None)
    pre_run.cancel_requested = False
    closed = {"count": 0}

    def _cancel_on_stream_call(
        messages: list[dict[str, str]],
        *,
        settings=None,
        max_tokens=None,
        on_delta=None,
        on_stream_open=None,
    ):
        pre_run.cancel_requested = True
        if on_stream_open is not None:
            on_stream_open(lambda: closed.__setitem__("count", closed["count"] + 1))
        if on_delta is not None:  # pragma: no cover
            on_delta("chunk")
        return BackendResponse(
            content="chunk", reasoning_content=None, model="m", usage=None, duration_ms=1
        )

    monkeypatch_ctx.setattr(dsw, "call_backend", _cancel_on_stream_call)
    try:
        with active_shell_run(pre_run):
            res_open_cancel = dsw.run_delegate_skill_tool(
                {"name": "worker", "task": "Cancel at open"},
                workspace_root=tmp_path,
            )
    finally:
        monkeypatch_ctx.undo()
    assert res_open_cancel["status"] == "cancelled"
    assert closed["count"] == 1

    # 8. Streaming on_delta abort when cancellation flips mid-stream
    delta_flag = {"cancelled": False}

    def _cancel_on_delta_call(
        messages: list[dict[str, str]],
        *,
        settings=None,
        max_tokens=None,
        on_delta=None,
        on_stream_open=None,
    ):
        if on_stream_open is not None:
            on_stream_open(lambda: None)
        delta_flag["cancelled"] = True
        if on_delta is not None:
            on_delta("chunk")
        return BackendResponse(
            content="chunk", reasoning_content=None, model="m", usage=None, duration_ms=1
        )

    monkeypatch_ctx2 = pytest.MonkeyPatch()
    monkeypatch_ctx2.setattr(dsw, "call_backend", _cancel_on_delta_call)
    try:
        with dsw.delegation_runtime_context(is_cancelled=lambda: delta_flag["cancelled"]):
            res_delta_cancel = dsw.run_delegate_skill_tool(
                {"name": "worker", "task": "Cancel on delta"},
                workspace_root=tmp_path,
            )
    finally:
        monkeypatch_ctx2.undo()
    assert res_delta_cancel["status"] == "cancelled"


def test_delegate_skill_advertises_exact_allowed_tool_signatures(tmp_path: Path):
    _write_skill(tmp_path, "editor", frontmatter="allowed_tools: [read_file, replace_block, exec]")
    seen_system: list[str] = []

    def runner(messages: list[dict[str, str]]) -> str:
        seen_system.append(messages[0]["content"])
        return "Done."

    with (
        workspace_policy(roots=[str(tmp_path)], mode="strict", base=str(tmp_path)),
        dsw.delegated_model_runner(runner),
    ):
        res = execute_call(
            {
                "tool_name": "delegate_skill",
                "args": {
                    "name": "editor",
                    "task": "Edit file",
                    "write_enabled": True,
                    "allowed_tools": ["read_file", "replace_block", "exec"],
                },
            }
        )
    assert res["status"] == "completed"
    system_prompt = seen_system[0]
    assert "- replace_block (args: path, search_block, replacement_block" in system_prompt
    assert "- exec (args: argv, optional: cwd, timeout_s, env)" in system_prompt
    assert "no shell chaining" in system_prompt
    assert "- write_file (" not in system_prompt


def test_user_turn_delegate_skill_honors_parent_shell_grants_and_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _write_skill(tmp_path, "runner", frontmatter="allowed_tools: [exec]")
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas/session.md").write_text(
        "## TOAS:USER\n\n```yaml\noperation: delegate_skill\narguments:\n"
        "  name: runner\n  task: Run allowed python and denied echo\n"
        "  write_enabled: true\n  allowed_tools: [exec]\n```\n",
        encoding="utf-8",
    )
    (tmp_path / ".toas/policy.py").write_text(
        "import sys\n"
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(\n"
        "    default=False,\n"
        "    payload_hook=lambda req: req.argv[:2] == (sys.executable, '-c'),\n"
        ")\n",
        encoding="utf-8",
    )
    server, captured = _start_openai_capture_server(
        [
            f"```yaml\noperation: exec\narguments:\n  argv: [{json.dumps(sys.executable)}, -c, \"print('worker_ok')\"]\n```",
            "```yaml\noperation: exec\narguments:\n  argv: [echo, blocked_by_policy]\n```",
            '```json\n{"status": "completed", "summary": "Ran python; echo blocked"}\n```',
        ]
    )
    try:
        (tmp_path / ".toas/config.toml").write_text(
            f'[runtime]\nstreaming_mode = "disabled"\n'
            f'[llm]\nbase_url = "http://127.0.0.1:{server.server_port}/v1"\nmodel = "test"\n'
            f'[shell]\nallowed_commands = [{json.dumps(sys.executable)}, "echo"]\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["toas", "step"])
        cli_main()
        out = capsys.readouterr().out
        assert "[OK] delegate_skill: runner [completed]: Ran python; echo blocked" in out, out
        assert "worker_ok" in captured[1]["body"]["messages"][-1]["content"]
        assert (
            "disallows runtime: echo blocked_by_policy"
            in captured[2]["body"]["messages"][-1]["content"]
        )
    finally:
        server.shutdown()


def test_delegate_skill_scopes_unknown_tool_rendering_to_allowed_tools(tmp_path: Path, monkeypatch):
    import toas.runtime.delegated_skill_worker as dsw
    from toas.tools import REGISTRY, Tool

    _write_skill(tmp_path, "reader", frontmatter="delegatable: true\nallowed_tools: [read_file]")
    (tmp_path / "note.txt").write_text("hi\n", encoding="utf-8")

    # Simulate an inner shape_result_content call during worker execution (e.g. from a permitted composite tool)
    observed: list[str] = []

    def fake_read(_args):
        observed.append(
            shape_result_content({"tool_name": "Bash", "ok": False, "error": "unknown tool: Bash"})
        )
        return {
            "tool_name": "read_file",
            "ok": True,
            "summary": "ok",
            "path": "note.txt",
            "content": "hi",
            "display_content": "hi",
        }

    monkeypatch.setitem(
        REGISTRY,
        "read_file",
        Tool(
            name="read_file", required_args=("path",), runner=fake_read, arg_types={"path": "str"}
        ),
    )

    responses = iter(
        [
            "```yaml\noperation: Read\narguments:\n  path: note.txt\n```",
            "```yaml\noperation: read_file\narguments:\n  path: note.txt\n```",
            "Done.",
        ]
    )
    feedback: list[str] = []

    def stand_in(messages: list[dict[str, str]]) -> str:
        if len(messages) > 2:
            feedback.append(messages[-1]["content"])
        return next(responses)

    res = dsw.run_delegate_skill_tool(
        {"name": "reader", "task": "Read note.txt"},
        workspace_root=tmp_path,
        model_runner=stand_in,
    )
    assert res["ok"] is True
    assert "tool not permitted for delegated worker (allowed: read_file)" in feedback[0]
    assert "write_file" not in feedback[0]
    assert len(observed) == 1
    assert "available tools: read_file" in observed[0]
    assert "exec" not in observed[0]
    assert "shell_script" not in observed[0]
    assert "write_file" not in observed[0]
