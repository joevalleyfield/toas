from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from toas.cli_host_commands import _stop_host_recorded_for_workdir
from toas.graph_record_writers import RunRecordSpec, write_run_spec
from toas.rpc_transport import RpcTransportError
from toas.runtime import session_host_ipc as ipc
from toas.runtime.process_liveness import is_pid_running
from toas.runtime.session_host_state import (
    SessionHostRecord,
    read_session_host_record,
    write_session_host_record,
)


def _cli_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_root}{os.pathsep}{existing}" if existing else src_root
    env["TOAS_RPC_MODE"] = "off"
    env.pop("TOAS_ASYNC_BACKEND_MODE", None)
    env.pop("TOAS_ASYNC_LOCAL_STRICT_GUARD", None)
    env.pop("TOAS_HOST_STDIO_JSON", None)
    env.setdefault("TOAS_HOST_IDLE_TIMEOUT_S", "5.0")
    if extra:
        env.update(extra)
    return env


def _run_toas(
    cwd: Path, *args: str, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "toas", *args],
        cwd=cwd,
        env=_cli_env(extra_env),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_host_idle_timeout_parsing(monkeypatch):
    monkeypatch.delenv("TOAS_HOST_IDLE_TIMEOUT_S", raising=False)
    assert ipc.host_idle_timeout_s() == 60.0
    monkeypatch.setenv("TOAS_HOST_IDLE_TIMEOUT_S", "bad")
    assert ipc.host_idle_timeout_s() == 60.0
    monkeypatch.setenv("TOAS_HOST_IDLE_TIMEOUT_S", "-2")
    assert ipc.host_idle_timeout_s() == 60.0
    monkeypatch.setenv("TOAS_HOST_IDLE_TIMEOUT_S", "0")
    assert ipc.host_idle_timeout_s() == 0.0
    monkeypatch.setenv("TOAS_HOST_IDLE_TIMEOUT_S", "12.5")
    assert ipc.host_idle_timeout_s() == 12.5


def test_local_host_endpoint_and_parsing(monkeypatch, tmp_path: Path):
    assert ipc.local_host_endpoint(tmp_path, os_name="nt")[0] == "pipe"
    assert ipc.local_host_endpoint(tmp_path, os_name="nt")[1].startswith(r"\\.\pipe\toas-host-")
    assert (
        ipc.parse_host_endpoint(r"\\.\pipe\toas-host-abc", os_name="nt")
        == r"\\.\pipe\toas-host-abc"
    )
    assert ipc.parse_host_endpoint("/tmp/host.sock", os_name="posix") == Path("/tmp/host.sock")

    short_dir = tmp_path / "r"
    short_dir.mkdir()
    monkeypatch.setattr(ipc, "_MAX_UNIX_SOCKET_BYTES", 200)
    assert ipc.local_host_endpoint(short_dir, os_name="posix") == (
        "unix",
        str((short_dir / ".toas" / "host.sock").resolve()),
    )

    monkeypatch.setattr(ipc, "_MAX_UNIX_SOCKET_BYTES", 20)
    monkeypatch.setattr(ipc.tempfile, "gettempdir", lambda: "/tmp")
    kind, ep = ipc.local_host_endpoint(short_dir, os_name="posix")
    assert kind == "unix"
    assert ep.startswith(str(Path("/tmp/toas-host-")))

    monkeypatch.setattr(ipc, "_MAX_UNIX_SOCKET_BYTES", 60)
    monkeypatch.setattr(ipc.tempfile, "gettempdir", lambda: "/tmp")
    kind2, ep2 = ipc.local_host_endpoint(short_dir, os_name="posix")
    assert kind2 == "unix"
    assert ep2.startswith(str(Path("/tmp/toas-host-")))

    rec_unix = SessionHostRecord("h1", 1, 1, 1.0, "unix", "/tmp/a.sock")
    rec_pipe = SessionHostRecord("h2", 1, 1, 1.0, "pipe", r"\\.\pipe\a")
    rec_stdio = SessionHostRecord("h3", 1, 1, 1.0, "stdio", "pipe://stdio")
    assert ipc.endpoint_target(rec_unix) == Path("/tmp/a.sock")
    assert ipc.endpoint_target(rec_pipe) == r"\\.\pipe\a"
    assert ipc.endpoint_target(rec_stdio) is None


def test_probe_host_endpoint(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        ipc, "send_request", lambda *_a, **_k: {"ok": True, "payload": {"status": "ok"}}
    )
    assert ipc.probe_host_endpoint(tmp_path / "h.sock") is True

    monkeypatch.setattr(
        ipc, "send_request", lambda *_a, **_k: {"ok": False, "payload": {"status": "bad"}}
    )
    assert ipc.probe_host_endpoint(tmp_path / "h.sock") is False

    def _boom(*_a, **_k):
        raise RpcTransportError("down")

    monkeypatch.setattr(ipc, "send_request", _boom)
    assert ipc.probe_host_endpoint(tmp_path / "h.sock") is False


def test_detached_popen_kwargs_posix_and_windows(tmp_path: Path):
    posix_kw = ipc._detached_popen_kwargs(tmp_path, {"A": "1"}, os_name="posix")
    assert posix_kw["start_new_session"] is True

    fake_sub = SimpleNamespace(
        DEVNULL=-1,
        DETACHED_PROCESS=8,
        CREATE_NEW_PROCESS_GROUP=512,
        CREATE_NO_WINDOW=0x08000000,
    )
    orig_sub = ipc.subprocess
    ipc.subprocess = fake_sub  # type: ignore[assignment]
    try:
        win_kw = ipc._detached_popen_kwargs(tmp_path, {"A": "1"}, os_name="nt")
    finally:
        ipc.subprocess = orig_sub
    assert win_kw["creationflags"] == (8 | 512 | 0x08000000)


def test_serve_session_host_ipc_lifecycle_and_idle_cleanup(monkeypatch, tmp_path: Path):
    closed = []
    calls = []

    class _Server:
        def __init__(self, ep, handler):
            self.ep = ep
            self.handler = handler
            self.once = False

        def start(self):
            return None

        def serve_one(self):
            if not self.once:
                self.once = True
                calls.append(self.handler({"op": "status"}))
                raise OSError("done")

        def close(self):
            closed.append(True)

    active_seq = [True, False]
    monkeypatch.setattr(ipc, "make_server", lambda ep, handler: _Server(ep, handler))
    monkeypatch.setattr(ipc, "has_active_runs", lambda: active_seq.pop(0) if active_seq else False)
    monkeypatch.setattr(ipc, "is_pid_running", lambda _pid: False)
    monkeypatch.setattr(ipc.time, "sleep", lambda _s: None)
    write_session_host_record(
        workdir=tmp_path,
        record=SessionHostRecord(
            "h1", os.getpid(), os.getpid(), 1.0, "unix", str(tmp_path / "h.sock")
        ),
    )

    ipc.serve_session_host_ipc(
        endpoint=tmp_path / "h.sock",
        request_handler=lambda req: {"ok": True, "op": req["op"]},
        workdir=tmp_path,
        owner_pid=999,
        idle_timeout_s=10.0,
        sleep_s=0.01,
    )
    assert calls == [{"ok": True, "op": "status"}]
    assert closed == [True]
    assert read_session_host_record(workdir=tmp_path) is None


def test_serve_session_host_ipc_idle_timeout_and_keyboard_interrupt(monkeypatch, tmp_path: Path):
    class _Server:
        def start(self):
            return None

        def serve_one(self):
            raise RuntimeError("closed")

        def close(self):
            return None

    mono = iter([100.0, 100.0, 101.0, 105.0])
    monkeypatch.setattr(ipc, "make_server", lambda _ep, _h: _Server())
    monkeypatch.setattr(ipc, "has_active_runs", lambda: False)
    monkeypatch.setattr(ipc.time, "monotonic", lambda: next(mono))
    monkeypatch.setattr(ipc.time, "sleep", lambda _s: None)

    ipc.serve_session_host_ipc(
        endpoint=tmp_path / "h.sock",
        request_handler=lambda req: req,
        idle_timeout_s=2.0,
        sleep_s=0.01,
    )

    monkeypatch.setattr(ipc.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(ipc.time, "sleep", lambda _s: (_ for _ in ()).throw(KeyboardInterrupt()))
    ipc.serve_session_host_ipc(
        endpoint=tmp_path / "h.sock",
        request_handler=lambda req: req,
        idle_timeout_s=0.0,
        sleep_s=0.01,
    )


@pytest.mark.parametrize(
    ("status", "expected_pid"),
    [
        ({"status": "ok"}, 777),
        ({"status": "ok", "host_pid": 778}, 778),
        ({"status": "ok", "host_pid": 0}, 777),
        ({"status": "ok", "host_pid": True}, 777),
    ],
)
def test_spawn_detached_ipc_host_success_and_failures(
    monkeypatch, tmp_path: Path, status, expected_pid
):
    seen_cmd = []

    class _ProcOk:
        pid = 777

        def poll(self):
            return None

    monkeypatch.setattr(ipc, "cleanup_stale_endpoint", lambda *_a, **_k: None)
    monkeypatch.setattr(
        ipc.subprocess,
        "Popen",
        lambda cmd, **_kw: seen_cmd.append(cmd) or _ProcOk(),
    )
    probes = iter([{"ok": False}, {"ok": True, "payload": status}])
    monkeypatch.setattr(ipc, "send_request", lambda *_a, **_k: next(probes))
    monkeypatch.setattr(ipc.time, "sleep", lambda _s: None)
    pid = ipc.spawn_detached_ipc_host(
        workdir=tmp_path, endpoint=str(tmp_path / "h.sock"), idle_timeout_s=3.0, timeout_s=1.0
    )
    assert pid == expected_pid
    assert "--idle-timeout" in seen_cmd[0]

    # Early exit failure
    class _ProcDead:
        pid = 778

        def poll(self):
            return 1

    monkeypatch.setattr(ipc.subprocess, "Popen", lambda *_a, **_kw: _ProcDead())
    with pytest.raises(RuntimeError, match="failed to start surviving local session host"):
        ipc.spawn_detached_ipc_host(
            workdir=tmp_path, endpoint=str(tmp_path / "h.sock"), timeout_s=1.0
        )

    # Timeout with terminate + TimeoutExpired -> kill
    killed = []

    class _ProcHung:
        pid = 779

        def poll(self):
            return None

        def terminate(self):
            killed.append("term")

        def wait(self, timeout=None):
            if len(killed) == 1:
                raise subprocess.TimeoutExpired("cmd", timeout or 1.0)
            return 0

        def kill(self):
            killed.append("kill")

    mono = iter([0.0, 0.1, 2.0])
    monkeypatch.setattr(ipc.subprocess, "Popen", lambda *_a, **_kw: _ProcHung())
    monkeypatch.setattr(ipc, "send_request", lambda *_a, **_k: {"ok": False})
    monkeypatch.setattr(ipc.time, "monotonic", lambda: next(mono))
    with pytest.raises(RuntimeError, match="failed to start surviving local session host"):
        ipc.spawn_detached_ipc_host(
            workdir=tmp_path, endpoint=str(tmp_path / "h.sock"), timeout_s=1.0
        )
    assert killed == ["term", "kill"]


def test_ensure_local_ipc_host_record_reuse_and_editor_refusal(monkeypatch, tmp_path: Path):
    editor_rec = SessionHostRecord(
        "h-ed", 10, 10, 1.0, "stdio", "pipe://stdio", owner_kind="editor", owner_id="vim-1"
    )
    write_session_host_record(workdir=tmp_path, record=editor_rec)
    monkeypatch.setattr(ipc, "record_is_stale", lambda _r: False)
    with pytest.raises(RuntimeError, match="editor-owned"):
        ipc.ensure_local_ipc_host_record(workdir=tmp_path, owner_kind="shell")

    shell_rec = SessionHostRecord(
        "h-sh", 11, 11, 1.0, "unix", str(tmp_path / "h.sock"), owner_kind="shell", owner_id=""
    )
    write_session_host_record(workdir=tmp_path, record=shell_rec)
    monkeypatch.setattr(ipc, "probe_host_endpoint", lambda _ep: True)
    assert ipc.ensure_local_ipc_host_record(workdir=tmp_path, owner_kind="shell") == shell_rec

    ed_same = SessionHostRecord(
        "h-ed2",
        12,
        12,
        1.0,
        "unix",
        str(tmp_path / "e.sock"),
        owner_kind="editor",
        owner_id="vim-1",
    )
    write_session_host_record(workdir=tmp_path, record=ed_same)
    assert (
        ipc.ensure_local_ipc_host_record(workdir=tmp_path, owner_kind="editor", owner_id="vim-1")
        == ed_same
    )

    write_session_host_record(workdir=tmp_path, record=shell_rec)
    monkeypatch.setattr(ipc, "probe_host_endpoint", lambda _ep: False)
    monkeypatch.setattr(ipc, "spawn_detached_ipc_host", lambda **_kw: 909)
    created = ipc.ensure_local_ipc_host_record(workdir=tmp_path, owner_kind="shell")
    assert created.pid == 909
    assert created.owner_pid == 909
    assert created.transport in {"unix", "pipe"}


def test_journal_lookup_watch_and_cancel_diagnostics(monkeypatch, tmp_path: Path):
    other = (tmp_path / "other").resolve()
    other.mkdir()
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)
    # Non-run event + another workdir's run + target runs
    events_path.write_text(
        json.dumps({"kind": "message", "id": "m1", "role": "user", "content": "hi"}) + "\n",
        encoding="utf-8",
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(run_id="r-other", status="started", workdir=str(other), host_pid=999999),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(run_id="r-orphan", status="started", workdir=str(tmp_path), host_pid=999999),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-live-no-ipc", status="started", workdir=str(tmp_path), host_pid=os.getpid()
        ),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-done",
            status="succeeded",
            workdir=str(tmp_path),
            host_pid=999999,
            recovery={
                "session_path": ".toas/session.md",
                "submitted": "u\n",
                "suffix": "\n### RESULT\n\nok",
            },
        ),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-fail",
            status="failed",
            workdir=str(tmp_path),
            detail="boom",
            host_pid=999999,
        ),
    )

    assert ipc.lookup_journal_run(tmp_path, "r-other") is None
    with pytest.raises(SystemExit, match="unknown run_id: missing"):
        ipc.journal_watch_response(tmp_path, "missing", offset=0)
    with pytest.raises(SystemExit, match="unknown run_id: missing"):
        ipc.journal_cancel_response(tmp_path, "missing")

    monkeypatch.setattr(ipc, "is_pid_running", lambda pid: pid == os.getpid())
    with pytest.raises(SystemExit, match="orphaned"):
        ipc.journal_watch_response(tmp_path, "r-orphan", offset=0)
    with pytest.raises(SystemExit, match="orphaned"):
        ipc.journal_cancel_response(tmp_path, "r-orphan")

    with pytest.raises(SystemExit, match="without a reachable local IPC endpoint"):
        ipc.journal_watch_response(tmp_path, "r-live-no-ipc", offset=0)
    with pytest.raises(SystemExit, match="without a reachable local IPC endpoint"):
        ipc.journal_cancel_response(tmp_path, "r-live-no-ipc")

    done_resp = ipc.journal_watch_response(tmp_path, "r-done", offset=0)
    assert done_resp["status"] == "succeeded"
    assert done_resp["events"][0]["payload"]["text"] == "### RESULT\n\nok\n"

    fail_resp = ipc.journal_watch_response(tmp_path, "r-fail", offset=0)
    assert fail_resp["status"] == "failed"
    assert fail_resp["error"] == "boom"

    assert ipc.journal_cancel_response(tmp_path, "r-done")["status"] == "succeeded"


@pytest.mark.slow
def test_fresh_cli_local_async_step_board_watch_recover_runs_once(tmp_path: Path):
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    (toas_dir / "session.md").write_text(
        "## TOAS:USER\n\n$ echo once >> effects\n", encoding="utf-8"
    )

    try:
        step = _run_toas(tmp_path, "step", "--async")
        assert step.returncode == 0, step.stderr
        match = re.search(
            r"run_id=([^\s]+)\s+status=([^\s]+)\s+backend=local\s+host=([^\s]+)", step.stdout
        )
        assert match is not None, step.stdout
        run_id = match.group(1)

        rec = read_session_host_record(workdir=tmp_path)
        assert rec is not None
        assert rec.owner_pid == rec.pid
        assert is_pid_running(rec.pid)

        watch = _run_toas(tmp_path, "watch", run_id, "--follow")
        assert watch.returncode == 0, watch.stderr
        assert "[OK]" in watch.stdout

        board = _run_toas(tmp_path, "board", "--local", "--json")
        assert board.returncode == 0, board.stderr
        board_data = json.loads(board.stdout)
        assert board_data["counts"] == {"active": 0, "attention": 0, "ready": 1, "idle": 0}
        row = board_data["surfaces"][0]
        assert row["run"]["run_id"] == run_id
        assert row["run"]["status"] == "succeeded"
        assert row["run"]["host_pid"] == rec.pid

        recover = _run_toas(tmp_path, "recover", run_id)
        assert recover.returncode == 0, recover.stderr
        assert "$ echo once >> effects" in recover.stdout
        assert "[OK]" in recover.stdout

        effects = (tmp_path / "effects").read_text(encoding="utf-8").splitlines()
        assert effects == ["once"]

        # Stopping the host leaves completed outcome observable via journal fallback.
        stop = _run_toas(tmp_path, "host", "stop")
        assert stop.returncode == 0, stop.stderr
        watch_after_stop = _run_toas(tmp_path, "watch", run_id)
        assert watch_after_stop.returncode == 0, watch_after_stop.stderr
        assert "[OK]" in watch_after_stop.stdout
    finally:
        _stop_host_recorded_for_workdir(tmp_path)


@pytest.mark.slow
def test_fresh_cli_local_async_idle_clears_host_record(tmp_path: Path):
    state = tmp_path / ".toas"
    state.mkdir()
    (state / "session.md").write_text("## TOAS:USER\n\n$ echo once\n", encoding="utf-8")
    try:
        step = _run_toas(tmp_path, "step", "--async", extra_env={"TOAS_HOST_IDLE_TIMEOUT_S": "2"})
        assert step.returncode == 0, step.stderr
        record = read_session_host_record(workdir=tmp_path)
        assert record is not None
        deadline = time.monotonic() + 10
        while is_pid_running(record.pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not is_pid_running(record.pid)
        assert read_session_host_record(workdir=tmp_path) is None
    finally:
        _stop_host_recorded_for_workdir(tmp_path)


@pytest.mark.slow
def test_fresh_cli_local_async_cancel_board_recover_and_refusals(tmp_path: Path):
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    py = Path(sys.executable).as_posix()
    (toas_dir / "session.md").write_text(
        f'## TOAS:USER\n\n$ "{py}" -c "import time; print(\'tick\', flush=True); time.sleep(30)"\n',
        encoding="utf-8",
    )

    try:
        step = _run_toas(tmp_path, "step", "--async")
        assert step.returncode == 0, step.stderr
        match = re.search(r"run_id=([^\s]+)", step.stdout)
        assert match is not None, step.stdout
        run_id = match.group(1)

        # Wait briefly until journal shows running on surviving host PID.
        deadline = time.monotonic() + 5.0
        board_active = {}
        while time.monotonic() < deadline:
            board_res = _run_toas(tmp_path, "board", "--local", "--json")
            assert board_res.returncode == 0, board_res.stderr
            board_active = json.loads(board_res.stdout)
            if (
                board_active["surfaces"]
                and board_active["surfaces"][0]["run"]["status"] == "running"
            ):
                break
            time.sleep(0.05)
        assert board_active["counts"]["active"] == 1
        assert board_active["surfaces"][0]["run"]["status"] == "running"

        cancel = _run_toas(tmp_path, "cancel", run_id)
        assert cancel.returncode == 0, cancel.stderr
        assert f"run_id={run_id} status=cancelling backend=local" in cancel.stdout

        watch = _run_toas(tmp_path, "watch", run_id, "--follow")
        assert watch.returncode == 0, watch.stderr
        assert "[run cancelled]" in watch.stdout

        board_done = json.loads(_run_toas(tmp_path, "board", "--local", "--json").stdout)
        assert board_done["counts"]["attention"] == 1
        assert board_done["surfaces"][0]["run"]["status"] == "cancelled"

        recover = _run_toas(tmp_path, "recover", run_id)
        assert recover.returncode != 0
        assert "Traceback" not in recover.stderr
        assert "No completed transcript" in recover.stderr

        # Unknown run diagnostics have no traceback.
        watch_unknown = _run_toas(tmp_path, "watch", "no-such-run")
        assert watch_unknown.returncode != 0
        assert "Traceback" not in watch_unknown.stderr
        assert "unknown run_id: no-such-run" in watch_unknown.stderr

        cancel_unknown = _run_toas(tmp_path, "cancel", "no-such-run")
        assert cancel_unknown.returncode != 0
        assert "Traceback" not in cancel_unknown.stderr
        assert "unknown run_id: no-such-run" in cancel_unknown.stderr

        # Orphaned run diagnostics have no traceback.
        write_run_spec(
            str(toas_dir / "events.jsonl"),
            RunRecordSpec(
                run_id="dead-run", status="started", workdir=str(tmp_path), host_pid=999999
            ),
        )
        watch_orphan = _run_toas(tmp_path, "watch", "dead-run")
        assert watch_orphan.returncode != 0
        assert "Traceback" not in watch_orphan.stderr
        assert "orphaned" in watch_orphan.stderr

        cancel_orphan = _run_toas(tmp_path, "cancel", "dead-run")
        assert cancel_orphan.returncode != 0
        assert "Traceback" not in cancel_orphan.stderr
        assert "orphaned" in cancel_orphan.stderr
    finally:
        _stop_host_recorded_for_workdir(tmp_path)


def test_fresh_cli_refuses_before_admission_on_editor_host_or_strict_guard(tmp_path: Path):
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    (toas_dir / "session.md").write_text(
        "## TOAS:USER\n\n$ echo never >> guarded\n", encoding="utf-8"
    )

    # Strict local guard refuses before admission.
    strict = _run_toas(
        tmp_path, "step", "--async", extra_env={"TOAS_ASYNC_LOCAL_STRICT_GUARD": "1"}
    )
    assert strict.returncode != 0
    assert "local backend not implemented yet" in strict.stderr
    assert not (tmp_path / "guarded").exists()
    assert not (toas_dir / "session-host.json").exists()

    # Active editor-owned host refuses shell attach before admission.
    write_session_host_record(
        workdir=tmp_path,
        record=SessionHostRecord(
            host_id="h-editor-live",
            pid=os.getpid(),
            owner_pid=os.getpid(),
            owner_kind="editor",
            owner_id="vim-live",
            started_at=time.time() - 1.0,
            transport="stdio",
            endpoint="pipe://stdio",
        ),
    )
    refused = _run_toas(tmp_path, "step", "--async")
    assert refused.returncode != 0
    assert "editor-owned" in refused.stderr
    assert not (tmp_path / "guarded").exists()
