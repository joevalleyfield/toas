from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

import toas.cli as cli
from toas.graph import append_nodes, read_logical_history
from toas.graph_message_edges import message_events
from toas.operator_api import StepError, StepOutcome
from toas.runtime import step_generation_runtime
from toas.runtime.offline_runner import (
    BlockPacket,
    OfflineRunOptions,
    classify_layer3_block,
    emit_block_notification,
    find_block_record,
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
        '[runtime]\nstreaming_mode = "disabled"\n'
        '[shell]\nallowed_commands = ["touch", "mkdir"]\n',
        encoding="utf-8",
    )
    events = workspace / "events.jsonl"

    def run_cli(*args: str) -> str:
        monkeypatch.setattr(sys, "argv", ["toas", "offline", *args])
        cli.main()
        return capsys.readouterr().out

    return run_cli, workspace, transcript, events


def test_permission_block_sink_and_allow_resume_loop(offline_env, capsys):
    _run_cli, workspace, transcript, events = offline_env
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
    assert f"toas offline resume {blocked.block.block_id} --reply <allow|deny>" in sink_payload["resume_hint"]

    # Durable history has block + run(blocked) without allocating message-event IDs for them.
    records = read_logical_history(str(events))
    assert any(r.get("kind") == "block" and r["payload"]["block_id"] == blocked.block.block_id for r in records)
    assert any(r.get("kind") == "run" and r["payload"]["status"] == "blocked" for r in records)
    assert all("role" in m and "id" in m for m in message_events(records))
    journal_prefix = events.read_bytes()

    # Refuses starting a new run while blocked on the same session.
    with pytest.raises(ValueError, match="session is blocked"):
        run_offline(session_path=transcript, events_path=events, options=OfflineRunOptions(emit_stdout=False))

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
    assert len(seen_messages) == 1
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


def test_permission_block_deny_resume_and_replay_from_history(offline_env):
    _run_cli, workspace, transcript, events = offline_env
    sink_dir = workspace / "sink-dir"
    sink_dir.mkdir()

    blocked = run_offline(
        session_path=transcript,
        events_path=events,
        options=OfflineRunOptions(max_turns=4, sink_path=sink_dir, emit_stdout=False),
    )
    assert blocked.status == "blocked" and blocked.block is not None
    assert blocked.sink_path == str((sink_dir / f"{blocked.block.block_id}.block.json").resolve())

    # Delete working transcript to verify replay reconstruction from events.jsonl.
    transcript.unlink()
    assert not transcript.exists()

    def generate(messages: list[dict]) -> dict:
        assert "deny" in str(messages[-1]["content"]).lower()
        return {"role": "assistant", "content": "Understood; stopping without mkdir."}

    resumed = resume_offline(
        events_path=events,
        reply="deny",
        options=OfflineRunOptions(max_turns=4, emit_stdout=False, generate=generate),
    )
    assert resumed.status == "quiescent"
    assert transcript.exists()
    assert not Path("denied-marker").exists()
    assert "Understood; stopping without mkdir." in transcript.read_text(encoding="utf-8")


def test_authorization_block_uses_free_text_resume(offline_env):
    _run_cli, workspace, transcript, events = offline_env
    (workspace / "policy.py").unlink()
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n'
        '[shell]\nallowed_commands = ["touch"]\n',
        encoding="utf-8",
    )
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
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


def test_layer2_recoverable_command_error_not_double_handled_as_block(offline_env):
    _run_cli, workspace, transcript, events = offline_env
    (workspace / "policy.py").unlink()
    (workspace / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n'
        '[shell]\nallowed_commands = ["false"]\n',
        encoding="utf-8",
    )
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [false]}\n"
        "```\n",
        encoding="utf-8",
    )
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
    transcript.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: shell\n  args: {argv: [false]}\n"
        "```\n",
        encoding="utf-8",
    )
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
    assert limited.status == "error" or limited.status == "turn_limit"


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
    append_nodes(str(events), [
        {"kind": "block", "payload": "not-a-dict"},
        {"kind": "block", "payload": {"block_id": "incomplete"}},
        {"kind": "block_resolution", "payload": {"block_id": "resolved_only_in_payload"}},
    ])
    with pytest.raises(ValueError, match="unknown offline block"):
        find_block_record(read_logical_history(str(events)), "missing-id")

    # Custom stream for emit_block_notification
    pkt = BlockPacket(
        block_id="blk_1", run_id="run_1", head_id="n1", block_kind="permission",
        response_shape="free_text", summary="blocked", decision={}, context=(),
        session_path=str(transcript),
    )
    buf = io.StringIO()
    assert emit_block_notification(pkt, emit_stdout=True, stream=buf) is None
    assert '"block_id": "blk_1"' in buf.getvalue()

    # Long transcript turn triggers context truncation in block packet
    long_text = "x" * 600
    transcript.write_text(
        f"## TOAS:USER\n\n{long_text}\n\n"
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
    assert any(item["content"].endswith("...") for item in blocked.block.context)

    # Empty or invalid allow_deny reply rejected
    with pytest.raises(ValueError, match="must not be empty"):
        resume_offline(events_path=events, block_id=blocked.block.block_id, reply="   ")
    with pytest.raises(ValueError, match="requires 'allow' or 'deny'"):
        resume_offline(events_path=events, block_id=blocked.block.block_id, reply="maybe")

    # Concurrent edit during step_bounded is detected before transcript adoption
    def edit_during_step(**_kwargs):
        transcript.write_text("## TOAS:USER\n\nConcurrent edit.\n", encoding="utf-8")
        return StepOutcome(completed=True, quiescent=True, rendered_text="## TOAS:ASSISTANT\n\nHi\n")

    monkeypatch.setattr("toas.runtime.offline_runner.step_bounded", edit_during_step)
    other_session = workspace / "other.md"
    other_session.write_text("## TOAS:USER\n\nStart.\n", encoding="utf-8")

    def edit_other(**_kwargs):
        other_session.write_text("## TOAS:USER\n\nEdited.\n", encoding="utf-8")
        return StepOutcome(completed=True, quiescent=True, rendered_text="## TOAS:ASSISTANT\n\nHi\n")

    monkeypatch.setattr("toas.runtime.offline_runner.step_bounded", edit_other)
    with pytest.raises(ValueError, match="transcript changed before adoption"):
        run_offline(session_path=other_session, events_path=events, options=OfflineRunOptions(emit_stdout=False))
