from __future__ import annotations

import json
from pathlib import Path

import pytest

from toas import cli_session_commands
from toas.graph import (
    list_heads,
    message_lineage,
    project_llm_input,
    read_log,
    write_message_events,
)
from toas.operator_api import llm_input_messages
from toas.runtime.channel_step import resolve_channel_append_parent
from toas.runtime.step_context_runtime import extract_frontier_step_directive
from toas.transcript import TranscriptChannelError


def _write_session(tmp_path: Path, text: str) -> Path:
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir(parents=True, exist_ok=True)
    session.write_text(text, encoding="utf-8")
    return session


def test_open_channel_step_sidebar_help_and_meta_roundtrip(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    main_u, main_a = write_message_events(
        str(events_path),
        [
            {"role": "user", "content": "Main task question"},
            {"role": "assistant", "content": "Main task answer"},
        ],
    )

    session_text = (
        "## TOAS:USER\n\nMain task question\n\n"
        "## TOAS:ASSISTANT\n\nMain task answer\n\n"
        "## TOAS:CHANNEL meta\n"
        "Why did the model stop?\n"
    )
    _write_session(tmp_path, session_text)
    inspected = llm_input_messages(events_path=events_path, inspect_active_channel=True).messages

    seen_messages: list[list[dict]] = []

    def fake_generate(messages: list[dict]) -> dict:
        seen_messages.append(messages)
        return {
            "role": "assistant",
            "content": "Because it hit a stopping condition.",
            "marker": "## TOAS:ASSISTANT <!-- id=t1 -->",
            "_llm_call": {
                "request_messages": messages,
                "requested_model": "stub-model",
                "response_content": "Because it hit a stopping condition.",
                "attempt": 1,
                "max_attempts": 1,
            },
        }

    outcome = cli_session_commands.run_step(generate_override=fake_generate)
    out = capsys.readouterr().out
    assert outcome.completed is True
    assert outcome.turns_executed == 1
    assert seen_messages == [inspected]
    assert out.startswith("### TOAS:ASSISTANT <!-- id=t1 -->\n\nBecause it hit a stopping condition.")

    events = read_log(str(events_path))
    assert [h["id"] for h in list_heads(events)] == [main_a["id"]]
    side_heads = list_heads(events, channel="inline:1:meta")
    assert len(side_heads) == 1
    assert side_heads[0]["role"] == "assistant"
    assert side_heads[0]["metadata"]["channel_kind"] == "meta"
    assert any(
        e.get("kind") == "llm_call" and e.get("payload", {}).get("message_id") == side_heads[0]["id"]
        for e in events
    )

    # Stepping on assistant tail emits a blank ### TOAS:USER prompt without calling the model.
    assert outcome.transcript is not None
    _write_session(tmp_path, outcome.transcript)
    flip = cli_session_commands.run_step(generate_override=fake_generate)
    flip_out = capsys.readouterr().out
    assert flip.completed is False
    assert flip.turns_executed == 0
    assert flip_out.strip() == "### TOAS:USER"
    assert len(seen_messages) == 1

    # Adding a follow-up user turn continues the same side lineage.
    follow_up_text = outcome.transcript + "\n### TOAS:USER\n\nWhat should I try next?\n"
    _write_session(tmp_path, follow_up_text)
    outcome2 = cli_session_commands.run_step(
        generate_override=lambda msgs: {"role": "assistant", "content": "Try branching from main."}
    )
    out2 = capsys.readouterr().out
    assert outcome2.completed is True
    assert out2.startswith("### TOAS:ASSISTANT\n\nTry branching from main.")
    events2 = read_log(str(events_path))
    side_heads2 = list_heads(events2, channel="inline:1:meta")
    assert len(side_heads2) == 1
    side_lineage = message_lineage(events2, head_id=side_heads2[0]["id"])
    assert [m["role"] for m in side_lineage] == ["user", "assistant", "user", "assistant"]
    assert side_lineage[2]["parent"] == side_heads[0]["id"]

    # Closing the channel and resuming main ignores the closed channel.
    assert outcome2.transcript is not None
    closed_text = (
        outcome2.transcript
        + "\n## /TOAS:CHANNEL\n\n## TOAS:USER\n\nBack on main thread.\n"
    )
    _write_session(tmp_path, closed_text)
    main_seen: list[list[dict]] = []
    cli_session_commands.run_step(
        generate_override=lambda working: (
            main_seen.append(working),
            {"role": "assistant", "content": "Continuing main."},
        )[1]
    )
    capsys.readouterr()
    events3 = read_log(str(events_path))
    main_input = project_llm_input(events3)
    assert all("Why did the model stop?" not in m["content"] for m in main_input)
    assert main_input[-1]["content"] == "Continuing main."
    assert main_u["id"] in {m["id"] for m in message_lineage(events3)}


def test_open_channel_edit_branches_and_ambiguous_tie_refuses_cleanly(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"

    _write_session(tmp_path, "## TOAS:CHANNEL help id=h1\nFirst question\n")
    first = cli_session_commands.run_step(
        generate_override=lambda _: {"role": "assistant", "content": "Answer A"}
    )
    capsys.readouterr()

    # Edit assistant answer inside the channel -> branches from the first user turn.
    edited = (
        "## TOAS:CHANNEL help id=h1\nFirst question\n\n"
        "### TOAS:ASSISTANT\n\nAnswer B\n\n"
        "### TOAS:USER\n\nFollow-up on B\n"
    )
    _write_session(tmp_path, edited)
    cli_session_commands.run_step(
        generate_override=lambda _: {"role": "assistant", "content": "Answer B2"}
    )
    capsys.readouterr()
    events = read_log(str(events_path))
    assert len(list_heads(events, channel="h1")) == 2

    # Continuing from the longer B branch selects it unambiguously.
    continued = edited + "\n### TOAS:ASSISTANT\n\nAnswer B2\n\n### TOAS:USER\n\nThird turn\n"
    _write_session(tmp_path, continued)
    cli_session_commands.run_step(
        generate_override=lambda _: {"role": "assistant", "content": "Answer B3"}
    )
    capsys.readouterr()
    assert first.completed is True

    # Kind mismatch refuses without touching the journal.
    before = events_path.read_bytes()
    _write_session(tmp_path, "## TOAS:CHANNEL meta id=h1\nWrong kind\n")
    with pytest.raises(ValueError, match="channel kind does not match"):
        cli_session_commands.run_step(generate_override=lambda _: {"role": "assistant", "content": "x"})
    assert events_path.read_bytes() == before

    # Distinct-parent tie refuses before calling model or modifying journal.
    u_a, = write_message_events(
        str(events_path),
        [{"role": "user", "content": "Shared", "parent": "n0", "metadata": {"channel": "tie", "channel_kind": "sidebar"}}],
    )
    write_message_events(
        str(events_path),
        [{"role": "user", "content": "Shared", "parent": u_a["id"], "metadata": {"channel": "tie", "channel_kind": "sidebar"}}],
    )
    # Create a second distinct branch that has identical first-turn content under a different parent:
    u_other, = write_message_events(
        str(events_path),
        [{"role": "user", "content": "Other", "parent": "n0", "metadata": {"channel": "tie2", "channel_kind": "sidebar"}}],
    )
    b1, = write_message_events(
        str(events_path),
        [{"role": "user", "content": "Same", "parent": u_a["id"], "metadata": {"channel": "tie2", "channel_kind": "sidebar"}}],
    )
    b2, = write_message_events(
        str(events_path),
        [{"role": "user", "content": "Same", "parent": u_other["id"], "metadata": {"channel": "tie2", "channel_kind": "sidebar"}}],
    )
    assert b1["id"] != b2["id"]
    tie_events = read_log(str(events_path))
    # Two heads whose lineages have equal prefix length 0? Both yield "n0" (same parent, not ambiguous).
    assert resolve_channel_append_parent(
        tie_events, channel_id="tie2", kind="sidebar", authored_turns=[{"role": "user", "content": "Fresh"}]
    ) == (0, "n0")

    # Two heads that both match a 1-turn prefix via distinct node IDs (different parents -> distinct IDs) tie ambiguously.
    b3, = write_message_events(
        str(events_path),
        [{"role": "user", "content": "X", "parent": b1["id"], "metadata": {"channel": "tie3", "channel_kind": "sidebar"}}],
    )
    b4, = write_message_events(
        str(events_path),
        [{"role": "user", "content": "X", "parent": b2["id"], "metadata": {"channel": "tie3", "channel_kind": "sidebar"}}],
    )
    assert b3["id"] != b4["id"]
    # Simulate two distinct side-root heads with identical content via synthetic events:
    synthetic_events = [
        {"id": "m_a", "parent": "n0", "role": "user", "content": "Same", "metadata": {"channel": "amb", "channel_kind": "sidebar"}},
        {"id": "m_b", "parent": "n0", "role": "user", "content": "Same", "metadata": {"channel": "amb", "channel_kind": "sidebar"}},
    ]
    with pytest.raises(ValueError, match="ambiguous channel lineage"):
        resolve_channel_append_parent(
            synthetic_events,
            channel_id="amb",
            kind="sidebar",
            authored_turns=[{"role": "user", "content": "Same"}, {"role": "user", "content": "Next"}],
        )


def test_open_channel_refusal_leaves_empty_journal_and_empty_channel_prompts(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"

    _write_session(tmp_path, "## TOAS:CHANNEL help continue=old\nQuestion\n")
    with pytest.raises(TranscriptChannelError, match="continued channels is pending"):
        cli_session_commands.run_step()
    assert events_path.read_text(encoding="utf-8") == ""

    # --infer-from is rejected on open channels too.
    _write_session(tmp_path, "## TOAS:CHANNEL sidebar\nHello\n")
    with pytest.raises(ValueError, match="--infer-from"):
        cli_session_commands.run_step(infer_from="n1")
    assert events_path.read_text(encoding="utf-8") == ""

    # Empty open channel emits ### TOAS:USER without appending records.
    _write_session(tmp_path, "## TOAS:CHANNEL help\n")
    outcome = cli_session_commands.run_step()
    out = capsys.readouterr().out
    assert outcome.completed is False
    assert out.strip() == "### TOAS:USER"
    assert events_path.read_text(encoding="utf-8") == ""

    # extract_frontier_step_directive leaves open channels untouched.
    raw = "## TOAS:CHANNEL help\n/step 3\n"
    assert extract_frontier_step_directive(raw) == (None, raw)


def test_open_channel_preview_and_streaming_callbacks(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_session(tmp_path, "## TOAS:CHANNEL sidebar\nPing\n")

    # Preview request + response with override does not create journal.
    outcome = cli_session_commands.run_step(
        preview=True,
        preview_response=True,
        generate_override=lambda msgs: {"role": "assistant", "content": f"pong:{msgs[-1]['content']}"},
    )
    out = capsys.readouterr().out
    assert outcome.completed is False
    assert not events_path.exists()
    lines = out.strip().splitlines()
    payload = json.loads("\n".join(lines[:-1]))
    assert payload["phase"] == "infer"
    assert payload["messages"] == [{"role": "user", "content": "Ping"}]
    assert lines[-1] == "pong:Ping"

    # Preview on empty/assistant channel reports no_inference.
    _write_session(tmp_path, "## TOAS:CHANNEL sidebar\n")
    no_inf = cli_session_commands.run_step(preview=True)
    out_no_inf = capsys.readouterr().out
    assert no_inf.completed is False
    assert json.loads(out_no_inf)["phase"] == "no_inference"

    # Preview response without override exercises generation_runner.execute_with_retry.
    _write_session(tmp_path, "## TOAS:CHANNEL sidebar\nPing2\n")
    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message",
        lambda messages, **kwargs: {"role": "assistant", "content": f"live:{messages[-1]['content']}"},
    )
    cli_session_commands.run_step(preview_response=True)
    assert capsys.readouterr().out.strip() == "live:Ping2"
    assert not events_path.exists()

    # Real generation path + projection callbacks + stream_state emitted newline.
    nodes_seen: list[list[dict]] = []
    deltas_seen: list[str] = []

    def _fake_stream(messages, **kwargs):
        if kwargs.get("on_delta"):
            kwargs["on_delta"]("streamed")
        return {"role": "assistant", "content": "streamed"}

    monkeypatch.setattr("toas.runtime.step_generation_runtime.generate_assistant_message", _fake_stream)
    outcome_live = cli_session_commands.run_step(
        stream_stdout_enabled=True,
        on_projection_nodes=nodes_seen.append,
        on_projection_delta=deltas_seen.append,
    )
    assert outcome_live.completed is True
    assert len(nodes_seen) == 1
    assert nodes_seen[0][0]["marker"] == "### TOAS:ASSISTANT"
    assert any("### TOAS:ASSISTANT" in delta for delta in deltas_seen)
    assert events_path.exists()


def test_open_channel_api_key_error_exits_and_emitted_stdout_newline(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _write_session(tmp_path, "## TOAS:CHANNEL sidebar\nHi")

    # Non-callback emitted stream path prints leading newline before canonical block.
    def _fake_stream(messages, **kwargs):
        if kwargs.get("on_delta"):
            kwargs["on_delta"]("hi")
        return {"role": "assistant", "content": "hi"}

    monkeypatch.setattr("toas.runtime.step_generation_runtime.generate_assistant_message", _fake_stream)
    outcome = cli_session_commands.run_step(stream_stdout_enabled=True)
    out = capsys.readouterr().out
    assert outcome.completed is True
    assert "### TOAS:ASSISTANT\n\nhi" in out

    # RuntimeError resolving API key converts to SystemExit just like flat run_step.
    monkeypatch.setattr(
        "toas.runtime.channel_step.resolve_runtime_generation_context",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("missing key")),
    )
    with pytest.raises(SystemExit, match="failed to resolve llm api key: missing key"):
        cli_session_commands.run_step()
