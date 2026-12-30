from toas.runtime import request_handlers as dh


def test_handle_status_returns_ok():
    out = dh.handle_status({})
    assert "step_async.session_text" in out["capabilities"]
    assert out["status"] == "ok"
    assert out["envelope"]["kind"] == "status"


def test_handle_step_async_delegates():
    out = dh.handle_step_async(
        {"workdir": "/tmp"}, start_async_step_fn=lambda payload: {"p": payload}
    )
    assert out == {"p": {"workdir": "/tmp"}}


def test_handle_step_async_cold_delegates():
    out = dh.handle_step_async_cold(
        {"workdir": "/tmp"}, start_async_step_fn=lambda payload: {"p": payload}
    )
    assert out == {"p": {"workdir": "/tmp"}}


def test_handle_step_async_accepts_session_fields():
    out = dh.handle_step_async(
        {"workdir": "/tmp", "session": ".toas/s1.md", "session_path": ".toas/s2.md"},
        start_async_step_fn=lambda payload: {"p": payload},
    )
    assert out["p"]["session"] == ".toas/s1.md"
    assert out["p"]["session_path"] == ".toas/s2.md"


def test_handle_backend_start_stop_restart_delegate():
    out_start = dh.handle_backend_start(
        {"mode": "managed-local"},
        managed_backend_start_fn=lambda payload: {"run_id": "b1", "status": payload["mode"]},
    )
    out_stop = dh.handle_backend_stop(
        {"mode": "managed-local"},
        managed_backend_stop_fn=lambda payload: {"run_id": "b1", "status": payload["mode"]},
    )
    out_restart = dh.handle_backend_restart(
        {"mode": "managed-local"},
        managed_backend_restart_fn=lambda payload: {"run_id": "b1", "status": payload["mode"]},
    )
    assert out_start["status"] == "managed-local"
    assert out_stop["status"] == "managed-local"
    assert out_restart["status"] == "managed-local"
    assert out_start["envelope"]["kind"] == "accepted"
    assert out_stop["envelope"]["kind"] == "cancelled"
    assert out_restart["envelope"]["kind"] == "accepted"


def test_handle_watch_and_cancel_delegate():
    assert dh.handle_watch(
        {"run_id": "r1"}, watch_async_step_fn=lambda payload: {"watch": payload["run_id"]}
    ) == {"watch": "r1"}
    assert dh.handle_stream_read(
        {"run_id": "r1"},
        stream_read_async_step_fn=lambda payload: {"stream_read": payload["run_id"]},
    ) == {"stream_read": "r1"}
    assert dh.handle_cancel(
        {"run_id": "r1"}, cancel_async_step_fn=lambda payload: {"cancel": payload["run_id"]}
    ) == {"cancel": "r1"}


def test_handle_stream_subscribe_delegates_to_stream_read_surface():
    seen = {}

    def _stream_read(payload):
        seen["payload"] = dict(payload)
        return {"stream_subscribe": True}

    out = dh.handle_stream_subscribe(
        {"run_id": "r1", "mode": "follow", "since_seq": 2},
        stream_read_async_step_fn=_stream_read,
    )

    assert seen["payload"] == {"run_id": "r1", "mode": "follow", "since_seq": 2}
    assert out == {"stream_subscribe": True}


def test_handle_backend_status_delegates_payload_and_adds_status_envelope(tmp_path):
    out = dh.handle_backend_status({}, managed_backend_status_fn=lambda payload: dict(payload))
    assert out["envelope"]["kind"] == "status"

    payload = {
        "mode": " managed-local ",
        "workdir": str(tmp_path),
        "fingerprint": "fp-123",
    }
    out2 = dh.handle_backend_status(
        payload,
        managed_backend_status_fn=lambda received: {**received, "status": "stale", "pid": 77},
    )
    assert out2["mode"] == " managed-local "
    assert out2["workdir"] == str(tmp_path)
    assert out2["fingerprint"] == "fp-123"
    assert out2["status"] == "stale"
    assert out2["envelope"]["kind"] == "status"
    assert out2["envelope"]["payload"]["status"] == "stale"


def test_build_op_handlers_contains_expected_keys():
    handlers = dh.build_op_handlers(
        handle_status_fn=lambda _p: {"status": "ok"},
        handle_step_async_fn=lambda _p: {},
        handle_step_async_cold_fn=lambda _p: {},
        handle_watch_fn=lambda _p: {},
        handle_stream_read_fn=lambda _p: {},
        handle_stream_subscribe_fn=lambda _p: {},
        handle_cancel_fn=lambda _p: {},
        handle_backend_status_fn=lambda _p: {},
        handle_backend_start_fn=lambda _p: {},
        handle_backend_stop_fn=lambda _p: {},
        handle_backend_restart_fn=lambda _p: {},
    )
    assert set(handlers) == {
        "status",
        "control_plane_snapshot",
        "flip_view",
        "outline",
        "recovery_state",
        "step_async",
        "step_async_cold",
        "watch",
        "stream_read",
        "stream_subscribe",
        "cancel",
        "time_limit",
        "backend_status",
        "backend_start",
        "backend_stop",
        "backend_restart",
    }


def test_daemon_handle_request_flip_view_and_validation(tmp_path):
    from toas import daemon

    transcript = (
        "## TOAS:USER\n\n"
        "```json exec toolset=toas\n"
        '{"tool": "read_file", "args": {"path": "app.py"}}\n'
        "```\n"
    )
    ok_resp = daemon.handle_request(
        {
            "protocol_version": 1,
            "request_id": "req-flip-1",
            "op": "flip_view",
            "payload": {
                "workdir": str(tmp_path),
                "text": transcript,
                "line": 4,
                "view": "yaml",
            },
        }
    )
    assert ok_resp["ok"] is True
    payload = ok_resp["payload"]
    assert payload["view"] == "yaml"
    assert payload["body_start_line"] == 3
    assert payload["body_end_line"] == 5
    assert "tool_name: read_file" in payload["content"]

    bad_payload = daemon.handle_request(
        {
            "protocol_version": 1,
            "request_id": "req-flip-2",
            "op": "flip_view",
            "payload": {"workdir": str(tmp_path), "line": 2},
        }
    )
    assert bad_payload["ok"] is False
    assert bad_payload["error"]["code"] == "op_error"
    assert "text must be string" in bad_payload["error"]["message"]

    outside = daemon.handle_request(
        {
            "protocol_version": 1,
            "request_id": "req-flip-3",
            "op": "flip_view",
            "payload": {
                "workdir": str(tmp_path),
                "text": "## TOAS:USER\nhello\n",
                "line": 2,
            },
        }
    )
    assert outside["ok"] is False
    assert outside["error"]["code"] == "op_error"
    assert "no flippable plan" in outside["error"]["message"]


def test_editor_reads_validate_live_text_and_options(tmp_path):
    from toas import daemon

    def request(op, payload):
        return daemon.handle_request(
            {"protocol_version": 1, "request_id": "editor", "op": op, "payload": payload}
        )

    text = "## TOAS:USER\n\nunsaved\n"
    result = request("outline", {"text": text, "depth": "all", "turns": True})
    assert result["payload"]["mode"] == "turns"
    assert result["payload"]["depth"] is None
    assert "unsaved" in result["payload"]["items"][0]["display_line"]
    base = {"workdir": str(tmp_path), "session_path": "a.md", "text": text}
    assert request("recovery_state", base)["payload"] == {"state": "none"}
    for op, payload in [
        ("outline", {"text": text, "depth": "0"}),
        ("outline", {"text": text, "turns": 1}),
        ("recovery_state", {**base, "text": None}),
        ("recovery_state", {**base, "session_path": ""}),
        ("recovery_state", {**base, "run_id": ""}),
    ]:
        assert request(op, payload)["error"]["code"] == "op_error"
    journal = tmp_path / "events.jsonl"
    journal.write_text(
        '{"kind":"run","payload":{"status":"succeeded","recovery":{"session_path":"a.md"}}}\n',
        encoding="utf-8",
    )
    assert request("recovery_state", base)["error"]["code"] == "op_error"
