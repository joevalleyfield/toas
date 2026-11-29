import json
import subprocess
import sys
from pathlib import Path

import pytest

import toas.cli as cli
from toas.graph import append_nodes, read_logical_history
from toas.operator_api import step_bounded
from toas.runtime import step_generation_runtime

_PLAN = """## TOAS:ASSISTANT

```yaml
- tool_name: shell
  args: {argv: [touch, prefix-marker]}
- tool_name: shell
  args: {argv: [mkdir, denied-marker]}
- tool_name: shell
  args: {argv: [touch, suffix-marker]}
```
"""


@pytest.fixture
def decision_cli(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    transcript = workspace / "session.md"
    transcript.write_bytes(_PLAN.replace("\n", "\r\n").encode())
    (workspace / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=False, prefix_matchers="
        "{'touch': (lambda argv: argv == ['touch', 'prefix-marker'],)})\n"
    )
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n'
        '[shell]\nallowed_commands = ["touch", "mkdir"]\n'
    )

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["toas", "decision", "--state-dir", "inbox", *args])
        cli.main()
        return capsys.readouterr().out

    return run, workspace, transcript


def test_decision_start_adopts_completed_result_before_model_failure(decision_cli, monkeypatch):
    run, workspace, transcript = decision_cli
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [touch, prefix-marker]}\n"
        "```\n"
    )

    def fail_generation(messages, **kwargs):
        assert "[OK] shell" in messages[-1]["content"]
        raise RuntimeError("fixture model unavailable")

    monkeypatch.setattr(step_generation_runtime, "generate_assistant_message", fail_generation)

    with pytest.raises(SystemExit, match="llm generation failed.*fixture model unavailable"):
        run("start", "2")

    saved = transcript.read_text()
    assert saved.count("[OK] shell") == 1
    assert "toas-command-decision" not in saved
    assert not Path("inbox").exists()
    marker = Path("prefix-marker")
    marker_time = marker.stat().st_mtime_ns

    with pytest.raises(SystemExit, match="llm generation failed.*fixture model unavailable"):
        run("start", "1")

    assert marker.stat().st_mtime_ns == marker_time
    assert transcript.read_text() == saved
    records = read_logical_history(str(workspace / "events.jsonl"))
    assert [record["kind"] for record in records if "kind" in record] == [
        "tool_request", "tool_result", "llm_call", "llm_call",
    ]


@pytest.mark.parametrize("historical_denial", [False, True])
def test_local_cli_adopts_deny_once_before_an_ordinary_step(decision_cli, historical_denial):
    run, workspace, transcript = decision_cli
    output = run("start", "2")
    decision_id = output.split(":", 1)[0]
    assert "awaiting reply" in output
    adopted_pause = transcript.read_bytes()
    assert b"BLOCKED" in adopted_pause
    assert b"\n" not in adopted_pause.replace(b"\r\n", b"")
    journal = workspace / "events.jsonl"
    if historical_denial:
        source = next(
            record for record in read_logical_history(str(journal))
            if record.get("kind") == "tool_result" and "grant_denial" in record.get("payload", {})
        )
        denial = {
            "kind": "command_decision",
            "related_to": source["related_to"],
            "payload": {"execution_id": decision_id, "operation_index": 1, "choice": "deny"},
        }
        append_nodes(str(journal), [denial])
        assert denial in read_logical_history(str(journal))
    before = journal.read_bytes()
    marker_time = Path("prefix-marker").stat().st_mtime_ns

    assert f"{decision_id}: pending" in run("adopt", decision_id)
    assert transcript.read_bytes() == adopted_pause
    with pytest.raises(SystemExit, match="awaiting a command decision"):
        run("start", "2")
    assert f"{decision_id}: awaiting reply" in run("publish", decision_id)
    assert f"{decision_id}: replied deny" in run("reply", decision_id, "deny")
    assert f"{decision_id}: adopted" in run("adopt", decision_id)
    assert f"{decision_id}: already adopted" in run("adopt", decision_id)
    assert journal.read_bytes() == before

    reply = f"Operator decision for request {decision_id}: deny. Stop the current plan."
    assert transcript.read_text().count(reply) == 1
    calls = []

    def generate(messages):
        calls.append(messages)
        return {"role": "assistant", "content": "Plan stopped."}

    outcome = step_bounded(max_turns=1, generate=generate)
    assert outcome.quiescent
    assert len(calls) == 1
    assert "BLOCKED" in str(calls[0]) and reply in str(calls[0])
    appended = [json.loads(line) for line in journal.read_bytes()[len(before):].splitlines()]
    assert not any(record.get("kind") for record in appended)
    assert Path("prefix-marker").stat().st_mtime_ns == marker_time
    assert not Path("denied-marker").exists() and not Path("suffix-marker").exists()


def test_live_cli_retries_same_id_and_rejects_stale_or_unsafe_replies(decision_cli, monkeypatch, capsys):
    run, workspace, transcript = decision_cli
    published = []
    poll_output = '{"choice":null}'
    first_try = True
    options = ("--live-executable", "agent-messaging", "--session", str(transcript))

    run_subprocess = subprocess.run

    def fake_executable(argv, *args, **kwargs):
        nonlocal first_try
        if argv[:1] != ["agent-messaging"]:
            return run_subprocess(argv, *args, **kwargs)
        assert argv[2:4] == ["--state-dir", "inbox"]
        if argv[1] == "publish":
            message = json.loads(kwargs["input"])
            assert f"toas-command-decision: {message['id']}" in transcript.read_text()
            assert message["choices"] == ["allow", "deny"]
            published.append(message)
            if first_try:
                first_try = False
                return subprocess.CompletedProcess(argv, 1, "", "relay unavailable")
            return subprocess.CompletedProcess(argv, 0, "", "")
        assert argv[1] == "poll" and argv[4:] == ["--id", published[0]["id"]]
        return subprocess.CompletedProcess(argv, 0, poll_output, "")

    monkeypatch.setattr(subprocess, "run", fake_executable)
    with pytest.raises(SystemExit, match="messaging publish failed: relay unavailable"):
        run(*options, "start", "1")
    decision_id = published[0]["id"]
    assert f"{decision_id}: pause adopted" in capsys.readouterr().out
    assert "awaiting reply" in run(*options, "publish", decision_id)
    assert len(published) == 2 and published[0] == published[1]
    before = transcript.read_bytes()
    journal = (workspace / "events.jsonl").read_bytes()
    assert "pending" in run(*options, "adopt", decision_id)
    poll_output = '{"choice":"allow"}'
    with pytest.raises(SystemExit, match="cannot adopt 'allow'"):
        run(*options, "adopt", decision_id)
    with pytest.raises(SystemExit, match="answer live requests"):
        run(*options, "reply", decision_id, "deny")
    assert transcript.read_bytes() == before
    poll_output = '{"choice":"deny"}'
    assert "adopted" in run(*options, "adopt", decision_id)
    assert "already adopted" in run(*options, "adopt", decision_id)
    assert transcript.read_text().count(f"Operator decision for request {decision_id}: deny.") == 1

    transcript.write_bytes(before)
    with transcript.open("a") as stream:
        stream.write("\n## TOAS:USER\n\nOperator took over.\n")
    with pytest.raises(SystemExit, match="transcript is not awaiting"):
        run(*options, "adopt", decision_id)
    with pytest.raises(SystemExit, match="transcript is not awaiting"):
        run(*options, "publish", decision_id)
    assert transcript.read_text().endswith("Operator took over.\n")
    assert (workspace / "events.jsonl").read_bytes() == journal


def test_start_rejects_invalid_count_and_concurrent_edit(decision_cli, monkeypatch):
    run, _, transcript = decision_cli
    with pytest.raises(SystemExit, match="positive integer"):
        run("start", "0")

    from toas.operator_api import StepOutcome

    def step_and_edit(**_kwargs):
        transcript.write_text("## TOAS:USER\n\nUser saved an edit.\n")
        return StepOutcome(rendered_text="ignored output", command_decision_id="decision-1")

    monkeypatch.setattr("toas.runtime.command_decision_handoff.step_bounded", step_and_edit)
    with pytest.raises(SystemExit, match="transcript changed"):
        run("start", "1")
    assert transcript.read_text() == "## TOAS:USER\n\nUser saved an edit.\n"


def test_start_reports_quiescence_without_publishing(decision_cli):
    run, _, transcript = decision_cli
    transcript.write_text("## TOAS:ASSISTANT\n\nDone.\n")
    assert run("start", "1").strip() == "quiescent"
    assert not Path("inbox").exists()


def test_wait_adopts_a_later_reply_and_returns_control(decision_cli, monkeypatch):
    run, workspace, transcript = decision_cli
    decision_id = run("start", "2").split(":", 1)[0]
    before = transcript.read_bytes()
    journal = (workspace / "events.jsonl").read_bytes()
    delays = []

    def receive_reply(delay):
        delays.append(delay)
        assert transcript.read_bytes() == before
        assert run("reply", decision_id, "deny").strip().endswith("replied deny")

    monkeypatch.setattr("toas.runtime.command_decision_handoff.sleep", receive_reply)
    assert run("wait", decision_id).strip().endswith(": adopted")
    assert delays == [2.0]
    assert run("wait", decision_id).strip().endswith(": already adopted")
    assert delays == [2.0]
    assert transcript.read_text().count(f"Operator decision for request {decision_id}: deny.") == 1
    assert (workspace / "events.jsonl").read_bytes() == journal
    assert not Path("denied-marker").exists() and not Path("suffix-marker").exists()


def test_wait_times_out_and_preserves_the_pending_pause(decision_cli, monkeypatch, capsys):
    run, workspace, transcript = decision_cli
    decision_id = run("start", "2").split(":", 1)[0]
    before = transcript.read_bytes()
    journal = (workspace / "events.jsonl").read_bytes()
    now = 0.0
    delays = []

    def advance(delay):
        nonlocal now
        delays.append(delay)
        now += delay

    monkeypatch.setattr("toas.runtime.command_decision_handoff.monotonic", lambda: now)
    monkeypatch.setattr("toas.runtime.command_decision_handoff.sleep", advance)
    with pytest.raises(SystemExit) as exc:
        run("wait", decision_id, "--poll-interval", "2", "--timeout", "3")
    assert exc.value.code == 2
    assert capsys.readouterr().out.strip().endswith(": timed out")
    assert delays == [2.0, 1.0]
    assert transcript.read_bytes() == before
    assert (workspace / "events.jsonl").read_bytes() == journal
    for option, value in [("--poll-interval", "nan"), ("--timeout", "0")]:
        with pytest.raises(SystemExit, match="finite positive number"):
            run("wait", decision_id, option, value)
    assert run("adopt", decision_id).strip().endswith(": pending")


def test_wait_stops_if_operator_takes_over(decision_cli, monkeypatch):
    run, workspace, transcript = decision_cli
    decision_id = run("start", "2").split(":", 1)[0]
    journal = (workspace / "events.jsonl").read_bytes()

    def take_over(_delay):
        assert run("reply", decision_id, "deny").strip().endswith("replied deny")
        with transcript.open("a") as stream:
            stream.write("\n## TOAS:USER\n\nOperator took over.\n")

    monkeypatch.setattr("toas.runtime.command_decision_handoff.sleep", take_over)
    with pytest.raises(SystemExit, match="transcript is not awaiting"):
        run("wait", decision_id)
    assert transcript.read_text().endswith("Operator took over.\n")
    assert "Operator decision for request" not in transcript.read_text()
    assert (workspace / "events.jsonl").read_bytes() == journal
