from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import sys
import threading
from pathlib import Path

import pytest

import toas.cli as cli
from toas.cli_usage import OFFLINE_USAGE, get_subcommand_help
from toas.graph import append_nodes, read_logical_history
from toas.graph_message_edges import message_events
from toas.operator_api import StepError, StepOutcome
from toas.runtime import offline_runner, step_generation_runtime
from toas.runtime.offline_runner import (
    BlockPacket,
    CommandNotificationSink,
    NotificationOutcome,
    OfflineRunOptions,
    classify_layer3_block,
    emit_block_notification,
    find_block_record,
    is_block_expired,
    list_pending_blocks,
    resume_offline,
    run_offline,
)

_MIXED_PLAN = """## TOAS:ASSISTANT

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
def offline_env(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    transcript = workspace / "session.md"
    transcript.write_text(_MIXED_PLAN, encoding="utf-8", newline="\n")
    (workspace / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=False, prefix_matchers="
        "{'touch': (lambda argv: argv == ['touch', 'prefix-marker'],)})\n",
        encoding="utf-8",
    )
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["touch", "mkdir"]\n',
        encoding="utf-8",
    )
    events = workspace / "events.jsonl"

    def run_cli(*args: str) -> str:
        monkeypatch.setattr(sys, "argv", ["toas", "offline", *args])
        cli.main()
        return capsys.readouterr().out

    return run_cli, workspace, transcript, events


def _split_plan(transcript: Path, plan_index: int | None) -> None:
    if plan_index is None:
        return
    commands = [
        {"tool_name": "shell", "args": {"argv": ["touch", "prefix-marker"]}},
        {"tool_name": "shell", "args": {"argv": ["mkdir", "denied-marker"]}},
        {"tool_name": "shell", "args": {"argv": ["touch", "suffix-marker"]}},
    ]
    split = 1 if plan_index == 1 else 2
    first = "\n".join(
        f"- tool_name: shell\n  args: {{argv: [{', '.join(call['args']['argv'])}]}}"
        for call in commands[:split]
    )
    second = json.dumps(commands[split:])
    transcript.write_text(
        f"## TOAS:ASSISTANT\n\n```yaml\n{first}\n```\n\n```json exec\n{second}\n```\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("plan_index", [None, 0, 1])
def test_permission_block_sink_and_allow_resume_loop(offline_env, capsys, plan_index):
    _run_cli, workspace, transcript, events = offline_env
    _split_plan(transcript, plan_index)
    sink_file = workspace / "notifications" / "latest.block.json"

    blocked = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=4, sink_path=sink_file, emit_stdout=True),
    )
    assert blocked.status == "blocked"
    assert blocked.block is not None
    assert blocked.block.block_kind == "permission"
    assert blocked.block.response_shape == "allow_deny"
    assert blocked.sink_path == str(sink_file.resolve())
    assert Path("prefix-marker").exists()
    assert not Path("denied-marker").exists()

    # Local sink file and stdout carry identical actionable JSON notification.
    sink_payload = json.loads(sink_file.read_text(encoding="utf-8"))
    stdout_payload = json.loads(capsys.readouterr().out)
    assert sink_payload == stdout_payload
    assert sink_payload["block_id"] == blocked.block.block_id
    assert sink_payload["run_id"] == blocked.run_id
    assert sink_payload["block_kind"] == "permission"
    assert sink_payload["response_shape"] == "allow_deny"
    assert sink_payload["decision"]["grant_denial"]["argv"] == ["mkdir", "denied-marker"]
    assert sink_payload["decision"]["grant_denial"]["plan_index"] == (plan_index or 0)
    assert (
        f"toas offline resume {blocked.block.block_id} --reply <allow|deny>"
        in sink_payload["resume_hint"]
    )

    # Durable history has block + run(blocked) without allocating message-event IDs for them.
    records = read_logical_history(str(events))
    assert any(
        r.get("kind") == "block" and r["payload"]["block_id"] == blocked.block.block_id
        for r in records
    )
    assert any(r.get("kind") == "run" and r["payload"]["status"] == "blocked" for r in records)
    assert all("role" in m and "id" in m for m in message_events(records))
    journal_prefix = events.read_bytes()
    request = next(r for r in records if r.get("kind") == "tool_request")
    denial = next(
        r for r in records if r.get("kind") == "tool_result" and "grant_denial" in r["payload"]
    )
    requests = (
        request["payload"]
        if plan_index is None
        else [item for plan in request["payload"]["plans"] for item in plan["requests"]]
    )
    assert denial["metadata"]["command_decision"] == requests[1]
    assert requests[2]["args"]["argv"] == ["touch", "suffix-marker"]
    prefix_time = Path("prefix-marker").stat().st_mtime_ns

    # Refuses starting a new run while blocked on the same session.
    with pytest.raises(ValueError, match="session is blocked"):
        run_offline(
            session_path=transcript,
            events_path=events,
            options=OfflineRunOptions(emit_stdout=False),
        )

    # Resume with allow: runs the exact blocked operation once, then calls the model to finish.
    seen_messages: list[list[dict]] = []

    def generate(messages: list[dict]) -> dict:
        seen_messages.append(messages)
        return {"role": "assistant", "content": "Directory created and task complete."}

    resumed = resume_offline(
        events_path=events,
        block_id=blocked.block.block_id,
        reply="allow",
        options=OfflineRunOptions(max_turns=4, emit_stdout=False, generate=generate),
    )
    assert resumed.status == "quiescent"
    assert resumed.run_id == blocked.run_id
    assert resumed.turns_executed == 2
    assert Path("denied-marker").is_dir()
    assert not Path("suffix-marker").exists()
    assert Path("prefix-marker").stat().st_mtime_ns == prefix_time
    assert len(seen_messages) == 1
    assert "suffix-marker" in str(seen_messages[0])
    assert "Directory created and task complete." in transcript.read_text(encoding="utf-8")

    # Append-only invariant: original journal bytes preserved; block_resolution + succeeded appended.
    assert events.read_bytes().startswith(journal_prefix)
    after = read_logical_history(str(events))
    assert list_pending_blocks(after) == []
    assert any(
        r.get("kind") == "block_resolution"
        and r.get("related_to") == blocked.block.block_id
        and r["payload"]["answer"] == "allow"
        for r in after
    )
    assert after[-1]["kind"] == "run" and after[-1]["payload"]["status"] == "succeeded"

    # Re-resolving an already-resolved block is rejected.
    with pytest.raises(ValueError, match="already resolved"):
        resume_offline(events_path=events, block_id=blocked.block.block_id, reply="allow")


def test_overlapping_offline_replies_resolve_block_once(offline_env, monkeypatch):
    _run_cli, _workspace, transcript, events = offline_env
    options = OfflineRunOptions(
        emit_stdout=False,
        generate=lambda _messages: {"role": "assistant", "content": "Decision delivered."},
    )
    blocked = run_offline(session_path=transcript, events_path=events, options=options)
    assert blocked.block is not None
    block_id = blocked.block.block_id
    with transcript.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    history_before = events.read_bytes()
    original_lock = offline_runner.journal_write_lock
    after_winner: dict[Path, bytes] = {}

    def admit_winner_before_lock(path):
        monkeypatch.setattr(offline_runner, "journal_write_lock", original_lock)
        winner = resume_offline(
            events_path=events, block_id=block_id, reply="allow", options=options, force=True
        )
        assert winner.status == "quiescent"
        after_winner.update({artifact: artifact.read_bytes() for artifact in (transcript, events)})
        return original_lock(path)

    monkeypatch.setattr(offline_runner, "journal_write_lock", admit_winner_before_lock)
    with pytest.raises(ValueError, match="already resolved"):
        resume_offline(
            events_path=events, block_id=block_id, reply="deny", options=options, force=True
        )

    assert after_winner == {artifact: artifact.read_bytes() for artifact in (transcript, events)}
    assert events.read_bytes().startswith(history_before)
    resolutions = [
        r for r in read_logical_history(str(events)) if r.get("kind") == "block_resolution"
    ]
    assert [record["payload"]["answer"] for record in resolutions] == ["allow"]
    assert transcript.read_text(encoding="utf-8").count("Operator decision for request") == 1
    assert Path("denied-marker").is_dir()
    assert not Path("suffix-marker").exists()


@pytest.mark.parametrize("plan_index", [None, 0, 1])
def test_permission_block_deny_resume_and_replay_from_history(offline_env, plan_index):
    _run_cli, workspace, transcript, events = offline_env
    _split_plan(transcript, plan_index)
    sink_dir = workspace / "sink-dir"
    sink_dir.mkdir()

    blocked = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=4, sink_path=sink_dir, emit_stdout=False),
    )
    assert blocked.status == "blocked" and blocked.block is not None
    assert blocked.sink_path == str((sink_dir / f"{blocked.block.block_id}.block.json").resolve())

    assert blocked.block.response_shape == "allow_deny"
    journal_prefix = events.read_bytes()
    prefix_time = Path("prefix-marker").stat().st_mtime_ns
    # Delete working transcript to verify replay reconstruction from events.jsonl.
    transcript.unlink()
    assert not transcript.exists()
    seen_messages: list[list[dict]] = []

    def generate(messages: list[dict]) -> dict:
        seen_messages.append(messages)
        assert "deny" in str(messages[-1]["content"]).lower()
        return {"role": "assistant", "content": "Understood; stopping without mkdir."}

    resumed = resume_offline(
        events_path=events,
        reply="deny",
        options=OfflineRunOptions(max_turns=4, emit_stdout=False, generate=generate),
    )
    assert resumed.status == "quiescent"
    assert transcript.exists()
    rebuilt = transcript.read_text(encoding="utf-8")
    assert "[OK] exec: exit=0" in rebuilt
    assert "[BLOCKED] exec: tool exec disallows runtime: mkdir denied-marker" in rebuilt
    assert "Understood; stopping without mkdir." in rebuilt
    assert len(seen_messages) == 1
    model_text = "\n".join(str(m.get("content", "")) for m in seen_messages[0])
    assert "prefix-marker" in model_text and "suffix-marker" in model_text
    assert "[OK] exec: exit=0" in model_text
    assert "[BLOCKED] exec: tool exec disallows runtime: mkdir denied-marker" in model_text
    assert "deny" in model_text.lower()
    assert not Path("denied-marker").exists()
    assert not Path("suffix-marker").exists()
    assert Path("prefix-marker").stat().st_mtime_ns == prefix_time
    assert events.read_bytes().startswith(journal_prefix)


def test_authorization_block_uses_free_text_resume(offline_env):
    _run_cli, workspace, transcript, events = offline_env
    (workspace / "policy.py").unlink()
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["touch"]\n',
        encoding="utf-8",
    )
    long_text = "x" * 600
    transcript.write_text(
        f"## TOAS:ASSISTANT\n\n{long_text}\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [mkdir, forbidden-dir]}\n"
        "```\n",
        encoding="utf-8",
    )

    blocked = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=4, emit_stdout=False),
    )
    assert blocked.status == "blocked" and blocked.block is not None
    assert blocked.block.block_kind == "authorization"
    assert any(item["content"].endswith("...") for item in blocked.block.context)
    assert blocked.block.response_shape == "free_text"
    assert '"<reply>"' in blocked.block.notification_payload()["resume_hint"]

    def generate(messages: list[dict]) -> dict:
        assert "Skip mkdir" in str(messages[-1]["content"])
        return {"role": "assistant", "content": "Skipped mkdir as instructed."}

    resumed = resume_offline(
        events_path=events,
        reply="Skip mkdir and summarize instead.",
        options=OfflineRunOptions(max_turns=4, emit_stdout=False, generate=generate),
    )
    assert resumed.status == "quiescent"
    assert "Skipped mkdir as instructed." in transcript.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "assistant_body",
    [
        "```yaml\n- tool_name: shell\n  args: {argv: [false]}\n```",
        "```bash exec\nfalse\n```",
        "```yaml\n- tool_name: read_file\n  args: {path: absent-offline-file.txt}\n```",
    ],
    ids=["yaml_shell", "bash_exec", "yaml_read_file"],
)
def test_layer2_recoverable_command_error_not_double_handled_as_block(offline_env, assistant_body):
    _run_cli, workspace, transcript, events = offline_env
    (workspace / "policy.py").unlink()
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["false"]\n',
        encoding="utf-8",
    )
    transcript.write_text(f"## TOAS:ASSISTANT\n\n{assistant_body}\n", encoding="utf-8")
    sink = workspace / "should-not-exist.json"

    # With turns remaining, step_bounded feeds Layer-2 error back to the model.
    def recover(_messages: list[dict]) -> dict:
        return {"role": "assistant", "content": "Recovered from non-zero exit."}

    outcome = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=4, sink_path=sink, emit_stdout=False, generate=recover),
    )
    assert outcome.status == "quiescent"
    assert outcome.block is None
    assert not sink.exists()
    assert list_pending_blocks(read_logical_history(str(events))) == []

    # Even on a 1-turn budget where StepError(recoverable=True) surfaces, it stays Layer 2 (error), never blocked.
    transcript.write_text(f"## TOAS:ASSISTANT\n\n{assistant_body}\n", encoding="utf-8")
    one_turn = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=1, sink_path=sink, emit_stdout=False),
    )
    assert one_turn.status == "error"
    assert one_turn.block is None
    assert not sink.exists()


def test_cli_offline_run_status_and_resume_end_to_end(offline_env, monkeypatch, capsys):
    run_cli, workspace, transcript, events = offline_env
    sink_file = workspace / "block.json"

    assert run_cli("status").strip() == "no pending blocks"

    with pytest.raises(SystemExit) as blocked_exit:
        run_cli("run", "--max-turns", "4", "--sink", str(sink_file))
    assert blocked_exit.value.code == 2
    emitted = json.loads(capsys.readouterr().out)
    block_id = emitted["block_id"]
    assert json.loads(sink_file.read_text(encoding="utf-8"))["block_id"] == block_id

    status_list = json.loads(run_cli("status"))
    assert len(status_list) == 1 and status_list[0]["block_id"] == block_id

    monkeypatch.setattr(
        step_generation_runtime,
        "generate_assistant_message",
        lambda _messages, **_kwargs: {"role": "assistant", "content": "All done via CLI."},
    )
    resume_out = run_cli("resume", block_id, "--reply", "allow", "--max-turns", "4")
    assert "quiescent" in resume_out
    assert Path("denied-marker").is_dir()
    assert "All done via CLI." in transcript.read_text(encoding="utf-8")
    assert run_cli("status").strip() == "no pending blocks"

    # Quiet completion emits nothing on stdout.
    assert run_cli("run", "--max-turns", "2", "--quiet") == ""
    assert not events.read_text(encoding="utf-8").endswith("blocked\n")


def test_cli_offline_error_and_edge_paths(offline_env, monkeypatch):
    run_cli, workspace, transcript, events = offline_env

    # Invalid max_turns
    with pytest.raises(SystemExit, match="positive integer"):
        run_cli("run", "--max-turns", "0")

    # Resume with no pending blocks
    with pytest.raises(SystemExit, match="no pending offline block"):
        run_cli("resume", "--reply", "allow")

    # Generation error propagates non-zero SystemExit
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [touch, prefix-marker]}\n"
        "```\n",
        encoding="utf-8",
    )

    def fail_gen(_messages, **_kwargs):
        raise RuntimeError("backend down")

    monkeypatch.setattr(step_generation_runtime, "generate_assistant_message", fail_gen)
    with pytest.raises(SystemExit, match="backend down"):
        run_cli("run", "--max-turns", "2")

    # Turn limit & interrupted statuses
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [touch, prefix-marker]}\n"
        "```\n",
        encoding="utf-8",
    )
    interrupted = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=2, emit_stdout=False, is_cancelled=lambda: True),
    )
    assert interrupted.status == "interrupted"

    limited = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=1, emit_stdout=False),
    )
    assert limited.status == "turn_limit"
    assert read_logical_history(str(events))[-1]["payload"]["status"] == "turn_limit"


def test_helpers_validation_truncation_and_concurrent_edit(offline_env, monkeypatch):
    _run_cli, workspace, transcript, events = offline_env

    # classify_layer3_block fallback when grant_denial is absent
    grant_only = StepOutcome(
        completed=False,
        quiescent=False,
        stop_reason="blocked",
        error=StepError("denied without struct", kind="grant_denial"),
    )
    classified = classify_layer3_block(grant_only)
    assert classified is not None
    assert classified[0] == "permission" and classified[1] == "free_text"
    assert classified[3] == "denied without struct"

    # Malformed block records are ignored; unknown block ID raises
    append_nodes(
        str(events),
        [
            {"kind": "block", "payload": "not-a-dict"},
            {"kind": "block", "payload": {"block_id": "incomplete"}},
            {"kind": "block_resolution", "payload": {"block_id": "resolved_only_in_payload"}},
        ],
    )
    with pytest.raises(ValueError, match="unknown offline block"):
        find_block_record(read_logical_history(str(events)), "missing-id")

    # Custom stream for emit_block_notification
    pkt = BlockPacket(
        block_id="blk_1",
        run_id="run_1",
        head_id="n1",
        block_kind="permission",
        response_shape="free_text",
        summary="blocked",
        decision={},
        context=(),
        session_path=str(transcript),
    )
    buf = io.StringIO()
    assert emit_block_notification(pkt, emit_stdout=True, stream=buf) is None
    assert '"block_id": "blk_1"' in buf.getvalue()

    # Approval packets keep the launch review instead of the raw transcript tail.
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [mkdir, denied-marker]}\n"
        "```\n",
        encoding="utf-8",
    )
    blocked = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=2, emit_stdout=False),
    )
    assert blocked.block is not None
    assert blocked.block.context == ()
    assert blocked.block.decision["launch"]["operation"]["args"]["argv"] == [
        "mkdir",
        "denied-marker",
    ]
    found_pkt, found_resolved = find_block_record(
        read_logical_history(str(events)), blocked.block.block_id
    )
    assert found_pkt.block_id == blocked.block.block_id and found_resolved is False

    # Empty or invalid allow_deny reply rejected
    with pytest.raises(ValueError, match="must not be empty"):
        resume_offline(events_path=events, block_id=blocked.block.block_id, reply="   ")
    with pytest.raises(ValueError, match="requires 'allow' or 'deny'"):
        resume_offline(events_path=events, block_id=blocked.block.block_id, reply="maybe")

    # Concurrent edit during step_bounded is detected before transcript adoption
    def edit_during_step(**_kwargs):
        transcript.write_text("## TOAS:USER\n\nConcurrent edit.\n", encoding="utf-8")
        return StepOutcome(
            completed=True, quiescent=True, rendered_text="## TOAS:ASSISTANT\n\nHi\n"
        )

    monkeypatch.setattr("toas.runtime.offline_runner.step_bounded", edit_during_step)
    other_session = workspace / "other.md"
    other_session.write_text("## TOAS:USER\n\nStart.\n", encoding="utf-8")

    def edit_other(**_kwargs):
        other_session.write_text("## TOAS:USER\n\nEdited.\n", encoding="utf-8")
        return StepOutcome(
            completed=True, quiescent=True, rendered_text="## TOAS:ASSISTANT\n\nHi\n"
        )

    monkeypatch.setattr("toas.runtime.offline_runner.step_bounded", edit_other)
    with pytest.raises(ValueError, match="transcript changed before adoption"):
        run_offline(
            session_path=other_session,
            events_path=events,
            options=OfflineRunOptions(emit_stdout=False),
        )


def test_notify_cmd_success_nonzero_timeout_and_custom_sink(offline_env, capsys):
    run_cli, workspace, transcript, events = offline_env
    captured = workspace / "hook-received.json"
    py = f'"{sys.executable}"'

    # 1. CLI --notify-cmd success: receives block JSON on stdin and records durable notification.
    if sys.platform != "win32":
        ok_cmd = f"cat > '{captured}'; echo sent-ok"
        fail_cmd = "echo 'webhook 502' >&2; exit 3"
        slow_cmd = "sleep 2"
        timeout_s = 0.02
    else:
        ok_cmd = (
            f'{py} -c "import pathlib, sys; '
            f"pathlib.Path(r'{captured}').write_text(sys.stdin.read(), encoding='utf-8'); "
            f"print('sent-ok')\""
        )
        fail_cmd = f"{py} -c \"import sys; sys.stderr.write('webhook 502\\n'); sys.exit(3)\""
        slow_cmd = f'{py} -c "import time; time.sleep(2)"'
        timeout_s = 0.05
    with pytest.raises(SystemExit) as blocked_exit:
        run_cli("run", "--max-turns", "4", "--notify-cmd", ok_cmd)
    assert blocked_exit.value.code == 2
    stdout_payload = json.loads(capsys.readouterr().out)
    hook_payload = json.loads(captured.read_text(encoding="utf-8"))
    assert hook_payload == stdout_payload
    assert hook_payload["state"] == "pending"

    records = read_logical_history(str(events))
    notif_records = [r for r in records if r.get("kind") == "block_notification"]
    assert len(notif_records) == 1
    assert notif_records[0]["related_to"] == stdout_payload["block_id"]
    assert notif_records[0]["payload"]["ok"] is True
    assert notif_records[0]["payload"]["channel"] == "notify_cmd"
    assert notif_records[0]["payload"]["detail"] == "sent-ok"
    assert notif_records[0]["payload"]["returncode"] == 0

    # 2. Direct notify_cmd option with non-zero exit: durable block preserved, failure recorded.
    s2 = workspace / "session2.md"
    s2.write_text(_MIXED_PLAN, encoding="utf-8", newline="\n")
    res_fail = run_offline(
        session_path=s2,
        events_path=events,
        options=OfflineRunOptions(max_turns=4, emit_stdout=False, notify_cmd=fail_cmd),
    )
    assert res_fail.status == "blocked" and res_fail.block is not None
    assert res_fail.notification is not None
    assert res_fail.notification.ok is False
    assert res_fail.notification.returncode == 3
    assert "webhook 502" in res_fail.notification.detail
    assert "webhook 502" in capsys.readouterr().err
    assert any(
        r.get("kind") == "block" and r["payload"]["block_id"] == res_fail.block.block_id
        for r in read_logical_history(str(events))
    )

    # 3. Timeout: bounded timeout records failure without crashing the durable block.
    s3 = workspace / "session3.md"
    s3.write_text(_MIXED_PLAN, encoding="utf-8", newline="\n")
    res_timeout = run_offline(
        session_path=s3,
        events_path=events,
        options=OfflineRunOptions(
            max_turns=4,
            emit_stdout=False,
            notify_sink=CommandNotificationSink(slow_cmd, timeout_s=timeout_s),
        ),
    )
    assert res_timeout.status == "blocked" and res_timeout.block is not None
    assert res_timeout.notification is not None
    assert res_timeout.notification.ok is False
    assert res_timeout.notification.returncode is None
    assert f"timed out after {timeout_s}s" in res_timeout.notification.detail
    assert "timed out" in capsys.readouterr().err

    # 4. Pluggable custom NotificationSink raising an exception is contained safely.
    s4 = workspace / "session4.md"
    s4.write_text(_MIXED_PLAN, encoding="utf-8", newline="\n")

    def boom_sink(_packet: BlockPacket, _payload_json: str) -> NotificationOutcome:
        raise RuntimeError("transport disconnected")

    res_boom = run_offline(
        session_path=s4,
        events_path=events,
        options=OfflineRunOptions(max_turns=4, emit_stdout=False, notify_sink=boom_sink),
    )
    assert res_boom.status == "blocked" and res_boom.notification is not None
    assert res_boom.notification.ok is False
    assert res_boom.notification.channel == "notify_sink"
    assert "transport disconnected" in res_boom.notification.detail
    assert "transport disconnected" in capsys.readouterr().err

    # Invalid notify timeout rejected.
    with pytest.raises(ValueError, match="notify_timeout_s must be a positive number"):
        CommandNotificationSink("echo ok", timeout_s=0)


def test_block_expiry_status_and_resume_force_semantics(offline_env, monkeypatch, capsys):
    run_cli, workspace, transcript, events = offline_env
    now = [1000.0]
    monkeypatch.setattr(offline_runner.time, "time", lambda: now[0])

    # Invalid --expire-after rejected.
    with pytest.raises(SystemExit, match="expire_after_s must be a positive number"):
        run_cli("run", "--expire-after", "0")

    # Block created at t=1000 with 60s expiry -> expires_at = 1060.0.
    with pytest.raises(SystemExit) as blocked_exit:
        run_cli("run", "--max-turns", "4", "--expire-after", "60")
    assert blocked_exit.value.code == 2
    emitted = json.loads(capsys.readouterr().out)
    block_id = emitted["block_id"]
    assert emitted["expires_at"] == 1060.0
    assert emitted["state"] == "pending"
    assert "--force" not in emitted["resume_hint"]

    # Before expiry (t=1059.5): status reports pending, is_block_expired is False.
    now[0] = 1059.5
    status_before = json.loads(run_cli("status"))
    assert len(status_before) == 1
    assert status_before[0]["state"] == "pending"
    assert status_before[0]["expires_at"] == 1060.0
    pending_pkts = list_pending_blocks(read_logical_history(str(events)))
    assert is_block_expired(pending_pkts[0], now=1059.5) is False

    # At/after expiry (t=1060.0): status reports expired and resume hint includes --force.
    now[0] = 1060.0
    assert is_block_expired(pending_pkts[0], now=1060.0) is True
    status_after = json.loads(run_cli("status"))
    assert status_after[0]["state"] == "expired"
    assert "--force" in status_after[0]["resume_hint"]

    # Starting a new run on the session with an expired block fails with clear guidance.
    with pytest.raises(ValueError, match="session has expired block"):
        run_offline(
            session_path=transcript,
            events_path=events,
            options=OfflineRunOptions(emit_stdout=False, clock=lambda: now[0]),
        )

    # Resuming without --force refuses the expired block and keeps it unresolved.
    with pytest.raises(SystemExit, match="has expired; pass --force"):
        run_cli("resume", block_id, "--reply", "allow")
    assert len(list_pending_blocks(read_logical_history(str(events)))) == 1

    # Resuming with --force succeeds, records forced=True on block_resolution, and completes.
    monkeypatch.setattr(
        step_generation_runtime,
        "generate_assistant_message",
        lambda _messages, **_kwargs: {"role": "assistant", "content": "Forced resume complete."},
    )
    out = run_cli("resume", block_id, "--reply", "allow", "--force", "--max-turns", "4")
    assert "quiescent" in out
    assert Path("denied-marker").is_dir()
    after = read_logical_history(str(events))
    assert list_pending_blocks(after) == []
    assert any(
        r.get("kind") == "block_resolution"
        and r.get("related_to") == block_id
        and r["payload"].get("forced") is True
        for r in after
    )


def test_cli_usage_exposes_offline_help(offline_env, monkeypatch, capsys):
    run_cli, _workspace, _transcript, _events = offline_env
    assert get_subcommand_help("offline") == OFFLINE_USAGE
    for token in (
        "toas offline run",
        "toas offline resume",
        "toas offline status",
        "--notify-cmd",
        "--expire-after",
        "--force",
        "edited",
    ):
        assert token in OFFLINE_USAGE

    with pytest.raises(SystemExit) as help_exc:
        run_cli("resume", "--help")
    assert help_exc.value.code == 0
    assert "edited" in capsys.readouterr().out

    for argv in (["toas", "offline", "--help"], ["toas", "help", "offline"]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert str(exc.value) == OFFLINE_USAGE


def test_paused_transcript_edit_guard_status_refusal_and_force_resume(
    offline_env, monkeypatch, capsys
):
    run_cli, _workspace, transcript, events = offline_env

    with pytest.raises(SystemExit) as blocked_exit:
        run_cli("run", "--max-turns", "4")
    assert blocked_exit.value.code == 2
    emitted = json.loads(capsys.readouterr().out)
    block_id = emitted["block_id"]
    assert "transcript_sha256" not in emitted
    assert "transcript_edited" not in emitted
    assert "--force" not in emitted["resume_hint"]

    expected_sha = hashlib.sha256(transcript.read_bytes()).hexdigest()
    block_records = [r for r in read_logical_history(str(events)) if r.get("kind") == "block"]
    assert len(block_records) == 1
    assert block_records[0]["payload"]["transcript_sha256"] == expected_sha

    # Unedited paused transcript omits transcript_edited in status.
    status_unedited = json.loads(run_cli("status"))
    assert len(status_unedited) == 1
    assert "transcript_edited" not in status_unedited[0]
    assert "--force" not in status_unedited[0]["resume_hint"]

    # Operator edits session.md while paused (takeover USER turn).
    edited_text = (
        transcript.read_text(encoding="utf-8") + "\n## TOAS:USER\n\nTakeover edit instead.\n"
    )
    transcript.write_text(edited_text, encoding="utf-8", newline="\n")
    events_before_refusal = events.read_bytes()

    status_edited = json.loads(run_cli("status"))
    assert status_edited[0]["state"] == "pending"
    assert status_edited[0]["transcript_edited"] is True
    assert status_edited[0]["resume_hint"].endswith(" --force")

    with pytest.raises(
        ValueError,
        match=r"\(paused transcript was edited\); resume with --force before starting a new run",
    ):
        run_offline(
            session_path=transcript,
            events_path=events,
            options=OfflineRunOptions(emit_stdout=False),
        )

    # Refuses resume without --force (both allow and deny), without mutating session/events or executing denied op.
    for reply in ("allow", "deny"):
        with pytest.raises(
            SystemExit,
            match=f"paused transcript .* was edited since block {block_id}; pass --force to resume anyway",
        ):
            run_cli("resume", block_id, "--reply", reply)
        assert not Path("denied-marker").exists()
        assert transcript.read_text(encoding="utf-8") == edited_text
        assert "Operator decision for request" not in transcript.read_text(encoding="utf-8")
        assert events.read_bytes() == events_before_refusal

    # Resuming with --force proceeds, records forced=True + transcript_edited=True, and continues stepping.
    monkeypatch.setattr(
        step_generation_runtime,
        "generate_assistant_message",
        lambda _messages, **_kwargs: {
            "role": "assistant",
            "content": "Adopted after forced resume.",
        },
    )
    out = run_cli("resume", block_id, "--reply", "deny", "--force", "--max-turns", "4")
    assert "quiescent" in out
    assert not Path("denied-marker").exists()
    assert "Adopted after forced resume." in transcript.read_text(encoding="utf-8")
    after = read_logical_history(str(events))
    assert list_pending_blocks(after) == []
    resolutions = [
        r for r in after if r.get("kind") == "block_resolution" and r.get("related_to") == block_id
    ]
    assert len(resolutions) == 1
    assert resolutions[0]["payload"]["forced"] is True
    assert resolutions[0]["payload"]["transcript_edited"] is True


def test_replay_allow_after_unlink_and_legacy_block_without_sha(offline_env):
    _run_cli, workspace, transcript, events = offline_env

    # 1. Deleting session.md while paused replays from history even for reply="allow" without --force.
    blocked = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=4, emit_stdout=False),
    )
    assert blocked.status == "blocked" and blocked.block is not None
    transcript.unlink()
    assert not transcript.exists()

    resumed = resume_offline(
        events_path=events,
        block_id=blocked.block.block_id,
        reply="allow",
        options=OfflineRunOptions(
            max_turns=4,
            emit_stdout=False,
            generate=lambda _msgs: {"role": "assistant", "content": "Allowed after replay."},
        ),
    )
    assert resumed.status == "quiescent"
    assert Path("denied-marker").is_dir()
    assert "Allowed after replay." in transcript.read_text(encoding="utf-8")

    # 2. Legacy kind="block" record lacking transcript_sha256 still works without --force.
    legacy_session = workspace / "legacy.md"
    legacy_session.write_text(
        "## TOAS:ASSISTANT\n\nLegacy prompt.\n", encoding="utf-8", newline="\n"
    )
    legacy_events = workspace / "legacy-events.jsonl"
    append_nodes(
        str(legacy_events),
        [
            {
                "kind": "block",
                "payload": {
                    "block_id": "blk_legacy123",
                    "run_id": "offline_legacy",
                    "head_id": None,
                    "block_kind": "authorization",
                    "response_shape": "free_text",
                    "summary": "Legacy block",
                    "decision": {"error": "denied"},
                    "context": [],
                    "session_path": str(legacy_session),
                },
            }
        ],
    )
    pending = list_pending_blocks(read_logical_history(str(legacy_events)))
    assert len(pending) == 1 and pending[0].block_id == "blk_legacy123"
    legacy_resumed = resume_offline(
        events_path=legacy_events,
        reply="Continue safely.",
        options=OfflineRunOptions(
            max_turns=2,
            emit_stdout=False,
            generate=lambda _msgs: {"role": "assistant", "content": "Legacy resumed."},
        ),
    )
    assert legacy_resumed.status == "quiescent"
    assert "Legacy resumed." in legacy_session.read_text(encoding="utf-8")


def test_single_turn_cli_resume_reports_turn_limit_and_preserves_errors(
    offline_env, monkeypatch, capsys
):
    run_cli, workspace, transcript, events = offline_env
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["mkdir", "false"]\n',
        encoding="utf-8",
    )
    (workspace / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=False, prefix_matchers={'false': (lambda _argv: True,)})\n",
        encoding="utf-8",
    )
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [mkdir, approved-marker]}\n"
        "```\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit) as blocked_exit:
        run_cli("run", "--max-turns", "1")
    assert blocked_exit.value.code == 2
    block_id = json.loads(capsys.readouterr().out)["block_id"]
    assert not Path("approved-marker").exists()
    journal_prefix = events.read_bytes()

    def unexpected_model(_messages, **_kwargs):
        raise AssertionError("single-turn allow resume must not call the model")

    monkeypatch.setattr(step_generation_runtime, "generate_assistant_message", unexpected_model)
    resume_out = run_cli("resume", block_id, "--reply", "allow", "--max-turns", "1")
    assert "turn_limit (1 turn(s))" in resume_out
    assert Path("approved-marker").is_dir()
    assert events.read_bytes().startswith(journal_prefix)

    appended = [
        json.loads(line) for line in events.read_bytes()[len(journal_prefix) :].splitlines()
    ]
    assert [r for r in appended if r.get("kind") == "block_resolution"][0]["payload"][
        "answer"
    ] == "allow"
    cmd_results = [r for r in appended if r.get("kind") == "command_result"]
    assert len(cmd_results) == 1 and cmd_results[0]["payload"]["ok"] is True
    assert not any(r.get("kind") == "llm_call" for r in appended)
    assert appended[-1]["kind"] == "run" and appended[-1]["payload"]["status"] == "turn_limit"

    # True single-turn command failure still exits non-zero and records error.
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: shell\n  args: {argv: [false]}\n```\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as err_exit:
        run_cli("run", "--max-turns", "1")
    assert err_exit.value.code != 0
    assert read_logical_history(str(events))[-1]["payload"]["status"] == "error"


def test_run_offline_continued_plan_feeds_all_results_and_preserves_layer3_block(
    offline_env, tmp_path
):
    _run_cli, workspace, transcript, events = offline_env
    (workspace / "policy.py").unlink()
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["ls"]\n',
        encoding="utf-8",
    )
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: read_file\n  continue_on_error: true\n  args: {path: absent-1.txt}\n"
        "- tool_name: python_script\n  continue_on_error: true\n  args: {script: \"open('ran.txt', 'a').write('once\\\\n')\"}\n"
        "- tool_name: shell\n  args: {argv: [ls, absent-2]}\n"
        "```\n",
        encoding="utf-8",
    )
    seen: list[list[dict]] = []
    outcome = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(
            max_turns=4,
            emit_stdout=False,
            generate=lambda msgs: (
                seen.append(msgs),
                {"role": "assistant", "content": "Finished continued plan."},
            )[1],
        ),
    )
    assert outcome.status == "quiescent"
    assert len(seen) == 1
    feedback = "\n".join(msg["content"] for msg in seen[0] if msg["role"] == "user")
    assert "[ERROR] read_file:" in feedback
    assert "[OK] python_script:" in feedback
    assert "[ERROR] exec:" in feedback
    assert (tmp_path / "ran.txt").read_text(encoding="utf-8") == "once\n"

    auth_session = workspace / "auth-continued.md"
    auth_events = workspace / "auth-events.jsonl"
    auth_session.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: read_file\n  continue_on_error: true\n  args: {path: absent.txt}\n"
        "- tool_name: shell\n  continue_on_error: true\n  args: {argv: [mkdir, blocked-dir]}\n"
        "```\n",
        encoding="utf-8",
    )
    blocked = run_offline(
        session_path=auth_session,
        events_path=auth_events,
        options=OfflineRunOptions(
            max_turns=4,
            emit_stdout=False,
            generate=lambda _m: pytest.fail("Layer-3 authorization in continued plan must block"),
        ),
    )
    assert blocked.status == "blocked"
    assert blocked.block is not None and blocked.block.block_kind == "authorization"


@pytest.mark.parametrize("plan_index", [None, 0, 1])
def test_replay_allow_after_unlink_preserves_paused_results(offline_env, plan_index):
    _run_cli, _workspace, transcript, events = offline_env
    _split_plan(transcript, plan_index)

    blocked = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=1, emit_stdout=False),
    )
    assert blocked.status == "blocked" and blocked.block is not None
    journal_prefix = events.read_bytes()
    prefix_time = Path("prefix-marker").stat().st_mtime_ns
    transcript.unlink()

    seen_messages: list[list[dict]] = []
    resumed = resume_offline(
        events_path=events,
        block_id=blocked.block.block_id,
        reply="allow",
        options=OfflineRunOptions(
            max_turns=4,
            emit_stdout=False,
            generate=lambda msgs: (
                seen_messages.append(msgs),
                {"role": "assistant", "content": "Approved directory created; suffix untouched."},
            )[1],
        ),
    )
    assert resumed.status == "quiescent"
    assert Path("prefix-marker").stat().st_mtime_ns == prefix_time
    assert Path("denied-marker").is_dir()
    assert not Path("suffix-marker").exists()
    assert events.read_bytes().startswith(journal_prefix)
    rebuilt = transcript.read_text(encoding="utf-8")
    assert rebuilt.count("[OK] exec: exit=0") == 2
    assert "[BLOCKED] exec: tool exec disallows runtime: mkdir denied-marker" in rebuilt
    assert len(seen_messages) == 1
    user_text = "\n".join(
        str(m.get("content", "")) for m in seen_messages[0] if m.get("role") == "user"
    )
    assert user_text.count("[OK] exec: exit=0") == 2
    assert "[BLOCKED] exec: tool exec disallows runtime: mkdir denied-marker" in user_text
    assert "/decision allow" in user_text
    assert "suffix-marker" in str(seen_messages[0][0]["content"])


def test_replay_free_text_multiturn_and_missing_results_fallbacks(
    offline_env, monkeypatch, tmp_path
):
    _run_cli, workspace, transcript, events = offline_env

    # 1. Free-text bash exec grant denial reconstructs [BLOCKED] shell_script observation.
    bash_dir = tmp_path / "bash_case"
    (bash_dir / ".toas").mkdir(parents=True)
    (bash_dir / ".toas" / "policy.py").write_text(
        (workspace / "policy.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (bash_dir / ".toas" / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["echo", "mkdir"]\n',
        encoding="utf-8",
    )
    bash_session = bash_dir / ".toas" / "session.md"
    bash_events = bash_dir / ".toas" / "events.jsonl"
    bash_session.write_text(
        "## TOAS:ASSISTANT\n\n```bash exec\necho hi\nmkdir denied-dir\n```\n", encoding="utf-8"
    )
    monkeypatch.chdir(bash_dir)
    bash_blocked = run_offline(
        session_path=bash_session,
        events_path=bash_events,
        options=OfflineRunOptions(emit_stdout=False),
    )
    assert bash_blocked.block is not None and bash_blocked.block.response_shape == "free_text"
    bash_session.unlink()
    seen_bash: list[list[dict]] = []
    bash_resumed = resume_offline(
        events_path=bash_events,
        reply="Skip mkdir.",
        options=OfflineRunOptions(
            emit_stdout=False,
            generate=lambda msgs: (
                seen_bash.append(msgs),
                {"role": "assistant", "content": "Bash skipped."},
            )[1],
        ),
    )
    assert bash_resumed.status == "quiescent"
    bash_model_text = "\n".join(str(m.get("content", "")) for m in seen_bash[0])
    assert "[BLOCKED] shell_script:" in bash_model_text
    assert "Skip mkdir." in bash_model_text

    # 2. Authorization block places [OK] + [ERROR] results before adopted Retry turn.
    auth_dir = tmp_path / "auth_case"
    (auth_dir / ".toas").mkdir(parents=True)
    (auth_dir / ".toas" / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["touch"]\n',
        encoding="utf-8",
    )
    auth_session = auth_dir / ".toas" / "session.md"
    auth_events = auth_dir / ".toas" / "events.jsonl"
    auth_session.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [touch, prefix-marker]}\n"
        "- tool_name: shell\n  args: {argv: [mkdir, auth-blocked]}\n"
        "```\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(auth_dir)
    auth_blocked = run_offline(
        session_path=auth_session,
        events_path=auth_events,
        options=OfflineRunOptions(emit_stdout=False),
    )
    assert auth_blocked.block is not None and auth_blocked.block.block_kind == "authorization"
    auth_session.unlink()
    seen_auth: list[list[dict]] = []
    auth_resumed = resume_offline(
        events_path=auth_events,
        reply="Do not retry mkdir.",
        options=OfflineRunOptions(
            emit_stdout=False,
            generate=lambda msgs: (
                seen_auth.append(msgs),
                {"role": "assistant", "content": "Auth handled."},
            )[1],
        ),
    )
    assert auth_resumed.status == "quiescent"
    auth_text = auth_session.read_text(encoding="utf-8")
    assert auth_text.index("[OK] exec: exit=0") < auth_text.index(
        "[ERROR] exec: tool exec disallows command: mkdir"
    )
    assert auth_text.index("[ERROR] exec: tool exec disallows command: mkdir") < auth_text.index(
        "Retry failed operation"
    )
    auth_model_text = "\n".join(str(m.get("content", "")) for m in seen_auth[0])
    assert "[OK] exec: exit=0" in auth_model_text
    assert "[ERROR] exec: tool exec disallows command: mkdir" in auth_model_text

    # 3. Multi-turn lineage does not duplicate earlier adopted RESULTs; unsupported_exec fallback also renders.
    mt_dir = tmp_path / "mt_case"
    (mt_dir / ".toas").mkdir(parents=True)
    (mt_dir / ".toas" / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=False, prefix_matchers={'touch': (lambda _argv: True,)})\n",
        encoding="utf-8",
    )
    (mt_dir / ".toas" / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n[shell]\nallowed_commands = ["touch", "mkdir"]\n',
        encoding="utf-8",
    )
    mt_session = mt_dir / ".toas" / "session.md"
    mt_events = mt_dir / ".toas" / "events.jsonl"
    monkeypatch.chdir(mt_dir)
    mt_session.write_text("## TOAS:USER\n\nStep 1 then step 2.\n", encoding="utf-8")
    turn = [0]

    def mt_gen(_msgs):
        turn[0] += 1
        if turn[0] == 1:
            return {
                "role": "assistant",
                "content": "```yaml\n- tool_name: shell\n  args: {argv: [touch, t1]}\n```",
            }
        return {
            "role": "assistant",
            "content": (
                "```ruby exec\nputs 'unsupported'\n```\n\n"
                "```yaml\n- tool_name: shell\n  args: {argv: [touch, t2]}\n"
                "- tool_name: shell\n  args: {argv: [mkdir, mt-denied]}\n```\n"
            ),
        }

    mt_blocked = run_offline(
        session_path=mt_session,
        events_path=mt_events,
        options=OfflineRunOptions(max_turns=6, emit_stdout=False, generate=mt_gen),
    )
    assert mt_blocked.status == "blocked" and mt_blocked.block is not None
    mt_session.unlink()
    seen_mt: list[list[dict]] = []
    mt_resumed = resume_offline(
        events_path=mt_events,
        reply="deny",
        options=OfflineRunOptions(
            max_turns=4,
            emit_stdout=False,
            generate=lambda msgs: (
                seen_mt.append(msgs),
                {"role": "assistant", "content": "Multi-turn done."},
            )[1],
        ),
    )
    assert mt_resumed.status == "quiescent"
    mt_rebuilt = mt_session.read_text(encoding="utf-8")
    assert mt_rebuilt.count("### RESULT") == 4
    assert "[ERROR] executable fence `ruby exec`" in mt_rebuilt
    mt_model_text = "\n".join(str(m.get("content", "")) for m in seen_mt[0])
    assert "[BLOCKED] exec: tool exec disallows runtime: mkdir mt-denied" in mt_model_text

    # 4. Synthetic blocks without tool_result records or without lineage fall back cleanly.
    no_msg_session = workspace / "no-msg.md"
    no_msg_events = workspace / "no-msg-events.jsonl"
    append_nodes(
        str(no_msg_events),
        [
            {
                "kind": "block",
                "payload": {
                    "block_id": "blk_nomsg",
                    "run_id": "offline_nomsg",
                    "head_id": None,
                    "block_kind": "authorization",
                    "response_shape": "free_text",
                    "summary": "No msg",
                    "decision": {"error": "denied"},
                    "context": [],
                    "session_path": str(no_msg_session),
                },
            }
        ],
    )
    assert (
        resume_offline(
            events_path=no_msg_events,
            reply="Proceed.",
            options=OfflineRunOptions(
                emit_stdout=False, generate=lambda _m: {"role": "assistant", "content": "OK."}
            ),
        ).status
        == "quiescent"
    )

    no_res_session = workspace / "no-res.md"
    no_res_events = workspace / "no-res-events.jsonl"
    append_nodes(
        str(no_res_events),
        [
            {"id": "m_root", "parent": None, "role": "user", "content": "Hello", "metadata": {}},
            {
                "kind": "block",
                "payload": {
                    "block_id": "blk_nores",
                    "run_id": "offline_nores",
                    "head_id": "m_root",
                    "block_kind": "permission",
                    "response_shape": "allow_deny",
                    "summary": "Missing results",
                    "decision": {"command_decision_id": "blk_nores"},
                    "context": [],
                    "session_path": str(no_res_session),
                },
            },
        ],
    )
    assert (
        resume_offline(
            events_path=no_res_events,
            reply="deny",
            options=OfflineRunOptions(
                emit_stdout=False,
                generate=lambda _m: {"role": "assistant", "content": "No results OK."},
            ),
        ).status
        == "quiescent"
    )

    no_res_ft_session = workspace / "no-res-ft.md"
    no_res_ft_events = workspace / "no-res-ft-events.jsonl"
    append_nodes(
        str(no_res_ft_events),
        [
            {"id": "m_root2", "parent": None, "role": "user", "content": "Hello", "metadata": {}},
            {
                "kind": "block",
                "payload": {
                    "block_id": "blk_nores_ft",
                    "run_id": "offline_nores_ft",
                    "head_id": "m_root2",
                    "block_kind": "authorization",
                    "response_shape": "free_text",
                    "summary": "Missing results",
                    "decision": {"error": "denied"},
                    "context": [],
                    "session_path": str(no_res_ft_session),
                },
            },
        ],
    )
    assert (
        resume_offline(
            events_path=no_res_ft_events,
            reply="Continue.",
            options=OfflineRunOptions(
                emit_stdout=False,
                generate=lambda _m: {"role": "assistant", "content": "No results ft OK."},
            ),
        ).status
        == "quiescent"
    )


@pytest.fixture(scope="module")
def _offline_replay_server():
    captured: list[dict] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            captured.append(json.loads(self.rfile.read(length).decode("utf-8")))
            raw = json.dumps(
                {
                    "id": "chatcmpl-test",
                    "object": "chat.completion",
                    "model": "test-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Fresh CLI quiescent."},
                            "finish_reason": "stop",
                        }
                    ],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format, *args):  # noqa: A002
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    try:
        yield server.server_address[1], captured
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("plan_index", "reply"),
    [
        (None, "allow"),
        (None, "deny"),
        (1, "deny"),
        (1, "allow"),
    ],
)
def test_cli_offline_fresh_process_missing_session_replay(
    tmp_path, monkeypatch, capsys, _offline_replay_server, plan_index, reply
):
    port, captured = _offline_replay_server
    captured.clear()
    work = tmp_path / "work"
    fake_home = tmp_path / "home"
    ws = work / ".toas"
    ws.mkdir(parents=True)
    fake_home.mkdir()
    transcript = ws / "session.md"
    events = ws / "events.jsonl"
    transcript.write_text(_MIXED_PLAN, encoding="utf-8", newline="\n")
    _split_plan(transcript, plan_index)
    (ws / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=False, prefix_matchers="
        "{'touch': (lambda argv: argv == ['touch', 'prefix-marker'],)})\n",
        encoding="utf-8",
    )
    (ws / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n'
        f'[llm]\nprovider = "openai"\nmodel = "test-model"\nbase_url = "http://127.0.0.1:{port}/v1"\n'
        '[shell]\nallowed_commands = ["touch", "mkdir"]\n',
        encoding="utf-8",
    )
    env_overrides = {
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "XDG_CONFIG_HOME": str(fake_home / ".config"),
        "TOAS_LLM_API_KEY": "sk-test",
    }

    def invoke_offline(*args: str) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "argv", ["toas", "offline", *args])
        try:
            cli.main()
            code = 0
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        out = capsys.readouterr()
        return code, out.out, out.err

    monkeypatch.chdir(work)
    for key in list(os.environ):
        if key.startswith("TOAS_LLM_"):
            monkeypatch.delenv(key, raising=False)
    for key, value in env_overrides.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    capsys.readouterr()

    rc1, out1, err1 = invoke_offline("run", "--max-turns", "1")
    assert rc1 == 2, (rc1, out1, err1)
    block_id = json.loads(out1)["block_id"]
    journal_prefix = events.read_bytes()
    prefix_time = (work / "prefix-marker").stat().st_mtime_ns
    transcript.unlink()

    rc2, out2, err2 = invoke_offline("resume", block_id, "--reply", reply, "--max-turns", "4")
    assert rc2 == 0, (rc2, out2, err2)
    assert "quiescent" in out2
    assert (work / "prefix-marker").stat().st_mtime_ns == prefix_time
    assert (work / "denied-marker").is_dir() is (reply == "allow")
    assert not (work / "suffix-marker").exists()
    assert events.read_bytes().startswith(journal_prefix)
    assert len(captured) == 1
    user_payload = "\n".join(m["content"] for m in captured[0]["messages"] if m["role"] == "user")
    assert "[OK] exec: exit=0" in user_payload
    assert "[BLOCKED] exec: tool exec disallows runtime: mkdir denied-marker" in user_payload
    assert reply in user_payload


@pytest.mark.parametrize("change", ["profile", "call"])
def test_offline_allow_rechecks_launch_even_with_force(offline_env, change):
    run, workspace, transcript, events = offline_env
    config = workspace / "config.toml"
    config.write_text(
        config.read_text()
        + """
[[shell.environment.profiles]]
name = "bound"
variables = { PRIVATE = "profile-canary" }
[[shell.environment.bindings]]
selector = "family:mkdir"
profile = "bound"
"""
    )
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: exec\n  args: {argv: [mkdir, marker], env: {LOCAL: call-canary}}\n"
        "```\n"
    )
    blocked = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=1, emit_stdout=False),
    )
    review = json.dumps(blocked.block.notification_payload())
    assert "canary" not in review
    assert "PRIVATE" in review and "LOCAL" in review
    prefix = events.read_bytes()
    assert b"profile-canary" not in prefix
    assert b"call-canary" not in prefix.split(b'"kind": "tool_result"', 1)[1]
    if change == "profile":
        config.write_text(config.read_text().replace("profile-canary", "changed"))
    else:
        transcript.write_text(transcript.read_text().replace("call-canary", "changed"))
    resume_offline(
        events_path=events,
        block_id=blocked.block.block_id,
        reply="allow",
        force=True,
        options=OfflineRunOptions(max_turns=1, emit_stdout=False),
    )
    assert "fresh decision" in transcript.read_text()
    assert events.read_bytes().startswith(prefix)
    assert not Path("marker").exists()
