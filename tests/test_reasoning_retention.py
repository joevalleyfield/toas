from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from toas import cli
from toas.backend_policy import generation_policy_from_config
from toas.config import OperatorConfig, StoragePolicy, config_value_choices
from toas.graph import read_log, write_llm_call_record, write_message_events
from toas.llm import Settings
from toas.runtime.model_invocation_contracts import default_model_invocation_port
from toas.runtime.session_step_edges import persist_messages_and_llm_calls
from toas.runtime.step_generation_cli_edges import build_step_cli_deps
from toas.runtime.step_generation_runtime import GenerationRunner


def _generate_with_retention(
    *,
    events_path: Path,
    working: list[dict],
    retention: str,
    reasoning_content: str | None = "step-by-step chain",
    content_origin: str = "answer",
) -> dict:
    config = OperatorConfig(storage=StoragePolicy(reasoning_retention=retention))
    deps = build_step_cli_deps()
    base_port = default_model_invocation_port()
    port = type(base_port)(
        generate=lambda *_args, **_kwargs: {
            "role": "assistant",
            "content": f"reply-{retention}",
            "response": {
                "model": "qwen4-test",
                "reasoning_content": reasoning_content,
                "content_origin": content_origin,
            },
        },
        classify_error=base_port.classify_error,
        model_name=base_port.model_name,
        transient_error=base_port.transient_error,
        permanent_error=base_port.permanent_error,
        stream_presenter=base_port.stream_presenter,
        write_audit=base_port.write_audit,
    )
    runner = GenerationRunner(
        deps=deps,
        events_path=events_path,
        operator_config=config,
        base_settings=Settings(
            llm_base_url="http://127.0.0.1:8080/v1", llm_api_key="k", llm_model="m"
        ),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=generation_policy_from_config(config),
        stream_state={},
        invocation_port=port,
    )
    node = runner.generate(working)
    return persist_messages_and_llm_calls(events_path, [node])[0]


def test_storage_reasoning_retention_modes_decoupled_from_trace_mode(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert config_value_choices("storage.reasoning_retention") == ("none", "presence", "full")
    assert StoragePolicy().reasoning_retention == "full"

    events_path = tmp_path / ".toas" / "events.jsonl"
    user = write_message_events(str(events_path), [{"role": "user", "content": "Think carefully"}])

    full_msg = _generate_with_retention(events_path=events_path, working=user, retention="full")
    pres_msg = _generate_with_retention(events_path=events_path, working=user, retention="presence")
    none_msg = _generate_with_retention(events_path=events_path, working=user, retention="none")

    calls = {
        e["payload"]["message_id"]: e["payload"]
        for e in read_log(str(events_path))
        if e.get("kind") == "llm_call"
    }
    # Full retains reasoning_content under minimal trace without dumping request_messages
    assert calls[full_msg["id"]]["trace_mode"] == "minimal"
    assert "messages" not in calls[full_msg["id"]]
    assert calls[full_msg["id"]]["response"]["reasoning_content"] == "step-by-step chain"
    assert calls[full_msg["id"]]["response_has_reasoning_content"] is True

    # Presence records presence flag only
    assert "reasoning_content" not in calls[pres_msg["id"]]["response"]
    assert calls[pres_msg["id"]]["response_has_reasoning_content"] is True

    # None omits both text and presence flag
    assert "reasoning_content" not in calls[none_msg["id"]]["response"]
    assert "response_has_reasoning_content" not in calls[none_msg["id"]]


def test_cli_reasoning_retrieval_across_segments_origins_and_errors(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = tmp_path / ".toas" / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    events_path.write_text("", encoding="utf-8")

    # Empty journal error
    monkeypatch.setattr(sys, "argv", ["toas", "reasoning"])
    with pytest.raises(SystemExit, match="no assistant llm_call records found"):
        cli.main()

    # Too many args error
    monkeypatch.setattr(sys, "argv", ["toas", "reasoning", "a", "b"])
    with pytest.raises(SystemExit, match="usage: toas reasoning"):
        cli.main()

    # Rotated segment holds an older assistant turn with reasoning_fallback origin
    seg_path = segments_dir / "000001-events.jsonl"
    seg_user = write_message_events(str(seg_path), [{"role": "user", "content": "Old turn"}])
    seg_asst = _generate_with_retention(
        events_path=seg_path,
        working=seg_user,
        retention="full",
        reasoning_content="old segment thinking",
        content_origin="reasoning_fallback",
    )

    # Hot journal holds presence-only and no-reasoning turns
    hot_user = write_message_events(str(events_path), [{"role": "user", "content": "Hot turn"}])
    pres_asst = _generate_with_retention(
        events_path=events_path, working=hot_user, retention="presence"
    )
    plain_asst = _generate_with_retention(
        events_path=events_path,
        working=hot_user,
        retention="full",
        reasoning_content=None,
    )

    # Default (no ref) reads latest assistant turn (plain_asst)
    monkeypatch.setattr(sys, "argv", ["toas", "reasoning"])
    cli.main()
    out = capsys.readouterr().out
    assert "# Reasoning [" in out
    assert "(no reasoning recorded for this turn)" in out

    # Explicit ref to presence-only turn
    monkeypatch.setattr(sys, "argv", ["toas", "reasoning", pres_asst["id"][:10]])
    cli.main()
    out = capsys.readouterr().out
    assert "text was not retained" in out

    # Explicit short *-hinted prefix resolving into rotated segment + content_origin
    hinted = f"{seg_asst['id'][:5]}*{seg_asst['id'][5:10]}"
    monkeypatch.setattr(sys, "argv", ["toas", "reasoning", hinted])
    cli.main()
    out = capsys.readouterr().out
    assert "origin=reasoning_fallback" in out
    assert "old segment thinking" in out

    # Error cases: unknown ref, user message without llm_call, ambiguous ref
    monkeypatch.setattr(sys, "argv", ["toas", "reasoning", "m_nonexistent"])
    with pytest.raises(SystemExit, match="no message matches"):
        cli.main()

    monkeypatch.setattr(sys, "argv", ["toas", "reasoning", hot_user[0]["id"]])
    with pytest.raises(SystemExit, match="no llm_call record found"):
        cli.main()

    # Ambiguous prefix (shared "m_")
    monkeypatch.setattr(sys, "argv", ["toas", "reasoning", "m_"])
    with pytest.raises(SystemExit, match="ambiguous message reference"):
        cli.main()

    # Low-level write_llm_call_record without reasoning_retention keeps trace_mode fallback
    write_llm_call_record(
        str(events_path),
        request_messages=[],
        requested_model="m",
        response_content="ok",
        reasoning_content="trace-only",
        trace_mode="full",
        message_id="m_tracefulltest",
    )
    last_rec = json.loads(events_path.read_text(encoding="utf-8").splitlines()[-1])
    assert last_rec["payload"]["response"]["reasoning_content"] == "trace-only"
    assert plain_asst["id"] != seg_asst["id"]
