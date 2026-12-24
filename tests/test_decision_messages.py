import json

import pytest

from toas.decision_messages import DecisionMessage, LocalDecisionInbox


@pytest.mark.parametrize("choice", ["allow", "deny"])
def test_local_decision_round_trip(tmp_path, choice):
    message = DecisionMessage(
        id="run-1_block-1",
        subject="Command needs permission",
        what_happened="The command was not run.",
        question="Allow this command?",
        choices=("allow", "deny"),
        source="events.jsonl#run-1_block-1",
    )
    inbox_path = tmp_path / "inbox"
    LocalDecisionInbox(inbox_path).publish(message)
    request = inbox_path / f"{message.id}.request.json"
    assert json.loads(request.read_text())["choices"] == ["allow", "deny"]

    operator = LocalDecisionInbox(inbox_path)
    assert operator.read(message.id) == message
    assert operator.poll(message.id) is None
    operator.reply(message.id, choice)
    operator.reply(message.id, choice)

    runner = LocalDecisionInbox(inbox_path)
    runner.publish(message)
    assert runner.poll(message.id) == choice
    with pytest.raises(FileExistsError):
        operator.reply(message.id, "deny" if choice == "allow" else "allow")
    assert runner.poll(message.id) == choice


def test_local_decision_rejects_unrecognized_ids_and_choices(tmp_path):
    inbox = LocalDecisionInbox(tmp_path)
    with pytest.raises(ValueError, match="invalid decision message ID"):
        inbox.poll("../elsewhere")
    with pytest.raises(FileNotFoundError):
        inbox.reply("unknown", "allow")
    with pytest.raises(ValueError, match="at least two distinct choices"):
        inbox.publish(
            DecisionMessage("one", "Subject", "Context", "Question?", ("yes", "yes"), "source")
        )

    inbox.publish(
        DecisionMessage("one", "Subject", "Context", "Question?", ("yes", "no"), "source")
    )
    with pytest.raises(ValueError, match="unknown choice"):
        inbox.reply("one", "yes for everything")
    (tmp_path / "one.reply.json").write_text('{"choice": "arbitrary value"}')
    with pytest.raises(ValueError, match="unknown choice"):
        inbox.poll("one")


@pytest.mark.parametrize(
    ("stdout", "message"),
    [("not json", "invalid JSON"), ("[]", "no choice field"), ('{"choice":1}', "invalid choice")],
)
def test_executable_decision_reports_invalid_poll(tmp_path, monkeypatch, stdout, message):
    import subprocess

    from toas.decision_messages import ExecutableDecisionTransport

    def completed(argv, **_kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(subprocess, "run", completed)
    with pytest.raises(RuntimeError, match=message):
        ExecutableDecisionTransport(tmp_path).poll("one")


def test_executable_decision_reports_missing_command_and_exit_code(tmp_path, monkeypatch):
    import subprocess

    from toas.decision_messages import ExecutableDecisionTransport

    transport = ExecutableDecisionTransport(tmp_path, executable=str(tmp_path / "absent"))
    with pytest.raises(RuntimeError, match="messaging poll failed"):
        transport.poll("one")

    def failed(argv, **_kwargs):
        return subprocess.CompletedProcess(argv, 3, "", "")

    monkeypatch.setattr(subprocess, "run", failed)
    with pytest.raises(RuntimeError, match="exit 3"):
        transport.poll("one")
