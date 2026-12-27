from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from toas import cli_session_commands
from toas.daemon import handle_request
from toas.graph import (
    list_heads,
    maybe_seal_hot_journal,
    message_lineage,
    project_llm_input,
    read_log,
    read_logical_history,
    write_message_events,
    write_surface_bind_record,
    write_surface_select_record,
)
from toas.operator_api import llm_input_messages
from toas.prompts import load_prompt_ref
from toas.runtime.channel_step import resolve_channel_append_parent
from toas.runtime.step_context_runtime import extract_frontier_step_directive
from toas.transcript import TranscriptChannelError, parse_transcript_document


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
    assert out.startswith(
        "### TOAS:ASSISTANT <!-- id=t1 -->\n\nBecause it hit a stopping condition."
    )

    events = read_log(str(events_path))
    assert [h["id"] for h in list_heads(events)] == [main_a["id"]]
    side_heads = list_heads(events, channel="inline:1:meta")
    assert len(side_heads) == 1
    assert side_heads[0]["role"] == "assistant"
    assert side_heads[0]["metadata"]["channel_kind"] == "meta"
    assert any(
        e.get("kind") == "llm_call"
        and e.get("payload", {}).get("message_id") == side_heads[0]["id"]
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
        outcome2.transcript + "\n## /TOAS:CHANNEL\n\n## TOAS:USER\n\nBack on main thread.\n"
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


def test_open_channel_edit_branches_and_ambiguous_tie_refuses_cleanly(
    tmp_path, monkeypatch, capsys
):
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
        cli_session_commands.run_step(
            generate_override=lambda _: {"role": "assistant", "content": "x"}
        )
    assert events_path.read_bytes() == before

    # Distinct-parent tie refuses before calling model or modifying journal.
    (u_a,) = write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": "Shared",
                "parent": "n0",
                "metadata": {"channel": "tie", "channel_kind": "sidebar"},
            }
        ],
    )
    write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": "Shared",
                "parent": u_a["id"],
                "metadata": {"channel": "tie", "channel_kind": "sidebar"},
            }
        ],
    )
    # Create a second distinct branch that has identical first-turn content under a different parent:
    (u_other,) = write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": "Other",
                "parent": "n0",
                "metadata": {"channel": "tie2", "channel_kind": "sidebar"},
            }
        ],
    )
    (b1,) = write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": "Same",
                "parent": u_a["id"],
                "metadata": {"channel": "tie2", "channel_kind": "sidebar"},
            }
        ],
    )
    (b2,) = write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": "Same",
                "parent": u_other["id"],
                "metadata": {"channel": "tie2", "channel_kind": "sidebar"},
            }
        ],
    )
    assert b1["id"] != b2["id"]
    tie_events = read_log(str(events_path))
    # Two heads whose lineages have equal prefix length 0? Both yield "n0" (same parent, not ambiguous).
    assert resolve_channel_append_parent(
        tie_events,
        channel_id="tie2",
        kind="sidebar",
        authored_turns=[{"role": "user", "content": "Fresh"}],
    ) == (0, "n0")

    # Two heads that both match a 1-turn prefix via distinct node IDs (different parents -> distinct IDs) tie ambiguously.
    (b3,) = write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": "X",
                "parent": b1["id"],
                "metadata": {"channel": "tie3", "channel_kind": "sidebar"},
            }
        ],
    )
    (b4,) = write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": "X",
                "parent": b2["id"],
                "metadata": {"channel": "tie3", "channel_kind": "sidebar"},
            }
        ],
    )
    assert b3["id"] != b4["id"]
    # Simulate two distinct side-root heads with identical content via synthetic events:
    synthetic_events = [
        {
            "id": "m_a",
            "parent": "n0",
            "role": "user",
            "content": "Same",
            "metadata": {"channel": "amb", "channel_kind": "sidebar"},
        },
        {
            "id": "m_b",
            "parent": "n0",
            "role": "user",
            "content": "Same",
            "metadata": {"channel": "amb", "channel_kind": "sidebar"},
        },
    ]
    with pytest.raises(ValueError, match="ambiguous channel lineage"):
        resolve_channel_append_parent(
            synthetic_events,
            channel_id="amb",
            kind="sidebar",
            authored_turns=[
                {"role": "user", "content": "Same"},
                {"role": "user", "content": "Next"},
            ],
        )


def test_open_channel_refusal_leaves_empty_journal_and_empty_channel_prompts(
    tmp_path, monkeypatch, capsys
):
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
        generate_override=lambda msgs: {
            "role": "assistant",
            "content": f"pong:{msgs[-1]['content']}",
        },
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
        lambda messages, **kwargs: {
            "role": "assistant",
            "content": f"live:{messages[-1]['content']}",
        },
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

    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message", _fake_stream
    )
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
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


@pytest.mark.parametrize("terminal", [False, True])
def test_open_channel_api_key_error_exits_and_emitted_stdout_newline(
    terminal, tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    _write_session(tmp_path, "## TOAS:CHANNEL sidebar\nHi")

    # Non-callback emitted stream path prints leading newline before canonical block on TTY,
    # and suppresses raw live deltas when stdout is captured.
    def _fake_stream(messages, **kwargs):
        if kwargs.get("on_delta"):
            kwargs["on_delta"]("hi")
        return {"role": "assistant", "content": "hi"}

    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message", _fake_stream
    )
    outcome = cli_session_commands.run_step(stream_stdout_enabled=True)
    out = capsys.readouterr().out
    assert outcome.completed is True
    if terminal:
        assert "hi\n### TOAS:ASSISTANT\n\nhi" in out
    else:
        assert out == "### TOAS:ASSISTANT\n\nhi\n\n"

    # RuntimeError resolving API key converts to SystemExit just like flat run_step.
    monkeypatch.setattr(
        "toas.runtime.channel_step.resolve_runtime_generation_context",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("missing key")),
    )
    with pytest.raises(SystemExit, match="failed to resolve llm api key: missing key"):
        cli_session_commands.run_step()


def _run_step_async_and_collect(workdir: Path, **payload) -> tuple[dict, list[dict]]:
    start = handle_request(
        {"request_id": "start", "op": "step_async", "payload": {"workdir": str(workdir), **payload}}
    )
    assert start["ok"], start
    run_id = start["payload"]["run_id"]
    since_seq = 0
    events: list[dict] = []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        watched = handle_request(
            {
                "request_id": "watch",
                "op": "watch",
                "payload": {
                    "workdir": str(workdir),
                    "run_id": run_id,
                    "mode": "poll",
                    "since_seq": since_seq,
                },
            }
        )
        assert watched["ok"], watched
        batch = watched["payload"]
        for event in batch.get("events", []):
            since_seq = max(since_seq, event["seq"])
            events.append(event)
        if batch["status"] in {"succeeded", "failed", "cancelled"}:
            return batch, events
        time.sleep(0.01)
    raise AssertionError("step_async did not finish before timeout")


@pytest.mark.parametrize("async_step", [False, True])
def test_open_channel_abridge_writes_only_explicit_transcript(tmp_path, monkeypatch, async_step):
    monkeypatch.chdir(tmp_path)
    selected = _write_session(tmp_path, "## TOAS:USER\n\nKeep A untouched\n")
    original = selected.read_bytes()
    journal = str(selected.with_name("events.jsonl"))
    write_surface_bind_record(journal, surface_id="alpha", transcript_path=".toas/session.md")
    write_surface_select_record(journal, surface_id="alpha")
    other = selected.with_name("b.md")
    other.write_text(
        "## TOAS:USER\n\n$ echo B\n\n### RESULT\n\nabcdef\n\n"
        "## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\n/abridge --threshold 0\n",
        encoding="utf-8",
    )
    if async_step:
        batch, _ = _run_step_async_and_collect(tmp_path, session_path=".toas/b.md")
        assert batch["status"] == "succeeded", batch
    else:
        assert cli_session_commands.run_step(session_path=".toas/b.md").completed
    assert selected.read_bytes() == original
    rewritten = other.read_text(encoding="utf-8")
    assert "### RESULT\n\n[RESULT: 6 chars, collapsed]\n## TOAS:CHANNEL sidebar" in rewritten
    assert "### TOAS:USER\n\n/abridge --threshold 0" in rewritten

    # Continuing inside the sidebar channel after adopting the acknowledgement works on the intended frontier.
    other.write_text(
        rewritten
        + "\n### TOAS:USER\n\n### RESULT\n\nabridge: collapsed 1 RESULT block(s) above threshold=0\n\n"
        "### TOAS:USER\n\n$ echo sidebar-next\n",
        encoding="utf-8",
    )
    follow_up = cli_session_commands.run_step(session_path=".toas/b.md")
    assert follow_up.completed
    assert "sidebar-next" in (follow_up.rendered_text or "")


def test_bounded_step_carries_abridged_transcript_in_ordinary_and_channel_lanes(
    tmp_path, monkeypatch
):
    from toas.operator_api import step_bounded
    from toas.runtime import step_generation_runtime as generation

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    ordinary = _write_session(
        tmp_path,
        "## TOAS:USER\n\n$ echo hi\n\n### RESULT\n\n0123456789\n\n"
        "## TOAS:USER\n\n/abridge --threshold 0\n",
    )
    prompts_seen: list[list[dict]] = []

    def _fake_generate(messages, **kwargs):
        prompts_seen.append(messages)
        return {
            "role": "assistant",
            "content": "after abridge",
            "response": {"content": "after abridge"},
        }

    monkeypatch.setattr(generation, "generate_assistant_message", _fake_generate)
    ordinary_outcome = step_bounded(session_path=str(ordinary), max_turns=2)
    assert ordinary_outcome.completed
    assert "0123456789" not in (ordinary_outcome.transcript or "")
    assert "[RESULT: 10 chars, collapsed]" in (ordinary_outcome.transcript or "")
    assert "abridge: collapsed 1 RESULT block(s) above threshold=0" in (
        ordinary_outcome.transcript or ""
    )
    assert "after abridge" in (ordinary_outcome.transcript or "")
    assert all("0123456789" not in msg["content"] for msg in prompts_seen[-1])

    sidebar = ordinary.with_name("sidebar.md")
    sidebar.write_text(
        "## TOAS:USER\n\n$ echo hi\n\n### RESULT\n\n0123456789\n\n"
        "## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\n/abridge --threshold 0\n",
        encoding="utf-8",
    )
    channel_outcome = step_bounded(session_path=str(sidebar), max_turns=2)
    assert channel_outcome.completed
    assert "## TOAS:CHANNEL sidebar" in (channel_outcome.transcript or "")
    assert "[RESULT: 10 chars, collapsed]" in (channel_outcome.transcript or "")
    assert "### TOAS:ASSISTANT\n\nafter abridge" in (channel_outcome.transcript or "")


def test_step_async_open_channel_reasoning_fallback_suppresses_duplicate_projection(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_STREAM_THINKING", "1")
    disk = tmp_path / ".toas" / "session.md"
    disk.parent.mkdir(parents=True, exist_ok=True)
    disk_bytes = b"## TOAS:USER\n\nDisk question\n"
    disk.write_bytes(disk_bytes)

    def _fake_generate(messages, **kwargs):
        if kwargs.get("on_reasoning_delta"):
            kwargs["on_reasoning_delta"]("thinking only")
        return {
            "role": "assistant",
            "content": "thinking only",
            "response": {
                "reasoning_content": "thinking only",
                "content_origin": "reasoning_fallback",
            },
        }

    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message", _fake_generate
    )

    batch, events = _run_step_async_and_collect(
        tmp_path,
        session_text="## TOAS:CHANNEL sidebar\n### TOAS:USER\nEditor question\n",
    )
    assert batch["status"] == "succeeded", batch
    assert disk.read_bytes() == disk_bytes
    projection_texts = [
        e["payload"]["text"]
        for e in events
        if e.get("type") == "projection_delta" and e.get("lane") == "projection"
    ]
    assert len(projection_texts) == 1
    assert "### TOAS:ASSISTANT" not in projection_texts[0]
    assert (
        "[WARN] no answer arrived; using already-streamed reasoning as the substantive completion"
        in projection_texts[0]
    )

    # Non-assistant markers and invalid prefixes (e.g. #### or _EXTRA) are not suppressed as assistant projections.
    from toas.runtime.async_step_runtime_worker import _is_rendered_assistant_projection

    assert _is_rendered_assistant_projection("## TOAS:ASSISTANT\n\nhi\n") is True
    assert _is_rendered_assistant_projection("### TOAS:ASSISTANT <!-- id=t1 -->\n\nhi\n") is True
    assert _is_rendered_assistant_projection("## TOAS:ASSISTANT_EXTRA\n\nhi\n") is False
    assert _is_rendered_assistant_projection("#### TOAS:ASSISTANT\n\nhi\n") is False


def test_step_async_open_channel_session_text_normal_inference_and_user_prompt(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    disk = tmp_path / ".toas" / "session.md"
    disk.parent.mkdir(parents=True, exist_ok=True)
    disk_bytes = b"## TOAS:USER\n\nDisk question\n"
    disk.write_bytes(disk_bytes)

    seen_messages: list[list[dict]] = []

    def _fake_generate(messages, **kwargs):
        seen_messages.append(messages)
        if kwargs.get("on_delta"):
            kwargs["on_delta"]("Editor answer")
        return {"role": "assistant", "content": "Editor answer"}

    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message", _fake_generate
    )

    # 1) Normal inference via session_text overrides disk without touching disk bytes.
    batch, events = _run_step_async_and_collect(
        tmp_path,
        session_text="## TOAS:CHANNEL sidebar\n### TOAS:USER\nEditor question\n",
    )
    assert batch["status"] == "succeeded", batch
    assert disk.read_bytes() == disk_bytes
    assert seen_messages == [[{"role": "user", "content": "Editor question"}]]
    assert [
        e["payload"]["text"]
        for e in events
        if e.get("type") == "llm_delta" and e.get("lane") == "llm_answer"
    ] == ["Editor answer"]
    projection_texts = [
        e["payload"]["text"]
        for e in events
        if e.get("type") == "projection_delta" and e.get("lane") == "projection"
    ]
    assert projection_texts == ["### TOAS:ASSISTANT\n\nEditor answer\n\n"]

    # 2) Assistant-tail open channel via session_text emits ### TOAS:USER with zero model calls.
    batch2, events2 = _run_step_async_and_collect(
        tmp_path,
        session_text="## TOAS:CHANNEL sidebar\n### TOAS:USER\nEditor question\n\n### TOAS:ASSISTANT\n\nEditor answer\n",
    )
    assert batch2["status"] == "succeeded", batch2
    assert len(seen_messages) == 1
    assert [
        e["payload"]["text"]
        for e in events2
        if e.get("type") == "projection_delta" and e.get("lane") == "projection"
    ] == ["### TOAS:USER\n\n\n\n"]

    # 3) Empty open channel via session_text emits ### TOAS:USER with zero model calls.
    batch3, events3 = _run_step_async_and_collect(
        tmp_path,
        session_text="## TOAS:CHANNEL help\n",
    )
    assert batch3["status"] == "succeeded", batch3
    assert len(seen_messages) == 1
    assert [
        e["payload"]["text"]
        for e in events3
        if e.get("type") == "projection_delta" and e.get("lane") == "projection"
    ] == ["### TOAS:USER\n\n\n\n"]
    assert disk.read_bytes() == disk_bytes


def test_sealed_named_channel_refuses_while_unnamed_channel_continues(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    big_text = "x" * 1_100_000
    write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": big_text,
                "parent": "n0",
                "metadata": {"channel": "notes", "channel_kind": "sidebar"},
            }
        ],
    )
    write_message_events(
        str(events_path),
        [
            {
                "role": "user",
                "content": "Prior unnamed",
                "parent": "n0",
                "metadata": {"channel": "inline:1:sidebar", "channel_kind": "sidebar"},
            }
        ],
    )
    sealed = maybe_seal_hot_journal(
        str(events_path),
        configured_limit_mb=1,
        events=read_log(str(events_path)),
    )
    assert sealed is not None
    assert list_heads(read_log(str(events_path)), channel="notes") == []
    assert len(list_heads(read_logical_history(str(events_path)), channel="notes")) == 1

    hot_before = events_path.read_bytes()
    seg_before = {
        p.name: p.read_bytes() for p in sorted((tmp_path / ".toas" / "segments").iterdir())
    }
    model_calls = 0

    def _fail_if_called(_messages):
        nonlocal model_calls
        model_calls += 1
        return {"role": "assistant", "content": "should not run"}

    _write_session(tmp_path, "## TOAS:CHANNEL sidebar id=notes\n### TOAS:USER\nContinue sealed\n")
    with pytest.raises(
        ValueError, match="channel is sealed and cannot continue without rollover contract: notes"
    ):
        cli_session_commands.run_step(generate_override=_fail_if_called)
    assert model_calls == 0
    assert events_path.read_bytes() == hot_before
    assert {
        p.name: p.read_bytes() for p in sorted((tmp_path / ".toas" / "segments").iterdir())
    } == seg_before

    # Unnamed inline:<idx>:<kind> channels are not blocked even when an earlier inline channel was sealed.
    _write_session(tmp_path, "## TOAS:CHANNEL sidebar\n### TOAS:USER\nFresh unnamed\n")
    outcome = cli_session_commands.run_step(
        generate_override=lambda msgs: {"role": "assistant", "content": f"ok:{msgs[-1]['content']}"}
    )
    capsys.readouterr()
    assert outcome.completed is True
    hot_heads = list_heads(read_log(str(events_path)), channel="inline:1:sidebar")
    assert len(hot_heads) == 1
    assert [
        m["content"]
        for m in message_lineage(read_log(str(events_path)), head_id=hot_heads[0]["id"])
    ] == [
        "Fresh unnamed",
        "ok:Fresh unnamed",
    ]


def test_help_profile_parity_and_meta_main_edit_reactivity(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    _, main_a = write_message_events(
        str(events_path),
        [
            {"role": "user", "content": "Original main prompt"},
            {"role": "assistant", "content": "Original main reply"},
        ],
    )

    # 1) help profile parity: zero main turns + help-reference_v1 seed, persists only channel turns.
    _write_session(
        tmp_path,
        "## TOAS:USER\n\nOriginal main prompt\n\n"
        "## TOAS:ASSISTANT\n\nOriginal main reply\n\n"
        "## TOAS:CHANNEL help id=h-parity\n"
        "### TOAS:USER\n\nHow do I configure TOAS?\n",
    )
    help_inspected = llm_input_messages(
        events_path=events_path, inspect_active_channel=True
    ).messages
    assert len(help_inspected) == 2
    assert help_inspected[0]["role"] == "system"
    assert help_inspected[0]["content"].startswith(load_prompt_ref("channel/help-reference_v1"))
    assert "operation: capability_help" in help_inspected[0]["content"]
    assert help_inspected[1] == {"role": "user", "content": "How do I configure TOAS?"}
    help_seen: list[list[dict]] = []
    help_outcome = cli_session_commands.run_step(
        generate_override=lambda msgs: (
            help_seen.append(msgs),
            {"role": "assistant", "content": "Use /config."},
        )[1]
    )
    capsys.readouterr()
    assert help_outcome.completed is True
    assert help_seen == [help_inspected]
    events_after_help = read_log(str(events_path))
    assert [h["id"] for h in list_heads(events_after_help)] == [main_a["id"]]
    help_heads = list_heads(events_after_help, channel="h-parity")
    assert len(help_heads) == 1
    assert [
        m["content"] for m in message_lineage(events_after_help, head_id=help_heads[0]["id"])
    ] == [
        "How do I configure TOAS?",
        "Use /config.",
    ]

    # 2) meta profile main-edit reactivity: editing main updates <transcript> subject without re-appending side turns.
    _write_session(
        tmp_path,
        "## TOAS:USER\n\nOriginal main prompt\n\n"
        "## TOAS:ASSISTANT\n\nOriginal main reply\n\n"
        "## TOAS:CHANNEL meta id=m-react\n"
        "### TOAS:USER\n\nExplain this.\n",
    )
    meta_first = cli_session_commands.run_step(
        generate_override=lambda _msgs: {"role": "assistant", "content": "First meta reply"}
    )
    capsys.readouterr()
    assert meta_first.completed is True
    first_meta_head = list_heads(read_log(str(events_path)), channel="m-react")[0]["id"]

    edited_meta_session = (
        "## TOAS:USER\n\nEdited main subject </transcript> & details\n\n"
        "## TOAS:ASSISTANT\n\nOriginal main reply\n\n"
        "## TOAS:CHANNEL meta id=m-react\n"
        "### TOAS:USER\n\nExplain this.\n\n"
        "### TOAS:ASSISTANT\n\nFirst meta reply\n\n"
        "### TOAS:USER\n\nRe-evaluate now.\n"
    )
    _write_session(tmp_path, edited_meta_session)
    meta_inspected = llm_input_messages(
        events_path=events_path, inspect_active_channel=True
    ).messages
    assert meta_inspected[0]["role"] == "system"
    assert "Edited main subject &lt;/transcript&gt; &amp; details" in meta_inspected[0]["content"]
    assert "Original main prompt" not in meta_inspected[0]["content"]
    assert meta_inspected[1:] == [
        {"role": "user", "content": "Explain this."},
        {"role": "assistant", "content": "First meta reply"},
        {"role": "user", "content": "Re-evaluate now."},
    ]

    meta_seen: list[list[dict]] = []
    meta_second = cli_session_commands.run_step(
        generate_override=lambda msgs: (
            meta_seen.append(msgs),
            {"role": "assistant", "content": "Second meta reply"},
        )[1]
    )
    capsys.readouterr()
    assert meta_second.completed is True
    assert meta_seen == [meta_inspected]
    events_after_meta = read_log(str(events_path))
    assert [h["id"] for h in list_heads(events_after_meta)] == [main_a["id"]]
    meta_heads = list_heads(events_after_meta, channel="m-react")
    assert len(meta_heads) == 1
    meta_lineage = message_lineage(events_after_meta, head_id=meta_heads[0]["id"])
    assert [m["content"] for m in meta_lineage] == [
        "Explain this.",
        "First meta reply",
        "Re-evaluate now.",
        "Second meta reply",
    ]
    assert meta_lineage[2]["parent"] == first_meta_head


def test_open_channel_escapes_channel_closer_and_isolates_model_selector(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"

    # 1) Literal ## /TOAS:CHANNEL in assistant reply escapes on stdout/transcript, persists unescaped, and reparses open.
    _write_session(tmp_path, "## TOAS:CHANNEL sidebar id=esc\n### TOAS:USER\nShow closer\n")
    reply_text = "Here is the closer:\n## /TOAS:CHANNEL\nStill inside."
    outcome = cli_session_commands.run_step(
        generate_override=lambda _msgs: {"role": "assistant", "content": reply_text}
    )
    stdout = capsys.readouterr().out
    assert "\\## /TOAS:CHANNEL" in stdout
    assert outcome.transcript is not None
    assert "\\## /TOAS:CHANNEL" in outcome.transcript

    side_heads = list_heads(read_log(str(events_path)), channel="esc")
    assert len(side_heads) == 1
    assert side_heads[0]["content"] == reply_text

    reparsed = parse_transcript_document(outcome.transcript)
    assert reparsed.active_channel is not None
    assert reparsed.active_channel.closed is False
    assert reparsed.active_channel.turns[-1] == {"role": "assistant", "content": reply_text}

    # 2) Literal /model select fixture-missing inside an open channel stays verbatim and never triggers model resolution.
    _write_session(
        tmp_path,
        "## TOAS:USER\n\nMain conversation\n\n"
        "## TOAS:CHANNEL sidebar\n\n"
        "### TOAS:USER\n\n"
        "```text\n/model select fixture-missing\n```\n",
    )
    inspected = llm_input_messages(events_path=events_path, inspect_active_channel=True).messages
    seen_wire: list[list[dict]] = []

    def _fake_generate(messages, **kwargs):
        seen_wire.append(messages)
        return {"role": "assistant", "content": "Literal text preserved."}

    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message", _fake_generate
    )
    model_outcome = cli_session_commands.run_step()
    capsys.readouterr()
    assert model_outcome.completed is True
    assert seen_wire == [inspected]
    assert "/model select fixture-missing" in seen_wire[0][-1]["content"]

    # Unfenced slash commands execute through the operator-command seam without calling the model.
    _write_session(
        tmp_path,
        "## TOAS:USER\n\nMain conversation\n\n"
        "## TOAS:CHANNEL sidebar\n\n"
        "### TOAS:USER\n\n"
        "/model select fixture-missing\n",
    )
    calls_before = len(seen_wire)
    model_outcome_unfenced = cli_session_commands.run_step()
    capsys.readouterr()
    assert model_outcome_unfenced.completed is True
    assert model_outcome_unfenced.quiescent is False
    assert len(seen_wire) == calls_before
    assert model_outcome_unfenced.rendered_text is not None
    assert "### TOAS:USER" in model_outcome_unfenced.rendered_text
    assert "### RESULT" in model_outcome_unfenced.rendered_text
    assert not any(
        line.startswith("## TOAS:") for line in model_outcome_unfenced.rendered_text.splitlines()
    )
    assert model_outcome_unfenced.transcript is not None
    assert parse_transcript_document(model_outcome_unfenced.transcript).active_channel is not None


def test_open_channel_executes_multiple_slash_commands_and_feeds_followup_inference(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_session(
        tmp_path,
        "# Try Channels\n\n"
        "## TOAS:CHANNEL help\n\n"
        "How do I turn on prompt streaming?\n\n"
        "### TOAS:ASSISTANT\n\n"
        "Run /help config and /help config streaming.\n\n"
        "### TOAS:USER\n\n"
        "/help config\n"
        "/help config streaming\n",
    )

    # Preview skips model inference and does not create events.jsonl.
    preview_outcome = cli_session_commands.run_step(preview=True)
    preview_out = capsys.readouterr().out
    assert preview_outcome.completed is False
    assert preview_outcome.turns_executed == 0
    assert "no_inference" in preview_out
    assert not events_path.exists()

    # Step 1: executes both slash commands with zero model calls.
    def _fail_generate(_messages):
        raise AssertionError("slash-command channel turn must not invoke model inference")

    outcome = cli_session_commands.run_step(generate_override=_fail_generate)
    capsys.readouterr()
    assert outcome.completed is True
    assert outcome.quiescent is False
    assert outcome.turns_executed == 1
    assert outcome.rendered_text is not None
    assert outcome.rendered_text.count("### TOAS:USER") == 2
    assert outcome.rendered_text.count("### RESULT") == 2
    assert not any(line.startswith("## TOAS:") for line in outcome.rendered_text.splitlines())
    assert "runtime.streaming_mode" in outcome.rendered_text

    # Durable history keeps main lineage untouched and attaches command records to the channel user turn.
    events = read_log(str(events_path))
    assert list_heads(events) == []
    side_heads = list_heads(events, channel="inline:1:help")
    assert len(side_heads) == 1
    side_user_id = side_heads[0]["id"]
    cmd_requests = [e for e in events if e.get("kind") == "command_request"]
    cmd_results = [e for e in events if e.get("kind") == "command_result"]
    assert len(cmd_requests) == 2
    assert len(cmd_results) == 2
    assert all(req["related_to"] == side_user_id for req in cmd_requests)

    # Repeating the same slash-command turn reuses the persisted channel user turn without duplicating it.
    repeat_outcome = cli_session_commands.run_step(generate_override=_fail_generate)
    capsys.readouterr()
    assert repeat_outcome.completed is True
    events_after_repeat = read_log(str(events_path))
    assert list_heads(events_after_repeat, channel="inline:1:help")[0]["id"] == side_user_id

    # Step 2: adopting the emitted ### RESULT blocks reparses cleanly and sends them to the model.
    assert outcome.transcript is not None
    reparsed = parse_transcript_document(outcome.transcript)
    assert reparsed.active_channel is not None
    assert reparsed.active_channel.closed is False
    _write_session(tmp_path, outcome.transcript)

    captured: list[list[dict]] = []

    def _followup_generate(messages):
        captured.append(messages)
        return {"role": "assistant", "content": "Set runtime.streaming_mode."}

    followup = cli_session_commands.run_step(generate_override=_followup_generate)
    capsys.readouterr()
    assert followup.completed is True
    assert len(captured) == 1
    assert "runtime.streaming_mode" in captured[0][-1]["content"]


def test_open_channel_slash_commands_side_effects_and_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    sub = tmp_path / "subdir"
    sub.mkdir()
    _write_session(
        tmp_path,
        "## TOAS:CHANNEL help\n\n"
        f"/cd {sub.name}\n"
        "/pwd\n"
        "/workspace mode unbounded\n"
        "/config set runtime.streaming_mode enabled\n"
        "/help too many extra args\n",
    )

    def _fail_generate(_messages):
        raise AssertionError("slash-command channel turn must not invoke model inference")

    outcome = cli_session_commands.run_step(generate_override=_fail_generate)
    capsys.readouterr()
    assert outcome.completed is True
    assert outcome.rendered_text is not None
    assert str(sub.resolve()) in outcome.rendered_text
    assert "[ERROR] /help:" in outcome.rendered_text
    assert not any(line.startswith("## TOAS:") for line in outcome.rendered_text.splitlines())
    assert outcome.transcript is not None
    assert parse_transcript_document(outcome.transcript).active_channel is not None


def test_open_channel_executes_user_shell_shorthand_and_mixed_intents(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    sample = tmp_path / "exclude.txt"
    sample.write_text(".toas/\n", encoding="utf-8")
    _write_session(
        tmp_path,
        "## TOAS:CHANNEL help\n\n### TOAS:USER\n\nI keep .toas untracked.\n\n$ cat exclude.txt\n",
    )

    # Preview skips model inference and does not create events.jsonl.
    preview_outcome = cli_session_commands.run_step(preview=True)
    preview_out = capsys.readouterr().out
    assert preview_outcome.completed is False
    assert "no_inference" in preview_out
    assert not events_path.exists()

    def _fail_generate(_messages):
        raise AssertionError("shell shorthand channel turn must not invoke model inference")

    shell_outcome = cli_session_commands.run_step(generate_override=_fail_generate)
    capsys.readouterr()
    assert shell_outcome.completed is True
    assert shell_outcome.quiescent is False
    assert shell_outcome.rendered_text is not None
    assert "### TOAS:USER" in shell_outcome.rendered_text
    assert "### RESULT" in shell_outcome.rendered_text
    assert ".toas/" in shell_outcome.rendered_text
    assert not any(line.startswith("## TOAS:") for line in shell_outcome.rendered_text.splitlines())

    events = read_log(str(events_path))
    assert list_heads(events) == []
    side_user_id = list_heads(events, channel="inline:1:help")[0]["id"]
    tool_requests = [e for e in events if e.get("kind") == "tool_request"]
    tool_results = [e for e in events if e.get("kind") == "tool_result"]
    assert len(tool_requests) == 1
    assert len(tool_results) == 1
    assert tool_requests[0]["related_to"] == side_user_id
    assert tool_results[0]["related_to"] == side_user_id

    # Adopting the shell RESULT feeds its output to follow-up inference.
    assert shell_outcome.transcript is not None
    assert parse_transcript_document(shell_outcome.transcript).active_channel is not None
    _write_session(tmp_path, shell_outcome.transcript)
    captured: list[list[dict]] = []

    def _followup_generate(messages):
        captured.append(messages)
        return {"role": "assistant", "content": "Confirmed .toas/ is excluded."}

    followup = cli_session_commands.run_step(generate_override=_followup_generate)
    capsys.readouterr()
    assert followup.completed is True
    assert ".toas/" in captured[0][-1]["content"]

    # Mixed /cd + $ pwd executes in source order and preserves scoped inner markers.
    sub = tmp_path / "nested"
    sub.mkdir()
    _write_session(
        tmp_path,
        f"## TOAS:CHANNEL sidebar id=mixed\n\n### TOAS:USER\n\n/cd {sub.name}\n$ pwd\n",
    )
    mixed_outcome = cli_session_commands.run_step(generate_override=_fail_generate)
    capsys.readouterr()
    assert mixed_outcome.completed is True
    assert mixed_outcome.rendered_text is not None
    assert str(sub.resolve()) in mixed_outcome.rendered_text
    assert not any(line.startswith("## TOAS:") for line in mixed_outcome.rendered_text.splitlines())
    assert mixed_outcome.transcript is not None
    assert parse_transcript_document(mixed_outcome.transcript).active_channel is not None


def test_open_channel_executes_assistant_yaml_tool_plan_and_feeds_followup(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_session(
        tmp_path,
        "## TOAS:CHANNEL help\n\n"
        "What tools are available?\n\n"
        "### TOAS:ASSISTANT\n\n"
        "Let me check.\n\n"
        "```yaml\n"
        "- operation: capability_help\n"
        "  arguments:\n"
        "    topic: core\n"
        "```\n",
    )

    preview_outcome = cli_session_commands.run_step(preview=True)
    preview_out = capsys.readouterr().out
    assert preview_outcome.completed is False
    assert "no_inference" in preview_out
    assert not events_path.exists()

    def _fail_generate(_messages):
        raise AssertionError("callable assistant channel turn must not invoke model inference")

    outcome = cli_session_commands.run_step(generate_override=_fail_generate)
    capsys.readouterr()
    assert outcome.completed is True
    assert outcome.quiescent is False
    assert outcome.rendered_text is not None
    assert "### TOAS:USER" in outcome.rendered_text
    assert "### RESULT" in outcome.rendered_text
    assert "capability help: core" in outcome.rendered_text
    assert not any(line.startswith("## TOAS:") for line in outcome.rendered_text.splitlines())

    events = read_log(str(events_path))
    assert list_heads(events) == []
    side_assistant_id = list_heads(events, channel="inline:1:help")[0]["id"]
    tool_requests = [e for e in events if e.get("kind") == "tool_request"]
    tool_results = [e for e in events if e.get("kind") == "tool_result"]
    assert len(tool_requests) == 1
    assert len(tool_results) == 1
    assert tool_requests[0]["related_to"] == side_assistant_id
    assert tool_results[0]["related_to"] == side_assistant_id

    assert outcome.transcript is not None
    assert parse_transcript_document(outcome.transcript).active_channel is not None
    _write_session(tmp_path, outcome.transcript)

    captured: list[list[dict]] = []

    def _followup_generate(messages):
        captured.append(messages)
        return {"role": "assistant", "content": "Here are the core tools."}

    followup = cli_session_commands.run_step(generate_override=_followup_generate)
    capsys.readouterr()
    assert followup.completed is True
    assert "capability help: core" in captured[0][-1]["content"]


def test_help_channel_lane_aware_advertisement_and_config_lookup(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_session(
        tmp_path,
        "## TOAS:CHANNEL help\n\n"
        "How do I turn on prompt streaming?\n\n"
        "### TOAS:ASSISTANT\n\n"
        "```yaml\n"
        "- operation: capability_help\n"
        "  arguments:\n"
        "    topic: config.streaming\n"
        "```\n",
    )

    def _fail_generate(_messages):
        raise AssertionError("assistant tool call must not invoke model inference")

    tool_outcome = cli_session_commands.run_step(generate_override=_fail_generate)
    capsys.readouterr()
    assert tool_outcome.completed is True
    assert tool_outcome.rendered_text is not None
    assert "user command: /help config streaming" in tool_outcome.rendered_text
    assert "runtime.prompt_progress_mode" in tool_outcome.rendered_text

    # Native lane advertises capability_help in request_fields and omits the YAML snippet.
    config_file = tmp_path / ".toas" / "config.toml"
    config_file.write_text(
        '[capability_advertisement]\nlane = "native"\nnative_tools = ["read_file"]\n',
        encoding="utf-8",
    )
    _write_session(tmp_path, "## TOAS:CHANNEL help\n\nHow do I turn on prompt streaming?\n")
    seen_calls: list[tuple[list[dict], dict | None]] = []

    def _fake_generate(messages, **kwargs):
        seen_calls.append((messages, kwargs.get("extra_body")))
        return {"role": "assistant", "content": "Use runtime.prompt_progress_mode."}

    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message", _fake_generate
    )
    native_outcome = cli_session_commands.run_step()
    capsys.readouterr()
    assert native_outcome.completed is True
    assert len(seen_calls) == 1
    native_msgs, native_body = seen_calls[0]
    assert "operation: capability_help" not in native_msgs[0]["content"]
    assert native_body is not None
    advertised = [t["function"]["name"] for t in native_body.get("tools", [])]
    assert advertised == ["capability_help"]

    # lane = "none" suppresses both native tools and the YAML advertisement.
    config_file.write_text('[capability_advertisement]\nlane = "none"\n', encoding="utf-8")
    _write_session(tmp_path, "## TOAS:CHANNEL help\n\nHow do I turn on prompt streaming?\n")
    none_outcome = cli_session_commands.run_step()
    capsys.readouterr()
    assert none_outcome.completed is True
    none_msgs, none_body = seen_calls[-1]
    assert "operation: capability_help" not in none_msgs[0]["content"]
    assert not (none_body or {}).get("tools")
    assert events_path.exists()


def test_open_channel_assistant_telemetry_uses_channel_lineage_and_exact_short_id(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    config_file = tmp_path / ".toas" / "config.toml"
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text('[session]\ntelemetry_decorations = "compact"\n', encoding="utf-8")

    # Seed a large main lineage with a /model turn so we also verify
    # main-lineage model selection still applies to channel steps.
    big_blob = "main context filler " * 400
    main_nodes = [
        {"role": "user", "content": "/model main-inherited-model"},
        {"role": "assistant", "content": big_blob, "metadata": {"tokens": 98000}},
        {"role": "user", "content": big_blob},
        {"role": "assistant", "content": big_blob, "metadata": {"tokens": 99000}},
        {"role": "user", "content": big_blob},
        {"role": "assistant", "content": big_blob, "metadata": {"tokens": 100000}},
    ]
    write_message_events(str(events_path), main_nodes)

    _write_session(tmp_path, "## TOAS:CHANNEL help\n\nWhat am I doing here?\n")
    seen_models: list[str | None] = []
    replies = iter(["First help answer.", "Second help answer."])

    def _fake_generate(messages, **kwargs):
        settings = kwargs.get("settings")
        seen_models.append(getattr(settings, "llm_model", None))
        return {"role": "assistant", "content": next(replies)}

    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message", _fake_generate
    )

    from toas.graph import resolve_message_id_matches
    from toas.runtime.turn_telemetry import parse_turn_stamp

    outcome1 = cli_session_commands.run_step()
    capsys.readouterr()
    assert outcome1.completed is True
    assert outcome1.rendered_text is not None
    assert seen_models == ["main-inherited-model"]

    events1 = read_log(str(events_path))
    side_head1 = list_heads(events1, channel="inline:1:help")[0]
    header1 = outcome1.rendered_text.splitlines()[0]
    stamp1 = parse_turn_stamp(header1)
    short_id1 = header1.rstrip("]").split()[-1]
    assert stamp1["id"] == "bravo"
    assert side_head1["metadata"]["tokens"] < 5000
    assert short_id1.startswith("m_")
    assert resolve_message_id_matches(events1, short_id1) == [side_head1["id"]]

    # Second turn in the same open channel advances the channel turn handle,
    # keeps tokens channel-scoped, and stamps a resolvable exact short ID.
    assert outcome1.transcript is not None
    _write_session(tmp_path, outcome1.transcript + "\n### TOAS:USER\n\nTell me more.\n")
    outcome2 = cli_session_commands.run_step()
    capsys.readouterr()
    assert outcome2.completed is True
    assert outcome2.rendered_text is not None

    events2 = read_log(str(events_path))
    side_head2 = list_heads(events2, channel="inline:1:help")[0]
    header2 = outcome2.rendered_text.splitlines()[0]
    stamp2 = parse_turn_stamp(header2)
    short_id2 = header2.rstrip("]").split()[-1]
    assert stamp2["id"] == "delta"
    assert side_head1["metadata"]["tokens"] < side_head2["metadata"]["tokens"] < 5000
    assert short_id2.startswith("m_")
    assert resolve_message_id_matches(events2, short_id2) == [side_head2["id"]]


def test_open_channel_promotes_staged_user_plan_without_inference(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _write_session(
        tmp_path,
        "## TOAS:CHANNEL help\n\n### TOAS:USER\n\n```yaml staged\n- tool_name: echo\n  args: {text: later}\n```\n",
    )
    preview = cli_session_commands.run_step(preview=True)
    assert not preview.completed
    assert "no_inference" in capsys.readouterr().out

    def fail_generate(_messages):
        raise AssertionError("staged channel plan must not reach generation")

    promoted = cli_session_commands.run_step(generate_override=fail_generate)
    assert promoted.rendered_text is not None
    assert "### TOAS:USER\n\n```yaml\n" in promoted.rendered_text
    assert "[OK] echo" not in promoted.rendered_text
    assert promoted.transcript is not None
    _write_session(tmp_path, promoted.transcript)
    executed = cli_session_commands.run_step(generate_override=fail_generate)
    assert "[OK] echo: later" in (executed.rendered_text or "")


def test_open_help_channel_honors_route_coupled_native_lanes_and_error_guidance(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    config_file = tmp_path / ".toas" / "config.toml"
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text(
        "[llm]\n"
        'target = "native_help"\n'
        "[llm.endpoints.local]\n"
        'base_url = "http://127.0.0.1:8080/v1"\n'
        'provider = "openai"\n'
        'models = ["qwen-help"]\n'
        "[llm.targets.native_help]\n"
        'endpoint = "local"\n'
        'model = "qwen-help"\n'
        "[llm.wire.native_lanes.targets.native_help]\n"
        'lane = "native"\n'
        'native_tools = ["read_file"]\n',
        encoding="utf-8",
    )
    _write_session(tmp_path, "## TOAS:CHANNEL help\n\nHow do I turn on prompt streaming?\n")

    inspected = llm_input_messages(events_path=events_path, inspect_active_channel=True).messages
    assert "operation: capability_help" not in inspected[0]["content"]

    seen_calls: list[tuple[list[dict], dict | None]] = []

    def _fake_generate(messages, **kwargs):
        seen_calls.append((messages, kwargs.get("extra_body")))
        return {"role": "assistant", "content": "Use runtime.prompt_progress_mode."}

    monkeypatch.setattr(
        "toas.runtime.step_generation_runtime.generate_assistant_message", _fake_generate
    )
    outcome = cli_session_commands.run_step()
    capsys.readouterr()
    assert outcome.completed is True
    assert len(seen_calls) == 1
    msgs, extra_body = seen_calls[0]
    assert "operation: capability_help" not in msgs[0]["content"]
    assert [t["function"]["name"] for t in (extra_body or {}).get("tools", [])] == [
        "capability_help"
    ]

    # Invalid capability_help inside the help channel renders native guidance, never YAML.
    _write_session(
        tmp_path,
        "## TOAS:CHANNEL help\n\n"
        "How do I turn on prompt streaming?\n\n"
        "### TOAS:USER\n\n"
        "```yaml\n"
        "- operation: capability_help\n"
        "  arguments:\n"
        '    topic: ""\n'
        "```\n",
    )
    err_outcome = cli_session_commands.run_step(
        generate_override=lambda _m: (_ for _ in ()).throw(AssertionError("no infer"))
    )
    capsys.readouterr()
    assert err_outcome.completed is True
    assert err_outcome.rendered_text is not None
    assert (
        'call function capability_help with arguments {"topic": "core"}'
        in err_outcome.rendered_text
    )
    assert "- operation:" not in err_outcome.rendered_text
