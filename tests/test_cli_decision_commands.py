import json
import subprocess
import sys
from pathlib import Path

import pytest

import toas.cli as cli
from toas.operator_api import step_bounded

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


def test_local_cli_adopts_deny_once_before_an_ordinary_step(decision_cli):
    run, workspace, transcript = decision_cli
    output = run("start", "2")
    decision_id = output.split(":", 1)[0]
    assert "awaiting reply" in output
    adopted_pause = transcript.read_bytes()
    assert b"BLOCKED" in adopted_pause
    assert b"\n" not in adopted_pause.replace(b"\r\n", b"")
    journal = workspace / "events.jsonl"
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
