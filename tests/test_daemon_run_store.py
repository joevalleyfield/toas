import time

import pytest

from toas.runtime import async_activity_store_impl as drs


@pytest.fixture(autouse=True)
def _clear_run_store():
    drs._RUNS.clear()
    yield
    drs._RUNS.clear()


def test_watch_async_step_returns_events_without_aggregate_chunk():
    run = drs.AsyncRun(run_id="r1", workdir="/tmp", process=None)
    with run.lock:
        run.output_watermark.record("hello")
        run.status = "running"
        drs.emit_stream_event(run, "llm_delta", {"text": "hello"})
    drs.register_run(run)

    out = drs.watch_async_step({"run_id": "r1", "offset": 0, "since_seq": 0})

    assert out["status"] == "running"
    assert "chunk" not in out
    assert out["next_offset"] == 5
    assert out["next_seq"] == 1
    assert out["events"][0]["type"] == "llm_delta"
    assert out["envelopes"][0]["kind"] == "llm_delta"
    assert out["envelopes"][0]["activity_id"] == "r1"


def test_emit_stream_event_supports_lane_phase_metadata():
    run = drs.AsyncRun(run_id="rmeta", workdir="/tmp", process=None)
    with run.lock:
        event = drs.emit_stream_event(
            run, "llm_delta", {"text": "x"}, lane="llm_answer", phase="delta"
        )
    assert event["lane"] == "llm_answer"
    assert event["phase"] == "delta"
    assert run.llm_answer_bytes == 1


def test_finalize_terminal_state_fails_succeeded_run_without_answer_payload():
    run = drs.AsyncRun(run_id="rinvariant", workdir="/tmp", process=None, status="succeeded")
    writes = []

    with run.lock:
        drs.emit_stream_event(
            run, "llm_reasoning", {"text": "thinking"}, lane="llm_reasoning", phase="delta"
        )
        drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))

    assert run.status == "failed"
    assert "missing llm_answer payload" in (run.error or "")
    assert any(e["type"] == "error" for e in run.events)
    assert any(e["type"] == "llm_done" and e["payload"]["status"] == "failed" for e in run.events)
    assert writes


def test_finalize_terminal_state_allows_succeeded_without_llm_activity():
    run = drs.AsyncRun(run_id="rnollm", workdir="/tmp", process=None, status="succeeded")
    writes = []
    with run.lock:
        drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))
    assert run.status == "succeeded"
    assert run.error is None
    assert any(
        e["type"] == "run_done"
        and e.get("lane") == "run"
        and e.get("phase") == "end"
        and e["payload"]["status"] == "succeeded"
        for e in run.events
    )


def test_finalize_terminal_state_allows_succeeded_without_answer_when_visible_reasoning_marked_authoritative():
    run = drs.AsyncRun(run_id="rvisible", workdir="/tmp", process=None, status="succeeded")
    writes = []

    with run.lock:
        drs.emit_stream_event(
            run, "llm_reasoning", {"text": "thinking"}, lane="llm_reasoning", phase="delta"
        )
        run.meta["allow_reasoning_only_success"] = True
        drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))

    assert run.status == "succeeded"
    assert run.error is None
    assert not any(e["type"] == "error" for e in run.events)
    assert any(
        e["type"] == "llm_done" and e["payload"]["status"] == "succeeded" for e in run.events
    )
    assert writes


def test_clear_cancel_closer_removes_registered_closer():
    run = drs.AsyncRun(run_id="rcloser", workdir="/tmp", process=None)

    def _closer():
        return None

    drs.register_cancel_closer(run, _closer)
    drs.clear_cancel_closer(run, _closer)

    assert "cancel_closer" not in run.meta


def test_finalize_terminal_state_emits_projection_done_when_projection_lane_open():
    run = drs.AsyncRun(run_id="rprojection", workdir="/tmp", process=None, status="succeeded")

    with run.lock:
        run.meta["projection_activity_seen"] = True
        drs.finalize_terminal_state(run, write_run_event_fn=lambda *_args: None)

    assert any(
        e["type"] == "projection_done"
        and e.get("lane") == "projection"
        and e.get("phase") == "end"
        and e["payload"]["status"] == "succeeded"
        for e in run.events
    )


def test_finalize_terminal_state_keeps_succeeded_with_answer_payload():
    run = drs.AsyncRun(run_id="rpass", workdir="/tmp", process=None, status="succeeded")
    writes = []
    with run.lock:
        drs.emit_stream_event(run, "llm_delta", {"text": "ok"}, lane="llm_answer", phase="delta")
        drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))
    assert run.status == "succeeded"
    assert run.error is None
    assert any(
        e["type"] == "llm_done" and e["payload"]["status"] == "succeeded" for e in run.events
    )
    assert writes


def test_finalize_terminal_state_emits_failed_terminal_on_finalize_exception(monkeypatch):
    run = drs.AsyncRun(run_id="rfinfail", workdir="/tmp", process=None, status="succeeded")
    writes = []

    def _boom(_run):
        raise RuntimeError("boom-finalize")

    monkeypatch.setattr(drs, "_finalize_terminal_event_once", _boom)

    with run.lock:
        drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))

    assert run.status == "failed"
    assert "terminal finalize failed: boom-finalize" in (run.error or "")
    assert any(e["type"] == "error" for e in run.events)
    assert any(e["type"] == "run_done" and e["payload"]["status"] == "failed" for e in run.events)
    assert writes


def test_watch_envelope_payload_carries_lane_phase_from_event_metadata():
    run = drs.AsyncRun(run_id="rmeta2", workdir="/tmp", process=None)
    with run.lock:
        run.output_watermark.record("x")
        run.status = "running"
        drs.emit_stream_event(run, "tool_progress", {"text": "x"}, lane="tool", phase="delta")
    drs.register_run(run)
    out = drs.watch_async_step({"run_id": "rmeta2", "offset": 0, "since_seq": 0})
    env_payload = out["envelopes"][0]["payload"]
    assert env_payload["lane"] == "tool"
    assert env_payload["phase"] == "delta"


def test_tool_progress_rejects_assistant_projection_even_with_projection_source_marker():
    run = drs.AsyncRun(run_id="rcontract", workdir="/tmp", process=None)

    with run.lock:
        with pytest.raises(AssertionError, match="assistant projection text emitted in tool lane"):
            drs.emit_stream_event(
                run,
                "tool_progress",
                {
                    "text": "## TOAS:USER\n\nseed\n\n## TOAS:ASSISTANT\n\nanswer",
                    "source": "projection",
                },
                lane="tool",
                phase="delta",
            )

    assert run.events == []


def test_event_with_lane_phase_defaults_adds_terminal_defaults_when_missing():
    err_event = drs._event_with_lane_phase_defaults(
        {"type": "error", "seq": 1, "payload": {"message": "boom"}}
    )
    done_event = drs._event_with_lane_phase_defaults(
        {"type": "llm_done", "seq": 2, "payload": {"status": "failed"}}
    )
    assert err_event["lane"] == "run"
    assert err_event["phase"] == "end"
    assert done_event["lane"] == "llm_answer"
    assert done_event["phase"] == "end"


def test_watch_async_step_omits_events_when_none_and_includes_error():
    run = drs.AsyncRun(run_id="r3", workdir="/tmp", process=None)
    with run.lock:
        run.output_watermark.record("x")
        run.status = "failed"
        run.error = "boom"
    drs.register_run(run)
    out = drs.watch_async_step({"run_id": "r3", "offset": 0, "since_seq": 0})
    assert "events" not in out
    assert "envelopes" not in out
    assert out["error"] == "boom"


def test_cancel_async_step_adds_lifecycle_envelope():
    run = drs.AsyncRun(run_id="rc", workdir="/tmp", process=None)
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": "rc"})

    assert out["status"] == "cancelling"
    assert out["envelope"]["kind"] == "cancel"
    assert out["envelope"]["payload"]["status"] == "cancelling"


def test_cancel_async_step_invokes_registered_cancel_closer():
    class _Proc:
        def terminate(self):
            return None

    run = drs.AsyncRun(run_id="rc-close", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    called = {"count": 0}
    drs.register_cancel_closer(run, lambda: called.__setitem__("count", called["count"] + 1))
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": "rc-close"})

    assert out["status"] == "cancelling"
    assert called["count"] == 1


def test_clear_cancel_closer_leaves_different_registered_closer_in_place():
    run = drs.AsyncRun(run_id="rc-clear", workdir="/tmp", process=None)
    original = lambda: None
    drs.register_cancel_closer(run, original)

    drs.clear_cancel_closer(run, closer=lambda: None)

    assert run.meta["cancel_closer"] is original


def test_cancel_async_step_ignores_registered_cancel_closer_errors():
    class _Proc:
        def terminate(self):
            return None

    run = drs.AsyncRun(run_id="rc-close-err", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    drs.register_cancel_closer(run, lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": "rc-close-err"})

    assert out["status"] == "cancelling"


def test_watch_async_step_filters_events_by_since_seq():
    run = drs.AsyncRun(run_id="r1", workdir="/tmp", process=None)
    with run.lock:
        run.output_watermark.record("ab")
        drs.emit_stream_event(run, "llm_delta", {"text": "a"})
        drs.emit_stream_event(run, "llm_delta", {"text": "b"})
    drs.register_run(run)

    out = drs.watch_async_step({"run_id": "r1", "since_seq": 1})

    assert len(out["events"]) == 1
    assert out["events"][0]["seq"] == 2


def test_watch_async_step_keeps_tool_done_non_terminal_until_run_done():
    run = drs.AsyncRun(run_id="r-tool-nonterminal", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
        drs.emit_stream_event(run, "tool_progress", {"text": "line\n"}, lane="tool", phase="delta")
        drs.emit_stream_event(
            run, "tool_done", {"operation": "shell", "ok": True}, lane="tool", phase="end"
        )
    drs.register_run(run)

    out = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})

    assert out["status"] == "running"
    assert [event["type"] for event in out["events"]] == ["tool_progress", "tool_done"]
    assert out["next_seq"] == 2


def test_watch_async_step_projects_tool_start_and_lifecycle_events():
    run = drs.AsyncRun(run_id="r-tool-start-lifecycle", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
        drs.emit_stream_event(
            run,
            "tool_start",
            {"operation": "read_file", "index": 1, "total": 2},
            lane="tool",
            phase="start",
        )
        drs.emit_stream_event(
            run,
            "tool_done",
            {"operation": "read_file", "ok": True, "index": 1, "total": 2},
            lane="tool",
            phase="end",
        )
    drs.register_run(run)

    out = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})

    assert out["status"] == "running"
    assert [event["type"] for event in out["events"]] == ["tool_start", "tool_done"]
    assert out["events"][0]["payload"] == {"operation": "read_file", "index": 1, "total": 2}
    assert out["events"][0]["phase"] == "start"
    assert out["events"][0]["lane"] == "tool"
    assert out["next_seq"] == 2


def test_watch_async_step_keeps_projection_done_non_terminal_until_run_done():
    run = drs.AsyncRun(run_id="r-projection-nonterminal", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
        drs.emit_stream_event(
            run,
            "projection_delta",
            {"text": "## RESULT\n\nx\n", "projection": {"source": "runtime_step"}},
            lane="projection",
            phase="delta",
        )
        drs.emit_stream_event(
            run,
            "projection_done",
            {"status": "running"},
            lane="projection",
            phase="end",
        )
    drs.register_run(run)

    mid = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})

    assert mid["status"] == "running"
    assert [event["type"] for event in mid["events"]] == ["projection_delta", "projection_done"]
    assert mid["next_seq"] == 2

    with run.lock:
        run.status = "succeeded"
        drs.emit_stream_event(run, "run_done", {"status": "succeeded"}, lane="run", phase="end")

    terminal = drs.watch_async_step(
        {"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 2}
    )

    assert terminal["status"] == "succeeded"
    assert [event["type"] for event in terminal["events"]] == ["run_done"]
    assert terminal["next_seq"] == 3


def test_follow_wait_returns_on_terminal_without_sleep(monkeypatch):
    run = drs.AsyncRun(run_id="term", workdir="/tmp", process=None)
    with run.lock:
        run.status = "succeeded"
    slept = {"n": 0}
    monkeypatch.setattr(drs.time, "sleep", lambda _d: slept.__setitem__("n", slept["n"] + 1))
    drs._follow_wait_for_change_or_terminal(run=run, timeout_s=1.0, offset=0, since_seq=0)
    assert slept["n"] == 0


def test_stream_read_async_step_matches_mode_bounds():
    run = drs.AsyncRun(run_id="srv", workdir="/tmp", process=None)
    with run.lock:
        run.output_watermark.record("abcdef")
        run.status = "running"
        drs.emit_stream_event(run, "llm_delta", {"text": "ab"})
        drs.emit_stream_event(run, "llm_delta", {"text": "cd"})

    poll_view = drs.stream_read_async_step(
        run=run,
        mode="poll",
        since_seq=0,
        initial_output_len=3,
        initial_event_seq=1,
    )
    assert "out" not in poll_view
    assert poll_view["next_offset"] == 3
    assert poll_view["status"] == "running"
    assert poll_view["err"] is None
    assert poll_view["next_seq"] == 1
    assert len(poll_view["events"]) == 1

    follow_view = drs.stream_read_async_step(
        run=run,
        mode="follow",
        since_seq=0,
        initial_output_len=3,
        initial_event_seq=1,
    )
    assert "out" not in follow_view
    assert follow_view["next_offset"] == 6
    assert follow_view["status"] == "running"
    assert follow_view["err"] is None
    assert follow_view["next_seq"] == 2
    assert len(follow_view["events"]) == 2


def test_stream_read_poll_snapshots_and_resumes_without_stranding_terminal_events():
    run = drs.AsyncRun(run_id="r4", workdir="/tmp", process=None)
    drs.register_run(run)
    request = {"run_id": "r4", "mode": "poll", "offset": 99}
    with run.lock:
        run.output_watermark.record("a")
        drs.emit_stream_event(run, "llm_delta", {"text": "a"}, lane="llm_answer", phase="delta")
    first = drs.stream_read_async_step_op(request)
    assert (first["status"], first["next_offset"], first["next_seq"]) == ("running", 1, 1)
    with run.lock:
        run.output_watermark.record("b")
        drs.emit_stream_event(run, "llm_delta", {"text": "b"}, lane="llm_answer", phase="delta")
        run.status = "succeeded"
        drs.finalize_terminal_state(run, write_run_event_fn=lambda *_: None)
    for limit in (0, 1, 3):
        bounded = drs.stream_read_async_step_op(
            dict(request, initial_output_len=0, initial_event_seq=limit)
        )
        assert "out" not in bounded
        assert bounded["next_offset"] == 0
        assert bounded["next_seq"] == limit
        assert bounded["status"] == "running"
        assert [e["seq"] for e in bounded["events"]] == list(range(1, limit + 1))
    for bound, length in ((1, 1), (9, 2), (-1, 1)):
        view = drs.stream_read_async_step_op(dict(request, initial_output_len=bound))
        assert view["next_offset"] == length
        assert view["health"]["output_bytes"] == 2
        assert view["events"] == run.events
        assert view["status"] == "succeeded"
    tail = drs.stream_read_async_step_op(dict(request, since_seq=first["next_seq"]))
    assert tail["status"] == "succeeded"
    assert "out" not in tail
    assert tail["next_offset"] == 2
    assert [e["type"] for e in tail["events"]] == ["llm_delta", "llm_done", "run_done"]
    assert tail["events"] == drs.watch_async_step(dict(request, since_seq=1))["events"]
    capped = drs.stream_read_async_step_op(dict(request, since_seq=2, initial_event_seq=1))
    assert capped["next_offset"] == 2
    assert capped["events"] == []
    assert capped["next_seq"] == 2
    assert capped["status"] == "running"
    empty = drs.stream_read_async_step_op(dict(request, since_seq=tail["next_seq"]))
    assert "out" not in empty
    assert empty["next_offset"] == 2
    assert empty["events"] == []
    assert empty["status"] == "succeeded"
    assert empty["next_seq"] == tail["next_seq"]


def test_stream_read_follow_wakes_for_output_without_events(monkeypatch):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_WATCH", "off")
    run = drs.AsyncRun(run_id="follow", workdir="/tmp", process=None)
    drs.register_run(run)

    def grow(_duration):
        with run.lock:
            run.output_watermark.record("é🙂")

    monkeypatch.setattr(drs.time, "sleep", grow)
    view = drs.stream_read_async_step_op({"run_id": run.run_id, "mode": "follow"})
    assert "out" not in view
    assert view["next_offset"] == 2
    assert view["health"]["output_bytes"] == 6
    assert view["next_seq"] == 0
    assert view["events"] == []


def test_stream_read_follow_waits_for_event_without_output_growth(monkeypatch):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_WATCH", "off")
    run = drs.AsyncRun(run_id="follow", workdir="/tmp", process=None)
    drs.register_run(run)

    def emit(_duration):
        with run.lock:
            drs.emit_stream_event(run, "tool_done", {"ok": True}, lane="tool", phase="end")

    monkeypatch.setattr(drs.time, "sleep", emit)
    view = drs.stream_read_async_step_op({"run_id": run.run_id, "mode": "follow"})
    assert "out" not in view
    assert view["next_offset"] == 0
    assert view["next_seq"] == 1
    assert view["events"][0]["type"] == "tool_done"


def test_watch_async_step_follow_waits_for_new_output(monkeypatch):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_WATCH", "off")
    run = drs.AsyncRun(run_id="r5", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
    drs.register_run(run)
    calls = {"n": 0}

    def _sleep(_duration):
        calls["n"] += 1
        if calls["n"] == 1:
            with run.lock:
                run.output_watermark.record("ready")
                drs.emit_stream_event(run, "llm_delta", {"text": "ready"})

    monkeypatch.setattr(drs.time, "sleep", _sleep)
    out = drs.watch_async_step(
        {"run_id": "r5", "mode": "follow", "offset": 0, "since_seq": 0, "timeout_s": 1.0}
    )
    assert out["mode"] == "follow"
    assert "chunk" not in out
    assert out["next_offset"] == 5
    assert out["next_seq"] == 1
    assert calls["n"] >= 1


def test_asyncio_watch_flag_parsing(monkeypatch):
    monkeypatch.delenv("TOAS_DAEMON_ASYNCIO_WATCH", raising=False)
    assert drs.asyncio_watch_enabled() is True
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_WATCH", "1")
    assert drs.asyncio_watch_enabled() is True
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_WATCH", "off")
    assert drs.asyncio_watch_enabled() is False


def test_asyncio_cancel_flag_parsing(monkeypatch):
    monkeypatch.delenv("TOAS_DAEMON_ASYNCIO_CANCEL", raising=False)
    assert drs.asyncio_cancel_enabled() is True
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_CANCEL", "1")
    assert drs.asyncio_cancel_enabled() is True
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_CANCEL", "off")
    assert drs.asyncio_cancel_enabled() is False


def test_asyncio_runtime_flag_parsing(monkeypatch):
    monkeypatch.delenv("TOAS_DAEMON_ASYNCIO", raising=False)
    assert drs.asyncio_runtime_enabled() is True
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO", "1")
    assert drs.asyncio_runtime_enabled() is True
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO", "off")
    assert drs.asyncio_runtime_enabled() is False


def test_watch_async_step_follow_asyncio_path_uses_asyncio_run(monkeypatch):
    run = drs.AsyncRun(run_id="r5a", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
    drs.register_run(run)
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_WATCH", "1")
    called = {"run": 0}

    def _fake_run(coro):
        called["run"] += 1
        coro.close()

    monkeypatch.setattr(drs.asyncio, "run", _fake_run)
    out = drs.watch_async_step(
        {"run_id": "r5a", "mode": "follow", "offset": 0, "since_seq": 0, "timeout_s": 0.01}
    )
    assert out["status"] == "running"
    assert called["run"] == 1


def test_follow_wait_async_returns_on_terminal_and_timeout(monkeypatch):
    run = drs.AsyncRun(run_id="ra", workdir="/tmp", process=None)
    with run.lock:
        run.status = "succeeded"
    drs.asyncio.run(
        drs._follow_wait_for_change_or_terminal_async(
            run=run,
            timeout_s=1.0,
            offset=0,
            since_seq=0,
        )
    )

    run2 = drs.AsyncRun(run_id="rb", workdir="/tmp", process=None)
    with run2.lock:
        run2.status = "running"
    monkeypatch.setattr(drs.time, "time", lambda: 1000.0)
    drs.asyncio.run(
        drs._follow_wait_for_change_or_terminal_async(
            run=run2,
            timeout_s=0.0,
            offset=0,
            since_seq=0,
        )
    )


def test_follow_wait_async_detects_output_growth():
    run = drs.AsyncRun(run_id="rc", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
        run.output_watermark.record("x")
    drs.asyncio.run(
        drs._follow_wait_for_change_or_terminal_async(
            run=run,
            timeout_s=1.0,
            offset=0,
            since_seq=0,
        )
    )


def test_follow_wait_sync_returns_on_timeout_before_sleep(monkeypatch):
    run = drs.AsyncRun(run_id="r-timeout", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
    monkeypatch.setattr(drs.time, "time", lambda: 1000.0)
    slept = {"n": 0}
    monkeypatch.setattr(drs.time, "sleep", lambda _s: slept.__setitem__("n", slept["n"] + 1))
    drs._follow_wait_for_change_or_terminal(run=run, timeout_s=0.0, offset=0, since_seq=0)
    assert slept["n"] == 0


def test_follow_wait_async_sleep_branch_runs(monkeypatch):
    run = drs.AsyncRun(run_id="rd", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
    calls = {"sleep": 0}

    async def _sleep(_dur):
        calls["sleep"] += 1
        with run.lock:
            run.output_watermark.record("ready")

    monkeypatch.setattr(drs.asyncio, "sleep", _sleep)
    drs.asyncio.run(
        drs._follow_wait_for_change_or_terminal_async(
            run=run,
            timeout_s=1.0,
            offset=0,
            since_seq=0,
        )
    )
    assert calls["sleep"] >= 1


def test_watch_async_step_follow_timeout_breaks_without_sleep(monkeypatch):
    run = drs.AsyncRun(run_id="rt", workdir="/tmp", process=None)
    with run.lock:
        run.status = "running"
    drs.register_run(run)
    monkeypatch.setattr(drs.time, "time", lambda: 10_000.0)
    out = drs.watch_async_step(
        {"run_id": "rt", "mode": "follow", "offset": 0, "since_seq": 0, "timeout_s": 0.0}
    )
    assert out["status"] == "running"
    assert "chunk" not in out


def test_watch_async_step_poll_exposes_incremental_progress_for_user_and_callable_shapes():
    run = drs.AsyncRun(run_id="r6", workdir="/tmp", process=None)
    drs.register_run(run)

    with run.lock:
        run.output_watermark.record("tick-u-1\n")
        drs.emit_stream_event(run, "llm_delta", {"text": "tick-u-1\n"})
    out_user = drs.watch_async_step({"run_id": "r6", "mode": "poll", "offset": 0, "since_seq": 0})
    assert "chunk" not in out_user
    assert out_user["next_offset"] == len("tick-u-1\n")
    assert out_user["next_seq"] == 1

    with run.lock:
        run.output_watermark.record("tick-c-1\n")
        drs.emit_stream_event(run, "llm_delta", {"text": "tick-c-1\n"})
    out_callable = drs.watch_async_step(
        {
            "run_id": "r6",
            "mode": "poll",
            "offset": out_user["next_offset"],
            "since_seq": out_user["next_seq"],
        }
    )
    assert "chunk" not in out_callable
    assert out_callable["next_offset"] == len("tick-u-1\ntick-c-1\n")
    assert out_callable["next_seq"] == 2


def test_cancel_async_step_terminal_returns_already_terminal():
    run = drs.AsyncRun(run_id="r1", workdir="/tmp", process=None)
    with run.lock:
        run.status = "succeeded"
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": "r1"})

    assert out["run_id"] == "r1"
    assert out["status"] == "succeeded"
    assert out["already_terminal"] is True
    assert out["envelope"]["kind"] == "cancelled"


def test_cancel_async_step_terminate_error_marks_failed():
    class _Proc:
        def terminate(self):
            raise RuntimeError("boom")

    run = drs.AsyncRun(run_id="r1", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": "r1"})

    assert out["status"] == "failed"
    assert "cancel failed" in out["error"]


def test_cancel_async_step_asyncio_path_uses_asyncio_run(monkeypatch):
    class _Proc:
        def terminate(self):
            return None

    run = drs.AsyncRun(run_id="ra-cancel", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    drs.register_run(run)
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_CANCEL", "1")
    called = {"run": 0}

    def _fake_run(coro):
        called["run"] += 1
        coro.close()

    monkeypatch.setattr(drs.asyncio, "run", _fake_run)
    out = drs.cancel_async_step({"run_id": "ra-cancel"})
    assert out["status"] == "cancelling"
    assert called["run"] == 1


def test_terminate_process_async_bridges_to_thread():
    called = {"to_thread": 0}

    class _Proc:
        def terminate(self):
            return None

    async def _fake_to_thread(fn, *args, **kwargs):
        called["to_thread"] += 1
        return None

    original = drs.asyncio.to_thread
    drs.asyncio.to_thread = _fake_to_thread
    try:
        drs.asyncio.run(drs._terminate_process_async(_Proc()))
    finally:
        drs.asyncio.to_thread = original
    assert called["to_thread"] == 1


def test_has_active_runs_tracks_running_and_cancelling():
    run = drs.AsyncRun(run_id="r1", workdir="/tmp", process=None)
    drs.register_run(run)
    assert drs.has_active_runs() is True
    with run.lock:
        run.status = "cancelling"
    assert drs.has_active_runs() is True
    with run.lock:
        run.status = "cancelled"
    assert drs.has_active_runs() is False


def test_watch_async_step_errors_and_offset_clamp():
    with pytest.raises(RuntimeError, match="watch requires run_id"):
        drs.watch_async_step({})
    with pytest.raises(RuntimeError, match="unknown run_id: missing"):
        drs.watch_async_step({"run_id": "missing"})

    run = drs.AsyncRun(run_id="r1", workdir="/tmp", process=None)
    with run.lock:
        run.output_watermark.record("abc")
        run.status = "running"
    drs.register_run(run)
    out = drs.watch_async_step({"run_id": "r1", "offset": 999})
    assert "chunk" not in out
    assert out["next_offset"] == 3

    with pytest.raises(RuntimeError, match="offset must be int >= 0"):
        drs.watch_async_step({"run_id": "r1", "offset": "bad"})
    with pytest.raises(RuntimeError, match="offset must be int >= 0"):
        drs.watch_async_step({"run_id": "r1", "offset": -1})
    with pytest.raises(RuntimeError, match="since_seq must be int >= 0"):
        drs.watch_async_step({"run_id": "r1", "since_seq": "bad"})
    with pytest.raises(RuntimeError, match="since_seq must be int >= 0"):
        drs.watch_async_step({"run_id": "r1", "since_seq": -1})
    with pytest.raises(RuntimeError, match="mode must be one of: poll, follow"):
        drs.watch_async_step({"run_id": "r1", "mode": "bad"})
    with pytest.raises(RuntimeError, match="timeout_s must be number >= 0"):
        drs.watch_async_step({"run_id": "r1", "timeout_s": "bad"})
    with pytest.raises(RuntimeError, match="timeout_s must be number >= 0"):
        drs.watch_async_step({"run_id": "r1", "timeout_s": -1})


def test_cancel_async_step_errors_and_cancelling_state():
    with pytest.raises(RuntimeError, match="cancel requires run_id"):
        drs.cancel_async_step({})
    with pytest.raises(RuntimeError, match="unknown run_id: missing"):
        drs.cancel_async_step({"run_id": "missing"})

    class _Proc:
        def __init__(self):
            self.called = 0

        def terminate(self):
            self.called += 1

    proc = _Proc()
    run = drs.AsyncRun(run_id="r2", workdir="/tmp", process=proc)  # type: ignore[arg-type]
    drs.register_run(run)
    out = drs.cancel_async_step({"run_id": "r2"})
    assert out["run_id"] == "r2"
    assert out["status"] == "cancelling"
    assert out["envelope"]["kind"] == "cancel"
    with run.lock:
        assert run.cancel_requested is True
        assert run.status == "cancelling"


def test_cancel_async_step_llm_observation_stage_records_intent_without_closing():
    closer_calls = {"count": 0}
    run = drs.AsyncRun(run_id="r2-llm-intent", workdir="/tmp", process=None)
    run.meta["cancel_closer"] = lambda: closer_calls.__setitem__("count", closer_calls["count"] + 1)
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": run.run_id})

    assert out["status"] == "cancelling"
    with run.lock:
        assert run.status == "cancelling"
        assert run.cancel_requested is False
        assert isinstance(run.meta.get("cancel_intent_at"), float)
    assert closer_calls["count"] == 0


def test_cancel_async_step_first_token_wait_closes_on_first_cancel_and_escalates():
    closer_calls = {"count": 0}
    run = drs.AsyncRun(run_id="r2-first-token-cancel", workdir="/tmp", process=None)
    run.meta["cancel_closer"] = lambda: closer_calls.__setitem__("count", closer_calls["count"] + 1)
    drs.emit_stream_event(run, "llm_start", {}, lane="llm_answer", phase="start")
    drs.register_run(run)

    first = drs.cancel_async_step({"run_id": run.run_id})
    assert first["status"] == "cancelling"
    assert closer_calls["count"] == 1
    with run.lock:
        assert run.cancel_requested is True
        assert "cancel_intent_at" not in run.meta

    forced = drs.cancel_async_step({"run_id": run.run_id})
    assert forced["status"] == "cancelled"
    assert forced["forced"] is True
    assert forced["error"] == "cancel escalated by operator; forced termination"


def test_cancel_async_step_post_first_token_preserves_observation_stage():
    closer_calls = {"count": 0}
    run = drs.AsyncRun(run_id="r2-post-token-cancel", workdir="/tmp", process=None)
    run.meta["cancel_closer"] = lambda: closer_calls.__setitem__("count", closer_calls["count"] + 1)
    drs.emit_stream_event(run, "llm_start", {}, lane="llm_answer", phase="start")
    drs.emit_stream_event(run, "llm_delta", {"text": "hi"}, lane="llm_answer", phase="delta")
    drs.register_run(run)

    first = drs.cancel_async_step({"run_id": run.run_id})
    assert first["status"] == "cancelling"
    assert closer_calls["count"] == 0
    with run.lock:
        assert run.cancel_requested is False
        assert isinstance(run.meta.get("cancel_intent_at"), float)


def test_watch_async_step_llm_observation_timeout_sends_close_and_terminalizes(monkeypatch):
    closer_calls = {"count": 0}
    run = drs.AsyncRun(run_id="r2-llm-timeout", workdir="/tmp", process=None)
    run.status = "cancelling"
    run.started_at = time.time() - 20.0
    run.meta["cancel_closer"] = lambda: closer_calls.__setitem__("count", closer_calls["count"] + 1)
    run.meta["cancel_intent_at"] = time.time() - 11.0
    drs.register_run(run)
    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "10")

    out = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})

    assert out["status"] == "cancelled"
    assert out.get("error") == "cancel observation window expired; close sent"
    assert closer_calls["count"] == 1
    with run.lock:
        assert run.status == "cancelled"
        assert run.cancel_requested is True


def test_watch_async_step_llm_observation_recent_activity_defers_close(monkeypatch):
    closer_calls = {"count": 0}
    run = drs.AsyncRun(run_id="r2-llm-recent", workdir="/tmp", process=None)
    run.status = "cancelling"
    run.started_at = time.time() - 20.0
    run.meta["cancel_closer"] = lambda: closer_calls.__setitem__("count", closer_calls["count"] + 1)
    run.meta["cancel_intent_at"] = time.time() - 11.0
    run.meta["last_llm_activity_at"] = time.time() - 2.0
    drs.register_run(run)
    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "10")

    out = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})

    assert out["status"] == "cancelling"
    assert closer_calls["count"] == 0
    with run.lock:
        assert run.status == "cancelling"
        assert run.cancel_requested is False


def test_cancel_observation_due_handles_missing_intent_and_newer_start(monkeypatch):
    run = drs.AsyncRun(run_id="r-observation-basis", workdir="/tmp", process=None)
    assert drs._cancel_observation_due(run) is False

    run.meta["cancel_intent_at"] = 90.0
    run.started_at = 95.0
    monkeypatch.setattr(drs.time, "time", lambda: 106.0)
    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "10")

    assert drs._cancel_observation_due(run) is True


def test_close_cancel_observed_run_swallows_closer_error_and_uses_write_hook():
    run = drs.AsyncRun(run_id="r-observation-close-error", workdir="/tmp", process=None)
    run.status = "cancelling"
    run.meta["cancel_closer"] = lambda: (_ for _ in ()).throw(RuntimeError("close failed"))
    writes = []

    drs._close_cancel_observed_run(
        run,
        reason="observation expired",
        write_run_event_fn=lambda *args: writes.append(args),
    )

    assert run.status == "cancelled"
    assert len(writes) == 1


def test_close_cancel_observed_run_returns_if_closer_terminalized_run():
    run = drs.AsyncRun(run_id="r-observation-already-closed", workdir="/tmp", process=None)
    run.status = "cancelling"

    def close_and_terminalize():
        run.status = "cancelled"

    run.meta["cancel_closer"] = close_and_terminalize

    drs._close_cancel_observed_run(run, reason="unused")

    assert run.status == "cancelled"
    assert run.cancel_requested is False


def test_cancel_async_step_second_request_forces_terminal_cancelled():
    class _Proc:
        def __init__(self):
            self.kill_called = 0

        def kill(self):
            self.kill_called += 1

    proc = _Proc()
    run = drs.AsyncRun(run_id="r2-force", workdir="/tmp", process=proc)  # type: ignore[arg-type]
    run.cancel_requested = True
    run.cancel_requested_at = time.time()
    run.status = "cancelling"
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": "r2-force"})

    assert out["run_id"] == "r2-force"
    assert out["status"] == "cancelled"
    assert out["forced"] is True
    assert out["envelope"]["kind"] == "cancelled"
    assert proc.kill_called == 1
    with run.lock:
        assert run.status == "cancelled"
    done_events = [e for e in run.events if e["type"] == "run_done"]
    assert len(done_events) == 1
    assert done_events[0]["payload"]["status"] == "cancelled"


def test_cancel_async_step_second_request_on_llm_observation_stage_closes_immediately():
    closer_calls = {"count": 0}
    run = drs.AsyncRun(run_id="r2-llm-force", workdir="/tmp", process=None)
    run.status = "cancelling"
    run.meta["cancel_closer"] = lambda: closer_calls.__setitem__("count", closer_calls["count"] + 1)
    run.meta["cancel_intent_at"] = time.time()
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": run.run_id})

    assert out["status"] == "cancelled"
    assert out["forced"] is True
    assert out["error"] == "cancel escalated by operator; close sent immediately"
    assert closer_calls["count"] == 1
    with run.lock:
        assert run.status == "cancelled"


def test_watch_async_step_after_second_cancel_surfaces_terminal_done_once():
    class _Proc:
        def __init__(self):
            self.kill_called = 0

        def kill(self):
            self.kill_called += 1

    proc = _Proc()
    run = drs.AsyncRun(run_id="r2-force-watch", workdir="/tmp", process=proc)  # type: ignore[arg-type]
    run.cancel_requested = True
    run.cancel_requested_at = time.time()
    run.status = "cancelling"
    drs.register_run(run)

    cancel_out = drs.cancel_async_step({"run_id": "r2-force-watch"})
    assert cancel_out["status"] == "cancelled"

    watch_out = drs.watch_async_step(
        {"run_id": "r2-force-watch", "mode": "poll", "offset": 0, "since_seq": 0}
    )

    assert watch_out["status"] == "cancelled"
    done_events = [e for e in watch_out.get("events", []) if e.get("type") == "run_done"]
    assert len(done_events) == 1
    assert done_events[0]["payload"]["status"] == "cancelled"
    assert proc.kill_called == 1


def test_force_cancel_run_swallow_cancel_closer_and_kill_errors_and_write_once():
    class _Proc:
        def kill(self):
            raise RuntimeError("kill failed")

    run = drs.AsyncRun(run_id="r-force-direct", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    run.status = "cancelling"
    run.meta["cancel_closer"] = lambda: (_ for _ in ()).throw(RuntimeError("closer failed"))

    writes = []
    drs._force_cancel_run(
        run,
        write_run_event_fn=lambda *args: writes.append(args),
        reason="forced now",
    )

    assert run.status == "cancelled"
    done_events = [e for e in run.events if e["type"] == "run_done"]
    assert len(done_events) == 1
    assert writes


def test_force_cancel_run_returns_early_when_already_cancelled():
    class _Proc:
        def __init__(self):
            self.kill_called = 0

        def kill(self):
            self.kill_called += 1

    proc = _Proc()
    run = drs.AsyncRun(run_id="r-force-already", workdir="/tmp", process=proc)  # type: ignore[arg-type]
    run.status = "cancelled"

    drs._force_cancel_run(run, reason="forced now")

    assert proc.kill_called == 1
    done_events = [e for e in run.events if e["type"] == "run_done"]
    assert done_events == []


def test_cancel_helpers_never_overwrite_succeeded_run():
    closer_calls = {"count": 0}
    run = drs.AsyncRun(run_id="r-already-succeeded", workdir="/tmp", process=None)
    run.status = "succeeded"
    run.meta["cancel_closer"] = lambda: closer_calls.__setitem__("count", closer_calls["count"] + 1)
    drs._close_cancel_observed_run(run, reason="unused")
    drs._force_cancel_run(run, reason="unused")
    assert run.status == "succeeded"
    assert closer_calls["count"] == 0


def test_cancel_escalation_returns_already_terminal_when_closer_finishes_succeeded():
    run = drs.AsyncRun(run_id="r-escalate-race-succeeded", workdir="/tmp", process=None)
    run.status = "cancelling"
    run.meta["cancel_intent_at"] = time.time()

    def close_and_succeed():
        assert run.meta.get("cancel_closing") is True
        run.status = "succeeded"

    run.meta["cancel_closer"] = close_and_succeed
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": run.run_id})
    assert out["status"] == "succeeded"
    assert out["already_terminal"] is True


def test_worker_respects_cancel_closing_flag_when_stream_ends_before_cancel_requested(tmp_path):
    from toas.runtime import async_step_runtime_worker as worker_mod

    run = drs.AsyncRun(run_id="r-worker-cancel-closing", workdir=str(tmp_path), process=None)

    def step_fn():
        run.meta["cancel_closing"] = True
        return None

    worker_mod._run_in_process_worker(
        run,
        write_run_event_fn=lambda *_args, **_kwargs: None,
        runtime_step_fn=step_fn,
    )
    assert run.status == "cancelled"


def test_watch_async_step_forces_cancel_after_timeout(monkeypatch):
    class _Proc:
        def __init__(self):
            self.kill_called = False

        def terminate(self):
            return None

        def kill(self):
            self.kill_called = True

    proc = _Proc()
    run = drs.AsyncRun(run_id="rc-timeout", workdir="/tmp", process=proc)
    run.status = "cancelling"
    run.cancel_requested = True
    run.cancel_requested_at = time.time() - 11.0
    drs.register_run(run)
    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "10")

    out = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})

    assert proc.kill_called is True
    assert out["status"] == "cancelled"
    assert "error" in out and "cancel timed out" in out["error"]


def test_watch_async_step_does_not_force_cancel_before_timeout(monkeypatch):
    class _Proc:
        def __init__(self):
            self.kill_called = False

        def terminate(self):
            return None

        def kill(self):
            self.kill_called = True

    proc = _Proc()
    run = drs.AsyncRun(run_id="rc-notyet", workdir="/tmp", process=proc)
    run.status = "cancelling"
    run.cancel_requested = True
    run.cancel_requested_at = time.time() - 2.0
    drs.register_run(run)
    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "10")

    out = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})

    assert proc.kill_called is False
    assert out["status"] == "cancelling"


def test_cancel_timeout_s_defaults_and_invalid_values(monkeypatch):
    monkeypatch.delenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", raising=False)
    assert drs.cancel_timeout_s() == 10.0

    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "not-a-number")
    assert drs.cancel_timeout_s() == 10.0

    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "0")
    assert drs.cancel_timeout_s() == 10.0


def test_watch_async_step_force_cancel_kill_exception_still_transitions_terminal(monkeypatch):
    class _Proc:
        def kill(self):
            raise RuntimeError("kill failed")

    run = drs.AsyncRun(run_id="rc-kill-fails", workdir="/tmp", process=_Proc())
    run.status = "cancelling"
    run.cancel_requested = True
    run.cancel_requested_at = time.time() - 11.0
    drs.register_run(run)
    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "10")

    out = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})

    assert out["status"] == "cancelled"
    assert "cancel timed out" in out.get("error", "")


def test_cancel_async_step_applies_timed_out_cancellation_policy_before_status_check(
    monkeypatch, _clear_run_store
):
    class _Proc:
        def terminate(self):
            return None

    run = drs.AsyncRun(run_id="rc-timeout", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    run.status = "cancelling"
    run.cancel_requested = True
    run.cancel_requested_at = time.time() - 11.0
    drs.register_run(run)

    out = drs.cancel_async_step({"run_id": run.run_id})
    assert out["status"] == "cancelled"
    assert out["already_terminal"] is True
    assert out["envelope"]["kind"] == "cancelled"


def test_watch_follow_force_cancel_surfaces_terminal_done_event_once(monkeypatch):
    class _Proc:
        def __init__(self):
            self.kill_called = False

        def kill(self):
            self.kill_called = True

    proc = _Proc()
    run = drs.AsyncRun(run_id="rc-follow-timeout", workdir="/tmp", process=proc)
    run.status = "cancelling"
    run.cancel_requested = True
    run.cancel_requested_at = time.time() - 11.0
    drs.register_run(run)
    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "10")

    out = drs.watch_async_step(
        {"run_id": run.run_id, "mode": "follow", "offset": 0, "since_seq": 0, "timeout_s": 0.25}
    )

    assert proc.kill_called is True
    assert out["status"] == "cancelled"
    done_events = [e for e in out.get("events", []) if e.get("type") == "run_done"]
    assert len(done_events) == 1
    assert done_events[0]["payload"]["status"] == "cancelled"


def test_forced_cancel_timeout_does_not_poison_subsequent_run(monkeypatch):
    class _Proc:
        def kill(self):
            return None

    cancelled = drs.AsyncRun(run_id="rc-clean-1", workdir="/tmp", process=_Proc())
    cancelled.status = "cancelling"
    cancelled.cancel_requested = True
    cancelled.cancel_requested_at = time.time() - 11.0
    drs.register_run(cancelled)
    monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "10")

    out_cancelled = drs.watch_async_step(
        {
            "run_id": cancelled.run_id,
            "mode": "follow",
            "offset": 0,
            "since_seq": 0,
            "timeout_s": 0.25,
        }
    )
    assert out_cancelled["status"] == "cancelled"

    next_run = drs.AsyncRun(run_id="rc-clean-2", workdir="/tmp", process=None)
    with next_run.lock:
        next_run.status = "running"
        next_run.output_watermark.record("hello")
        drs.emit_stream_event(next_run, "llm_delta", {"text": "hello"})
    drs.register_run(next_run)

    out_next = drs.watch_async_step(
        {"run_id": next_run.run_id, "mode": "poll", "offset": 0, "since_seq": 0}
    )
    assert out_next["status"] == "running"
    assert "chunk" not in out_next
    assert out_next["next_seq"] == 1


def test_finalize_terminal_state_emits_once_and_writes_once():
    run = drs.AsyncRun(run_id="rtf", workdir="/tmp", process=None, status="failed", error="boom")
    writes = []

    drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))
    drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))

    done_events = [e for e in run.events if e["type"] == "run_done"]
    assert len(done_events) == 1
    assert done_events[0]["payload"] == {"status": "failed", "error": "boom"}
    assert len(writes) == 1


def test_forced_cancel_then_finalize_terminal_state_keeps_single_done_event_and_single_write():
    class _Proc:
        def kill(self):
            return None

    run = drs.AsyncRun(run_id="rtf2", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    run.status = "cancelling"
    run.cancel_requested = True
    run.cancel_requested_at = time.time() - 11.0
    drs.register_run(run)

    out = drs.watch_async_step({"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0})
    assert out["status"] == "cancelled"

    writes = []
    drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))
    drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))

    done_events = [e for e in run.events if e["type"] == "run_done"]
    assert len(done_events) == 1
    assert len(writes) == 1


def test_finalize_terminal_state_interleaving_with_pre_emitted_done_event_writes_once():
    run = drs.AsyncRun(run_id="rtf3", workdir="/tmp", process=None, status="failed", error="boom")
    drs.emit_stream_event(run, "llm_done", {"status": "failed", "error": "boom"})
    run.terminal_event_emitted = True

    writes = []
    drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))
    drs.finalize_terminal_state(run, write_run_event_fn=lambda *args: writes.append(args))

    done_events = [e for e in run.events if e["type"] == "llm_done"]
    assert len(done_events) == 1
    assert len(writes) == 1


def test_forced_cancel_policy_with_write_hook_finalizes_record_once():
    run = drs.AsyncRun(run_id="rtf4", workdir="/tmp", process=None)
    run.status = "cancelling"
    run.cancel_requested = True
    run.cancel_requested_at = time.time() - 11.0

    writes = []
    drs._apply_cancellation_terminality_policy(
        run, write_run_event_fn=lambda *args: writes.append(args)
    )
    drs._apply_cancellation_terminality_policy(
        run, write_run_event_fn=lambda *args: writes.append(args)
    )

    done_events = [e for e in run.events if e["type"] == "run_done"]
    assert run.status == "cancelled"
    assert len(done_events) == 1
    assert len(writes) == 1


def test_create_and_register_run_sets_fields_and_registers():
    run = drs.create_and_register_run(
        run_id="created-1",
        workdir="/tmp",
        stream_thinking_enabled=True,
        stream_prompt_progress_enabled=False,
        run_mode="cold_asyncio",
    )
    assert run.run_id == "created-1"
    assert run.workdir == "/tmp"
    assert run.process is None
    assert run.stream_thinking_enabled is True
    assert run.stream_prompt_progress_enabled is False
    assert run.run_mode == "cold_asyncio"
    assert drs._resolve_run("created-1") is run


def test_run_async_or_sync_selects_sync_path():
    calls = []

    async def _a():
        calls.append("async")

    def _s():
        calls.append("sync")

    drs._run_async_or_sync(use_asyncio=False, async_fn=_a, sync_fn=_s)
    assert calls == ["sync"]


def test_run_async_or_sync_selects_async_path(monkeypatch):
    calls = []

    async def _a():
        calls.append("async")

    def _s():
        calls.append("sync")

    monkeypatch.setattr(drs.asyncio, "run", lambda coro: (coro.close(), calls.append("async_run")))
    drs._run_async_or_sync(use_asyncio=True, async_fn=_a, sync_fn=_s)
    assert calls == ["async_run"]


@pytest.mark.parametrize("watch_flag", ["off", "1"])
def test_watch_follow_protocol_shape_parity_across_watch_flag(monkeypatch, watch_flag):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_WATCH", watch_flag)
    run = drs.AsyncRun(run_id=f"wp-{watch_flag}", workdir="/tmp", process=None)
    with run.lock:
        run.output_watermark.record("hello")
        run.status = "succeeded"
    drs.register_run(run)
    out = drs.watch_async_step(
        {"run_id": run.run_id, "mode": "follow", "offset": 0, "since_seq": 0, "timeout_s": 0.01}
    )
    assert set(out.keys()) == {
        "run_id",
        "status",
        "run_mode",
        "next_offset",
        "next_seq",
        "mode",
        "stream_policy",
        "health",
    }
    assert out["status"] == "succeeded"
    assert out["mode"] == "follow"


@pytest.mark.parametrize("cancel_flag", ["off", "1"])
def test_cancel_protocol_shape_parity_across_cancel_flag(monkeypatch, cancel_flag):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO_CANCEL", cancel_flag)

    class _Proc:
        def terminate(self):
            return None

        def kill(self):
            return None

    run = drs.AsyncRun(run_id=f"cp-{cancel_flag}", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    drs.register_run(run)
    out = drs.cancel_async_step({"run_id": run.run_id})
    assert out["run_id"] == run.run_id
    assert out["status"] == "cancelling"
    assert out["envelope"]["kind"] == "cancel"


def test_debug_log_emits_via_stdlib_logging(caplog):
    import logging

    with caplog.at_level(logging.DEBUG, logger="toas.runtime.async_activity_store_impl"):
        drs._debug_log({"kind": "watch", "run_id": "r1"})
    assert any('"kind": "watch"' in r.message for r in caplog.records)


def test_debug_log_suppressed_when_level_above_debug(caplog):
    import logging

    with caplog.at_level(logging.WARNING, logger="toas.runtime.async_activity_store_impl"):
        drs._debug_log({"kind": "watch", "run_id": "r1"})
    assert not caplog.records
