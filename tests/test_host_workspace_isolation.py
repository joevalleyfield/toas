import os
import sys
import threading
from pathlib import Path

import pytest

from toas import cli, cli_commands, operator_api, rpc_client
from toas.graph import read_log, write_run_record
from toas.rpc_protocol import encode_message, make_request
from toas.runtime import async_activity_store_impl as store
from toas.runtime.request_handler_assembly import build_request_handler_runtime
from toas.runtime.session_host_process import _handle_stdio_json_request_line


@pytest.mark.parametrize("asyncio_mode", ["0", "1"])
def test_host_isolates_competing_requests(tmp_path, monkeypatch, asyncio_mode):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO", asyncio_mode)
    monkeypatch.setenv("TOAS_RPC_MODE", "on")
    streams = sys.stdout, sys.stderr
    host = build_request_handler_runtime(cli_module=cli_commands)
    # The CLI client normally runs in a different process from the host.
    monkeypatch.setattr(cli, "_rpc_enabled_for_call", lambda: True)
    monkeypatch.setattr(rpc_client, "send_request", lambda endpoint, req: host.handle_request(req))

    def request(op, **payload):
        response = host.handle_request(
            {"protocol_version": 1, "request_id": op, "op": op, "payload": payload}
        )
        assert response["ok"], response
        return response["payload"]

    for name in (".", "a", "b", "c", "d"):
        state = tmp_path / name / ".toas"
        state.mkdir(parents=True)
        (state / "session.md").write_text(
            f"## TOAS:USER\n\n$ echo marker-{name}\n", encoding="utf-8"
        )
    request("step")
    journal = tmp_path / "d/.toas/events.jsonl"
    submitted = "## TOAS:USER\n\nunsaved\n"
    write_run_record(
        str(journal),
        run_id="done",
        status="succeeded",
        recovery={"session_path": ".toas/session.md", "submitted": submitted, "suffix": "result"},
    )
    before = journal.read_bytes()
    entered = threading.Event()
    release = threading.Event()
    executed = []
    original = operator_api.step_bounded

    def step(**kwargs):
        executed.append(Path.cwd())
        if len(executed) == 1:
            entered.set()
            assert release.wait(5)
        assert os.environ["TOAS_RPC_MODE"] == "off"
        return original(**kwargs)

    monkeypatch.setattr(operator_api, "step_bounded", step)
    monkeypatch.setattr(store, "_RUNS", {})
    runs = []
    try:
        first = request("step_async", workdir=str(tmp_path / "a"))["run_id"]
        runs.append(first)
        assert entered.wait(3)
        assert request("control_plane_snapshot")["workdir"] == str(tmp_path)
        assert request("control_plane_snapshot", workdir="b")["workdir"] == str(tmp_path / "b")
        assert request("outline", text=submitted)["turn_count"] == 1
        recovery = request(
            "recovery_state",
            workdir="d",
            session_path=".toas/session.md",
            run_id="done",
            text=submitted,
        )
        assert recovery["state"] == "ready"
        assert recovery["transcript"] == submitted + "result"
        assert journal.read_bytes() == before
        second = request("step_async_cold", workdir="b")["run_id"]
        runs.append(second)
        queued = request("step_async", workdir="c")["run_id"]
        runs.append(queued)
        emitted = threading.Event()
        frames = []

        def emit(frame):
            frames.append(frame)
            if len(frames) == 2:
                emitted.set()

        for name, payload in (("implicit", {}), ("explicit", {"workdir": "d"})):
            result = _handle_stdio_json_request_line(
                encode_message(make_request(name, "history", payload)),
                request_handler=host.handle_request,
                stream_emit_fn=emit,
            )
            assert result == []
        with pytest.raises(SystemExit, match="daemon busy"):
            cli.run_step()
        for op in ("step", "session_continue", "transcript"):
            response = host.handle_request(make_request(op, op, {"workdir": "d", "record": True}))
            assert response["error"]["code"] == "busy"
        assert request("watch", run_id=second)["status"] == "running"
        request("cancel", run_id=queued)
        store._RUNS[queued].reader_thread.join(2)
        assert request("watch", run_id=queued)["status"] == "cancelled"
        assert executed == [tmp_path / "a"]
        assert not emitted.is_set()
        assert journal.read_bytes() == before
    finally:
        release.set()
        for run_id in runs:
            store._RUNS[run_id].reader_thread.join(5)
    assert emitted.wait(3)
    assert len(frames) == 2
    history = {frame["request_id"]: frame["payload"]["stdout"] for frame in frames}
    assert "marker-." in history["implicit"]
    assert "marker-a" not in history["implicit"]
    assert "marker-." not in history["explicit"]
    request("step", workdir="d")
    assert executed == [tmp_path / "a", tmp_path / "b"]
    assert Path.cwd() == tmp_path
    assert os.environ["TOAS_RPC_MODE"] == "on"
    assert (sys.stdout, sys.stderr) == streams
    for name in (".", "a", "b", "c", "d"):
        records = read_log(str(tmp_path / name / ".toas/events.jsonl"))
        messages = [entry["content"] for entry in records if entry.get("role") == "user"]
        assert messages == ([] if name == "c" else [f"$ echo marker-{name}"])
        if name in "abc":
            expected = "cancelled" if name == "c" else "succeeded"
            assert [
                entry["payload"]["status"] for entry in records if entry.get("kind") == "run"
            ] == ["started", expected]
