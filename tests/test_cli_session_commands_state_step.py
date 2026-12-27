import json
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from toas import cli_session_commands, cli_state_input, cli_state_projection, cli_state_step
from toas.config import OperatorConfig
from toas.graph import append_state_step_records, read_log
from toas.runtime.presentation_edges import preview_request_display
from toas.runtime.result_nodes import make_result_node
from toas.runtime.state_step import (
    parse_state_turn,
    partition_state_transcript,
    render_state_template,
    render_state_turn,
)
from toas.runtime.step_options import (
    PreviewOptions,
    StateSessionFiles,
    StateStepRequest,
    StateTurnHints,
)
from toas.transcript import render_transcript


def test_regular_step_routes_typed_state_turn_through_state_runtime(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    session.write_text("## TOAS:USER\n\nEarlier conversation.")
    events_path = tmp_path / "events.jsonl"
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        resolve_session_path=lambda _events: session,
        read_text_preserve_newlines=lambda path: path.read_text() if path.exists() else "",
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    seed_out = render_state_template("swe_v1", format="markdown")
    session.write_text(session.read_text() + "\n\n" + seed_out)
    seeded = parse_state_turn(session.read_text())
    state = dict(seeded["state"])
    state["goal"] = "inspect"
    prefix_turns, _state_turn, _suffix = partition_state_transcript(session.read_text())
    prefix = (render_transcript(prefix_turns, spaced=True) + "\n\n") if prefix_turns else ""
    session.write_text(
        prefix + render_state_turn(state, observation={"content": "begin"}, format="markdown")
    )
    append_state_step_records(
        str(events_path),
        [
            {"kind": "state_snapshot", "transition_id": "st0", "state": state},
            {
                "kind": "state_observation",
                "transition_id": "st0",
                "observation": {
                    "kind": "toas.compound-observation/1",
                    "operator_observation": {"content": "begin"},
                    "tool_outcomes": [],
                },
            },
        ],
    )
    (tmp_path / "later.txt").write_text("later", encoding="utf-8")
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )
    packets = []

    def generate(packet):
        packets.append(packet)
        if len(packets) == 1:
            return {
                "content": '{"state_patch":{"progress":["started"]},"tool_calls":[{"tool_name":"read_file","args":{"path":"later.txt"}}]}'
            }
        return {"content": '{"state_patch":{},"tool_calls":[]}'}

    config = OperatorConfig()
    gen_ctx_patch = lambda **_kwargs: (
        config,
        {},
        SimpleNamespace(generate_state_packet=generate),
        {},
    )
    monkeypatch.setattr(cli_state_step, "resolve_runtime_generation_context", gen_ctx_patch)
    monkeypatch.setattr(cli_state_input, "resolve_runtime_generation_context", gen_ctx_patch)
    monkeypatch.setattr(
        cli_state_input,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    from toas import step as step_mod

    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _working: {})
    monkeypatch.setattr(step_mod, "resolve_effective_shell_allowed", lambda *_args: ())

    # Both preview modes exercise the typed-state preview route without advancing it.
    base_text = session.read_text()
    session.write_text(
        base_text
        + (
            "\n\n## TOAS:USER\n\nPlease inspect the current state.\n\n"
            "## TOAS:USER\n\n### RESULT\n\nA prior result.\n"
        )
    )
    cli_session_commands.run_step(session_path=str(session), preview=True)
    assert '"phase": "infer"' in capsys.readouterr().out
    with monkeypatch.context() as m:
        m.setattr(
            cli_state_step,
            "resolve_state_input_turns",
            lambda **kwargs: (
                kwargs["files"].normalized_transcript,
                kwargs["input_turns"],
                [],
                True,
            ),
        )
        cli_session_commands.run_step(session_path=str(session))
        capsys.readouterr()
    session.write_text(base_text)

    # Step 1: infer
    session.write_text(base_text.rstrip("\n"))
    initial_text = session.read_text()
    cli_session_commands.run_step(session_path=str(session))
    assert session.read_text() == initial_text  # disk is not mutated by run_step
    out1 = capsys.readouterr().out
    assert "progress:\n  - started" in out1
    session.write_text(session.read_text() + out1)  # simulate >> session.md
    assert "Earlier conversation." in session.read_text()

    cli_session_commands.run_step(session_path=str(session), preview=True)
    assert '"phase": "execute_batch"' in capsys.readouterr().out
    session.write_text(session.read_text().rstrip("\n"))

    # Step 2: batch execution
    before_step2 = session.read_text()
    projected = []
    cli_session_commands.run_step(session_path=str(session), on_projection_nodes=projected.extend)
    assert session.read_text() == before_step2
    out2 = capsys.readouterr().out
    assert projected
    session.write_text(session.read_text() + out2)

    # Step 3: next infer
    before_step3 = session.read_text()
    cli_session_commands.run_step(session_path=str(session))
    assert session.read_text() == before_step3
    out3 = capsys.readouterr().out
    session.write_text(session.read_text() + out3)
    records = read_log(str(events_path))
    state_kinds = [record["kind"] for record in records if "kind" in record]
    assert state_kinds[2:] == [
        "state_transition",
        "state_diff",
        "state_snapshot",
        "state_observation",
        "state_tool_request",
        "state_transition",
        "state_tool_result",
        "state_transition",
        "state_transition",
        "state_diff",
        "state_snapshot",
        "state_observation",
    ]
    message_roles = [record["role"] for record in records if "role" in record]
    assert "state" in message_roles
    assert packets[-1]["observation"]["tool_outcomes"][0]["status"] == "completed"
    monkeypatch.setattr(cli_state_projection, "write_llm_call_record", lambda *_a, **_k: None)
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (
            config,
            {},
            SimpleNamespace(
                generate_state_packet=lambda _packet: {
                    "content": '{"state_patch":{},"tool_calls":[]}',
                    "_llm_call": {"requested_model": "test"},
                }
            ),
            {},
        ),
    )
    cli_session_commands.run_step(session_path=str(session), preview_response=True)
    assert capsys.readouterr().out.startswith("{")


def test_state_step_cli_truncated_tool_result_in_transcript_takes_precedence(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    events_path.touch()
    session.write_text("## TOAS:STATE/1\n\nstate: {goal: inspect, progress: []}\n")
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    (tmp_path / "huge.txt").write_text("line 1\nline 2\nline 3\nline 4\nline 5", encoding="utf-8")
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )
    packets = []

    def generate(packet):
        packets.append(packet)
        if len(packets) == 1:
            return {
                "content": '{"state_patch":{"progress":["reading"]},"tool_calls":[{"tool_name":"read_file","args":{"path":"huge.txt"}}]}'
            }
        return {"content": '{"state_patch":{},"tool_calls":[]}'}

    config = OperatorConfig()
    gen_ctx_patch = lambda **_kwargs: (
        config,
        {},
        SimpleNamespace(generate_state_packet=generate),
        {},
    )
    monkeypatch.setattr(cli_state_step, "resolve_runtime_generation_context", gen_ctx_patch)
    monkeypatch.setattr(cli_state_input, "resolve_runtime_generation_context", gen_ctx_patch)
    monkeypatch.setattr(
        cli_state_input,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    # Step 1: infer
    cli_session_commands.run_step(session_path=str(session))
    out1 = capsys.readouterr().out
    session.write_text(session.read_text() + out1)

    # Step 2: batch execution
    cli_session_commands.run_step(session_path=str(session))
    out2 = capsys.readouterr().out
    assert "line 1" in out2
    session.write_text(session.read_text() + out2)

    # Operator truncates the result in session.md
    transcript_before_truncation = session.read_text()
    assert "line 5" in transcript_before_truncation
    truncated_transcript = transcript_before_truncation.replace(
        "line 5", "[TRUNCATED AFTER LINE 4]"
    )
    session.write_text(truncated_transcript)

    # Step 3: next infer
    cli_session_commands.run_step(session_path=str(session))
    _out3 = capsys.readouterr().out

    # Verify inference packet received operator's truncated result
    step3_packet = packets[-1]
    outcome = step3_packet["observation"]["tool_outcomes"][0]
    assert outcome["status"] == "completed"
    outcome_content = outcome["result"][0]["content"]
    assert "[TRUNCATED AFTER LINE 4]" in outcome_content
    assert "line 5" not in outcome_content

    # Verify durable history in events.jsonl still retains untruncated result
    records = read_log(str(events_path))
    tool_results = [r for r in records if r.get("kind") == "state_tool_result"]
    assert len(tool_results) == 1
    assert "line 5" in tool_results[0]["result"][0]["content"]


def test_state_step_cli_deleted_tool_result_in_transcript_is_not_resurrected(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    events_path.touch()
    session.write_text("## TOAS:STATE/1\n\nstate: {goal: inspect, progress: []}\n")
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    (tmp_path / "data.txt").write_text("some data", encoding="utf-8")
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )
    packets = []

    def generate(packet):
        packets.append(packet)
        if len(packets) == 1:
            return {
                "content": '{"state_patch":{"progress":["reading"]},"tool_calls":[{"tool_name":"read_file","args":{"path":"data.txt"}}]}'
            }
        return {"content": '{"state_patch":{},"tool_calls":[]}'}

    config = SimpleNamespace(shell=SimpleNamespace(assistant_timeout_s=5))
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (config, {}, SimpleNamespace(generate_state_packet=generate), {}),
    )

    # Step 1: infer
    cli_session_commands.run_step(session_path=str(session))
    out1 = capsys.readouterr().out
    session.write_text(session.read_text() + out1)

    # Step 2: batch execution
    cli_session_commands.run_step(session_path=str(session))
    out2 = capsys.readouterr().out
    assert "some data" in out2
    session.write_text(session.read_text() + out2)

    # Operator deletes the batch execution result from session.md completely
    session.write_text(session.read_text().split("## TOAS:USER")[0])

    # Step 3: next infer
    cli_session_commands.run_step(session_path=str(session))
    _out3 = capsys.readouterr().out

    # Verify inference packet has empty tool_outcomes (no resurrection from events.jsonl)
    step3_packet = packets[-1]
    assert step3_packet["observation"]["tool_outcomes"] == []


def test_user_turn_after_state_is_inferred_directly_when_frontier_is_non_executable(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    events_path.touch()
    session.write_text(
        "## TOAS:STATE/1\n\nstate: {goal: inspect, progress: []}\n\n"
        "## TOAS:USER\n\nRead the project manifest.\n"
    )
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(cli_state_step, "read_log", lambda _path: [])
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )
    packets = []

    def generate(packet):
        packets.append(packet)
        return {"content": '{"state_patch":{"goal":"updated by model"},"tool_calls":[]}'}

    config = SimpleNamespace(shell=SimpleNamespace(assistant_timeout_s=5))
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (config, {}, SimpleNamespace(generate_state_packet=generate), {}),
    )
    monkeypatch.setattr(
        cli_state_step,
        "resolve_state_input_turns",
        lambda **kwargs: (
            kwargs["files"].normalized_transcript,
            kwargs.get("input_turns", []),
            [],
            False,
        ),
    )

    initial_text = session.read_text()
    cli_session_commands.run_step(session_path=str(session))
    assert session.read_text() == initial_text  # disk unmodified

    out = capsys.readouterr().out
    combined = initial_text + out
    accepted = parse_state_turn(combined)
    assert accepted["state"] == {"goal": "updated by model", "progress": []}
    assert accepted.get("observation") is None
    assert "## TOAS:USER\n\nRead the project manifest." in combined

    assert packets[0]["observation"]["user_inputs"] == [{"content": "Read the project manifest."}]


def test_latest_control_intent_uses_normal_frontier_and_embeds_result(monkeypatch, tmp_path):
    from toas.runtime import step_runtime
    from toas.transcript import parse_transcript

    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    events_path.touch()
    transcript = (
        "## TOAS:STATE/1\n\nstate: {goal: inspect}\n\n"
        "## TOAS:USER\n\n/help\n\n"
        "## TOAS:CONTROL\n\n/pwd\n"
    )
    session.write_text(transcript)
    _ = parse_state_turn(transcript)
    calls = []

    def resolve_frontier(transcript, _log, **_kwargs):
        frontier = parse_transcript(transcript)[-1]
        calls.append((transcript, frontier["role"]))
        return [
            make_result_node(
                f"result from {frontier['role']}",
                origin_role=frontier["role"],
                origin_kind="slash_command",
            )
        ], []

    deps = SimpleNamespace(
        step_fn=resolve_frontier,
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(
        cli_state_input,
        "build_runtime_context",
        lambda **_kwargs: {
            "head_id": None,
            "lineage": [],
            "log": [],
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
            "bind_index": 0,
        },
    )
    monkeypatch.setattr(
        cli_state_input,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (object(), {}, SimpleNamespace(generate=lambda _messages: None), {}),
    )
    monkeypatch.setattr(step_runtime, "frontier_has_callable_intent", lambda **_kwargs: True)
    monkeypatch.setattr(cli_state_input, "persist_step_outputs", lambda *_args, **_kwargs: "")

    updated, resolved_input_turns, _events, intent_resolved = (
        cli_state_input.resolve_state_input_turns(
            deps=deps,
            files=StateSessionFiles(events_path, session, transcript, "\n"),
        )
    )

    assert intent_resolved is True
    assert [role for _text, role in calls] == ["control"]
    assert "## TOAS:STATE/1" in calls[0][0]
    turns = resolved_input_turns
    assert len(turns) == 3
    assert turns[0]["role"] == "user" and turns[0]["content"] == "/help"
    assert turns[1]["role"] == "control" and turns[1]["content"] == "/pwd"
    assert turns[2]["role"] == "control" and "result from control" in turns[2]["content"]
    assert session.read_text() == transcript  # session file on disk is not mutated
    assert "## TOAS:USER\n\n/help\n\n## TOAS:CONTROL" in updated
    assert "## TOAS:CONTROL\n\n/pwd\n\n## TOAS:CONTROL\n\n### RESULT" in updated


def test_resolved_user_intent_does_not_reexecute_on_subsequent_step(monkeypatch, tmp_path):
    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    events_path.touch()
    transcript = (
        "## TOAS:STATE/1\n\nstate: {goal: inspect}\n\n"
        "## TOAS:USER\n\n$ cat AGENTS.md\n\n"
        "## TOAS:USER\n\n### RESULT\n\n[OK] shell: exit=0\nstdout:\nnotes\n"
    )
    session.write_text(transcript)
    _ = parse_state_turn(transcript)

    def unexpected_step(*_args, **_kwargs):

        raise AssertionError("already resolved user command must not re-execute")

    deps = SimpleNamespace(
        step_fn=unexpected_step,
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(
        cli_state_input,
        "build_runtime_context",
        lambda **_kwargs: {
            "head_id": None,
            "lineage": [],
            "log": [],
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )
    monkeypatch.setattr(
        cli_state_input,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (
            OperatorConfig(),
            {},
            SimpleNamespace(generate=lambda _messages: None),
            {},
        ),
    )

    updated, resolved_input_turns, _events, intent_resolved = (
        cli_state_input.resolve_state_input_turns(
            deps=deps,
            files=StateSessionFiles(events_path, session, transcript, "\n"),
        )
    )

    assert intent_resolved is False
    assert updated == transcript
    assert len(resolved_input_turns) == 2


def test_plain_user_observation_does_not_enter_conversation_step_runtime(monkeypatch, tmp_path):
    from toas.runtime import step_runtime

    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    events_path.touch()
    transcript = (
        "## TOAS:STATE/1\n\nstate: {goal: inspect}\n\n## TOAS:USER\n\nRead the project manifest.\n"
    )
    session.write_text(transcript)
    config = object()
    monkeypatch.setattr(
        cli_state_input,
        "build_runtime_context",
        lambda **_kwargs: {"head_id": None, "lineage": [], "log": []},
    )
    monkeypatch.setattr(
        cli_state_input,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (config, {}, SimpleNamespace(generate=lambda _messages: None), {}),
    )
    monkeypatch.setattr(
        cli_state_input,
        "build_step_kwargs",
        lambda **_kwargs: {},
    )
    monkeypatch.setattr(step_runtime, "frontier_has_callable_intent", lambda **_kwargs: False)

    def unexpected_conversation_step(*_args, **_kwargs):
        raise AssertionError("plain state observation must not enter conversation inference")

    deps = SimpleNamespace(step_fn=unexpected_conversation_step)
    _updated, _resolved_inputs, _events, intent_resolved = (
        cli_state_input.resolve_state_input_turns(
            deps=deps,
            files=StateSessionFiles(events_path, session, transcript, "\n"),
        )
    )

    assert intent_resolved is False


@pytest.mark.parametrize(
    "payload, expected_status",
    [
        ({"ok": True}, "completed"),
        (None, "completed"),
        ({"ok": False, "summary": "denied"}, "failed"),
        ({"ok": False, "outcome": "cancelled"}, "cancelled"),
        ({"ok": False, "outcome": "indeterminate"}, "indeterminate"),
    ],
)
def test_state_diff_step_executes_pending_plan_through_existing_capability_adapter(
    monkeypatch, tmp_path, payload, expected_status
):
    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_snapshot",
                "transition_id": "st0",
                "state": {"goal": "inspect", "progress": []},
            },
            {
                "kind": "state_transition",
                "transition_id": "st1",
                "status": "pending",
                "tool_calls": [{"tool_name": "echo", "args": {"text": "go"}}],
            },
        ],
    )
    deps = SimpleNamespace(apply_newline_style=lambda text, _newline: text)
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: pytest.fail("pending batch execution must not resolve model credentials"),
    )
    from toas import step as step_mod

    calls = []
    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _working: {})
    monkeypatch.setattr(step_mod, "resolve_effective_shell_allowed", lambda *_args: ("echo",))
    monkeypatch.setattr(
        step_mod,
        "_execute_plan",
        lambda plan, **kwargs: calls.append((plan, kwargs)) or [{"payload": payload}],
    )
    cli_state_step.run_state_step(
        StateStepRequest(
            deps=deps,
            files=StateSessionFiles(
                events_path,
                session,
                "## TOAS:STATE-DIFF/1\n\n```yaml\nstate_patch:\n  progress:\n    - read\nobservation: run\n```\n",
                "\n",
            ),
            events=[],
        )
    )
    assert calls[0][0] == [{"tool_name": "echo", "args": {"text": "go"}}]
    assert calls[0][1]["shell_allowed_commands"] == ("echo",)
    assert read_log(str(events_path))[-1]["status"] == expected_status


def test_state_diff_requires_a_prior_accepted_snapshot(tmp_path):
    events_path = tmp_path / "events.jsonl"
    with pytest.raises(ValueError, match="no earlier accepted state snapshot"):
        cli_state_step.run_state_step(
            StateStepRequest(
                deps=SimpleNamespace(),
                files=StateSessionFiles(
                    events_path,
                    tmp_path / "session.md",
                    "## TOAS:STATE-DIFF/1\n\n```yaml\nstate_patch: {}\n```\n",
                    "\n",
                ),
                events=[],
            )
        )


def test_render_state_template_emits_yaml_and_markdown():
    out_md = render_state_template("swe_v1", format="markdown")
    assert out_md.startswith("## TOAS:STATE/1\n\n```yaml\n")
    parsed_md = parse_state_turn(out_md)
    assert parsed_md["state"]["goal"] == ""
    assert "protocol" in parsed_md

    out_yaml = render_state_template("swe_v1", format="yaml")
    assert out_yaml.startswith("## TOAS:STATE/1\n\nprotocol:\n  handle: toas.state-step/1")
    parsed_yaml = parse_state_turn(out_yaml)
    assert parsed_yaml["state"]["goal"] == ""
    assert "protocol" in parsed_yaml
    assert parsed_yaml["protocol"]["handle"] == "toas.state-step/1"


def test_state_step_progresses_ordinal_and_preserves_unfolding_history(monkeypatch, tmp_path):
    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    initial_transcript = "## TOAS:STATE/1\n\nstate:\n  goal: check tasks\n  progress: []\n"
    session.write_text(initial_transcript)
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_snapshot",
                "transition_id": "st0",
                "state": {"goal": "check tasks", "progress": []},
            },
        ],
    )
    (tmp_path / "task.txt").write_text("task content", encoding="utf-8")

    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(cli_state_step, "read_log", lambda _path: read_log(str(events_path)))
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    call_count = 0

    def generate(packet):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return {
                "content": json.dumps(
                    {
                        "state_patch": {"progress": ["found task"]},
                        "tool_calls": [{"tool_name": "read_file", "args": {"path": "task.txt"}}],
                    }
                )
            }
        return {
            "content": json.dumps(
                {
                    "state_patch": {"progress": ["found task", "read task"]},
                    "tool_calls": [],
                }
            )
        }

    config = OperatorConfig()
    gen_ctx_patch = lambda **_kwargs: (
        config,
        {},
        SimpleNamespace(generate_state_packet=generate),
        {},
    )
    monkeypatch.setattr(cli_state_step, "resolve_runtime_generation_context", gen_ctx_patch)
    monkeypatch.setattr(cli_state_input, "resolve_runtime_generation_context", gen_ctx_patch)
    monkeypatch.setattr(
        cli_state_input,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    from toas import step as step_mod

    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _working: {})
    monkeypatch.setattr(step_mod, "resolve_effective_shell_allowed", lambda *_args: ())

    deltas = []

    # Step 1: Infer -> streams STATE/2; disk is not mutated
    cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
    assert session.read_text() == initial_transcript  # disk is not mutated
    assert any("## TOAS:STATE/2" in d for d in deltas)
    session.write_text(session.read_text() + deltas[-1])  # editor sink applies delta to buffer
    session_after_step1 = session.read_text()
    assert "## TOAS:STATE/1" in session_after_step1
    assert "## TOAS:STATE/2" in session_after_step1
    assert "pending_tools:" in session_after_step1
    assert "read_file" in session_after_step1
    assert "observation:" not in session_after_step1

    # Step 2: Execute batch -> streams result block without rewriting STATE/2; disk is not mutated
    before_step2 = session.read_text()
    cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
    assert session.read_text() == before_step2  # disk is not mutated
    assert any("### RESULT" in d for d in deltas)
    session.write_text(session.read_text() + deltas[-1])  # editor sink applies delta to buffer
    session_after_step2 = session.read_text()
    assert "## TOAS:STATE/1" in session_after_step2
    assert "## TOAS:STATE/2" in session_after_step2
    assert "## TOAS:USER\n\n### RESULT" in session_after_step2
    assert "task content" in session_after_step2

    # Step 3: Infer next -> streams STATE/3 while keeping RESULT block intact; disk is not mutated
    before_step3 = session.read_text()
    cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
    assert session.read_text() == before_step3  # disk is not mutated
    assert any("## TOAS:STATE/3" in d for d in deltas)
    session.write_text(session.read_text() + deltas[-1])  # editor sink applies delta to buffer
    session_after_step3 = session.read_text()
    assert "## TOAS:STATE/1" in session_after_step3
    assert "## TOAS:STATE/2" in session_after_step3
    assert "## TOAS:USER\n\n### RESULT" in session_after_step3
    assert "task content" in session_after_step3
    assert "## TOAS:STATE/3" in session_after_step3
    parsed3 = parse_state_turn(session_after_step3)
    assert parsed3["state_number"] == 3
    assert parsed3["state"]["progress"] == ["found task", "read task"]


def test_state_step_materializes_state_turns_and_participates_in_heads_and_project_transcript(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    session.write_text(
        "## TOAS:USER\n\nHello there\n\n"
        "## TOAS:STATE/1\n\nstate:\n  goal: research\n  progress: []\n"
    )
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        resolve_session_path=lambda _events: session,
        read_text_preserve_newlines=lambda path: path.read_text() if path.exists() else "",
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    def generate(packet):
        return {
            "content": json.dumps(
                {
                    "state_patch": {"progress": ["reading"]},
                    "tool_calls": [],
                }
            )
        }

    config = SimpleNamespace(shell=SimpleNamespace(assistant_timeout_s=5))
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (config, {}, SimpleNamespace(generate_state_packet=generate), {}),
    )

    cli_session_commands.run_step(session_path=str(session))
    out = capsys.readouterr().out
    session.write_text(session.read_text() + "\n\n" + out)

    records = read_log(str(events_path))
    message_events = [r for r in records if "role" in r]
    assert len(message_events) == 3
    assert message_events[0]["id"].startswith("m_")
    assert message_events[0]["role"] == "user"
    assert message_events[0]["parent"] is None
    assert message_events[0]["content"] == "Hello there"

    assert message_events[1]["id"].startswith("m_")
    assert message_events[1]["role"] == "state"
    assert message_events[1]["parent"] == message_events[0]["id"]

    assert message_events[2]["id"].startswith("m_")
    assert message_events[2]["role"] == "state"
    assert message_events[2]["parent"] == message_events[1]["id"]

    from toas.graph import list_heads, project_transcript

    heads = list_heads(records)
    assert len(heads) == 1
    assert heads[0]["id"] == message_events[2]["id"]

    projected = project_transcript(records, head_id=message_events[2]["id"])
    assert "## TOAS:USER\n\nHello there" in projected
    assert "## TOAS:STATE/1" in projected
    assert "## TOAS:STATE/2" in projected

    from toas.graph_message_edges import project_llm_input_from_messages

    llm_input = project_llm_input_from_messages(message_events)
    # State turns are excluded from conversational LLM inputs
    assert [m["role"] for m in llm_input] == ["user"]
    assert llm_input[0]["content"] == "Hello there"


def test_state_diff_resolves_base_snapshot_from_branch_lineage(monkeypatch, tmp_path):
    from toas.graph import append_state_step_records, write_message_events

    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    # Pre-populate DAG in events.jsonl:
    # Root n1 (user)
    # Branch A: n2 (state, goal: A, count: 1)
    # Branch B: n3 (state, goal: B, count: 10) diverging from n1
    write_message_events(
        str(events_path),
        [
            {"id": "n1", "parent": None, "role": "user", "content": "start"},
            {
                "id": "n2",
                "parent": "n1",
                "role": "state",
                "content": "state: {goal: A, count: 1}",
                "metadata": {"marker": "TOAS:STATE/1"},
            },
            {
                "id": "n3",
                "parent": "n1",
                "role": "state",
                "content": "state: {goal: B, count: 10}",
                "metadata": {"marker": "TOAS:STATE/1"},
            },
        ],
    )
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_snapshot",
                "transition_id": "st_a",
                "state": {"goal": "A", "count": 1},
                "message_id": "n2",
            },
            {
                "kind": "state_snapshot",
                "transition_id": "st_b",
                "state": {"goal": "B", "count": 10},
                "message_id": "n3",
            },
        ],
    )

    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:STATE/1\n\nstate: {goal: A, count: 1}\n\n"
        "## TOAS:STATE-DIFF/2\n\nstate_patch:\n  count: 2\n"
    )
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        resolve_session_path=lambda _events: session,
        read_text_preserve_newlines=lambda path: path.read_text() if path.exists() else "",
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    captured_packet = {}

    def generate(packet):
        captured_packet.update(packet)
        return {"content": json.dumps({"state_patch": {}, "tool_calls": []})}

    config = SimpleNamespace(shell=SimpleNamespace(assistant_timeout_s=5))
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (config, {}, SimpleNamespace(generate_state_packet=generate), {}),
    )

    cli_session_commands.run_step(session_path=str(session))

    # Base snapshot was resolved from Branch A (n2: {"goal": "A", "count": 1}), NOT Branch B (n3: {"goal": "B", "count": 10})
    assert captured_packet["state"] == {"goal": "A", "count": 2}


def test_state_branching_from_prior_state_creates_dag_branch_without_mutation(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    events_path = tmp_path / "events.jsonl"
    session.write_text(
        "## TOAS:USER\n\nstart\n\n## TOAS:STATE/1\n\nstate:\n  goal: original\n  progress: []\n"
    )
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        resolve_session_path=lambda _events: session,
        read_text_preserve_newlines=lambda path: path.read_text() if path.exists() else "",
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    call_index = 0

    def generate(packet):
        nonlocal call_index
        call_index += 1
        goal = packet["state"]["goal"]
        return {
            "content": json.dumps({"state_patch": {"progress": [f"step_{goal}"]}, "tool_calls": []})
        }

    config = SimpleNamespace(shell=SimpleNamespace(assistant_timeout_s=5))
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (config, {}, SimpleNamespace(generate_state_packet=generate), {}),
    )

    # Step 1 on Branch A
    cli_session_commands.run_step(session_path=str(session))
    out1 = capsys.readouterr().out
    session.write_text(session.read_text() + "\n\n" + out1)

    from toas.graph import list_heads, project_transcript

    heads1 = list_heads(read_log(str(events_path)))
    assert len(heads1) == 1
    branch_a_head = heads1[0]["id"]

    # Now simulate user editing session.md back to STATE/1 with an alternative goal:
    session.write_text(
        "## TOAS:USER\n\nstart\n\n## TOAS:STATE/1\n\nstate:\n  goal: alternative\n  progress: []\n"
    )

    # Step 2 on Branch B
    cli_session_commands.run_step(session_path=str(session))
    out2 = capsys.readouterr().out
    session.write_text(session.read_text() + "\n\n" + out2)

    records = read_log(str(events_path))
    heads2 = list_heads(records)
    assert len(heads2) == 2
    head_ids = {h["id"] for h in heads2}
    assert branch_a_head in head_ids
    branch_b_head = (head_ids - {branch_a_head}).pop()

    # Project Branch A: intact and unchanged
    proj_a = project_transcript(records, head_id=branch_a_head)
    assert "goal: original" in proj_a
    assert "step_original" in proj_a

    # Project Branch B: has alternative branch content
    proj_b = project_transcript(records, head_id=branch_b_head)
    assert "goal: alternative" in proj_b
    assert "step_alternative" in proj_b


def test_state_step_cli_renders_failed_tool_with_name_and_detail(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    session.write_text("## TOAS:STATE/1\n\nstate:\n  goal: inspect\n  progress: []\n")
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )
    config = SimpleNamespace(shell=SimpleNamespace(assistant_timeout_s=5))
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (
            config,
            {},
            SimpleNamespace(
                generate_state_packet=lambda _p: {
                    "content": json.dumps(
                        {
                            "state_patch": {"progress": ["inspecting"]},
                            "tool_calls": [
                                {"tool_name": "get_structure", "args": {"path": str(tmp_path)}}
                            ],
                        }
                    )
                }
            ),
            {},
        ),
    )

    bad_py = tmp_path / "broken.py"
    bad_py.write_text("def syntax_err(\n", encoding="utf-8")

    # Step 1: infer
    cli_session_commands.run_step(session_path=str(session))
    out1 = capsys.readouterr().out
    session.write_text(session.read_text() + out1)

    # Step 2: batch execution
    cli_session_commands.run_step(session_path=str(session))
    out2 = capsys.readouterr().out
    assert "[FAILED] tool 0 (get_structure):" in out2
    assert "broken.py" in out2


def test_state_step_cli_renders_partial_success_with_failure_lines(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    session.write_text("## TOAS:STATE/1\n\nstate:\n  goal: inspect\n  progress: []\n")
    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )
    config = SimpleNamespace(shell=SimpleNamespace(assistant_timeout_s=5))
    good_file = tmp_path / "good.txt"
    good_file.write_text("good content", encoding="utf-8")
    bad_py = tmp_path / "broken.py"
    bad_py.write_text("def syntax_err(\n", encoding="utf-8")

    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (
            config,
            {},
            SimpleNamespace(
                generate_state_packet=lambda _p: {
                    "content": json.dumps(
                        {
                            "state_patch": {"progress": ["inspecting"]},
                            "tool_calls": [
                                {"tool_name": "read_file", "args": {"path": "good.txt"}},
                                {"tool_name": "get_structure", "args": {"path": str(tmp_path)}},
                            ],
                        }
                    )
                }
            ),
            {},
        ),
    )

    # Step 1: infer
    cli_session_commands.run_step(session_path=str(session))
    out1 = capsys.readouterr().out
    session.write_text(session.read_text() + out1)

    # Step 2: batch execution
    cli_session_commands.run_step(session_path=str(session))
    out2 = capsys.readouterr().out
    assert "good content" in out2
    assert "[FAILED] tool 1 (get_structure):" in out2
    assert "broken.py" in out2


def test_state_input_resolution_no_inputs_and_callable_without_results(monkeypatch, tmp_path):
    events = tmp_path / "events.jsonl"
    events.touch()
    deps = SimpleNamespace(step_fn=lambda *_args, **_kwargs: ([], []))
    files = StateSessionFiles(
        events, tmp_path / "session.md", "## TOAS:STATE/1\n\nstate: {}\n", "\n"
    )
    empty = cli_state_input.resolve_state_input_turns(
        deps=deps,
        files=files,
        prefix_turns=[],
        state_turn={},
        input_turns=[],
    )
    assert empty[1:] == ([], [], False)
    monkeypatch.setattr(
        cli_state_input,
        "build_runtime_context",
        lambda **_kwargs: {
            "events": [],
            "log": [],
            "head_id": None,
            "lineage": [],
        },
    )
    monkeypatch.setattr(
        cli_state_input,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (object(), {}, object(), {}),
    )
    monkeypatch.setattr(cli_state_input, "build_step_kwargs", lambda **_kwargs: {})
    from toas.runtime import step_runtime

    monkeypatch.setattr(step_runtime, "frontier_has_callable_intent", lambda **_kwargs: True)
    resolved = cli_state_input.resolve_state_input_turns(
        deps=deps,
        files=files,
        prefix_turns=[],
        state_turn={},
        input_turns=[{"role": "user", "content": "read the file"}],
    )
    assert resolved[1] == [{"role": "user", "content": "read the file"}]
    assert resolved[3] is True


def test_state_cli_execute_batch_without_result_nodes_uses_status_fallback(
    monkeypatch, tmp_path, capsys
):
    from toas.runtime import state_step
    from toas.transcript import parse_transcript

    events = tmp_path / "events.jsonl"
    events.touch()
    transcript = "## TOAS:STATE/1\n\nstate: {goal: inspect}"
    turns = parse_transcript(transcript)
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
            "log": [],
            "head_id": None,
            "lineage": [],
        },
    )
    monkeypatch.setattr(
        state_step,
        "step_state",
        lambda **_kwargs: {
            "phase": "execute_batch",
            "outcomes": [],
            "status": "completed",
        },
    )
    cli_state_step.run_state_step(
        StateStepRequest(
            deps=SimpleNamespace(),
            files=StateSessionFiles(events, tmp_path / "session.md", transcript, "\n"),
            events=[],
        ),
        StateTurnHints(turns=turns, state_index=0, parsed_turn=parse_state_turn(turns[0])),
    )
    assert "[COMPLETED] batch execution completed" in capsys.readouterr().out


def test_conventional_step_preview_request_and_response(monkeypatch, tmp_path, capsys):
    import json

    from toas.runtime.step_generation_runtime import GenerationOutcome, GenerationRunner

    monkeypatch.chdir(tmp_path)
    session = tmp_path / "session.md"
    session.write_text("## TOAS:USER\n\nhello", encoding="utf-8")
    events = tmp_path / "events.jsonl"

    cli_session_commands.run_step(session_path=str(session), preview=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["phase"] == "infer"
    assert payload["messages"][-1]["content"] == "hello"
    assert not events.exists() or events.read_text(encoding="utf-8") == ""

    cli_session_commands.run_step(
        session_path=str(session),
        preview=True,
        preview_request_pretty=True,
        preview_response=True,
        generate_override=lambda _working: {"role": "assistant", "content": "previewed reply"},
    )
    out = capsys.readouterr().out
    assert '"phase": "infer"' in out
    assert "previewed reply" in out

    # Cover preview_response without generate_override and native_tool_advertisement passthrough.
    orig_prepare = GenerationRunner.prepare_request

    def _prepare_with_tools(self, working):
        plan = orig_prepare(self, working)
        return SimpleNamespace(
            **{
                **plan.__dict__,
                "native_tool_advertisement": {"request_fields": {"tools": []}},
            }
        )

    monkeypatch.setattr(GenerationRunner, "prepare_request", _prepare_with_tools)
    monkeypatch.setattr(
        GenerationRunner,
        "execute_with_retry",
        lambda _self, _plan, *, record_failures: GenerationOutcome(
            node={"role": "assistant", "content": "runner preview reply"}, attempt=1, max_attempts=1
        ),
    )
    cli_session_commands.run_step(session_path=str(session), preview=True, preview_response=True)
    out2 = capsys.readouterr().out
    assert '"native_tool_advertisement"' in out2
    assert "runner preview reply" in out2

    # Non-inference frontier (operator command) reports no_inference without mutating history.
    session.write_text("## TOAS:USER\n\n/shell list\n", encoding="utf-8")
    cli_session_commands.run_step(session_path=str(session), preview=True)
    no_inf = json.loads(capsys.readouterr().out)
    assert no_inf["phase"] == "no_inference"
    assert not events.exists() or events.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize(
    ("frontier", "preview_options"),
    [
        ("## TOAS:USER\n\n$ touch preview-marker\n", {"preview": True}),
        ("## TOAS:CONTROL\n\n$ touch preview-marker\n", {"preview_response": True}),
        (
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- operation: write_file\n  arguments: {path: preview-marker, content: test}\n"
            "```\n",
            {"preview": True, "preview_request_pretty": True},
        ),
        (
            "## TOAS:USER\n\n/compact\n$ touch preview-marker\n",
            {"preview_response": True},
        ),
        ("## TOAS:USER\n\n/unknown-preview-command\n", {"preview": True}),
    ],
)
def test_ordinary_preview_skips_pending_actions(
    monkeypatch, tmp_path, capsys, frontier, preview_options
):
    monkeypatch.chdir(tmp_path)
    session = tmp_path / "session.md"
    session.write_text(frontier, encoding="utf-8")

    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=lambda _working: pytest.fail("action preview reached model generation"),
        **preview_options,
    )

    assert json.loads(capsys.readouterr().out) == {
        "phase": "no_inference",
        "status": "frontier_did_not_reach_model_inference",
    }
    assert not (tmp_path / "preview-marker").exists()
    assert not (tmp_path / ".toas" / "events.jsonl").exists()
    assert session.read_text(encoding="utf-8") == frontier


def test_ordinary_preview_preserves_generation_for_compact(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    session = tmp_path / "session.md"
    authored = "## TOAS:USER\n\nEarlier context\n\n## TOAS:USER\n\n/compact\n"
    session.write_text(authored, encoding="utf-8")

    def generate(working):
        assert "Earlier context" in working[-2]["content"]
        assert "/compact" not in working[-1]["content"]
        return {"role": "assistant", "content": "previewed handoff"}

    cli_session_commands.run_step(
        session_path=str(session),
        preview=True,
        preview_response=True,
        generate_override=generate,
    )

    out = capsys.readouterr().out
    assert '"phase": "infer"' in out
    assert "Earlier context" in out
    assert "previewed handoff" in out
    assert not (tmp_path / ".toas" / "events.jsonl").exists()
    assert session.read_text(encoding="utf-8") == authored


def test_ordinary_preview_response_does_not_journal_model_failure(monkeypatch, tmp_path):
    from toas.llm import PermanentGenerationError
    from toas.runtime.step_generation_runtime import GenerationRunner

    monkeypatch.chdir(tmp_path)
    session = tmp_path / "session.md"
    authored = "## TOAS:USER\n\nInspect a model response.\n"
    session.write_text(authored, encoding="utf-8")

    def fail(_self, _plan):
        raise PermanentGenerationError("fixture failure")

    monkeypatch.setattr(GenerationRunner, "_call_model_once", fail)
    with pytest.raises(SystemExit, match="fixture failure"):
        cli_session_commands.run_step(session_path=str(session), preview_response=True)

    assert not (tmp_path / ".toas" / "events.jsonl").exists()
    assert session.read_text(encoding="utf-8") == authored


def test_state_preview_skips_result_turns_and_refuses_unresolved_intent(
    monkeypatch, tmp_path, capsys
):
    from toas.runtime import step_runtime

    state_turn = {"role": "state", "marker": "## TOAS:STATE/1", "content": "state: {}"}
    turns = [
        state_turn,
        {"role": "user", "content": "### RESULT\n\nold result"},
        {"role": "user", "content": "prose with attached result"},
        {"role": "user", "content": "### RESULT\n\nnew result"},
        {"role": "user", "content": "$ echo maybe"},
    ]
    monkeypatch.setattr(step_runtime, "frontier_has_callable_intent", lambda **_kwargs: True)
    cli_state_step.run_state_step(
        StateStepRequest(
            deps=SimpleNamespace(),
            files=StateSessionFiles(tmp_path / "events.jsonl", tmp_path / "session.md", "", "\n"),
            events=[],
            preview=PreviewOptions(preview=True),
        ),
        StateTurnHints(
            turns=turns,
            state_index=0,
            parsed_turn={"turn_type": "state", "state": {}, "observation": None},
        ),
    )
    assert '"phase": "resolve_user_intent"' in capsys.readouterr().out


@pytest.mark.parametrize("next_turn", ["adopted_output", "new_run", "reexposed_run", "observation"])
def test_only_active_state_user_turn_can_select_run(monkeypatch, tmp_path, capsys, next_turn):
    monkeypatch.chdir(tmp_path)
    session = tmp_path / "session.md"
    counter = tmp_path / "counter.txt"
    events = tmp_path / ".toas" / "events.jsonl"
    declaration = "\n## TOAS:USER\n\nShell policy: add set\n"
    run = "\n## TOAS:USER\n\n/run\n"
    original = (
        "## TOAS:STATE/1\n\nstate: {goal: replay}\npending_tools:\n"
        '- tool_name: shell\n  args: {command: "echo probe >> counter.txt"}\n'
        "\n## TOAS:USER\n\n/shell add set\n" + declaration + "\n/run\n"
    )
    session.write_text(original)
    cli_session_commands.run_step(session_path=str(session))
    results = capsys.readouterr().out
    assert counter.read_text().splitlines() == ["probe"]
    assert "### RESULT" in results

    # The original replay had an adopted declaration between /run and output.
    transcript = original + declaration + results
    if next_turn == "new_run":
        transcript += run
    elif next_turn == "reexposed_run":
        transcript = original
    elif next_turn == "observation":
        transcript = original + "\n## TOAS:USER\n\nContinue from this observation.\n"
    session.write_text(transcript)
    prior_journal = events.read_bytes()
    runs = next_turn in {"new_run", "reexposed_run"}

    cli_session_commands.run_step(session_path=str(session), preview=True)
    phase = json.loads(capsys.readouterr().out)["phase"]
    assert phase == ("resolve_user_intent" if runs else "infer")
    assert events.read_bytes() == prior_journal
    assert counter.read_text().splitlines() == ["probe"]

    packets = []
    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=lambda packet: (
            packets.append(packet) or {"content": '{"state_patch": {}, "tool_calls": []}'}
        ),
    )
    assert len(packets) == int(not runs)
    assert counter.read_text().splitlines() == ["probe"] * (1 + int(runs))
    assert session.read_text() == transcript
    after = events.read_bytes()
    assert after.startswith(prior_journal)
    requests = [
        row["payload"]["command"]
        for line in after[len(prior_journal) :].splitlines()
        if (row := json.loads(line)).get("kind") == "command_request"
    ]
    assert requests == (["run"] if runs else [])


def test_state_user_shell_tail_after_result_heading_uses_ordinary_intent_lane(
    monkeypatch,
    tmp_path,
    capsys,
    python_command,
):
    monkeypatch.chdir(tmp_path)
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    ignored = python_command("raise RuntimeError('fenced command must stay inert')")
    command = python_command(
        "from pathlib import Path; Path('ran').write_text('once'); print('tail-ran')"
    )
    state = "## TOAS:STATE/3\n\nstate: {goal: inspect}\n"
    turn_body = (
        "### RESULT\n\n[OK] shell_script\n"
        "```text toas-output kind=stdout source=tool.shell_script potency=inert\n"
        f"$ {ignored}\n"
        "```\n\nNo crying about detached HEAD. We're in jj here.\n\n"
        f"$ {command}\n"
    )
    transcript = state + "\n## TOAS:USER\n\n" + turn_body
    session.write_text(transcript)

    cli_session_commands.run_step(session_path=str(session), preview=True)
    assert json.loads(capsys.readouterr().out)["phase"] == "resolve_user_intent"
    assert not (tmp_path / "ran").exists()
    assert not events_path.exists() or events_path.read_bytes() == b""

    cli_session_commands.run_step(session_path=str(session))
    output = capsys.readouterr().out
    assert "tail-ran" in output
    assert "fenced command must stay inert" not in output
    assert (tmp_path / "ran").read_text() == "once"
    assert session.read_text() == transcript
    records = read_log(str(events_path))
    assert any(
        row.get("role") == "user" and row.get("content") == turn_body.strip() for row in records
    )
    assert sum(row.get("kind") == "tool_result" for row in records) == 1

    session.write_text(transcript + output)
    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=lambda _packet: {"content": '{"state_patch": {}, "tool_calls": []}'},
    )
    assert "## TOAS:STATE/4" in capsys.readouterr().out
    assert sum(row.get("kind") == "tool_result" for row in read_log(str(events_path))) == 1


def test_state_user_command_durable_lineage_and_subsequent_inference(
    monkeypatch, tmp_path, capsys, python_command
):
    shell_command = python_command("print('active-feature')")
    import os
    from unittest.mock import patch

    from toas.graph import list_heads, message_lineage

    old_cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        session = tmp_path / "session.md"
        events_path = tmp_path / ".toas" / "events.jsonl"
        session.write_text(
            "## TOAS:STATE/1\n\n"
            "state:\n  goal: inspect repo\n  progress: []\n\n"
            "## TOAS:USER\n\n"
            "Note the current branch.\n\n"
            "## TOAS:USER\n\n"
            f"$ {shell_command}\n"
        )

        # Step 1: execute user command
        cli_session_commands.run_step(session_path=str(session))
        step1_out = capsys.readouterr().out
        assert "active-feature" in step1_out
        assert "### RESULT" in step1_out

        events1 = read_log(str(events_path))
        heads1 = list_heads(events1)
        assert len(heads1) == 1
        user_head_id = heads1[0]["id"]
        assert heads1[0]["role"] == "user"

        lineage1 = message_lineage(events1)
        assert len(lineage1) == 3
        assert lineage1[0]["role"] == "state"
        assert lineage1[1]["role"] == "user"
        assert lineage1[1]["content"] == "Note the current branch."
        assert lineage1[1]["parent"] == lineage1[0]["id"]
        assert lineage1[2]["role"] == "user"
        assert lineage1[2]["content"] == f"$ {shell_command}"
        assert lineage1[2]["parent"] == lineage1[1]["id"]
        assert lineage1[2]["id"] == user_head_id

        # Tool request and result records should be present and stitched
        tool_requests = [e for e in events1 if e.get("kind") == "tool_request"]
        tool_results = [e for e in events1 if e.get("kind") == "tool_result"]
        assert len(tool_requests) == 1
        assert len(tool_results) == 1

        # Now simulate session.md update with embedded result
        session.write_text(
            session.read_text()
            + "\n\n## TOAS:USER\n\n### RESULT\n\n[OK] shell: exit=0\nstdout:\n```text toas-output kind=stdout source=tool.shell potency=inert\nactive-feature\n```\n"
        )

        # Step 2: preview should be eligible for inference
        cli_session_commands.run_step(session_path=str(session), preview=True)
        preview_out = capsys.readouterr().out
        assert '"phase": "infer"' in preview_out
        preview_data = json.loads(preview_out)
        req_packet = json.loads(preview_data["request_messages"][0]["content"])
        # Both user inputs and embedded result enter the compound observation
        assert req_packet["observation"]["user_inputs"] == [
            {"content": "Note the current branch."},
            {"content": f"$ {shell_command}"},
        ]
        assert any(
            "active-feature" in node.get("content", "")
            for outcome in req_packet["observation"].get("tool_outcomes", [])
            for node in outcome.get("result", [])
        )

        # Step 3: full inference step advancing to STATE/2
        class MockRunner:
            def generate_state_packet(self, packet):
                return {
                    "content": json.dumps(
                        {
                            "state_patch": {"progress": ["identified active-feature"]},
                            "tool_calls": [],
                        }
                    )
                }

        from toas.config import OperatorConfig

        config = OperatorConfig()
        with patch.object(
            cli_state_step,
            "resolve_runtime_generation_context",
            return_value=(config, {}, MockRunner(), {}),
        ):
            cli_session_commands.run_step(session_path=str(session))

        step3_out = capsys.readouterr().out
        assert "## TOAS:STATE/2" in step3_out

        events2 = read_log(str(events_path))
        heads2 = list_heads(events2)
        assert len(heads2) == 1
        assert heads2[0]["role"] == "state"
        assert heads2[0]["metadata"].get("marker") == "## TOAS:STATE/2"
        lineage2 = message_lineage(events2)
        assert [m["role"] for m in lineage2] == ["state", "user", "user", "user", "state"]
        adopted_result = lineage2[-2]
        assert adopted_result["content"].startswith("### RESULT")
        assert adopted_result["parent"] == user_head_id
        assert heads2[0]["parent"] == adopted_result["id"]
    finally:
        os.chdir(old_cwd)


def test_state_turn_pending_tools_execute_at_frontier(
    monkeypatch, tmp_path, capsys, python_command
):
    shell_command = python_command("print('frontier-tool-executed')")
    monkeypatch.setattr(
        "toas.step.resolve_effective_shell_allowed",
        lambda *_args: ("glob:" + sys.executable.replace("\\", "/"),),
    )
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    session.write_text(
        "## TOAS:STATE/1\n\n"
        "state:\n  goal: run tools\n"
        "pending_tools:\n"
        "  - tool_name: shell\n"
        "    args:\n"
        f"      command: {json.dumps(shell_command)}\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.graph import read_log

    # Stepping on frontier state turn with pending_tools executes the batch
    cli.run_step(session_path=str(session))
    out = capsys.readouterr().out
    assert "frontier-tool-executed" in out

    records = read_log(str(events_path))
    results = [r for r in records if r.get("kind") == "state_tool_result"]
    assert len(results) == 1
    assert results[0]["status"] == "completed"


def test_state_pending_tool_uses_workspace_spill_config(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "toas.toml").write_text(
        "[spill]\nthreshold_lines = 20\npreview_lines = 10\n", encoding="utf-8"
    )
    (tmp_path / "data.txt").write_text(
        "\n".join(f"data line {number:03}" for number in range(1, 31)) + "\n",
        encoding="utf-8",
    )
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\n"
        "state:\n  goal: inspect\n"
        "pending_tools:\n"
        "  - tool_name: read_file\n"
        "    args:\n"
        "      path: data.txt\n",
        encoding="utf-8",
    )

    cli_session_commands.run_step(session_path=str(session))

    out = capsys.readouterr().out
    assert "Output exceeded threshold" in out
    assert "lines=1..10 of 30" in out
    assert "data line 010" in out
    assert "data line 011" not in out


def test_state_turn_tools_outside_frontier_do_not_execute(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    session.write_text(
        "## TOAS:STATE/1\n\n"
        "state:\n  goal: step 1\n"
        "pending_tools:\n"
        "  - tool_name: shell\n"
        "    args:\n"
        "      command: echo historical-tool\n\n"
        "## TOAS:USER\n\n### RESULT\n\n[COMPLETED] tool 0\n\n"
        "## TOAS:STATE/2\n\n"
        "state:\n  goal: step 2\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.graph import read_log

    class MockRunner:
        def generate_state_packet(self, packet):
            assert packet["state"]["goal"] == "step 2"
            return {"content": json.dumps({"state_patch": {"step": "done"}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        cli.run_step(session_path=str(session))

    out = capsys.readouterr().out
    # Historical tool in STATE/1 must NOT have executed
    assert "historical-tool" not in out
    assert "## TOAS:STATE/3" in out

    records = read_log(str(events_path))
    results = [r for r in records if r.get("kind") == "state_tool_result"]
    assert len(results) == 0


def test_state_turn_run_command_parity(monkeypatch, tmp_path, capsys, python_command):
    shell_command = python_command("print('run-parity-success')")
    monkeypatch.setattr(
        "toas.step.resolve_effective_shell_allowed",
        lambda *_args: ("glob:" + sys.executable.replace("\\", "/"),),
    )
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\n"
        "state:\n  goal: test run parity\n"
        "pending_tools:\n"
        "  - tool_name: shell\n"
        "    args:\n"
        f"      command: {json.dumps(shell_command)}\n\n"
        "## TOAS:USER\n\n"
        "/run\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli

    # Step 1: /run resolves pending_tools from STATE/1 and executes them
    cli.run_step(session_path=str(session))
    out1 = capsys.readouterr().out
    assert "run-parity-success" in out1
    assert "### RESULT" in out1
    session.write_text(session.read_text() + "\n\n" + out1)

    # Step 2: Next step infers STATE/2 incorporating the run result
    class MockRunner:
        def generate_state_packet(self, packet):
            obs = packet["observation"]
            assert any("run-parity-success" in str(x) for x in obs.get("tool_outcomes", []))
            return {"content": json.dumps({"state_patch": {"observed": True}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        cli.run_step(session_path=str(session))

    out2 = capsys.readouterr().out
    assert "## TOAS:STATE/2" in out2
    assert "observed: true" in out2


def test_state_turn_branching_seeds_snapshot_and_isolates_diff(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    session.write_text("## TOAS:STATE/1\n\nstate:\n  goal: branch-A\n  val: 10\n")
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.graph import list_heads, read_log

    call_count = 0

    def generate(packet):
        nonlocal call_count
        call_count += 1
        return {
            "content": json.dumps(
                {"state_patch": {"val": packet["state"]["val"] + 1}, "tool_calls": []}
            )
        }

    runner = SimpleNamespace(generate_state_packet=generate)
    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, runner, {}),
    ):
        # Step 1 on Branch A: infers STATE/2
        cli.run_step(session_path=str(session))
        out1 = capsys.readouterr().out
        session.write_text(session.read_text() + "\n\n" + out1)

    events1 = read_log(str(events_path))
    heads1 = list_heads(events1)
    assert len(heads1) == 1
    branch_a_head = heads1[0]["id"]

    # Now simulate user editing session.md back to an alternative STATE/1:
    session.write_text("## TOAS:STATE/1\n\nstate:\n  goal: branch-B\n  val: 100\n")
    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, runner, {}),
    ):
        # Step 2 on Branch B: infers STATE/2 from branch-B base
        cli.run_step(session_path=str(session))
        out2 = capsys.readouterr().out
        assert "val: 101" in out2
        session.write_text(session.read_text() + "\n\n" + out2)

    events2 = read_log(str(events_path))
    heads2 = list_heads(events2)
    assert len(heads2) == 2
    assert branch_a_head in {h["id"] for h in heads2}

    # Verify snapshots: both branch A's state and branch B's state have dedicated snapshots
    snapshots = [r for r in events2 if r.get("kind") == "state_snapshot"]
    branch_b_snapshots = [s for s in snapshots if s.get("state", {}).get("goal") == "branch-B"]
    assert len(branch_b_snapshots) >= 1
    seed_b = next(s for s in branch_b_snapshots if s.get("transition_id", "").startswith("seed_"))
    assert seed_b["state"]["val"] == 100

    # Now test a STATE-DIFF on Branch B: it must diff relative to Branch B's snapshot!
    session.write_text(
        "## TOAS:STATE/1\n\n"
        "state:\n  goal: branch-B\n  val: 100\n\n"
        "## TOAS:STATE-DIFF/2\n\n"
        "```yaml\n"
        "state_patch:\n"
        "  val: 200\n"
        "```\n"
    )
    captured = {}

    def generate_diff(packet):
        captured.update(packet)
        return {"content": json.dumps({"state_patch": {}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(
            OperatorConfig(),
            {},
            SimpleNamespace(generate_state_packet=generate_diff),
            {},
        ),
    ):
        cli.run_step(session_path=str(session))

    assert captured["state"]["goal"] == "branch-B"
    assert captured["state"]["val"] == 200


def test_state_proposal_overtake_and_cancellation(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    # Seed session with an inferred state turn that has a pending tool transition in events
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_snapshot",
                "transition_id": "st0",
                "state": {"goal": "test"},
                "message_id": "m1",
            },
            {
                "kind": "state_transition",
                "transition_id": "st1",
                "status": "pending",
                "tool_calls": [{"tool_name": "shell", "args": {"command": "echo stale-proposal"}}],
                "message_id": "m1",
            },
        ],
    )
    # Operator explicitly empties pending_tools in session.md
    session.write_text("## TOAS:STATE/1\n\nstate:\n  goal: test\npending_tools: []\n")
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.graph import read_log

    class MockRunner:
        def generate_state_packet(self, packet):
            return {"content": json.dumps({"state_patch": {"cancelled": True}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        cli.run_step(session_path=str(session))

    out = capsys.readouterr().out
    # Stale proposal must NOT have executed
    assert "stale-proposal" not in out
    assert "## TOAS:STATE/2" in out

    records = read_log(str(events_path))
    # The pending transition st1 was marked cancelled
    cancelled_records = [
        r
        for r in records
        if r.get("kind") == "state_transition"
        and r.get("transition_id") == "st1"
        and r.get("status") == "cancelled"
    ]
    assert len(cancelled_records) == 1


def test_state_intermediate_user_turn_edit_branches_dag(
    monkeypatch, tmp_path, capsys, python_command
):
    shell_command = python_command("print('turn-A')")
    second_shell_command = python_command("print('turn-B')")
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  goal: original\n\n"
        f"## TOAS:USER\n\n$ {shell_command}\n\n"
        "### RESULT\n\nturn-A\n\n"
        "## TOAS:STATE/2\n\nstate:\n  goal: advanced\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.graph import list_heads, read_log

    class MockRunner:
        def generate_state_packet(self, packet):
            return {"content": json.dumps({"state_patch": {"step": "next"}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        # Step 1: establish initial lineage
        cli.run_step(session_path=str(session))
        capsys.readouterr()

    events1 = read_log(str(events_path))
    heads1 = list_heads(events1)
    assert len(heads1) == 1
    head_a = heads1[0]["id"]

    # Now edit intermediate user turn to branch history at STATE/1:
    session.write_text(
        f"## TOAS:STATE/1\n\nstate:\n  goal: original\n\n## TOAS:USER\n\n$ {second_shell_command}\n"
    )
    deltas = []
    # Step 2: resolves user turn-B and executes it
    cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
    out2 = capsys.readouterr().out
    assert "turn-B" in out2
    session.write_text(session.read_text() + "\n" + deltas[-1])

    # Step 3: next state step infers STATE/2 on Branch B
    class MockRunnerB:
        def generate_state_packet(self, packet):
            obs = packet["observation"]
            assert any("turn-B" in str(x) for x in obs.get("tool_outcomes", []))
            return {"content": json.dumps({"state_patch": {"branch": "B"}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunnerB(), {}),
    ):
        cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
        assert any("branch: B" in d for d in deltas)

    events2 = read_log(str(events_path))
    heads2 = list_heads(events2)
    assert len(heads2) == 2
    head_ids = {h["id"] for h in heads2}
    assert head_a in head_ids


def test_preview_request_display_unpacks_stringified_json_payload():
    request = {
        "phase": "infer",
        "request_messages": [
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "instructions": "line one\nline two",
                        "schema": {"required": ["state_patch"]},
                        "tools": [],
                        "state": {"step": 1},
                        "observation": {"tool_outcomes": [{"output": "raw"}]},
                    },
                    ensure_ascii=False,
                ),
            }
        ],
    }
    raw = preview_request_display(request, pretty=False)
    raw_obj = json.loads(raw)
    assert isinstance(raw_obj["request_messages"][0]["content"], str)
    assert "line one\\nline two" in raw_obj["request_messages"][0]["content"]
    pretty = preview_request_display(request, pretty=True)
    pretty_obj = json.loads(pretty)
    content = pretty_obj["request_messages"][0]["content"]
    assert isinstance(content, dict)
    assert content["instructions"] == "line one\nline two"
    assert content["schema"] == {"required": ["state_patch"]}
    assert content["state"] == {"step": 1}
    assert content["observation"]["tool_outcomes"][0]["output"] == "raw"

    not_json = preview_request_display(
        {"request_messages": [{"role": "user", "content": "{not-json"}]},
        pretty=True,
    )
    not_json_obj = json.loads(not_json)
    assert not_json_obj["request_messages"][0]["content"] == "{not-json"


def test_state_infer_from_parses_directive_and_projects_sequence(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  goal: original\n  step: 1\n\n"
        "## TOAS:USER\n\n$ echo first-command\n\n"
        "### RESULT\n\nfirst-output\n\n"
        "## TOAS:STATE/2\n\nstate:\n  goal: original\n  step: 2\n\n"
        "## TOAS:USER\n\nPlease rethink direction.\n/infer-from STATE/1\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.config import OperatorConfig

    captured_packet = {}

    class MockRunner:
        def generate_state_packet(self, packet):
            captured_packet.update(packet)
            return {
                "content": json.dumps(
                    {"state_patch": {"step": 3, "rethought": True}, "tool_calls": []}
                )
            }

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        # Preview request to verify message sequence
        cli.run_step(session_path=str(session), preview_request=True)
        preview_out = capsys.readouterr().out
        preview_req = json.loads(preview_out)
        req_messages = preview_req["request_messages"]
        assert len(req_messages) >= 4
        # System instructions
        assert req_messages[0]["role"] == "system"
        # State/1 assistant turn retaining explicit STATE marker
        assert req_messages[1]["role"] == "assistant"
        assert "## TOAS:STATE/1" in req_messages[1]["content"]
        assert "step: 1" in req_messages[1]["content"]
        # Intermediate user turn with command & result
        assert req_messages[2]["role"] == "user"
        assert "first-command" in req_messages[2]["content"]
        assert "first-output" in req_messages[2]["content"]
        # State/2 assistant turn retaining explicit STATE marker
        assert req_messages[3]["role"] == "assistant"
        assert "## TOAS:STATE/2" in req_messages[3]["content"]
        assert "step: 2" in req_messages[3]["content"]
        # Trailing user turn with redirection prose and without /infer-from
        assert req_messages[4]["role"] == "user"
        assert "Please rethink direction." in req_messages[4]["content"]
        assert "/infer-from" not in req_messages[4]["content"]

        # Now execute the step
        deltas = []
        cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
        assert any("## TOAS:STATE/3" in d for d in deltas)
        assert any("rethought: true" in d for d in deltas)


def test_state_infer_from_pretty_preview_request_preserves_sequence(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  goal: original\n  step: 1\n\n"
        "## TOAS:STATE/2\n\nstate:\n  goal: original\n  step: 2\n\n"
        "## TOAS:USER\n\nPlease rethink direction.\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli

    class MockRunner:
        def generate_state_packet(self, packet):
            return {"content": json.dumps({"state_patch": {"step": 3}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        cli.run_step(
            session_path=str(session),
            preview_request=True,
            preview_request_pretty=True,
            infer_from="1",
        )
        preview_out = capsys.readouterr().out
        preview_req = json.loads(preview_out)
        req_messages = preview_req["request_messages"]
        assert any("## TOAS:STATE/1" in m.get("content", "") for m in req_messages)
        assert any("## TOAS:STATE/2" in m.get("content", "") for m in req_messages)
        assert req_messages[-1]["role"] == "user"
        assert req_messages[-1]["content"] == "Please rethink direction."


def test_state_infer_from_cli_option_parity(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  goal: original\n  step: 1\n\n"
        "## TOAS:STATE/2\n\nstate:\n  goal: original\n  step: 2\n\n"
        "## TOAS:USER\n\nPlease rethink direction.\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.config import OperatorConfig

    class MockRunner:
        def generate_state_packet(self, packet):
            return {"content": json.dumps({"state_patch": {"step": 3}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        # Test preview with --infer-from 1 (integer label matching STATE/1)
        cli.run_step(session_path=str(session), preview_request=True, infer_from="1")
        preview_out = capsys.readouterr().out
        preview_req = json.loads(preview_out)
        req_messages = preview_req["request_messages"]
        assert any("## TOAS:STATE/1" in m.get("content", "") for m in req_messages)
        assert any("## TOAS:STATE/2" in m.get("content", "") for m in req_messages)


def test_state_infer_from_advances_frontier_and_single_step_lifetime(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  count: 1\n\n"
        "## TOAS:STATE/2\n\nstate:\n  count: 2\n\n"
        "## TOAS:USER\n\n/infer-from STATE/1\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas.config import OperatorConfig

    received_packets = []

    class MockRunner:
        def generate_state_packet(self, packet):
            received_packets.append(packet)
            val = packet["state"]["count"] + 1
            return {"content": json.dumps({"state_patch": {"count": val}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        deltas = []
        # Step 1: uses /infer-from STATE/1
        cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
        assert any("count: 3" in d for d in deltas)
        assert "request_messages" in received_packets[0]
        session.write_text(session.read_text() + "\n" + deltas[-1])

        # Step 2: ordinary step (no /infer-from in frontier STATE/3 turn)
        deltas2 = []
        cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas2.append)
        assert any("count: 4" in d for d in deltas2)
        # Normal step does NOT use multi-state sequence request_messages
        assert "request_messages" not in received_packets[1]


def test_state_infer_from_overtakes_earlier_pending_proposal(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  step: 1\n\n"
        "## TOAS:STATE/2\n\nstate:\n  step: 2\n"
        "pending_tools:\n"
        "  - tool_name: shell\n"
        "    args:\n"
        "      command: echo should-not-run\n\n"
        "## TOAS:USER\n\nSkip that tool.\n/infer-from STATE/1\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas.config import OperatorConfig

    class MockRunner:
        def generate_state_packet(self, packet):
            return {"content": json.dumps({"state_patch": {"step": 3}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        deltas = []
        cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
        out = capsys.readouterr().out
        assert "should-not-run" not in out
        assert any("## TOAS:STATE/3" in d for d in deltas)


def test_state_infer_from_invalid_label_raises_error(monkeypatch, tmp_path):
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  step: 1\n\n## TOAS:USER\n\n/infer-from STATE/99\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli

    with pytest.raises(ValueError, match="STATE/99"):
        cli.run_step(session_path=str(session))


def test_state_infer_from_rejected_on_non_state_transcript(monkeypatch, tmp_path):
    session = tmp_path / "session.md"
    session.write_text("## TOAS:USER\n\nHello\n")
    monkeypatch.chdir(tmp_path)
    from toas import cli_session_commands

    with pytest.raises(
        ValueError, match="--infer-from is only supported in state-oriented transcripts"
    ):
        cli_session_commands.run_step(session_path=str(session), infer_from="STATE/1")


def test_state_infer_from_label_parsing_and_sequence_edges():
    from toas.runtime.state_step import (
        build_multi_state_sequence_packet,
        find_state_turn_index_by_label,
        parse_infer_from_directive,
    )

    # 1. parse_infer_from_directive with non-user/control turn and non-string content
    turns = [
        {"role": "assistant", "content": "hi"},
        {"role": "user", "content": 123},
        {"role": "user", "content": "/infer-from 1\ntext"},
    ]
    label, modified = parse_infer_from_directive(turns)
    assert label == "1"
    assert modified[0]["role"] == "assistant"
    assert modified[1]["content"] == 123
    assert modified[2]["content"] == "text"

    # 2. find_state_turn_index_by_label with ## TOAS:STATE/1 and TOAS:STATE/1
    all_turns = [
        {"role": "state", "content": "state:\n  x: 1", "marker": "## TOAS:STATE/1"},
        {"role": "state-diff", "content": "state_patch:\n  x: 2", "marker": "## TOAS:STATE-DIFF/2"},
    ]
    assert find_state_turn_index_by_label(all_turns, "## TOAS:STATE/1") == 0
    assert find_state_turn_index_by_label(all_turns, "TOAS:STATE-DIFF/2") == 1
    assert find_state_turn_index_by_label(all_turns, "2") == 1

    # 3. Invalid label shapes
    with pytest.raises(ValueError, match="not found"):
        find_state_turn_index_by_label(all_turns, "unparseable_label")

    # 4. Mismatched role
    with pytest.raises(ValueError, match="not found"):
        find_state_turn_index_by_label(all_turns, "STATE-DIFF/1")

    # 5. Consecutive user turns in build_multi_state_sequence_packet
    seq_turns = [
        {"role": "state", "content": "state:\n  x: 1", "marker": "## TOAS:STATE/1"},
        {"role": "user", "content": "first part"},
        {"role": "user", "content": "second part"},
    ]
    packet = build_multi_state_sequence_packet(
        events_path="dummy",
        state={"x": 1},
        turns=seq_turns,
        start_index=0,
    )
    user_msgs = [m for m in packet["request_messages"] if m["role"] == "user"]
    assert len(user_msgs) == 1
    assert "first part\n\nsecond part" in user_msgs[0]["content"]


def test_step_state_and_alias_forwards_streaming_callbacks(tmp_path):
    from toas.runtime.state_step import execute_state_step, step_state

    assert execute_state_step is step_state

    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    captured_kwargs = {}

    def mock_generate(packet, **kwargs):
        captured_kwargs.update(kwargs)
        if "on_reasoning_delta" in kwargs and kwargs["on_reasoning_delta"]:
            kwargs["on_reasoning_delta"]("thinking...")
        if "on_delta" in kwargs and kwargs["on_delta"]:
            kwargs["on_delta"]('{"state_patch": {"done": true}, "tool_calls": []}')
        if "on_prompt_progress" in kwargs and kwargs["on_prompt_progress"]:
            kwargs["on_prompt_progress"]({"tokens": 10})
        return {"content": '{"state_patch": {"done": true}, "tool_calls": []}'}

    deltas = []
    reasoning = []
    progress = []

    res = step_state(
        events_path=events_path,
        state={"goal": "test"},
        observation={"kind": "user_input", "content": "go"},
        generate=mock_generate,
        execute_call=lambda _c: [],
        on_delta=deltas.append,
        on_reasoning_delta=reasoning.append,
        on_prompt_progress=progress.append,
    )
    assert res["status"] == "completed"
    assert res["state"]["done"] is True
    assert reasoning == ["thinking..."]
    assert deltas == ['{"state_patch": {"done": true}, "tool_calls": []}']
    assert progress == [{"tokens": 10}]

    # Fallback when generate takes only packet without kwargs
    def one_arg_generate(packet):
        return {"content": '{"state_patch": {}, "tool_calls": []}'}

    res2 = execute_state_step(
        events_path=events_path,
        state={"goal": "test"},
        observation={"kind": "user_input", "content": "go"},
        generate=one_arg_generate,
        execute_call=lambda _c: [],
        on_delta=deltas.append,
    )
    assert res2["status"] == "completed"


def test_step_state_once_forwards_streaming_callbacks(tmp_path):
    from toas.operator_api import step_state_once

    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    deltas = []
    reasoning = []
    progress = []

    def mock_gen(packet, **kwargs):
        if kwargs.get("on_delta"):
            kwargs["on_delta"]("chunk")
        if kwargs.get("on_reasoning_delta"):
            kwargs["on_reasoning_delta"]("thought")
        if kwargs.get("on_prompt_progress"):
            kwargs["on_prompt_progress"]({"phase": "ready"})
        return {"content": '{"state_patch": {}, "tool_calls": []}'}

    res = step_state_once(
        events_path=events_path,
        state={"goal": "test"},
        observation={"kind": "user_input", "content": "go"},
        generate=mock_gen,
        execute_call=lambda _c: [],
        on_delta=deltas.append,
        on_reasoning_delta=reasoning.append,
        on_prompt_progress=progress.append,
    )
    assert res["status"] == "completed"
    assert deltas == ["chunk"]
    assert reasoning == ["thought"]
    assert progress == [{"phase": "ready"}]


def test_generation_runner_generate_state_packet_streaming_callbacks(monkeypatch, tmp_path):
    from toas.runtime.step_generation_runtime import GenerationRunner

    runner = GenerationRunner.__new__(GenerationRunner)
    runner.events_path = tmp_path / "events.jsonl"
    runner.on_llm_answer_delta = lambda _s: None
    runner.on_llm_reasoning_delta = lambda _s: None
    runner.on_llm_prompt_progress = lambda _p: None

    original_delta = runner.on_llm_answer_delta
    original_reasoning = runner.on_llm_reasoning_delta
    original_progress = runner.on_llm_prompt_progress

    observed_in_call = {}

    def fake_prepare(_self, packet):
        observed_in_call["delta"] = runner.on_llm_answer_delta
        observed_in_call["reasoning"] = runner.on_llm_reasoning_delta
        observed_in_call["progress"] = runner.on_llm_prompt_progress
        return "plan"

    monkeypatch.setattr(GenerationRunner, "prepare_state_request", fake_prepare)
    monkeypatch.setattr(GenerationRunner, "execute_with_retry", lambda _self, _plan: "res")
    monkeypatch.setattr(
        GenerationRunner, "build_artifacts", lambda _self, _plan, _res: {"content": "{}"}
    )

    custom_delta = lambda _s: "custom"
    custom_reasoning = lambda _s: "thought"
    custom_progress = lambda _p: "prog"

    runner.generate_state_packet(
        {"state": {}},
        on_delta=custom_delta,
        on_reasoning_delta=custom_reasoning,
        on_prompt_progress=custom_progress,
    )

    assert observed_in_call["delta"] is custom_delta
    assert observed_in_call["reasoning"] is custom_reasoning
    assert observed_in_call["progress"] is custom_progress

    assert runner.on_llm_answer_delta is original_delta
    assert runner.on_llm_reasoning_delta is original_reasoning
    assert runner.on_llm_prompt_progress is original_progress


def test_run_step_state_mode_streams_and_replaces_with_canonical_turn(monkeypatch, tmp_path):
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  goal: inspect\n\nobservation:\n  kind: start\n"
    )
    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        resolve_session_path=lambda _events: session,
        read_text_preserve_newlines=lambda path: path.read_text(),
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(cli_state_step, "read_log", lambda _path: [])
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    reasoning_deltas = []
    answer_deltas = []
    prompt_progresses = []
    projection_deltas = []

    def mock_generate_packet(packet, **kwargs):
        cb_reasoning = kwargs.get("on_reasoning_delta")
        cb_delta = kwargs.get("on_delta")
        cb_prog = kwargs.get("on_prompt_progress")
        if cb_prog:
            cb_prog({"stage": "input"})
        if cb_reasoning:
            cb_reasoning("pondering state...")
        if cb_delta:
            cb_delta('{"state_patch": {"inspected": true}, "tool_calls": []}')
        return {"content": '{"state_patch": {"inspected": true}, "tool_calls": []}'}

    config = SimpleNamespace(shell=SimpleNamespace(assistant_timeout_s=5))
    generation_runner = SimpleNamespace(
        generate_state_packet=mock_generate_packet,
        on_llm_answer_delta=None,
        on_llm_reasoning_delta=None,
        on_llm_prompt_progress=None,
        on_llm_stream_open=None,
        on_llm_completion=None,
        stream_stdout_enabled=None,
        stream_thinking_enabled=None,
        stream_prompt_progress_enabled=None,
        llm_stream_mode=None,
        debug_prompt_progress_enabled=None,
        debug_prompt_progress_file=None,
    )

    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (config, {}, generation_runner, {}),
    )

    cli_session_commands.run_step(
        session_path=str(session),
        on_llm_answer_delta=answer_deltas.append,
        on_llm_reasoning_delta=reasoning_deltas.append,
        on_llm_prompt_progress=prompt_progresses.append,
        on_projection_delta=projection_deltas.append,
        stream_stdout_enabled=True,
        stream_thinking_enabled=True,
        stream_prompt_progress_enabled=True,
        llm_stream_mode="full",
        debug_prompt_progress_enabled=True,
        debug_prompt_progress_file=str(tmp_path / "debug.log"),
    )

    # 1. Real-time streaming feedback was delivered during generation
    assert reasoning_deltas == ["pondering state..."]
    assert answer_deltas == ['{"state_patch": {"inspected": true}, "tool_calls": []}']
    assert prompt_progresses == [{"stage": "input"}]

    # 2. generation_runner was configured with stream settings
    assert generation_runner.stream_stdout_enabled is True
    assert generation_runner.stream_thinking_enabled is True
    assert generation_runner.stream_prompt_progress_enabled is True
    assert generation_runner.llm_stream_mode == "full"
    assert generation_runner.debug_prompt_progress_enabled is True
    assert generation_runner.debug_prompt_progress_file == str(tmp_path / "debug.log")

    # 3. Canonical state turn was delivered to projection delta
    assert len(projection_deltas) == 1
    assert (
        "## TOAS:STATE [[2]]" in projection_deltas[0] or "## TOAS:STATE/2" in projection_deltas[0]
    )
    assert "inspected: true" in projection_deltas[0]


def test_run_step_state_mode_generate_override_and_preview_response(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  goal: inspect\n\nobservation:\n  kind: start\n"
    )
    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        resolve_session_path=lambda _events: session,
        read_text_preserve_newlines=lambda path: path.read_text(),
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(cli_state_step, "read_log", lambda _path: [])
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    deltas = []
    override_calls = []

    def override_gen(packet, **kwargs):
        override_calls.append(packet)
        if kwargs.get("on_delta"):
            kwargs["on_delta"]("streamed")
        return {"content": '{"state_patch": {"overridden": true}, "tool_calls": []}'}

    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=override_gen,
        on_llm_answer_delta=deltas.append,
    )
    assert len(override_calls) == 1
    assert deltas == ["streamed"]

    # Test preview_response with streaming callback
    deltas.clear()
    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=override_gen,
        preview_response=True,
        on_llm_answer_delta=deltas.append,
    )
    assert deltas == ["streamed"]
    out = capsys.readouterr().out
    assert '{"state_patch": {"overridden": true}' in out

    # Test one-arg generate_override fallback when TypeError is raised
    one_arg_override = lambda _p: {"content": '{"state_patch": {}, "tool_calls": []}'}
    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=one_arg_override,
        on_llm_answer_delta=deltas.append,
    )


def test_run_step_state_mode_invalid_response_projects_diagnostic_and_preserves_clean_durable_state(
    monkeypatch, tmp_path
):
    session = tmp_path / "session.md"
    initial_text = "## TOAS:STATE/1\n\nstate:\n  goal: inspect\n\nobservation:\n  kind: start\n"
    session.write_text(initial_text)
    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        resolve_session_path=lambda _events: session,
        read_text_preserve_newlines=lambda path: path.read_text(),
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(cli_state_step, "read_log", lambda _path: [])
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    answer_deltas = []
    reasoning_deltas = []
    projection_deltas = []

    def broken_gen(packet, **kwargs):
        if kwargs.get("on_delta"):
            kwargs["on_delta"]('{"state_patch": broken')
        if kwargs.get("on_reasoning_delta"):
            kwargs["on_reasoning_delta"]("pondering broken json...")
        return {"content": '{"state_patch": broken'}

    with pytest.raises(ValueError, match="invalid state-step JSON response"):
        cli_session_commands.run_step(
            session_path=str(session),
            generate_override=broken_gen,
            on_llm_answer_delta=answer_deltas.append,
            on_llm_reasoning_delta=reasoning_deltas.append,
            on_projection_delta=projection_deltas.append,
        )

    # 1. Real-time transient streaming delivered draft deltas
    assert answer_deltas == ['{"state_patch": broken']
    assert reasoning_deltas == ["pondering broken json..."]

    # 2. Validation diagnostic replaced transient draft via projection delta
    assert len(projection_deltas) == 1
    assert (
        "## TOAS:USER\n\n### RESULT\n\n[ERROR] invalid state-step JSON response:"
        in projection_deltas[0]
    )

    # 3. Durable state logged the failure without advancing state
    events = read_log(str(events_path))
    assert len(events) == 3
    assert events[-1]["kind"] == "state_transition"
    assert events[-1]["status"] == "failed"
    assert events[-1]["failure_phase"] == "response_validation"
    assert events[-1]["response_content"] == '{"state_patch": broken'

    # 4. Session transcript was not corrupted
    assert session.read_text() == initial_text


def test_run_step_state_mode_invalid_response_prints_diagnostic_when_no_projection_callback(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    initial_text = "## TOAS:STATE/1\n\nstate:\n  goal: inspect\n\nobservation:\n  kind: start"
    session.write_text(initial_text)
    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    deps = SimpleNamespace(
        resolve_events_path=lambda: events_path,
        ensure_file=lambda path: path.touch(exist_ok=True),
        resolve_session_path=lambda _events: session,
        read_text_preserve_newlines=lambda path: path.read_text(),
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, _newline: text,
    )
    monkeypatch.setattr(cli_session_commands, "_build_step_cli_deps", lambda: deps)
    monkeypatch.setattr(cli_state_step, "read_log", lambda _path: [])
    monkeypatch.setattr(
        cli_session_commands,
        "_prepare_session_transcript",
        lambda **_kwargs: (session, session.read_text(), session.read_text(), "\n"),
    )
    monkeypatch.setattr(
        cli_state_step,
        "build_runtime_context",
        lambda **_kwargs: {
            "command_cwd": str(tmp_path),
            "workspace_mode": "strict",
            "workspace_roots": [str(tmp_path)],
        },
    )

    with pytest.raises(ValueError, match="state-step model response must contain JSON text"):
        cli_session_commands.run_step(
            session_path=str(session),
            generate_override=lambda _p: {"content": None},
        )

    out = capsys.readouterr().out
    assert (
        "## TOAS:USER\n\n### RESULT\n\n[ERROR] state-step model response must contain JSON text"
        in out
    )


def test_generation_runner_state_packet_fires_on_llm_completion(tmp_path):
    from toas.config import OperatorConfig
    from toas.runtime.step_generation_runtime import GenerationCompletion, GenerationRunner

    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    completions: list[GenerationCompletion] = []
    runner = GenerationRunner(
        deps=SimpleNamespace(
            project_llm_input_from_messages=lambda msgs: msgs,
            resolve_selected_endpoint=lambda _cfg, _sett: ("http://localhost", "default"),
            resolve_selected_model=lambda _cfg, _sett: ("test-model", "default"),
            resolve_secret=lambda _key: None,
        ),
        operator_config=OperatorConfig(),
        base_settings=SimpleNamespace(
            llm_base_url="http://localhost",
            llm_transport_mode="chat_messages",
            llm_trace="minimal",
        ),
        settings_sources={"transport": "default"},
        policy=SimpleNamespace(max_tokens=100),
        events_path=events_path,
        stream_state={},
        on_llm_completion=completions.append,
    )

    runner.prepare_state_request = lambda _packet: SimpleNamespace(
        selected_settings=SimpleNamespace(
            llm_base_url="http://localhost",
            llm_model="test-model",
            llm_transport_mode="chat_messages",
            llm_trace="minimal",
        ),
        selected_endpoint_source="default",
        selected_model_source="default",
        selected_api_key_source="default",
        messages=[],
        attempts=1,
        retry_delay_s=0,
    )
    runner.execute_with_retry = lambda _plan: SimpleNamespace(
        node={
            "content": '{"state_patch": {}, "tool_calls": []}',
            "response": {
                "model": "test-model",
                "reasoning_content": "thinking deeply",
                "content_origin": "answer",
            },
        },
        attempt=1,
        max_attempts=1,
    )

    res = runner.generate_state_packet({"state": {}})
    assert res["content"] == '{"state_patch": {}, "tool_calls": []}'
    assert len(completions) == 1
    assert completions[0].content == '{"state_patch": {}, "tool_calls": []}'
    assert completions[0].reasoning_content == "thinking deeply"
    assert completions[0].content_origin == "answer"

    # Also exercise when node has no response dictionary
    runner.execute_with_retry = lambda _plan: SimpleNamespace(
        node={"content": "{}"},
        attempt=1,
        max_attempts=1,
    )
    runner.generate_state_packet({"state": {}})
    assert len(completions) == 2
    assert completions[1].reasoning_content is None
    assert completions[1].content_origin == "answer"


def test_generation_runner_projects_empty_native_tool_call_completion(tmp_path):
    from toas.config import OperatorConfig
    from toas.runtime.step_generation_runtime import GenerationCompletion, GenerationRunner

    events_path = tmp_path / "events.jsonl"
    events_path.touch()
    completions: list[GenerationCompletion] = []
    runner = GenerationRunner(
        deps=SimpleNamespace(
            project_llm_input_from_messages=lambda msgs: msgs,
            resolve_selected_endpoint=lambda _cfg, _sett: ("http://localhost", "default"),
            resolve_selected_model=lambda _cfg, _sett: ("test-model", "default"),
            resolve_secret=lambda _key: None,
        ),
        operator_config=OperatorConfig(),
        base_settings=SimpleNamespace(
            llm_base_url="http://localhost",
            llm_model="test-model",
            llm_provider="openai",
            llm_transport_mode="chat_messages",
            llm_trace="minimal",
        ),
        settings_sources={"transport": "default"},
        policy=SimpleNamespace(max_tokens=100),
        events_path=events_path,
        stream_state={},
        on_llm_completion=completions.append,
    )
    runner.prepare_request = lambda _working: SimpleNamespace(
        messages=[], selected_settings=runner.base_settings
    )
    tool_calls = [
        {"id": "c1", "type": "function", "function": {"name": "echo", "arguments": '{"text":"hi"}'}}
    ]

    runner.execute_with_retry = lambda _plan: SimpleNamespace(
        node={"content": "", "response": {"tool_calls": tool_calls, "content_origin": "answer"}},
        attempt=1,
        max_attempts=1,
    )
    runner.generate([])
    assert completions[0].content.startswith(
        "[READY] native tool calls: 1 request(s) staged for the next step."
    )

    runner.execute_with_retry = lambda _plan: SimpleNamespace(
        node={
            "content": "Preamble.",
            "response": {"tool_calls": tool_calls, "content_origin": "answer"},
        },
        attempt=1,
        max_attempts=1,
    )
    runner.generate([])
    assert "Preamble." in completions[1].content
    assert completions[1].replaces_answer


def test_generation_runner_canonicalizes_assistant_yaml_and_preserves_raw_response_content(
    tmp_path,
):
    from types import SimpleNamespace

    from toas.config import OperatorConfig
    from toas.runtime.step_generation_runtime import GenerationRunner

    events_file = tmp_path / "events.jsonl"
    events_file.write_text("", encoding="utf-8")
    deps = SimpleNamespace(
        project_llm_input_from_messages=lambda msgs: msgs,
        resolve_selected_endpoint=lambda _cfg, _sett: ("http://localhost", "default"),
        resolve_selected_model=lambda _cfg, _sett: ("test-model", "default"),
        resolve_secret=lambda _key: None,
    )
    runner = GenerationRunner(
        deps=deps,
        operator_config=OperatorConfig(),
        base_settings=SimpleNamespace(
            llm_base_url="http://localhost",
            llm_transport_mode="chat_messages",
            llm_trace="minimal",
            llm_model="test-model",
        ),
        settings_sources={
            "transport": "default",
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
        },
        policy=SimpleNamespace(
            backend_profile=None, model="test-model", attempts=1, retry_delay_s=0, max_tokens=100
        ),
        events_path=events_file,
        stream_state={},
    )
    runner.prepare_request = lambda _working: SimpleNamespace(
        messages=[{"role": "user", "content": "do edit"}],
        selected_settings=runner.base_settings,
        attempts=1,
        retry_delay_s=0,
    )
    raw_yaml_turn = (
        "Here is the change:\n"
        "```yaml\n"
        "- operation: replace_block\n"
        "arguments:\n"
        "path: foo.py\n"
        "search_block: |\n"
        "def bar():\n"
        "    pass\n"
        "replacement_block: |\n"
        "def bar():\n"
        "    return 1\n"
        "```\n"
    )
    runner.execute_with_retry = lambda _plan: SimpleNamespace(
        node={
            "content": raw_yaml_turn,
            "response": {"model": "test-model"},
        },
        attempt=1,
        max_attempts=1,
    )
    res = runner.generate([{"role": "user", "content": "do edit"}])
    # node["content"] is canonicalized with |2 and indented arguments
    assert "search_block: |2\n      def bar():\n          pass" in res["content"]
    assert "replacement_block: |2\n      def bar():\n          return 1" in res["content"]
    # _llm_call preserves raw unadulterated response_content for forensic audit
    assert res["_llm_call"]["response_content"] == raw_yaml_turn


def test_state_step_infers_turn_referencing_named_handle(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from toas import cli_session_commands
    from toas.runtime.state_step import parse_state_turn

    monkeypatch.chdir(tmp_path)
    session = tmp_path / "session.md"
    session.write_text(
        "## TOAS:STATE [[alpha]]\n\nprotocol: toas.state-step/1\nstate:\n  goal: test named handle\n\n",
        encoding="utf-8",
    )

    deltas = []

    def _gen(_packet, **_kwargs):
        return {"content": '{"state_patch": {"step": 2}, "tool_calls": []}'}

    config = SimpleNamespace(
        workdir=tmp_path,
        log_file=tmp_path / ".toas" / "events.jsonl",
        session_file=session,
    )
    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (config, {}, SimpleNamespace(generate_state_packet=_gen), {}),
    )

    from toas import step as step_mod

    monkeypatch.setattr(step_mod, "resolve_effective_env_modifiers", lambda _working: {})
    monkeypatch.setattr(step_mod, "resolve_effective_shell_allowed", lambda *_args: ())

    cli_session_commands.run_step(session_path=str(session), on_projection_delta=deltas.append)
    assert len(deltas) > 0
    inferred_text = deltas[-1]
    assert "ref: alpha" in inferred_text
    parsed = parse_state_turn(inferred_text)
    assert parsed["protocol"] == {"ref": "alpha"}


def test_state_pending_transition_from_earlier_turn_does_not_execute_on_reseeded_turn_with_user_input(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_snapshot",
                "transition_id": "st_earlier",
                "state": {"goal": "earlier goal"},
                "message_id": "n17",
            },
            {
                "kind": "state_transition",
                "transition_id": "st_earlier",
                "source": "model",
                "status": "pending",
                "tool_calls": [
                    {"tool_name": "shell", "args": {"command": "echo ghost-tool-executed"}}
                ],
                "message_id": "n17",
            },
        ],
    )
    from toas.graph import append_nodes

    append_nodes(
        str(events_path),
        [
            {
                "id": "n17",
                "parent": "n0",
                "role": "state",
                "content": "state:\n  goal: earlier goal",
            },
            {"id": "n18", "parent": "n17", "role": "user", "content": "/prompt state"},
        ],
    )

    session.write_text(
        "## TOAS:STATE/1\n\n"
        "state:\n  goal: ''\n\n"
        "## TOAS:USER\n\n"
        "List open tasks.\n\n"
        "## TOAS:USER\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.graph import read_log

    inferred_packet = []

    class MockRunner:
        def generate_state_packet(self, packet):
            inferred_packet.append(packet)
            return {
                "content": json.dumps(
                    {"state_patch": {"progress": ["listed tasks"]}, "tool_calls": []}
                )
            }

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        cli.run_step(session_path=str(session))

    out = capsys.readouterr().out
    assert "ghost-tool-executed" not in out
    assert "listed tasks" in out
    assert len(inferred_packet) == 1
    obs = inferred_packet[0]["observation"]
    assert "List open tasks." in str(obs)

    records = read_log(str(events_path))
    cancelled = [
        r
        for r in records
        if r.get("kind") == "state_transition"
        and r.get("transition_id") == "st_earlier"
        and r.get("status") == "cancelled"
    ]
    assert len(cancelled) == 1


def test_state_pending_transition_cancelled_when_pending_tools_deleted_by_operator(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_snapshot",
                "transition_id": "st1",
                "state": {"goal": "test"},
                "message_id": "m1",
            },
            {
                "kind": "state_transition",
                "transition_id": "st1",
                "status": "pending",
                "tool_calls": [
                    {"tool_name": "shell", "args": {"command": "echo ghost-tool-deleted"}}
                ],
                "message_id": "m1",
            },
        ],
    )
    session.write_text("## TOAS:STATE/1\n\nstate:\n  goal: test\n")
    monkeypatch.chdir(tmp_path)
    from toas import cli
    from toas.graph import read_log

    class MockRunner:
        def generate_state_packet(self, packet):
            return {"content": json.dumps({"state_patch": {"done": True}, "tool_calls": []})}

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        cli.run_step(session_path=str(session))

    out = capsys.readouterr().out
    assert "ghost-tool-deleted" not in out
    records = read_log(str(events_path))
    cancelled = [
        r
        for r in records
        if r.get("kind") == "state_transition"
        and r.get("transition_id") == "st1"
        and r.get("status") == "cancelled"
    ]
    assert len(cancelled) == 1


def test_state_preview_request_does_not_report_execute_batch_for_reseeded_turn(
    monkeypatch, tmp_path, capsys
):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_transition",
                "transition_id": "st_earlier",
                "status": "pending",
                "tool_calls": [{"tool_name": "shell", "args": {"command": "echo ghost"}}],
                "message_id": "n17",
            },
        ],
    )
    session.write_text(
        "## TOAS:STATE/1\n\n"
        "state:\n  goal: ''\n\n"
        "## TOAS:USER\n\n"
        "List open tasks.\n\n"
        "## TOAS:USER\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli

    cli.run_step(session_path=str(session), preview=True)
    out = capsys.readouterr().out
    assert '"phase": "infer"' in out
    assert '"phase": "execute_batch"' not in out


def test_cli_state_step_renders_report_and_terminal_message(monkeypatch, tmp_path, capsys):
    session = tmp_path / "session.md"
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    session.write_text(
        "## TOAS:STATE/1\n\nstate:\n  goal: List tasks\n\n## TOAS:USER\n\nPlease list the tasks.\n"
    )
    monkeypatch.chdir(tmp_path)
    from toas import cli

    class MockRunner:
        def generate_state_packet(self, packet):
            return {
                "content": json.dumps(
                    {
                        "state_patch": {"progress": ["enumerated"]},
                        "tool_calls": [],
                        "outcome": "complete",
                        "report": "Found 46 tasks in repository.",
                    }
                )
            }

    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        cli.run_step(session_path=str(session))

    out = capsys.readouterr().out
    assert "outcome: complete" in out
    assert "Found 46 tasks in repository." in out

    # Append the rendered state turn to session file and step again on terminal state
    session.write_text(session.read_text() + "\n\n" + out.strip() + "\n")
    with patch.object(
        cli_state_step,
        "resolve_runtime_generation_context",
        return_value=(OperatorConfig(), {}, MockRunner(), {}),
    ):
        cli.run_step(session_path=str(session))

    out_terminal = capsys.readouterr().out
    assert "[COMPLETED] state goal completed" in out_terminal
    assert "Found 46 tasks in repository." in out_terminal


@pytest.mark.parametrize("failure_index", [0, 1, 2])
def test_state_batch_projection_keeps_operation_identity_after_result_edits(
    monkeypatch,
    tmp_path,
    capsys,
    failure_index,
):
    monkeypatch.chdir(tmp_path)
    events_dir = tmp_path / ".toas"
    events_dir.mkdir()
    events = events_dir / "events.jsonl"
    session = events_dir / "session.md"
    (tmp_path / "east.txt").write_text("East result")
    (tmp_path / "west.txt").write_text("West result")
    paths = ["east.txt", "west.txt"]
    paths.insert(failure_index, "missing.txt")
    transcript = (
        "## TOAS:STATE/1\n\nstate: {goal: survey}\n"
        "continue_on_error: true\npending_tools:\n"
        + "".join(
            f"  - tool_name: read_file\n    args: {{path: {path}}}\n    label: {path}\n"
            for path in paths
        )
    )
    session.write_text(transcript)
    projected = []
    cli_session_commands.run_step(session_path=str(session), on_projection_nodes=projected.extend)
    stdout = capsys.readouterr().out
    assert len(projected) == 3
    assert all(node["result_marker"] in stdout for node in projected)
    assert f"[FAILED] tool {failure_index} (read_file):" in stdout
    prefix = events.read_bytes()

    def preview(body):
        session.write_text(body)
        cli_session_commands.run_step(session_path=str(session), preview=True)
        request = json.loads(capsys.readouterr().out)
        assert events.read_bytes().startswith(prefix)
        return json.loads(request["request_messages"][0]["content"])["observation"]

    verbatim = preview(transcript + stdout)
    assert [item["index"] for item in verbatim["tool_outcomes"]] == [0, 1, 2]
    assert [item["status"] for item in verbatim["tool_outcomes"]] == [
        "failed" if path == "missing.txt" else "completed" for path in paths
    ]
    east_index = paths.index("east.txt")
    west_index = paths.index("west.txt")
    sections = ["## TOAS:USER" + block for block in stdout.split("## TOAS:USER")[1:]]
    retained = "~~~text\n### RESULT state_result=quoted/example\n~~~"
    west = sections[west_index].replace("West result", "Edited West result").rstrip()
    west += f"\n\n{retained}\n"
    authored = "## TOAS:USER\n\n### RESULT\n\nAuthored note\n"
    adopted = transcript + "\n" + "\n".join([west, sections[failure_index], authored])
    observation = preview(adopted)
    outcomes = {item["index"]: item for item in observation["tool_outcomes"]}
    assert set(outcomes) == {west_index, failure_index}
    assert outcomes[west_index]["captured_artifact"]["label"] == "west.txt"
    assert "Edited West result" in outcomes[west_index]["result"][0]["content"]
    assert retained in outcomes[west_index]["result"][0]["content"]
    assert observation["user_results"] == ["Authored note"]
    assert events.read_bytes() == prefix

    duplicate = preview(transcript + "\n" + west + "\n" + sections[west_index])
    assert duplicate["tool_outcomes"] == []
    assert len(duplicate["user_results"]) == 2

    session.write_text(transcript)
    cli_session_commands.run_step(session_path=str(session))
    rerun = capsys.readouterr().out
    new_markers = [line for line in rerun.splitlines() if "state_result=" in line]
    old_markers = [node["result_marker"] for node in projected]
    assert [marker.split("/", 1)[1] for marker in new_markers] == [
        marker.split("/", 1)[1] for marker in old_markers
    ]
    assert new_markers != old_markers
    assert preview(transcript + stdout) == verbatim

    packets = []
    session.write_text(adopted)
    journal_before_inference = events.read_bytes()
    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=lambda packet: (
            packets.append(packet) or {"content": '{"state_patch": {}, "tool_calls": []}'}
        ),
    )
    successor = capsys.readouterr().out
    assert packets[0]["observation"] == observation
    appended = events.read_bytes()[len(journal_before_inference) :]
    assert not any(
        json.loads(line).get("kind") == "state_tool_result" for line in appended.splitlines()
    )

    expired = preview(adopted + "\n" + successor + "\n" + sections[east_index])
    assert expired["tool_outcomes"] == []
    assert len(expired["user_results"]) == 1

    empty_west = f"## TOAS:USER\n\n{projected[west_index]['result_marker']}\n"
    empty = preview(transcript + "\n" + empty_west)
    assert empty["tool_outcomes"] == []

    rows = [json.loads(line) for line in prefix.splitlines()]
    anchor = next(row["id"] for row in rows if row.get("role") == "state")
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "status": "completed",
                "transition_id": "legacy",
                "message_id": anchor,
            },
            {
                "kind": "state_tool_result",
                "status": "completed",
                "transition_id": "legacy",
                "index": 0,
            },
        ],
    )
    legacy = preview(transcript + "\n" + authored)
    assert legacy["tool_outcomes"] == []
    assert legacy["user_results"] == ["Authored note"]


def test_state_step_redaction_preserves_closed_channel_later_turns_and_crlf(
    monkeypatch, tmp_path, capsys
):
    from toas import cli
    from toas.graph import project_llm_input
    from toas.runtime.session_step_edges import redact_secret_lines

    monkeypatch.chdir(tmp_path)
    events_dir = tmp_path / ".toas"
    events_dir.mkdir()
    events = events_dir / "events.jsonl"
    events.touch()

    secret_line = "/config secret set llm_api_key PLACEHOLDER_FOR_REDACTION_ONLY"
    before_lf = (
        "## TOAS:USER\n\n"
        "Earlier question.\n\n"
        "## TOAS:ASSISTANT\n\n"
        f"Example command:\n{secret_line}\n\n"
        "```markdown\n"
        "## TOAS:CHANNEL demo\n"
        "```\n\n"
        "## TOAS:CHANNEL help\n"
        "How do I configure an endpoint?\n"
        "### TOAS:ASSISTANT\n"
        "Channel-only answer that must stay out of llm-input.\n"
        "## /TOAS:CHANNEL\n\n"
        "## TOAS:STATE/1\n\n"
        "state:\n"
        "  goal: inspect\n\n"
        "## TOAS:USER\n\n"
        "/pwd\n\n"
        "## TOAS:USER\n\n"
        "Later authored turn.\n\n/pwd\n"
    )
    session = events_dir / "session.md"
    session.write_bytes(before_lf.replace("\n", "\r\n").encode("utf-8"))

    cli.run_step(session_path=str(session))

    out = capsys.readouterr().out
    assert str(tmp_path) in out
    expected_bytes = redact_secret_lines(before_lf).replace("\n", "\r\n").encode("utf-8")
    assert session.read_bytes() == expected_bytes

    llm_text = "\n".join(msg["content"] for msg in project_llm_input(read_log(str(events))))
    assert "Channel-only answer that must stay out of llm-input." not in llm_text


def test_state_step_without_secret_leaves_closed_channel_session_byte_identical(
    monkeypatch, tmp_path, capsys
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    events_dir = tmp_path / ".toas"
    events_dir.mkdir()
    events = events_dir / "events.jsonl"
    events.touch()

    before_lf = (
        "## TOAS:USER\n\n"
        "Earlier question.\n\n"
        "## TOAS:ASSISTANT\n\n"
        "No secret here.\n\n"
        "## TOAS:CHANNEL help\n"
        "How do I configure an endpoint?\n"
        "### TOAS:ASSISTANT\n"
        "Channel-only answer.\n"
        "## /TOAS:CHANNEL\n\n"
        "## TOAS:STATE/1\n\n"
        "state:\n"
        "  goal: inspect\n\n"
        "## TOAS:USER\n\n"
        "/pwd\n"
    )
    session = events_dir / "session.md"
    before_bytes = before_lf.encode("utf-8")
    session.write_bytes(before_bytes)

    cli.run_step(session_path=str(session))

    out = capsys.readouterr().out
    assert str(tmp_path) in out
    assert session.read_bytes() == before_bytes


def test_user_run_over_state_proposal_inherits_continue_on_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    events_dir = tmp_path / ".toas"
    events_dir.mkdir()
    (events_dir / "events.jsonl").touch()
    session = events_dir / "session.md"
    (tmp_path / "east.txt").write_text("East result")
    (tmp_path / "west.txt").write_text("West result")

    read_transcript = (
        "## TOAS:STATE/1\n\nstate: {goal: survey}\n"
        "continue_on_error: true\npending_tools:\n"
        "  - tool_name: read_file\n    args: {path: east.txt}\n"
        "  - tool_name: read_file\n    args: {path: missing.txt}\n"
        "  - tool_name: read_file\n    args: {path: west.txt}\n\n"
        "## TOAS:USER\n\n/run\n"
    )
    session.write_text(read_transcript)
    cli_session_commands.run_step(session_path=str(session))
    read_out = capsys.readouterr().out
    assert "East result" in read_out
    assert "missing.txt" in read_out
    assert "West result" in read_out
    assert "/run p1.o3.." not in read_out

    shell_transcript = (
        "## TOAS:STATE/1\n\nstate: {goal: survey}\n"
        "continue_on_error: true\npending_tools:\n"
        "  - tool_name: shell\n    args: {command: echo East}\n"
        "  - tool_name: shell\n    args: {command: 'false'}\n"
        "  - tool_name: shell\n    args: {command: echo West}\n\n"
        "## TOAS:USER\n\n/run\n"
    )
    session.write_text(shell_transcript)
    cli_session_commands.run_step(session_path=str(session))
    shell_out = capsys.readouterr().out
    assert "East" in shell_out
    assert "exit=1" in shell_out
    assert "West" in shell_out
    assert "/run p1.o3.." not in shell_out


def test_prepare_state_request_uses_state_lineage_for_model_selection(monkeypatch, tmp_path):
    from toas.backend_policy import generation_policy_from_config
    from toas.config import EndpointCatalogEntry, LLMPolicy, OperatorConfig, TargetCatalogEntry
    from toas.llm import Settings
    from toas.runtime.step_generation_runtime import GenerationRunner

    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)
    events_path.write_text("", encoding="utf-8")

    config = OperatorConfig(
        llm=LLMPolicy(
            target="qwen38",
            endpoints=(
                EndpointCatalogEntry(id="local", base_url="http://localhost:8080/v1"),
                EndpointCatalogEntry(
                    id="qwen4", base_url="http://localhost:8081/v1", default_model="qwen4-35b-a3b"
                ),
            ),
            targets=(
                TargetCatalogEntry(id="qwen38", endpoint="local", model="Qwen3.8"),
                TargetCatalogEntry(id="qwen4", endpoint="qwen4", model="qwen4-35b-a3b"),
            ),
        )
    )
    runner = GenerationRunner(
        deps=cli_session_commands._build_step_cli_deps(),
        operator_config=config,
        base_settings=Settings(),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=generation_policy_from_config(config),
        events_path=events_path,
        stream_state={},
        state_lineage=[
            {"id": "n1", "parent": "n0", "role": "user", "content": "/model select qwen4"},
            {
                "id": "n2",
                "parent": "n1",
                "role": "user",
                "content": "Model selection: target=qwen4",
            },
            {"id": "n3", "parent": "n2", "role": "state", "content": "state: {goal: test}"},
        ],
    )
    invocation = runner.prepare_state_request({"state": {"goal": "test"}, "observation": {}})
    assert invocation.selected_settings.llm_model == "qwen4-35b-a3b"
    assert invocation.selected_settings.llm_base_url == "http://localhost:8081/v1"


def test_state_inference_persists_adopted_results_on_the_submitted_lineage(
    monkeypatch,
    tmp_path,
    capsys,
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    session = tmp_path / "session.md"
    journal = tmp_path / ".toas" / "events.jsonl"
    original = (
        "## TOAS:STATE/1\n\nstate: {goal: verify}\npending_tools: []\n"
        "\n## TOAS:USER\n\n$ printf audit-first\n$ printf audit-second\n"
    )
    packets = []

    def generate(packet):
        packets.append(packet)
        return {"content": '{"state_patch":{"status":"checked"},"tool_calls":[]}'}

    monkeypatch.setattr(
        cli_state_step,
        "resolve_runtime_generation_context",
        lambda **_kwargs: (
            OperatorConfig(),
            {},
            SimpleNamespace(generate_state_packet=generate),
            {},
        ),
    )

    def step(submitted):
        prior = journal.read_bytes() if journal.exists() else b""
        session.write_text(submitted)
        cli.run_step(session_path=str(session))
        assert session.read_text() == submitted
        assert journal.read_bytes().startswith(prior)
        return capsys.readouterr().out, read_log(str(journal))

    projected, rows = step(original)
    seed, commands = [row for row in rows if "role" in row]
    assert packets == []
    adopted = original + "\n## TOAS:USER" + projected.split("## TOAS:USER", 1)[1]

    def infer(text, observation):
        output, rows = step(text)
        assert "## TOAS:STATE/2" in output
        bodies = packets[-1]["observation"]["tool_outcomes"]
        assert observation in str(bodies[0]) and "audit-second" in str(bodies[1])
        messages = {row["id"]: row for row in rows if "role" in row}
        transition = [row for row in rows if row.get("source") == "model"][-1]
        state = messages[transition["message_id"]]
        second = messages[state["parent"]]
        first = messages[second["parent"]]
        assert first["role"] == second["role"] == "user"
        assert first["parent"] == commands["id"]
        assert observation in first["content"] and "audit-second" in second["content"]
        assert "ref: STATE/1" in state["content"]
        assert transition["state_before"] == {"goal": "verify"}
        snapshot = next(
            row
            for row in rows
            if row.get("kind") == "state_snapshot"
            and row["transition_id"] == transition["transition_id"]
        )
        assert snapshot["message_id"] == state["id"]
        return output, state, messages

    successor, state, messages = infer(adopted, "audit-first")
    retry, retry_state, retried_messages = infer(adopted, "audit-first")
    assert retry == successor and retry_state == state and retried_messages == messages

    edited = adopted.replace("\naudit-first\n", "\ncorrected-first\n")
    edited_output, edited_state, edited_messages = infer(edited, "corrected-first")
    assert edited_state["content"] == state["content"]
    assert edited_state["id"] != state["id"]
    assert len(edited_messages) == len(messages) + 3

    for text, output, branch in (
        (adopted, successor, state),
        (edited, edited_output, edited_state),
    ):
        continuation, rows = step(text + "\n" + output)
        assert "## TOAS:STATE/3" in continuation
        new_state = [row for row in rows if row.get("role") == "state"][-1]
        assert new_state["parent"] == branch["id"]
        assert commands["parent"] == seed["id"]
        assert sum(row.get("kind") == "tool_request" for row in rows) == 2
        assert sum(row.get("kind") == "tool_result" for row in rows) == 2


@pytest.mark.parametrize(
    "expected_statuses",
    [
        ("failed", "completed", "completed"),
        ("completed", "failed", "completed"),
        ("failed", "failed", "completed"),
    ],
)
def test_state_mixed_batch_preserves_alignment_across_stdout_journal_and_wire_packet(
    monkeypatch,
    tmp_path,
    capsys,
    expected_statuses,
):
    monkeypatch.chdir(tmp_path)
    events_dir = tmp_path / ".toas"
    events_dir.mkdir()
    events = events_dir / "events.jsonl"
    session = events_dir / "session.md"

    specs = []
    for idx, status in enumerate(expected_statuses):
        filename = f"missing-{idx}.txt" if status == "failed" else f"report-{idx}.txt"
        token = f"PAYLOAD_TOKEN_{idx}"
        if status == "completed":
            (tmp_path / filename).write_text(f"{token}\n", encoding="utf-8", newline="\n")
        specs.append(
            {
                "index": idx,
                "status": status,
                "path": filename,
                "label": f"slot_{idx}",
                "token": token,
            }
        )

    initial = (
        "## TOAS:STATE/1\n\n"
        "```yaml\n"
        "state:\n"
        "  goal: compare reports\n"
        "```\n\n"
        "## TOAS:USER\n\n"
        "Read all three report slots in one batch.\n"
    )
    session.write_text(initial, encoding="utf-8", newline="\n")

    captured_packets = []
    batch_proposal = json.dumps(
        {
            "state_patch": {"progress": ["reading three slots"]},
            "continue_on_error": True,
            "tool_calls": [
                {"tool_name": "read_file", "args": {"path": spec["path"]}, "label": spec["label"]}
                for spec in specs
            ],
        }
    )
    final_proposal = json.dumps(
        {
            "state_patch": {"progress": ["done"]},
            "tool_calls": [],
            "outcome": "complete",
            "report": "Compared available reports.",
        }
    )

    # Step 1: infer STATE/2 containing the 3-operation mixed batch.
    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=lambda packet: (
            captured_packets.append(packet) or {"content": batch_proposal}
        ),
    )
    step1_out = capsys.readouterr().out
    assert "## TOAS:STATE/2" in step1_out
    transcript_after_infer = initial + step1_out
    session.write_text(transcript_after_infer, encoding="utf-8", newline="\n")

    # Step 2: execute the batch and inspect emitted stdout + durable journal rows.
    cli_session_commands.run_step(session_path=str(session))
    step2_out = capsys.readouterr().out
    stdout_blocks = ["## TOAS:USER" + chunk for chunk in step2_out.split("## TOAS:USER")[1:]]
    assert len(stdout_blocks) == len(specs)

    journal_results = [
        row for row in read_log(str(events)) if row.get("kind") == "state_tool_result"
    ]
    assert [row["index"] for row in journal_results] == [0, 1, 2]
    assert tuple(row["status"] for row in journal_results) == expected_statuses

    for spec, block, jrow in zip(specs, stdout_blocks, journal_results, strict=True):
        idx = spec["index"]
        expected_tag = f"state_result={jrow['transition_id']}/{jrow['operation_id']}/{idx}/0"
        assert expected_tag in block
        if spec["status"] == "failed":
            assert f"[FAILED] tool {idx} (read_file):" in block
            assert spec["path"] in block
            assert "captured_artifact" not in jrow
            assert jrow.get("error")
            for other in specs:
                if other["status"] == "completed":
                    assert other["token"] not in block
        else:
            assert "[OK] read_file:" in block
            assert spec["token"] in block
            assert "[FAILED]" not in block
            assert jrow["captured_artifact"]["label"] == spec["label"]
            for other in specs:
                if other["index"] != idx:
                    assert other["token"] not in block

    # Step 3: adopt stdout verbatim and verify next observation.tool_outcomes wire packet.
    adopted = transcript_after_infer + step2_out
    session.write_text(adopted, encoding="utf-8", newline="\n")
    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=lambda packet: (
            captured_packets.append(packet) or {"content": final_proposal}
        ),
    )
    _ = capsys.readouterr().out
    assert len(captured_packets) == 2

    obs = captured_packets[1]["observation"]
    assert "user_results" not in obs
    outcomes = obs["tool_outcomes"]
    assert len(outcomes) == len(specs)

    for spec, jrow, outcome in zip(specs, journal_results, outcomes, strict=True):
        idx = spec["index"]
        assert outcome["index"] == idx
        assert outcome["status"] == spec["status"]
        assert outcome["tool_name"] == "read_file"
        assert outcome["operation_id"] == jrow["operation_id"]
        assert len(outcome["result"]) == 1
        content = outcome["result"][0]["content"]
        if spec["status"] == "failed":
            assert outcome["error"] == jrow["error"]
            assert "captured_artifact" not in outcome
            assert f"[FAILED] tool {idx} (read_file):" in content
            for other in specs:
                if other["status"] == "completed":
                    assert other["token"] not in content
        else:
            assert "error" not in outcome
            assert outcome["captured_artifact"]["label"] == spec["label"]
            assert (
                outcome["captured_artifact"]["descriptor"]["id"]
                == jrow["captured_artifact"]["descriptor"]["id"]
            )
            assert spec["token"] in content
            assert "[FAILED]" not in content
            for other in specs:
                if other["index"] != idx:
                    assert other["token"] not in content


def test_state_step_input_turn_honors_route_coupled_native_lane_error_guidance(
    tmp_path, monkeypatch, capsys
):
    from toas import cli_session_commands

    monkeypatch.chdir(tmp_path)
    events_dir = tmp_path / ".toas"
    events_dir.mkdir()
    (events_dir / "events.jsonl").touch()
    (events_dir / "config.toml").write_text(
        "[llm]\n"
        'target = "native_state"\n'
        "[llm.endpoints.local]\n"
        'base_url = "http://127.0.0.1:8080/v1"\n'
        'provider = "openai"\n'
        'models = ["qwen-state"]\n'
        "[llm.targets.native_state]\n"
        'endpoint = "local"\n'
        'model = "qwen-state"\n'
        "[llm.wire.native_lanes.targets.native_state]\n"
        'lane = "native"\n'
        'native_tools = ["read_file"]\n',
        encoding="utf-8",
    )
    session = events_dir / "session.md"
    session.write_text(
        "## TOAS:STATE/1\n\n"
        "```yaml\n"
        "state:\n"
        "  goal: test native error guidance\n"
        "```\n\n"
        "## TOAS:USER\n\n"
        "```yaml\n"
        "- operation: read_file\n"
        "  arguments: {}\n"
        "```\n",
        encoding="utf-8",
        newline="\n",
    )
    cli_session_commands.run_step(
        session_path=str(session),
        generate_override=lambda _packet: (_ for _ in ()).throw(AssertionError("should not infer")),
    )
    out = capsys.readouterr().out
    assert 'call function read_file with arguments {"path": "<value>"}' in out
    assert "- operation: read_file" not in out
