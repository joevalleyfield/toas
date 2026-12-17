from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from toas.llm import BackendResponse
from toas.runtime import delegated_skill_worker as dsw
from toas.tools import (
    execute_call,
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


def test_delegate_skill_handoff_variants_and_default_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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

    # Default model runner calls toas.llm.call_backend
    captured: list[list[dict[str, str]]] = []

    def fake_call_backend(messages: list[dict[str, str]]) -> BackendResponse:
        captured.append(messages)
        return BackendResponse(
            content="Default runner succeeded.",
            reasoning_content=None,
            model="fake",
            usage=None,
            duration_ms=1,
        )

    monkeypatch.setattr(dsw, "call_backend", fake_call_backend)
    res_default = dsw.run_delegate_skill_tool(
        {"name": "reviewer", "task": "Run default"},
        workspace_root=tmp_path,
    )
    assert res_default["ok"] is True
    assert res_default["worker_summary"] == "Default runner succeeded."
    assert len(captured) == 1
    assert "...[truncated]" not in captured[0][1]["content"]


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
        ({"name": "v", "task": "ok", "context_files": [{"path": "a.txt", "start_line": 0}]}, "start_line must be a positive int"),
        ({"name": "v", "task": "ok", "context_files": [{"path": "a.txt", "end_line": True}]}, "end_line must be a positive int"),
        ({"name": "v", "task": "ok", "allowed_tools": "read_file"}, "allowed_tools must be a list"),
        ({"name": "v", "task": "ok", "max_turns": 0}, "max_turns must be a positive int"),
        ({"name": "v", "task": "ok", "timeout_s": 0}, "timeout_s must be a positive number"),
        ({"name": "v", "task": "ok", "persist_trace": "yes"}, "persist_trace must be a bool"),
    ],
)
def test_delegate_skill_argument_validation(tmp_path: Path, args: dict[str, Any], match: str):
    _write_skill(tmp_path, "v")
    with pytest.raises(RuntimeError, match=match):
        dsw.run_delegate_skill_tool(args, workspace_root=tmp_path, model_runner=lambda _m: "ok")


def test_delegate_skill_trace_persistence_multi_turn_and_parent_isolation(tmp_path: Path):
    _write_skill(tmp_path, "auditor", frontmatter="allowed_tools: [read_file, write_file]\nmax_turns: 6")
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
    assert [rec["kind"] for rec in records] == ["start", "turn", "turn", "turn", "turn", "turn", "handoff"]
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
        {"name": "worker", "task": "Quick check"}, workspace_root=tmp_path, model_runner=lambda _m: "done",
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
        {"name": "blocked-skill", "task": "Blocked"}, workspace_root=tmp_path, model_runner=lambda _m: "unused",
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
        {"name": "worker", "task": "Fail"}, workspace_root=tmp_path, model_runner=fail_model,
    )
    failed_lines = [
        json.loads(line)
        for line in (tmp_path / res_failed["trace_path"]).read_text(encoding="utf-8").splitlines()
    ]
    assert [r["kind"] for r in failed_lines] == ["start", "turn", "handoff"]
    assert failed_lines[1]["error"] == "offline"
    assert failed_lines[1]["response"] is None
    assert failed_lines[2]["status"] == "failed"
