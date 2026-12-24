import json
from pathlib import Path

import pytest

from toas.cli_session_commands import run_step
from toas.graph import write_message_events
from toas.graph_message_edges import project_llm_input_from_messages


def _setup_session(
    tmp_path: Path, monkeypatch, messages: list[dict] | None = None
) -> tuple[Path, Path]:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.chdir(tmp_path)
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir(parents=True, exist_ok=True)
    events_path = toas_dir / "events.jsonl"
    session_path = toas_dir / "session.md"
    if messages:
        write_message_events(str(events_path), messages)
    else:
        events_path.touch()
    return events_path, session_path


def test_state_command_seeds_with_inference_assist_and_blank(tmp_path, monkeypatch):
    _, session_path = _setup_session(
        tmp_path,
        monkeypatch,
        [
            {"role": "user", "content": "Login is failing on refresh."},
            {"role": "assistant", "content": "Found naive UTC bug in auth.py."},
        ],
    )
    transcript = (
        "## TOAS:USER\n\nLogin is failing on refresh.\n\n"
        "## TOAS:ASSISTANT\n\nFound naive UTC bug in auth.py.\n\n"
        "## TOAS:USER\n\n/state Fix refresh token expiry\n"
    )
    session_path.write_text(transcript, encoding="utf-8")

    def fake_seed_gen(messages, **kwargs):
        return {
            "role": "assistant",
            "content": "```yaml\nstate:\n  goal: Fix refresh token expiry\n  context: Naive UTC in auth.py\n```",
        }

    out = run_step(
        session_path=str(session_path), session_text=transcript, generate_override=fake_seed_gen
    )
    assert "## TOAS:STATE [[alpha]]" in (out.rendered_text or "")
    assert "goal: Fix refresh token expiry" in (out.rendered_text or "")
    assert "context: Naive UTC in auth.py" in (out.rendered_text or "")

    blank_transcript = (
        "## TOAS:USER\n\nLogin is failing on refresh.\n\n"
        "## TOAS:ASSISTANT\n\nFound naive UTC bug in auth.py.\n\n"
        "## TOAS:USER\n\n/state --template swe_v1 --blank Manual goal\n"
    )
    session_path.write_text(blank_transcript, encoding="utf-8")
    out_blank = run_step(
        session_path=str(session_path),
        session_text=blank_transcript,
        generate_override=lambda *a, **kw: pytest.fail("blank seed should not invoke LLM"),
    )
    assert "## TOAS:STATE [[alpha]]" in (out_blank.rendered_text or "")
    assert "goal: Manual goal" in (out_blank.rendered_text or "")


def test_state_command_missing_template_arg_raises_usage(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = "## TOAS:USER\n\n/state --template\n"
    session_path.write_text(transcript, encoding="utf-8")
    out = run_step(session_path=str(session_path), session_text=transcript)
    assert "usage: /state" in (out.rendered_text or "")


@pytest.mark.parametrize(("entry_role", "exit_role"), [("USER", "CONTROL"), ("CONTROL", "USER")])
def test_state_episode_sticky_across_complete_and_exits_on_done(
    tmp_path, monkeypatch, entry_role, exit_role
):
    _, session_path = _setup_session(
        tmp_path,
        monkeypatch,
        [
            {"role": "user", "content": "Login is failing on refresh."},
            {"role": "assistant", "content": "Found naive UTC bug in auth.py."},
        ],
    )

    # 1. Seed via /state
    t1 = (
        "## TOAS:USER\n\nLogin is failing on refresh.\n\n"
        "## TOAS:ASSISTANT\n\nFound naive UTC bug in auth.py.\n\n"
        f"## TOAS:{entry_role}\n\n/state Fix refresh token expiry\n"
    )
    session_path.write_text(t1, encoding="utf-8")
    out1 = run_step(
        session_path=str(session_path),
        session_text=t1,
        generate_override=lambda msgs, **kw: {
            "role": "assistant",
            "content": "goal: Fix refresh token expiry\n",
        },
    )

    # 2. Step in state mode -> model proposes outcome: complete
    t2 = out1.transcript
    session_path.write_text(t2, encoding="utf-8")

    def fake_state_gen_1(packet, **kwargs):
        ans = {
            "state_patch": {"progress": "Fixed auth.py"},
            "tool_calls": [],
            "outcome": "complete",
            "report": "Fixed naive UTC.",
        }
        return {
            "content": json.dumps(ans),
            "_llm_call": {
                "model": "fake",
                "request_messages": [{"role": "user", "content": json.dumps(packet)}],
                "response_content": json.dumps(ans),
            },
        }

    out2 = run_step(
        session_path=str(session_path), session_text=t2, generate_override=fake_state_gen_1
    )
    assert "outcome: complete" in (out2.rendered_text or "")

    # 3. Operator disagrees with complete and appends USER follow-up without /done -> stays in state mode
    t3 = out2.transcript + "\n## TOAS:USER\n\nWait, also check cookie path.\n"
    session_path.write_text(t3, encoding="utf-8")
    state_packets = []

    def fake_state_gen_2(packet, **kwargs):
        state_packets.append(packet)
        ans = {
            "state_patch": {"progress": "Fixed auth.py + cookie path"},
            "tool_calls": [],
            "outcome": "complete",
            "report": "Fixed UTC and cookie path.",
        }
        return {
            "content": json.dumps(ans),
            "_llm_call": {
                "model": "fake",
                "request_messages": [{"role": "user", "content": json.dumps(packet)}],
                "response_content": json.dumps(ans),
            },
        }

    out3 = run_step(
        session_path=str(session_path), session_text=t3, generate_override=fake_state_gen_2
    )
    assert len(state_packets) == 1
    assert "Fixed UTC and cookie path." in (out3.rendered_text or "")

    # 4. Operator explicitly closes episode with /done
    t4 = out3.transcript + f"\n## TOAS:{exit_role}\n\n/done\n"
    session_path.write_text(t4, encoding="utf-8")
    out4 = run_step(session_path=str(session_path), session_text=t4)
    assert "## TOAS:ASSISTANT" in (out4.rendered_text or "")
    assert "Fixed UTC and cookie path." in (out4.rendered_text or "")

    # 5. Subsequent USER turn routes back to normal conversation
    t5 = out4.transcript + "\n## TOAS:USER\n\nWrite a commit message.\n"
    session_path.write_text(t5, encoding="utf-8")
    chat_calls = []

    def fake_chat_gen(messages, **kwargs):
        chat_calls.append(messages)
        return {"role": "assistant", "content": "fix(auth): use aware UTC and root cookie path"}

    out5 = run_step(
        session_path=str(session_path), session_text=t5, generate_override=fake_chat_gen
    )
    assert len(chat_calls) == 1
    assert "fix(auth): use aware UTC and root cookie path" in (out5.rendered_text or "")

    projected = project_llm_input_from_messages(chat_calls[0])
    assert projected == [
        {"role": "user", "content": "Login is failing on refresh."},
        {"role": "assistant", "content": "Found naive UTC bug in auth.py."},
        {"role": "assistant", "content": "Fixed UTC and cookie path."},
        {"role": "user", "content": "Write a commit message."},
    ]


def test_done_fallback_summary_without_report(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Ship feature\n  progress: Halfway\n\n"
        "## TOAS:CONTROL\n\n/done\nExtra note\n"
    )
    session_path.write_text(transcript, encoding="utf-8")
    deltas: list[str] = []
    out = run_step(
        session_path=str(session_path), session_text=transcript, on_projection_delta=deltas.append
    )
    assert "Goal: Ship feature" in (out.rendered_text or "")
    assert "Progress: Halfway" in (out.rendered_text or "")
    assert deltas == [out.rendered_text]


def test_project_llm_input_collapses_episode_without_slash_state():
    messages = [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi"},
        {"role": "state", "content": "state:\n  goal: Direct state"},
        {"role": "control", "content": "/done"},
        {"role": "assistant", "content": "Finished direct state."},
        {"role": "user", "content": "Next?"},
    ]
    assert project_llm_input_from_messages(messages) == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi"},
        {"role": "assistant", "content": "Finished direct state."},
        {"role": "user", "content": "Next?"},
    ]


def test_state_command_uses_current_turn_prose_when_no_args(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = "## TOAS:USER\n\nLet's build BRL-CAD.\n\n/state \n"
    session_path.write_text(transcript, encoding="utf-8")
    out = run_step(
        session_path=str(session_path),
        session_text=transcript,
        generate_override=lambda msgs, **kw: {
            "role": "assistant",
            "content": "goal: Let's build BRL-CAD.\n",
        },
    )
    assert "## TOAS:STATE [[alpha]]" in (out.rendered_text or "")
    assert "goal: Let's build BRL-CAD." in (out.rendered_text or "")


def test_stray_assistant_after_state_does_not_exit_without_done(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Build BRL-CAD\n\n"
        '## TOAS:ASSISTANT\n\n. Awaiting user instructions."}\n\n'
        "## TOAS:USER\n\nContinue building.\n"
    )
    session_path.write_text(transcript, encoding="utf-8")
    state_packets = []

    def fake_state_gen(packet, **kwargs):
        state_packets.append(packet)
        ans = {"state_patch": {"progress": "configuring"}, "tool_calls": [], "outcome": "continue"}
        return {
            "content": json.dumps(ans),
            "_llm_call": {
                "model": "fake",
                "request_messages": [{"role": "user", "content": json.dumps(packet)}],
                "response_content": json.dumps(ans),
            },
        }

    out = run_step(
        session_path=str(session_path), session_text=transcript, generate_override=fake_state_gen
    )
    assert len(state_packets) == 1
    assert "configuring" in (out.rendered_text or "")


def test_state_step_shell_grants_are_branch_isolated(tmp_path, monkeypatch):
    from toas.graph import write_policy_override_record

    events_path, session_path = _setup_session(
        tmp_path,
        monkeypatch,
        [
            {"id": "n1", "parent": None, "role": "user", "content": "root"},
            {"id": "n2", "parent": "n1", "role": "control", "content": "sibling-start"},
            {"id": "n3", "parent": "n2", "role": "control", "content": "/shell add uname"},
        ],
    )
    session_path.with_name("config.toml").write_text(
        '[shell]\nallowed_commands = ["echo"]\n', encoding="utf-8"
    )
    write_policy_override_record(
        str(events_path),
        key="shell.allowed_commands",
        scope="session",
        action="add",
        value=("uname",),
        source_message_id="n3",
    )

    transcript = (
        "## TOAS:USER\n\nroot\n\n"
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Test branch isolation\n"
        "pending_tools:\n"
        "- tool_name: shell\n"
        "  args:\n"
        "    argv: [uname, -a]\n"
    )
    session_path.write_text(transcript, encoding="utf-8")
    # Pre-materialize STATE [[alpha]] as n4? No: n3 is already after n1, and when
    # run_step materializes STATE [[alpha]] it becomes n4. Wait: if sibling n5 is created
    # AFTER n4 (the STATE turn), then n5 is the latest head in events.jsonl!
    from toas.graph import write_message_events

    write_message_events(
        str(events_path),
        [
            {
                "id": "n4",
                "parent": "n1",
                "role": "state",
                "content": "state:\n  goal: Test branch isolation\npending_tools:\n- tool_name: shell\n  args:\n    argv: [uname, -a]",
                "metadata": {"marker": "## TOAS:STATE [[alpha]]"},
            },
            {"id": "n5", "parent": "n3", "role": "user", "content": "later sibling"},
        ],
    )
    out = run_step(session_path=str(session_path), session_text=transcript)
    assert "disallows command: uname" in (out.rendered_text or "")


def test_approve_captures_redirected_streams_from_tool_payload(tmp_path, monkeypatch):
    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    (tmp_path / "artifacts").mkdir()
    stdout_path = tmp_path / "artifacts" / "out.log"
    stdout_path.write_text("existing\n", encoding="utf-8")
    transcript = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Inspect redirected streams\n"
        "pending_tools:\n"
        "- tool_name: shell_script\n"
        "  args:\n"
        "    script: |\n"
        "      printf 'build stdout\\n'\n"
        "      printf 'build stderr\\n' >&2\n"
        "  out: artifacts/out.log\n"
        "  err: scratch\n"
        "  append_out: true\n\n"
        "## TOAS:CONTROL\n\n/approve\n"
    )
    session_path.write_text(transcript, encoding="utf-8")

    result = run_step(session_path=str(session_path))

    assert stdout_path.read_text(encoding="utf-8") == "existing\nbuild stdout\n"
    assert session_path.read_text(encoding="utf-8") == transcript
    records = [json.loads(line) for line in events_path.read_bytes().splitlines()]
    outcome = next(record for record in records if record.get("kind") == "state_tool_result")
    assert outcome["status"] == "completed"
    captures = outcome["captured_artifacts"]
    assert [capture["label"] for capture in captures] == ["out.log", "stderr"]
    stdout, stderr = [capture["descriptor"] for capture in captures]
    payload = outcome["result"][0]["payload"]
    assert (stdout["id"], stdout["path"]) == (payload["out_block_id"], payload["out_target"])
    assert (stderr["id"], stderr["path"]) == (payload["err_block_id"], payload["err_target"])
    assert (tmp_path / stderr["path"]).read_text(encoding="utf-8") == "build stderr\n"
    assert stderr["path"] in (result.rendered_text or "")


def test_approve_directive_grants_pending_shell_commands_and_executes_batch(tmp_path, monkeypatch):
    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    session_path.with_name("config.toml").write_text(
        '[shell]\nallowed_commands = ["echo"]\n', encoding="utf-8"
    )
    (tmp_path / "note.txt").write_text("hi\n", encoding="utf-8")
    transcript = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Approve and run\n"
        "pending_tools:\n"
        "- tool_name: read_file\n"
        "  args:\n"
        "    path: note.txt\n"
        "- tool_name: shell\n"
        "  args:\n"
        "    argv: [uname, -a]\n"
        "- tool_name: shell\n"
        "  args:\n"
        "    command: uname -s\n\n"
        "## TOAS:CONTROL\n\n/approve\n"
    )
    session_path.write_text(transcript, encoding="utf-8")
    projected = []
    out = run_step(
        session_path=str(session_path),
        session_text=transcript,
        on_projection_nodes=projected.extend,
    )
    assert "[OK] exec: exit=0" in (out.rendered_text or "")
    assert any(
        token in (out.rendered_text or "")
        for token in ("Darwin", "Linux", "MINGW", "MSYS", "CYGWIN")
    )

    assert out.rendered_text is not None
    assert 'Added session shell grants: ["uname"]' in out.rendered_text
    assert projected[0]["projection_lane"] == "control"
    assert 'Added session shell grants: ["uname"]' in projected[0]["content"]

    records = [json.loads(line) for line in events_path.read_bytes().splitlines()]
    approval = next(record for record in records if record.get("content") == "/approve")
    grant = next(record for record in records if record.get("kind") == "policy_override")
    assert grant["related_to"] == approval["id"]
    assert grant["payload"]["scope"] == "session"
    assert grant["payload"]["value"] == ["uname"]

    # Keep both the approval and its adopted output while editing the proposal.
    # The old approval cannot add a grant for the newly proposed executable.
    adopted = transcript.replace("uname", "whoami") + out.rendered_text
    before = events_path.read_bytes()
    packets = []
    result = run_step(
        session_path=str(session_path),
        session_text=adopted,
        generate_override=lambda packet: (
            packets.append(packet) or {"content": '{"state_patch": {}, "tool_calls": []}'}
        ),
    )
    assert len(packets) == 1
    assert "## TOAS:STATE/2" in (result.rendered_text or "")
    appended = events_path.read_bytes()
    assert appended.startswith(before)
    new_records = [json.loads(line) for line in appended[len(before) :].splitlines()]
    assert all(
        record.get("kind") not in {"state_tool_result", "policy_override"} for record in new_records
    )


def test_approve_directive_grants_path_executable(tmp_path, monkeypatch):
    import sys

    from toas.shell_grants import parse_shell_grant

    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Path executable\n"
        "pending_tools:\n"
        "- tool_name: shell\n"
        "  args:\n"
        f"    argv: [{sys.executable}, -c, \"print('path-ok')\"]\n\n"
        "## TOAS:USER\n\n/approve\n"
    )
    session_path.write_text(transcript, encoding="utf-8")
    out = run_step(session_path=str(session_path), session_text=transcript)
    assert "[OK] exec: exit=0" in (out.rendered_text or "")
    assert "path-ok" in (out.rendered_text or "")

    records = [json.loads(line) for line in events_path.read_bytes().splitlines()]
    grant = next(record for record in records if record.get("kind") == "policy_override")
    try:
        expected_grant = parse_shell_grant(sys.executable).raw
    except ValueError:
        expected_grant = f"glob:{sys.executable}"
    assert grant["payload"]["value"] == [expected_grant]


def test_approve_directive_grants_relative_slash_path_as_exact_and_non_exact_as_glob(
    tmp_path, monkeypatch
):
    import os
    import sys

    if sys.platform == "win32":
        pytest.skip("POSIX executable script test")

    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    exact_script = tmp_path / "scripts" / "check.sh"
    exact_script.parent.mkdir(parents=True)
    exact_script.write_text("#!/bin/sh\necho exact-path-ok\n", encoding="utf-8")
    os.chmod(exact_script, 0o755)

    spaced_script = tmp_path / "my scripts" / "check.sh"
    spaced_script.parent.mkdir(parents=True)
    spaced_script.write_text("#!/bin/sh\necho spaced-path-ok\n", encoding="utf-8")
    os.chmod(spaced_script, 0o755)

    transcript = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Relative path scripts\n"
        "pending_tools:\n"
        "- tool_name: shell\n"
        "  args:\n"
        '    argv: ["./scripts/check.sh"]\n'
        "- tool_name: shell\n"
        "  args:\n"
        '    argv: ["./my scripts/check.sh"]\n\n'
        "## TOAS:CONTROL\n\n/approve\n"
    )
    session_path.write_text(transcript, encoding="utf-8")
    out = run_step(session_path=str(session_path), session_text=transcript)
    assert "exact-path-ok" in (out.rendered_text or "")
    assert "spaced-path-ok" in (out.rendered_text or "")
    assert 'Added session shell grants: ["./scripts/check.sh", "glob:./my scripts/check.sh"]' in (
        out.rendered_text or ""
    )

    records = [json.loads(line) for line in events_path.read_bytes().splitlines()]
    grant = next(record for record in records if record.get("kind") == "policy_override")
    assert grant["payload"]["value"] == ["./scripts/check.sh", "glob:./my scripts/check.sh"]


def test_pending_shell_commands_wraps_non_exact_tokens_as_glob():
    from toas.runtime.state_step import pending_shell_commands

    assert pending_shell_commands(
        [
            {"tool_name": "shell", "args": {"argv": ["./scripts/check.sh"]}},
            {"tool_name": "shell", "args": {"argv": ["./my scripts/check.sh"]}},
            {
                "tool_name": "shell",
                "args": {"argv": [r"C:\Program Files (x86)\CMake\bin\cmake.exe"]},
            },
        ]
    ) == (
        "./scripts/check.sh",
        "glob:./my scripts/check.sh",
        r"C:\Program Files (x86)\CMake\bin\cmake.exe",
    )


def test_approve_pending_shell_commands_recognizes_normalized_windows_grant(tmp_path, monkeypatch):
    from toas.cli_state_input import PendingShellApprovalRequest, approve_pending_shell_commands
    from toas.config import OperatorConfig, ShellPolicy

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    events, lineage, missing = approve_pending_shell_commands(
        PendingShellApprovalRequest(
            events_path=events_path,
            events=[],
            approve_turn={"role": "control", "content": "/approve"},
            pending_tools=[
                {
                    "tool_name": "shell",
                    "args": {"argv": ["C:/Program Files/CMake/bin/cmake.exe", "--version"]},
                }
            ],
            state_lineage=[],
            operator_config=OperatorConfig(
                shell=ShellPolicy(allowed_commands=(r"C:\Program Files\CMake\bin\cmake.exe",))
            ),
            current_state_message_id=None,
            resolve_allowed_fn=lambda _l, cfg, _e: tuple(cfg.shell.allowed_commands),
            pending_cmds_fn=lambda _p: ("C:/Program Files/CMake/bin/cmake.exe",),
        )
    )
    assert missing == ()
    assert events == []
    assert lineage == []


def test_approve_directive_noop_when_already_allowed(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Already allowed\n"
        "pending_tools:\n"
        "- tool_name: shell\n"
        "  args:\n"
        "    argv: [ls, .]\n\n"
        "## TOAS:USER\n\n/approve\n"
    )
    session_path.write_text(transcript, encoding="utf-8")
    out = run_step(session_path=str(session_path), session_text=transcript)
    assert "[OK] exec: exit=0" in (out.rendered_text or "")


def test_approve_grant_is_detached_when_approve_turn_is_deleted(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    session_path.with_name("config.toml").write_text(
        '[shell]\nallowed_commands = ["echo"]\n', encoding="utf-8"
    )
    base_state = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Test transcript supremacy\n"
        "pending_tools:\n"
        "- tool_name: shell\n"
        "  args:\n"
        "    argv: [uname, -a]\n"
    )
    with_approve = base_state + "\n## TOAS:CONTROL\n\n/approve\n"
    session_path.write_text(with_approve, encoding="utf-8")
    out1 = run_step(session_path=str(session_path), session_text=with_approve)
    assert "[OK] exec: exit=0" in (out1.rendered_text or "")

    # Delete /approve from the transcript and step on STATE [[alpha]] again:
    # the grant must NOT persist on STATE [[alpha]].
    session_path.write_text(base_state, encoding="utf-8")
    out2 = run_step(session_path=str(session_path), session_text=base_state)
    assert "disallows command: uname" in (out2.rendered_text or "")


def test_projection_preserves_conversation_before_state_and_after_close():
    messages = [
        {"role": "user", "content": "Record the initial observation."},
        {"role": "control", "content": "/state Check display"},
        {"role": "state", "content": "state:\n  goal: Check display"},
        {"role": "user", "content": "The display is steady now.\n/done \t"},
        {"role": "control", "content": "No further changes."},
        {"role": "assistant", "content": "Display checked."},
        {"role": "user", "content": "Keep this literal line in ordinary chat:\n/done"},
        {"role": "assistant", "content": "Acknowledged."},
    ]
    assert project_llm_input_from_messages(messages) == [
        {"role": "user", "content": "Record the initial observation."},
        {"role": "assistant", "content": "Display checked."},
        {"role": "user", "content": "Keep this literal line in ordinary chat:\n/done"},
        {"role": "assistant", "content": "Acknowledged."},
    ]


def test_conversation_projection_keeps_episode_open_for_quoted_done():
    observation = "Keep this observation.\n\n~~~text\n/done\n~~~"
    messages = [
        {"role": "state", "content": "state: {goal: Inspect}"},
        {"role": "user", "content": observation},
        {"role": "assistant", "content": "I saw the example."},
    ]
    projected = project_llm_input_from_messages(messages)
    assert projected == [
        {"role": "user", "content": observation},
        {"role": "assistant", "content": "I saw the example."},
    ]


def test_state_step_reports_exact_parse_diagnostics_on_extra_brace(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = "## TOAS:STATE [[alpha]]\n\nstate:\n  goal: Recover\n"
    session_path.write_text(transcript, encoding="utf-8")

    bad_response = (
        'Apologies, fixing that.\n\n{"state_patch": {"progress": "ok"}}}, "tool_calls": []}'
    )
    with pytest.raises(ValueError) as exc_info:
        run_step(
            session_path=str(session_path),
            session_text=transcript,
            generate_override=lambda _p, **kw: {"content": bad_response},
        )
    msg = str(exc_info.value)
    assert "tool_calls" in msg
    assert "state_patch" in msg
    assert "trailing=" in msg


@pytest.mark.parametrize("wrapped", [True, False])
def test_rejected_state_response_remains_inspectable_and_inert(tmp_path, monkeypatch, wrapped):
    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = "## TOAS:STATE/1\n\nstate: {goal: Repair the proposal}\n"
    session_path.write_text(transcript)
    response = (
        "An invalid proposal. " * 20
        + "\n```text\n## TOAS:USER\n\n$ touch rejected-command-ran\n```\n"
        + "End of rejected response."
    )
    answer = {"content": response} if wrapped else response
    projection = []
    projected_turns = []
    with pytest.raises(ValueError, match="invalid state-step JSON response"):
        run_step(
            session_path=str(session_path),
            session_text=transcript,
            generate_override=lambda _packet: answer,
            on_projection_delta=projection.append,
            on_projection_nodes=projected_turns.extend,
        )
    assert len(projection) == 1
    assert projected_turns[0]["role"] == "user"
    assert projected_turns[0]["projection_replaces_answer"] is True
    visible = projection[0]
    assert "Rejected model response" in visible
    assert "kind=rejected_response source=model.state potency=inert" in visible
    assert response in visible
    assert session_path.read_text() == transcript
    before = events_path.read_bytes()
    rejected = next(
        row
        for line in before.splitlines()
        if (row := json.loads(line)).get("failure_phase") == "response_validation"
    )
    assert rejected["response_content"] == response

    recovered = []

    def correct(packet):
        recovered.append(packet)
        return {"content": '{"state_patch": {"repaired": true}, "tool_calls": []}'}

    adopted = transcript + visible
    session_path.write_text(adopted)
    outcome = run_step(
        session_path=str(session_path),
        session_text=adopted,
        generate_override=correct,
        on_projection_nodes=projected_turns.extend,
    )
    assert projected_turns[-1]["role"] == "state"
    assert projected_turns[-1]["projection_replaces_answer"] is True
    assert len(recovered) == 1
    assert recovered[0]["state"] == {"goal": "Repair the proposal"}
    observed = recovered[0]["observation"]["tool_outcomes"]
    assert response in observed[0]["result"][0]["content"]
    assert (
        "invalid state-step JSON response"
        in recovered[0]["observation"]["format_rejection"]["error"]
    )
    assert "repaired: true" in (outcome.rendered_text or "")
    assert not (tmp_path / "rejected-command-ran").exists()
    assert events_path.read_bytes().startswith(before)


@pytest.mark.parametrize(
    "opening, closing",
    [
        ("```text toas-output kind=rejected_response source=model.state potency=inert", "```"),
        ("~~~text", "~~~"),
        ("[[inert]]", "[[/inert]]"),
    ],
)
@pytest.mark.parametrize("directive", ["/done", "/approve", "/sync", "/infer-from missing"])
def test_fenced_state_directives_remain_observation_text(
    tmp_path,
    monkeypatch,
    directive,
    opening,
    closing,
):
    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    transcript = (
        "## TOAS:STATE/1\n\nstate: {goal: Observe without executing}\n"
        "pending_tools:\n- tool_name: read_file\n  args: {path: pending.txt}\n"
        "## TOAS:USER\n\n### RESULT\n\n"
        f"{opening}\n{directive}\n{closing}\n"
    )
    (tmp_path / "pending.txt").write_text("pending tool must not run")
    packets = []
    outcome = run_step(
        session_path=str(session_path),
        session_text=transcript,
        generate_override=lambda packet: (
            packets.append(packet) or {"content": '{"state_patch": {}, "tool_calls": []}'}
        ),
    )
    assert len(packets) == 1
    assert "## TOAS:STATE/2" in (outcome.rendered_text or "")
    assert directive in json.dumps(packets[0]["observation"])
    rows = [json.loads(line) for line in events_path.read_bytes().splitlines()]
    assert not any(
        row.get("kind") in {"state_tool_result", "policy_override", "state_key_designation"}
        for row in rows
    )


def test_state_step_retains_leading_prose_in_transcript_but_not_pure_packet(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    t1 = "## TOAS:STATE [[alpha]]\n\nstate:\n  goal: Retain prose\n"
    session_path.write_text(t1, encoding="utf-8")

    prose_plus_json = (
        "Good catches -- my apologies on both points.\n\n"
        '{"state_patch": {"progress": "explained"}, "tool_calls": [], "outcome": "continue"}'
    )
    out1 = run_step(
        session_path=str(session_path),
        session_text=t1,
        generate_override=lambda _p, **kw: {"content": prose_plus_json},
    )
    assert "## TOAS:ASSISTANT\n\nGood catches -- my apologies on both points." in (
        out1.rendered_text or ""
    )
    assert "## TOAS:STATE/2" in (out1.rendered_text or "")

    t2 = out1.transcript + "\n## TOAS:USER\n\nProceed.\n"
    session_path.write_text(t2, encoding="utf-8")
    packets = []

    def fake_gen2(packet, **kwargs):
        packets.append(packet)
        ans = {
            "state_patch": {"progress": "done"},
            "tool_calls": [],
            "outcome": "complete",
            "report": "All done.",
        }
        return {"content": json.dumps(ans)}

    out2 = run_step(session_path=str(session_path), session_text=t2, generate_override=fake_gen2)
    assert len(packets) == 1
    assert "Good catches" not in json.dumps(packets[0])
    assert "All done." in (out2.rendered_text or "")


def test_build_state_step_packet_skips_multiline_ref_without_oserror(tmp_path):
    from toas.runtime.state_step import build_state_step_packet

    multiline_ref = "````text toas-output kind=result\n" + ("x" * 300) + "\n````"
    long_segment_ref = "x" * 300
    packet = build_state_step_packet(
        state={"goal": "Inspect"},
        observation={
            "artifacts": {"listing": {"ref": multiline_ref}, "long": {"ref": long_segment_ref}}
        },
        events_path=tmp_path / ".toas" / "events.jsonl",
    )
    obs_dump = json.dumps(packet["observation"])
    assert "x" * 300 in obs_dump


@pytest.mark.parametrize("exit_role", ["USER", "CONTROL"])
def test_durable_episode_exit_retries_and_recovers_original_lineage(
    tmp_path, monkeypatch, exit_role
):
    from toas.graph import read_log
    from toas.operator_api import transcript_text

    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    before_episode = "## TOAS:USER\n\nBefore episode.\n\n"
    authored = (
        before_episode + "## TOAS:USER\n\n/state Verify\n\n"
        "## TOAS:STATE [[alpha]]\n\nstate: {goal: Verify}\n"
        "outcome: complete\nreport: Ready.\n\n"
        f"## TOAS:{exit_role}\n\nAuthored observation.\n/done  \nExtra prose.\n\n"
        "## TOAS:USER\n\nLast note before handoff.\n"
    )
    session_path.write_text(authored, encoding="utf-8")
    first = run_step(session_path=str(session_path), session_text=authored)
    assert first.rendered_text == "\n## TOAS:ASSISTANT\n\nReady.\n"
    original = events_path.read_bytes()
    repeated = run_step(session_path=str(session_path), session_text=authored)
    assert repeated.rendered_text == first.rendered_text
    assert events_path.read_bytes() == original

    original_handoff = read_log(str(events_path))[-1]
    edited = authored.replace("Last note before handoff.", "Edited final note.")
    assert (
        run_step(session_path=str(session_path), session_text=edited).rendered_text
        == first.rendered_text
    )
    rows = read_log(str(events_path))
    assert events_path.read_bytes().startswith(original)
    original_final_note = next(row for row in rows if row.get("id") == original_handoff["parent"])
    assert rows[-2]["parent"] == original_final_note["parent"]
    assert rows[-2]["content"] == "Edited final note."
    assert rows[-1]["parent"] == rows[-2]["id"]

    recovered = transcript_text(events_path=events_path, head_id=original_handoff["id"]).text
    assert recovered == authored + first.rendered_text
    assert session_path.read_text(encoding="utf-8") == authored
    requests = []

    def generate(messages, **kwargs):
        requests.append(project_llm_input_from_messages(messages))
        return {"role": "assistant", "content": "Continuing ordinary chat."}

    continued = recovered + "\n## TOAS:USER\n\nNext question.\n"
    run_step(session_path=str(session_path), session_text=continued, generate_override=generate)
    assert requests == [
        [
            {"role": "user", "content": "Before episode."},
            {"role": "assistant", "content": "Ready."},
            {"role": "user", "content": "Next question."},
        ]
    ]
    new_rows = read_log(str(events_path))[len(rows) :]
    assert [(row["content"], row["parent"]) for row in new_rows if row.get("role") == "user"] == [
        ("Next question.", original_handoff["id"]),
    ]


def test_ambiguous_done_does_not_choose_between_identical_state_parents(tmp_path, monkeypatch):
    from toas.graph import JournalIntegrityError

    state = {"role": "state", "content": "state: {goal: Verify}"}
    events_path, session_path = _setup_session(
        tmp_path,
        monkeypatch,
        [
            {**state, "id": "n1", "parent": None},
            {**state, "id": "n2", "parent": None},
        ],
    )
    before = events_path.read_bytes()
    with pytest.raises(
        JournalIntegrityError, match=r"duplicate_sibling.*'n1'.*'n2'.*rotate.*repair"
    ):
        run_step(
            session_path=str(session_path),
            session_text="## TOAS:STATE/1\n\nstate: {goal: Verify}\n\n## TOAS:USER\n\n/done\n",
        )
    assert events_path.read_bytes() == before


def test_state_close_ignores_fenced_done_before_assistant(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    authored = (
        "## TOAS:STATE/1\n\nstate: {goal: Verify}\n\n"
        "## TOAS:USER\n\n~~~text\n/done\n~~~\n\n"
        "## TOAS:ASSISTANT\n\nI saw the example.\n\n"
        "## TOAS:USER\n\nContinue.\n"
    )

    def generate(packet):
        assert packet["state"] == {"goal": "Verify"}
        return {"content": '{"state_patch": {}, "tool_calls": []}'}

    assert (
        "## TOAS:STATE/2"
        in run_step(
            session_path=str(session_path),
            session_text=authored,
            generate_override=generate,
        ).rendered_text
    )


def test_preview_and_exit_resolve_state_diff_without_running_a_model(tmp_path, monkeypatch, capsys):
    from toas.graph import append_state_step_records, read_log

    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    base = "## TOAS:STATE [[alpha]]\n\nstate: {goal: Original}\n"
    diff = (
        base + "\n## TOAS:STATE-DIFF [[alpha->beta]]\n\nstate_patch: {goal: Revised}\n\n"
        "## TOAS:CONTROL\n\n/done\n"
    )

    def step(text, **options):
        return run_step(
            session_path=str(session_path),
            session_text=text,
            generate_override=lambda *args, **kwargs: pytest.fail("exit must not call the model"),
            **options,
        )

    with pytest.raises(ValueError, match="state-diff turn has no earlier accepted state snapshot"):
        step(diff, preview=True)
    assert not events_path.read_bytes()

    step(base + "\n## TOAS:USER\n\n/done\n")
    capsys.readouterr()
    before = events_path.read_bytes()
    prior_count = len(before.splitlines())
    preview = step(diff, preview_response=True)
    assert events_path.read_bytes() == before
    result = step(diff)
    assert result.rendered_text == preview.rendered_text == "\n## TOAS:ASSISTANT\n\nGoal: Revised\n"
    assert events_path.read_bytes().startswith(before)
    new_messages = [row for row in read_log(str(events_path))[prior_count:] if row.get("role")]
    assert [row["role"] for row in new_messages] == ["state-diff", "control", "assistant"]
    assert new_messages[-1]["parent"] == new_messages[-2]["id"]

    seed = next(row for row in read_log(str(events_path)) if row.get("kind") == "state_snapshot")
    append_state_step_records(str(events_path), [{**seed, "state": {"progress": "Changed later"}}])
    after_new_snapshot = events_path.read_bytes()
    assert step(diff).rendered_text == result.rendered_text
    assert events_path.read_bytes() == after_new_snapshot


def test_rewound_state_does_not_leak_future_artifacts_or_observations(tmp_path, monkeypatch):
    from toas.runtime.state_step import build_state_step_packet

    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    (tmp_path / "note.txt").write_text("future spike\n", encoding="utf-8")
    initial = "## TOAS:STATE [[alpha]]\n\nstate: {goal: Verify}\n\n## TOAS:USER\n\nInspect note.\n"

    def generate_with_tool(packet):
        return {
            "content": json.dumps(
                {
                    "state_patch": {"step": 1},
                    "tool_calls": [
                        {
                            "tool_name": "read_file",
                            "label": "future_spike",
                            "target": "artifacts",
                            "arguments": {"path": "note.txt"},
                        }
                    ],
                    "outcome": "continue",
                }
            )
        }

    step1 = run_step(
        session_path=str(session_path),
        session_text=initial,
        generate_override=generate_with_tool,
    )
    assert "## TOAS:STATE/2" in step1.rendered_text

    # Execute the pending tool on STATE/2 so state_tool_result + captured_artifact are recorded.
    step2 = run_step(
        session_path=str(session_path),
        session_text=initial + step1.rendered_text,
        generate_override=lambda packet: {
            "content": '{"state_patch": {"step": 2}, "tool_calls": []}'
        },
    )
    assert "future spike" in step2.rendered_text

    # Rewind session.md back to the first TOAS:STATE turn, pruning the future tool episode.
    rewound = "## TOAS:STATE [[alpha]]\n\nstate: {goal: Verify}\n\n## TOAS:USER\n\nFresh branch.\n"
    packets: list[dict] = []

    def generate_fresh(packet):
        packets.append(packet)
        return {"content": '{"state_patch": {"branch": "fresh"}, "tool_calls": []}'}

    run_step(
        session_path=str(session_path),
        session_text=rewound,
        generate_override=generate_fresh,
    )
    assert len(packets) == 1
    assert "artifacts" not in packets[0]["state"]
    assert packets[0]["observation"].get("tool_outcomes") == []

    # Direct packet call with an unmaterialized state_message_id falls back cleanly.
    fallback = build_state_step_packet(
        events_path=events_path,
        state={"goal": "Verify"},
        observation={},
        state_message_id="unmaterialized_id",
    )
    assert fallback["state"]["goal"] == "Verify"


def test_elided_state_transcript_anchors_by_explicit_id_without_leaking_future(
    tmp_path, monkeypatch
):
    from toas.graph import format_short_message_id, read_log
    from toas.runtime.state_step import parse_state_turn, resolve_state_turn_protocol

    events_path, session_path = _setup_session(tmp_path, monkeypatch)
    (tmp_path / "note.txt").write_text("future spike\n", encoding="utf-8")

    # Build a 2-step history: STATE [[alpha]] -> STATE/2 (with tool capture on STATE/2).
    step1_text = "## TOAS:STATE [[alpha]]\n\nstate: {goal: Verify}\n\n## TOAS:USER\n\nSeed.\n"
    step1 = run_step(
        session_path=str(session_path),
        session_text=step1_text,
        generate_override=lambda p: {"content": '{"state_patch": {"step": 1}, "tool_calls": []}'},
    )
    assert "## TOAS:STATE/2" in step1.rendered_text

    # Find the materialized STATE/2 node ID (X), then advance a future episode after X with a tool capture.
    msgs_after_step1 = [r for r in read_log(str(events_path)) if "role" in r and "content" in r]
    anchor_node = msgs_after_step1[-1]
    anchor_id = anchor_node["id"]
    anchor_hint = format_short_message_id(anchor_id, [m["id"] for m in msgs_after_step1])

    future_step = run_step(
        session_path=str(session_path),
        session_text=step1_text + step1.rendered_text + "\n## TOAS:USER\n\nCapture future.\n",
        generate_override=lambda p: {
            "content": json.dumps(
                {
                    "state_patch": {"step": 2},
                    "tool_calls": [
                        {
                            "tool_name": "read_file",
                            "label": "future_spike",
                            "target": "artifacts",
                            "arguments": {"path": "note.txt"},
                        }
                    ],
                    "outcome": "continue",
                }
            )
        },
    )
    # Execute the future tool so captured_artifact is written AFTER anchor_id.
    run_step(
        session_path=str(session_path),
        session_text=step1_text
        + step1.rendered_text
        + "\n## TOAS:USER\n\nCapture future.\n"
        + future_step.rendered_text,
        generate_override=lambda p: {"content": '{"state_patch": {"step": 3}, "tool_calls": []}'},
    )

    # Now submit an elided transcript containing ONLY a STATE-DIFF anchored to X via protocol.anchor!
    elided = (
        f"## TOAS:STATE-DIFF [[alpha->elided]]\n\n"
        f"```yaml\n"
        f"protocol:\n"
        f"  handle: toas.state-step/1\n"
        f"  anchor: {anchor_hint}\n"
        f"state_patch:\n"
        f"  elided_branch: true\n"
        f"```\n\n"
        f"## TOAS:USER\n\nContinue from X.\n"
    )
    packets: list[dict] = []
    run_step(
        session_path=str(session_path),
        session_text=elided,
        generate_override=lambda p: (
            packets.append(p) or {"content": '{"state_patch": {"ok": true}, "tool_calls": []}'}
        ),
    )
    assert len(packets) == 1
    assert packets[0]["state"] == {"goal": "Verify", "step": 1, "elided_branch": True}
    assert "artifacts" not in packets[0]["state"]

    # Also test elided STATE turn matching anchor_node exactly via marker ID hint.
    elided_exact = (
        f"## TOAS:STATE/2 [{anchor_hint}]\n\n"
        f"{anchor_node['content']}\n\n"
        f"## TOAS:USER\n\nBranch from exact X.\n"
    )
    packets.clear()
    run_step(
        session_path=str(session_path),
        session_text=elided_exact,
        generate_override=lambda p: (
            packets.append(p) or {"content": '{"state_patch": {"exact": true}, "tool_calls": []}'}
        ),
    )
    assert len(packets) == 1
    assert "artifacts" not in packets[0]["state"]

    # Error cases: non-string anchor, missing anchor, ambiguous anchor.
    with pytest.raises(ValueError, match="protocol anchor must be a string"):
        parse_state_turn("## TOAS:STATE/1\n\nprotocol:\n  anchor: 123\nstate: {}\n")

    with pytest.raises(ValueError, match="not found in events"):
        run_step(
            session_path=str(session_path),
            session_text="## TOAS:STATE/1\n\nprotocol:\n  anchor: m_zzzzzzz\nstate: {}\n\n## TOAS:USER\n\nGo.\n",
        )

    with pytest.raises(ValueError, match="ambiguous explicit state anchor"):
        run_step(
            session_path=str(session_path),
            session_text="## TOAS:STATE/1\n\nprotocol:\n  anchor: m_\nstate: {}\n\n## TOAS:USER\n\nGo.\n",
        )

    # resolve_state_turn_protocol handles ID-like protocol.ref without failing on missing in-transcript label.
    resolved = resolve_state_turn_protocol({"ref": anchor_hint}, turns=[])
    assert resolved["handle"] == "toas.state-step/1"


def test_state_seed_loads_reserved_indicator_values(tmp_path, monkeypatch):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    outcome = run_step(
        session_path=str(session_path),
        session_text="## TOAS:USER\n\n/state verify seed\n",
        generate_override=lambda _msgs: {
            "content": (
                "```yaml\nstate:\n"
                "  references: [1, 2]\n"
                "  done_when: `jj status` on @ # ordinary comment\n"
                "  next_steps:\n    - @alice's check\n    - true\n"
                "  context: |\n    example: @keep verbatim\n"
                "  tag: retained\n"
                "```"
            )
        },
    )

    from toas.runtime.state_step import parse_state_turn

    assert outcome.rendered_text is not None
    state = parse_state_turn(outcome.rendered_text)
    assert state["state"]["done_when"] == "`jj status` on @"
    assert state["state"]["next_steps"] == ["@alice's check", True]
    assert state["state"]["references"] == [1, 2]
    assert state["state"]["context"] == "example: @keep verbatim\n"


@pytest.mark.parametrize(
    ("seed", "location", "original"),
    [
        ("goal: Verify seed\ndone_when: %status", "line 2, col 12", "done_when: %status"),
        ("goal: Verify seed\n@status: ready", "line 2, col 1", "@status: ready"),
        ("goal: Verify seed\ndone_when:\n  @status", "line 3, col 3", "@status"),
        (
            "goal: Verify seed\ncontext: [\n  status: @ready, done\n]",
            "line 3, col 11",
            "status: @ready, done",
        ),
        (
            "goal: Verify seed\ndone_when: `status`\ncontext: [",
            "line 2, col 12",
            "done_when: `status`",
        ),
    ],
)
def test_state_seed_yaml_error_surfaces_clear_single_line_diagnostic(
    tmp_path, monkeypatch, seed, location, original
):
    _, session_path = _setup_session(tmp_path, monkeypatch)
    outcome = run_step(
        session_path=str(session_path),
        session_text="## TOAS:USER\n\n/state verify seed\n",
        generate_override=lambda _msgs: {"content": f"```yaml\n{seed}\n```"},
    )
    assert outcome.completed is True
    assert outcome.error is None
    assert "invalid /state seed YAML:" in outcome.rendered_text
    assert location in outcome.rendered_text
    assert "Rejected `/state` seed YAML" in outcome.rendered_text
    assert original in outcome.rendered_text
