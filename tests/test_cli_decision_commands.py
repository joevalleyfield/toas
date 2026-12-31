import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import toas.cli as cli
from toas.decision_messages import LocalDecisionInbox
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
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["touch", "mkdir"]\n'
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
        assert "[OK] exec" in messages[-1]["content"]
        raise RuntimeError("fixture model unavailable")

    monkeypatch.setattr(step_generation_runtime, "generate_assistant_message", fail_generation)

    with pytest.raises(SystemExit, match="llm generation failed.*fixture model unavailable"):
        run("start", "2")

    saved = transcript.read_text()
    assert saved.count("[OK] exec") == 1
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
        "tool_request",
        "tool_result",
        "llm_call",
        "llm_call",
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
            record
            for record in read_logical_history(str(journal))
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
    appended = [json.loads(line) for line in journal.read_bytes()[len(before) :].splitlines()]
    assert not any(record.get("kind") for record in appended)
    assert Path("prefix-marker").stat().st_mtime_ns == marker_time
    assert not Path("denied-marker").exists() and not Path("suffix-marker").exists()


def test_live_cli_retries_same_id_and_rejects_stale_or_unsafe_replies(
    decision_cli, monkeypatch, capsys
):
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
    poll_output = '{"choice":"defer"}'
    with pytest.raises(SystemExit, match="cannot adopt 'defer'"):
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


def test_local_cli_adopts_allow_and_executes_exact_operation_once(decision_cli):
    run, workspace, transcript = decision_cli
    decision_id = run("start", "2").split(":", 1)[0]
    journal = workspace / "events.jsonl"
    before_adopt = journal.read_bytes()
    marker_time = Path("prefix-marker").stat().st_mtime_ns

    assert f"{decision_id}: replied allow" in run("reply", decision_id, "allow")
    assert f"{decision_id}: adopted" in run("adopt", decision_id)
    assert f"{decision_id}: already adopted" in run("adopt", decision_id)
    assert journal.read_bytes() == before_adopt
    assert f"/decision allow {decision_id}" in transcript.read_text()
    assert not Path("denied-marker").exists() and not Path("suffix-marker").exists()

    calls = []

    def fail_if_called(messages):
        calls.append(messages)
        raise AssertionError("ordinary step after adopted allow should not call the model")

    outcome = step_bounded(max_turns=1, generate=fail_if_called)
    assert outcome.completed
    assert not calls
    assert "[OK] exec" in (outcome.rendered_text or "")
    assert Path("denied-marker").is_dir()
    assert Path("prefix-marker").stat().st_mtime_ns == marker_time
    assert not Path("suffix-marker").exists()

    # Applying the same decision ID a second time is rejected.
    replay = step_bounded(
        max_turns=1,
        session_text=f"## TOAS:USER\n\n/decision allow {decision_id}\n",
    )
    assert "already applied" in (replay.rendered_text or "")

    # Approval does not carry over to any later assistant operation.
    later = step_bounded(
        max_turns=1,
        pause_on_grant_denial=True,
        session_text=(
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: shell\n  args: {argv: [mkdir, second-denied]}\n"
            "- tool_name: shell\n  args: {argv: [touch, suffix-marker]}\n"
            "```\n"
        ),
    )
    assert later.stop_reason == "blocked"
    assert not Path("second-denied").exists() and not Path("suffix-marker").exists()


def test_wait_adopts_allow_reply_without_executing_until_ordinary_step(decision_cli, monkeypatch):
    run, workspace, transcript = decision_cli
    decision_id = run("start", "2").split(":", 1)[0]
    journal = (workspace / "events.jsonl").read_bytes()
    marker_time = Path("prefix-marker").stat().st_mtime_ns

    def receive_allow(_delay):
        assert run("reply", decision_id, "allow").strip().endswith("replied allow")

    monkeypatch.setattr("toas.runtime.command_decision_handoff.sleep", receive_allow)
    assert run("wait", decision_id).strip().endswith(": adopted")
    assert run("wait", decision_id).strip().endswith(": already adopted")
    assert (workspace / "events.jsonl").read_bytes() == journal
    assert not Path("denied-marker").exists()

    outcome = step_bounded(max_turns=1)
    assert "[OK] exec" in (outcome.rendered_text or "")
    assert Path("denied-marker").is_dir()
    assert Path("prefix-marker").stat().st_mtime_ns == marker_time
    assert not Path("suffix-marker").exists()


def _install_shadow_mkdir(directory: Path) -> None:
    directory.mkdir(exist_ok=True)
    if sys.platform.startswith("win"):
        (directory / "mkdir.cmd").write_text("@echo shadowed\r\n", encoding="utf-8")
    else:
        script = directory / "mkdir"
        script.write_text("#!/bin/sh\necho shadowed\n", encoding="utf-8")
        script.chmod(0o755)


def _block_mkdir(transcript: Path, run, *, name: str = "denied-marker") -> str:
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        f"- tool_name: shell\n  args: {{argv: [mkdir, {name}]}}\n"
        "```\n"
    )
    decision_id = run("start", "1").strip().splitlines()[-1].split(":", 1)[0]
    assert f"{decision_id}: replied allow" in run("reply", decision_id, "allow")
    assert f"{decision_id}: adopted" in run("adopt", decision_id)
    return decision_id


def test_allow_preserves_cwd_path_grant_and_workspace_checks(decision_cli, tmp_path):
    run, _workspace, transcript = decision_cli

    # Usage and unknown ID checks.
    bad_usage = step_bounded(max_turns=1, session_text="## TOAS:USER\n\n/decision deny nope\n")
    assert "usage: /decision allow <id>" in (bad_usage.rendered_text or "")
    unknown = step_bounded(max_turns=1, session_text="## TOAS:USER\n\n/decision allow missing-id\n")
    assert "no recorded command decision: missing-id" in (unknown.rendered_text or "")

    # Changing PATH to shadow mkdir refuses execution.
    path_id = _block_mkdir(transcript, run)
    shadow_bin = tmp_path / "shadow-bin"
    _install_shadow_mkdir(shadow_bin)
    path_changed = step_bounded(
        max_turns=1,
        session_text=(
            f"## TOAS:USER\n\n/env set PATH {shadow_bin}\n\n"
            f"## TOAS:USER\n\n/decision allow {path_id}\n"
        ),
    )
    assert "executable changed since denial" in (path_changed.rendered_text or "")
    assert not Path("denied-marker").exists()

    # Changing cwd via /cd refuses execution.
    cwd_id = _block_mkdir(transcript, run)
    subdir = tmp_path / "sub"
    subdir.mkdir()
    cwd_changed = step_bounded(
        max_turns=1,
        session_text=(f"## TOAS:USER\n\n/cd sub\n\n## TOAS:USER\n\n/decision allow {cwd_id}\n"),
    )
    assert "working directory changed since denial" in (cwd_changed.rendered_text or "")
    assert not (subdir / "denied-marker").exists() and not Path("denied-marker").exists()

    # Tightening workspace scope so cwd is outside workspace still blocks execution.
    ws_id = _block_mkdir(transcript, run)
    other_root = tmp_path / "other-root"
    other_root.mkdir()
    outside_ws = step_bounded(
        max_turns=1,
        session_text=(
            f"## TOAS:USER\n\n/workspace add {other_root}\n\n"
            f"## TOAS:USER\n\n/workspace remove {tmp_path}\n\n"
            f"## TOAS:USER\n\n/decision allow {ws_id}\n"
        ),
    )
    assert "disallows cwd outside workspace" in (outside_ws.rendered_text or "")
    assert not Path("denied-marker").exists()


def test_allow_rejects_missing_denial_metadata(decision_cli, tmp_path):
    _, workspace, _ = decision_cli
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n'
        '[shell]\nallowed_commands = ["missing-fixture-bin", "mkdir"]\n'
    )
    # Unresolvable executable at denial time cannot be approved later.
    missing_exe = step_bounded(
        max_turns=1,
        pause_on_grant_denial=True,
        session_text=(
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: shell\n  args: {argv: [missing-fixture-bin, arg]}\n```\n"
        ),
    )
    assert missing_exe.command_decision_id is not None
    res_no_exe = step_bounded(
        max_turns=1,
        session_text=f"## TOAS:USER\n\n/decision allow {missing_exe.command_decision_id}\n",
    )
    assert "missing recorded executable" in (res_no_exe.rendered_text or "")

    # Records missing required evidence cannot be approved.
    missing_cwd = step_bounded(
        max_turns=1,
        pause_on_grant_denial=True,
        session_text=(
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: shell\n  args: {argv: [mkdir, legacy-dir]}\n```\n"
        ),
    )
    assert missing_cwd.command_decision_id is not None
    missing_env = step_bounded(
        max_turns=1,
        pause_on_grant_denial=True,
        session_text="## TOAS:ASSISTANT\n\n```yaml\n- tool_name: exec\n  args: {argv: [mkdir, old-dir]}\n```\n",
    )
    missing_request = step_bounded(
        max_turns=1,
        pause_on_grant_denial=True,
        session_text="## TOAS:ASSISTANT\n\n```yaml\n- tool_name: exec\n  args: {argv: [mkdir, no-request]}\n```\n",
    )
    journal = workspace / "events.jsonl"
    records = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    records = [
        record
        for record in records
        if not (
            record.get("kind") == "tool_request"
            and record.get("metadata", {}).get("execution_id")
            == missing_request.command_decision_id
        )
    ]
    for rec in records:
        if (
            rec.get("kind") == "tool_result"
            and rec.get("metadata", {}).get("execution_id") == missing_cwd.command_decision_id
        ):
            rec["payload"].pop("grant_denial_cwd", None)
        if (
            rec.get("metadata", {}).get("execution_id") == missing_env.command_decision_id
            and rec.get("kind") == "tool_result"
        ):
            rec["payload"].pop("grant_denial_environment")
    journal.write_text("\n".join(json.dumps(rec) for rec in records) + "\n", encoding="utf-8")
    res_no_cwd = step_bounded(
        max_turns=1,
        session_text=f"## TOAS:USER\n\n/decision allow {missing_cwd.command_decision_id}\n",
    )
    assert "missing recorded working directory" in (res_no_cwd.rendered_text or "")
    assert not Path("legacy-dir").exists()
    res_no_env = step_bounded(
        max_turns=1,
        session_text=f"## TOAS:USER\n\n/decision allow {missing_env.command_decision_id}\n",
    )
    assert "missing recorded environment" in res_no_env.rendered_text
    assert not Path("old-dir").exists()
    res_no_request = step_bounded(
        max_turns=1,
        session_text=f"## TOAS:USER\n\n/decision allow {missing_request.command_decision_id}\n",
    )
    assert "missing or inconsistent command request" in res_no_request.rendered_text
    assert not Path("no-request").exists()


def test_allow_rejects_retargeted_working_directory_symlink(decision_cli, tmp_path):
    run, _, transcript = decision_cli
    original = tmp_path / "original"
    replacement = tmp_path / "replacement"
    original.mkdir()
    replacement.mkdir()
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(original, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        pytest.skip("creating directory symlinks requires Windows developer mode or privileges")

    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [mkdir, target-dir], cwd: alias}\n```\n"
    )
    decision_id = run("start", "1").split(":", 1)[0]
    alias.unlink()
    alias.symlink_to(replacement, target_is_directory=True)
    assert f"{decision_id}: replied allow" in run("reply", decision_id, "allow")
    assert f"{decision_id}: adopted" in run("adopt", decision_id)

    outcome = step_bounded(max_turns=1)
    assert "working directory changed since denial" in (outcome.rendered_text or "")
    assert not (original / "target-dir").exists()
    assert not (replacement / "target-dir").exists()


@pytest.mark.parametrize("alias", ["exec", "shell"])
@pytest.mark.parametrize(
    "change", ["none", "profile", "binding", "path", "session", "call", "host"]
)
def test_allow_binds_environment_and_submitted_pause(decision_cli, monkeypatch, change, alias):
    run, workspace, transcript = decision_cli
    monkeypatch.setenv("HOST_SETTING", "one")
    monkeypatch.setenv("DROP_ME", "hidden")
    config = workspace / "config.toml"
    config.write_text(
        config.read_text()
        + """
[[shell.environment.profiles]]
name = "boost"
variables = { BOOST_ROOT = "one", PRIVATE = "profile-canary" }
[[shell.environment.profiles]]
name = "bound"
variables = { BOUND = "one" }
[[shell.environment.bindings]]
selector = "family:mkdir"
profile = "bound"
"""
    )
    transcript.write_text(
        "## TOAS:USER\n\n/env use boost\n/env set LOCAL one\n/env unset DROP_ME\n\n"
        "## TOAS:ASSISTANT\n\n```yaml\n"
        f"- tool_name: {alias}\n  args: {{argv: [mkdir, marker], env: {{CALL: call-canary}}}}\n"
        "```\n"
    )
    decision_id = run("start", "1").split(":", 1)[0]
    review = LocalDecisionInbox(Path("inbox")).read(decision_id).what_happened
    assert all(name in review for name in ("boost", "BOUND", "LOCAL", "CALL", "PRIVATE"))
    assert "canary" not in review
    assert "bound" in review and "values hidden" in review
    assert '"unset": ["DROP_ME"]' in review
    journal = workspace / "events.jsonl"
    prefix = journal.read_bytes()
    assert b"profile-canary" not in prefix
    denial = read_logical_history(str(journal))[-1]
    assert "call-canary" not in json.dumps(denial)
    assert "TOAS_HEAD_MESSAGE_ID" not in review
    if change == "profile":
        config.write_text(config.read_text().replace("profile-canary", "changed"))
    if change == "binding":
        config.write_text(config.read_text().replace('BOUND = "one"', 'BOUND = "two"'))
    if change == "path":
        monkeypatch.setenv("PATH", os.environ["PATH"] + os.pathsep + str(workspace))
    if change == "session":
        transcript.write_text(transcript.read_text().replace("LOCAL one", "LOCAL two"))
    if change == "call":
        transcript.write_text(transcript.read_text().replace("call-canary", "other"))
    if change == "host":
        monkeypatch.setenv("HOST_SETTING", "two")
    run("reply", decision_id, "allow")
    run("adopt", decision_id)
    result = step_bounded(max_turns=1)
    assert journal.read_bytes().startswith(prefix)
    assert b"profile-canary" not in journal.read_bytes()
    if change == "none":
        assert "[OK] exec" in result.rendered_text
        assert Path("marker").is_dir()
    else:
        assert "fresh decision" in result.rendered_text
        assert not Path("marker").exists()
        if change == "profile":
            retry = step_bounded(
                max_turns=1, session_text=f"## TOAS:USER\n\n/decision allow {decision_id}\n"
            )
            assert "already applied" in retry.rendered_text
            assert not Path("marker").exists()
            fresh = _block_mkdir(transcript, run, name="marker")
            assert fresh != decision_id
            assert "[OK] exec" in step_bounded(max_turns=1).rendered_text
            assert Path("marker").is_dir()


def test_allow_once_even_with_repeated_intent_in_one_turn(decision_cli):
    run, _, transcript = decision_cli
    decision_id = _block_mkdir(transcript, run)
    with transcript.open("a") as stream:
        stream.write(f"/decision allow {decision_id}\n")
    outcome = step_bounded(max_turns=1)
    assert outcome.rendered_text.count("[OK] exec") == 1
    assert "already applied" in outcome.rendered_text
    assert Path("denied-marker").is_dir()


def test_standalone_approval_does_not_authorize_control_turn(decision_cli):
    run, _, transcript = decision_cli
    decision_id = _block_mkdir(transcript, run)
    outcome = step_bounded(
        max_turns=1, session_text=f"## TOAS:CONTROL\n\n/decision allow {decision_id}\n"
    )
    assert "only a user" in outcome.rendered_text
    assert not Path("denied-marker").exists()


def test_approval_checks_explicit_override_of_turn_provenance(decision_cli):
    run, workspace, transcript = decision_cli
    config = workspace / "config.toml"
    config.write_text(
        config.read_text()
        + """
[[shell.environment.profiles]]
name = "bound"
variables = { TOAS_HEAD_MESSAGE_ID = "one" }
[[shell.environment.bindings]]
selector = "family:mkdir"
profile = "bound"
"""
    )
    _block_mkdir(transcript, run)
    config.write_text(config.read_text().replace('"one"', '"two"'))
    outcome = step_bounded(max_turns=1)
    assert "launch environment changed" in outcome.rendered_text
    assert not Path("denied-marker").exists()
