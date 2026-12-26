from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from toas import cli, cli_commands
from toas.graph import (
    write_coordination_state_record,
    write_surface_bind_record,
    write_surface_select_record,
)
from toas.runtime import async_activity_store_impl as store
from toas.runtime.control_plane import (
    build_control_plane_snapshot,
    create_and_register_surface_run,
    normalize_surface_path,
    render_control_plane_snapshot,
    snapshot_runs,
)
from toas.runtime.request_handler_assembly import build_request_handler_runtime


@pytest.fixture(autouse=True)
def _clean_runs():
    with store._RUNS_LOCK:
        saved = dict(store._RUNS)
        store._RUNS.clear()
    try:
        yield
    finally:
        with store._RUNS_LOCK:
            store._RUNS.clear()
            store._RUNS.update(saved)


def test_normalize_surface_path_relative_absolute_and_external(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from toas.runtime import control_plane

    work = tmp_path / "repo"
    work.mkdir()
    outside = tmp_path / "other.md"
    assert normalize_surface_path(work, ".toas/auth.md") == ".toas/auth.md"
    assert normalize_surface_path(work, work / ".toas" / "auth.md") == ".toas/auth.md"
    assert normalize_surface_path(work, outside) == outside.resolve().as_posix()

    def _boom(**_kwargs):
        raise RuntimeError("config unavailable")

    monkeypatch.setattr(control_plane, "config_from_discovered_paths", _boom)
    assert control_plane.default_surface_path(work) == ".toas/session.md"


def _surface_run_opts(run_id: str, workdir: str, session_path: str) -> SimpleNamespace:
    return SimpleNamespace(
        run_id=run_id,
        workdir=workdir,
        session_path=session_path,
        thinking_enabled=False,
        prompt_progress_enabled=False,
        run_mode="cold",
    )


def test_per_surface_concurrency_guard_allows_distinct_and_blocks_duplicate(tmp_path: Path):
    w1 = str((tmp_path / "repo1").resolve())
    w2 = str((tmp_path / "repo2").resolve())

    r1 = create_and_register_surface_run(
        _surface_run_opts("run-a1", w1, ".toas/auth.md"),
        create_run_fn=store.create_and_register_run,
    )
    # Distinct surface in same workdir is allowed.
    create_and_register_surface_run(
        _surface_run_opts("run-b1", w1, ".toas/billing.md"),
        create_run_fn=store.create_and_register_run,
    )
    # Same relative surface in a different workdir is allowed.
    create_and_register_surface_run(
        _surface_run_opts("run-w2", w2, ".toas/auth.md"),
        create_run_fn=store.create_and_register_run,
    )
    # Duplicate active run on same (workdir, session_path) fails closed.
    with pytest.raises(RuntimeError, match=r"surface already has active run: run-a1"):
        create_and_register_surface_run(
            _surface_run_opts("run-a2", w1, ".toas/auth.md"),
            create_run_fn=store.create_and_register_run,
        )

    # Once terminal, starting a new run on the same surface succeeds.
    with r1.lock:
        r1.status = "succeeded"
    r2 = create_and_register_surface_run(
        _surface_run_opts("run-a2", w1, ".toas/auth.md"),
        create_run_fn=store.create_and_register_run,
    )
    assert r2.run_id == "run-a2"
    assert len(snapshot_runs(workdir=w1)) == 3
    assert len(snapshot_runs()) == 4


def test_control_plane_snapshot_empty_workspace(tmp_path: Path):
    snap = build_control_plane_snapshot(workdir=tmp_path, now=1000.0)
    assert snap["counts"] == {"active": 0, "attention": 0, "ready": 0, "idle": 0}
    assert snap["surfaces"] == []
    rendered = render_control_plane_snapshot(snap)
    assert f"TOAS Control Plane ({tmp_path.name})" in rendered
    assert "[0 active | 0 attn | 0 ready]" in rendered
    assert "(no active or bound surfaces)" in rendered


def test_control_plane_snapshot_joins_runs_bindings_and_coordination_tiers(tmp_path: Path):
    workdir = tmp_path / "repo"
    toas_dir = workdir / ".toas"
    toas_dir.mkdir(parents=True)
    events_path = toas_dir / "events.jsonl"
    events_path.write_text("", encoding="utf-8")

    # Cold archive next to hot log must never be read or touched.
    cold_gz = toas_dir / "events.0001.jsonl.gz"
    cold_gz.write_bytes(b"not-valid-gzip-if-read")

    # Bind surfaces + write surface_select (which snapshot must ignore).
    write_surface_bind_record(str(events_path), surface_id="auth", transcript_path=".toas/auth.md")
    write_surface_bind_record(str(events_path), surface_id="docs", transcript_path=".toas/docs.md")
    write_surface_bind_record(str(events_path), surface_id="ops", transcript_path=".toas/ops.md")
    write_surface_bind_record(str(events_path), surface_id="qa", transcript_path=".toas/qa.md")
    write_surface_bind_record(str(events_path), surface_id="idle", transcript_path=".toas/idle.md")
    write_surface_select_record(str(events_path), surface_id="idle")

    # Coordination states across attention + non-attention statuses.
    write_coordination_state_record(
        str(events_path),
        payload={
            "id": "cs-1",
            "procedure_id": "p1",
            "step_id": "s1",
            "subject_surface_id": "auth",
            "status": "in_progress",
            "summary": "initial pass",
        },
    )
    write_coordination_state_record(
        str(events_path),
        payload={
            "id": "cs-2",
            "procedure_id": "p2",
            "step_id": "s1",
            "subject_surface_id": "auth",
            "status": "blocked",
            "summary": "waiting on schema",
            "needs": ["confirm prod schema"],
        },
    )
    write_coordination_state_record(
        str(events_path),
        payload={
            "id": "cs-3",
            "procedure_id": "p1",
            "step_id": "s1",
            "subject_surface_id": "ops",
            "status": "off_track",
            "summary": "diverged",
            "exception_reason": "manual hotfix needed",
        },
    )
    write_coordination_state_record(
        str(events_path),
        payload={
            "id": "cs-4",
            "procedure_id": "p1",
            "step_id": "s1",
            "subject_surface_id": "qa",
            "status": "reached_barrier",
            "summary": "ready for signoff",
            "evidence_refs": ["tests/pass.log"],
        },
    )
    write_coordination_state_record(
        str(events_path),
        payload={
            "id": "cs-5",
            "procedure_id": "p1",
            "step_id": "s1",
            "subject_surface_id": "docs",
            "status": "in_progress",
            "summary": "drafting notes",
        },
    )
    before_bytes = events_path.read_bytes()

    w = str(workdir.resolve())
    # 1. Failed unbound surface with multiline error.
    r_fail = store.AsyncRun(
        run_id="r-fail",
        workdir=w,
        process=None,
        status="failed",
        started_at=980.0,
        updated_at=998.0,
        error="LLM timeout after 15s\ntraceback line 2",
        meta={"session_path": ".toas/migrations.md"},
    )
    # 2. Cancelled unbound surface.
    r_cancel = store.AsyncRun(
        run_id="r-cancel",
        workdir=w,
        process=None,
        status="cancelled",
        started_at=900.0,
        updated_at=990.0,
        meta={"session_path": ".toas/cancel.md"},
    )
    # 3. Running surface with phase (and an older finished run on same surface).
    r_old = store.AsyncRun(
        run_id="r-old",
        workdir=w,
        process=None,
        status="succeeded",
        started_at=800.0,
        updated_at=810.0,
        meta={"session_path": ".toas/billing.md"},
    )
    r_run = store.AsyncRun(
        run_id="r-run",
        workdir=w,
        process=None,
        status="running",
        started_at=986.0,
        updated_at=995.0,
        meta={"session_path": ".toas/billing.md", "phase": "syncing"},
    )
    # 4. Succeeded surface (muted ready tier, >1h elapsed to cover hour formatting).
    r_ready = store.AsyncRun(
        run_id="r-ready",
        workdir=w,
        process=None,
        status="succeeded",
        started_at=100.0,
        updated_at=200.0,
        meta={"session_path": ".toas/auth-ready.md"},
    )
    # 5. Succeeded run with no session_path (falls back to default_surface_path, minutes elapsed).
    r_default = store.AsyncRun(
        run_id="r-default",
        workdir=w,
        process=None,
        status="succeeded",
        started_at=800.0,
        updated_at=880.0,
    )
    for run in (r_fail, r_cancel, r_old, r_run, r_ready, r_default):
        store.register_run(run)

    snap = build_control_plane_snapshot(workdir=workdir, now=4000.0)
    assert events_path.read_bytes() == before_bytes
    assert snap["counts"] == {"active": 1, "attention": 5, "ready": 2, "idle": 2}

    by_path = {row["session_path"]: row for row in snap["surfaces"]}
    assert by_path[".toas/migrations.md"]["tier"] == "attention"
    assert by_path[".toas/migrations.md"]["detail"] == "LLM timeout after 15s"
    assert by_path[".toas/cancel.md"]["tier"] == "attention"
    assert by_path[".toas/cancel.md"]["detail"] == "cancelled"
    assert by_path[".toas/auth.md"]["surface_id"] == "auth"
    assert by_path[".toas/auth.md"]["tier"] == "attention"
    assert by_path[".toas/auth.md"]["detail"] == "needs: confirm prod schema"
    assert by_path[".toas/ops.md"]["tier"] == "attention"
    assert by_path[".toas/ops.md"]["detail"] == "exception: manual hotfix needed"
    assert by_path[".toas/qa.md"]["tier"] == "attention"
    assert by_path[".toas/qa.md"]["detail"] == "ready for signoff"
    assert by_path[".toas/billing.md"]["tier"] == "active"
    assert by_path[".toas/billing.md"]["run"]["run_id"] == "r-run"
    assert by_path[".toas/billing.md"]["detail"] == "syncing"
    assert by_path[".toas/auth-ready.md"]["tier"] == "ready"
    assert by_path[".toas/auth-ready.md"]["detail"] == "updated 1h ago"
    assert by_path[".toas/session.md"]["tier"] == "ready"
    assert by_path[".toas/session.md"]["detail"] == "updated 52m ago"
    assert by_path[".toas/docs.md"]["tier"] == "idle"
    assert by_path[".toas/docs.md"]["detail"] == "drafting notes"
    assert by_path[".toas/idle.md"]["tier"] == "idle"
    assert by_path[".toas/idle.md"]["detail"] == ""

    # Tier ordering: attention before active before ready before idle.
    tiers = [row["tier"] for row in snap["surfaces"]]
    rank = {"attention": 0, "active": 1, "ready": 2, "idle": 3}
    assert [rank[t] for t in tiers] == sorted(rank[t] for t in tiers)

    rendered = render_control_plane_snapshot(snap)
    assert "! .toas/migrations.md" in rendered
    assert "▸ .toas/billing.md" in rendered
    assert ".toas/auth.md (auth)" in rendered
    assert "[blocked] needs: confirm prod schema" in rendered
    assert "ready 1m" in rendered


@pytest.mark.parametrize("implicit_first", [True, False])
def test_host_rpc_control_plane_snapshot_and_concurrent_step_async(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, implicit_first: bool
):
    workdir = tmp_path / "repo"
    (workdir / ".toas").mkdir(parents=True)
    (workdir / ".toas" / "a.md").write_text("USER:\nhello a\n", encoding="utf-8")
    (workdir / ".toas" / "b.md").write_text("USER:\nhello b\n", encoding="utf-8")
    journal = str(workdir / ".toas/events.jsonl")
    for name in "ab":
        write_surface_bind_record(journal, surface_id=name, transcript_path=f".toas/{name}.md")
    write_surface_select_record(journal, surface_id="a")

    started = threading.Event()
    release = threading.Event()
    targets = []

    def _fake_step_bounded(*, options, is_cancelled):
        started.set()
        release.wait(timeout=5.0)
        targets.append(options.target.session_path)
        return None

    import toas.operator_api as operator_api

    monkeypatch.setattr(operator_api, "step_bounded", _fake_step_bounded)

    runtime = build_request_handler_runtime(cli_module=cli_commands)

    # Validation error on empty workdir.
    bad = runtime.handle_request(
        {
            "protocol_version": 1,
            "request_id": "bad-1",
            "op": "control_plane_snapshot",
            "payload": {"workdir": "   "},
        }
    )
    assert bad["ok"] is False

    implicit = {"workdir": str(workdir)}
    explicit = {**implicit, "session_path": str(workdir / ".toas/a.md")}
    first, duplicate = (implicit, explicit) if implicit_first else (explicit, implicit)
    # Start surface A.
    resp_a = runtime.handle_request(
        {
            "protocol_version": 1,
            "request_id": "step-a",
            "op": "step_async",
            "payload": first,
        }
    )
    assert resp_a["ok"] is True
    run_a_id = resp_a["payload"]["run_id"]
    assert started.wait(timeout=3.0)

    # The absolute path and selection identify the same active run.
    dup_a = runtime.handle_request(
        {
            "protocol_version": 1,
            "request_id": "step-a-dup",
            "op": "step_async",
            "payload": duplicate,
        }
    )
    assert dup_a["ok"] is False
    assert run_a_id in dup_a["error"]["message"]

    # Change selection before the worker inspects its target.
    write_surface_select_record(journal, surface_id="b")
    resp_b = runtime.handle_request(
        {
            "protocol_version": 1,
            "request_id": "step-b",
            "op": "step_async",
            "payload": implicit,
        }
    )
    assert resp_b["ok"] is True

    # Host RPC control_plane_snapshot sees both active surfaces.
    snap_resp = runtime.handle_request(
        {
            "protocol_version": 1,
            "request_id": "snap-1",
            "op": "control_plane_snapshot",
            "payload": {"workdir": str(workdir)},
        }
    )
    assert snap_resp["ok"] is True
    snap = snap_resp["payload"]
    assert snap["counts"]["active"] == 2
    assert {row["session_path"] for row in snap["surfaces"]} == {".toas/a.md", ".toas/b.md"}
    assert {row["surface_id"]: row["run"]["run_id"] for row in snap["surfaces"]} == {
        "a": run_a_id,
        "b": resp_b["payload"]["run_id"],
    }
    assert snap["observer"]["scope"] == "session_host"
    assert snap["observer"]["attached"] is True
    assert snap["observer"]["endpoint"] == "stdio"
    assert "Scope: session host" in render_control_plane_snapshot(snap)

    release.set()
    # Wait for both worker threads to finish cleanly.
    with store._RUNS_LOCK:
        threads = [r.reader_thread for r in store._RUNS.values() if r.reader_thread is not None]
    for thread in threads:
        thread.join(timeout=3.0)
    assert sorted(targets) == sorted([first.get("session_path", ".toas/a.md"), ".toas/b.md"])


def test_cli_board_text_json_and_usage_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    workdir = tmp_path / "repo"
    (workdir / ".toas").mkdir(parents=True)
    events_path = workdir / ".toas" / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    write_surface_bind_record(str(events_path), surface_id="auth", transcript_path=".toas/auth.md")

    monkeypatch.setattr("sys.argv", ["toas", "board", "--workdir", str(workdir)])
    cli.main()
    out_text = capsys.readouterr().out
    assert ".toas/auth.md (auth)" in out_text
    assert "idle" in out_text
    assert "Scope: local CLI + journal" in out_text
    assert "unattached" in out_text

    monkeypatch.setattr("sys.argv", ["toas", "board", "--workdir", str(workdir), "--json"])
    cli.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"] == {"active": 0, "attention": 0, "ready": 0, "idle": 1}
    assert payload["surfaces"][0]["surface_id"] == "auth"
    assert payload["observer"]["scope"] == "local_process"
    assert payload["observer"]["attached"] is False
    assert payload["observer"]["cross_host_visible"] is True
    assert payload["observer"]["journal_runs_included"] is True

    from toas.cli_usage import BOARD_USAGE, get_subcommand_help

    assert get_subcommand_help("board") == BOARD_USAGE

    for bad_argv in (
        ["toas", "board", "--unknown"],
        ["toas", "board", "--workdir"],
        ["toas", "board", "--workdir", "   "],
    ):
        monkeypatch.setattr("sys.argv", bad_argv)
        with pytest.raises(SystemExit, match="usage: toas board"):
            cli.main()


def test_cli_board_attaches_to_daemon_rpc_and_falls_back_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    from toas import cli_control_plane, daemon
    from toas.rpc_client import RpcClientError

    workdir = (tmp_path / "repo").resolve()
    (workdir / ".toas").mkdir(parents=True)
    events_path = workdir / ".toas" / "events.jsonl"
    events_path.write_text("", encoding="utf-8")

    # Simulate live active, ready, and cancelled runs owned by the daemon process.
    store.register_run(
        store.AsyncRun(
            run_id="r-act",
            workdir=str(workdir),
            process=None,
            status="running",
            started_at=100.0,
            updated_at=110.0,
            meta={"session_path": ".toas/a.md", "phase": "syncing"},
        )
    )
    store.register_run(
        store.AsyncRun(
            run_id="r-ready",
            workdir=str(workdir),
            process=None,
            status="succeeded",
            started_at=80.0,
            updated_at=90.0,
            meta={"session_path": ".toas/b.md"},
        )
    )
    store.register_run(
        store.AsyncRun(
            run_id="r-cancel",
            workdir=str(workdir),
            process=None,
            status="cancelled",
            started_at=70.0,
            updated_at=75.0,
            meta={"session_path": ".toas/c.md"},
        )
    )

    sock = workdir / ".toas" / "toas.sock"
    sock.write_text("", encoding="utf-8")

    def _fake_rpc_request(op: str, payload: dict | None = None, *, endpoint=None):
        assert op == "control_plane_snapshot"
        assert endpoint == sock
        resp = daemon.handle_request(
            {
                "protocol_version": 1,
                "request_id": "cli-1",
                "op": op,
                "payload": payload or {},
            }
        )
        assert resp["ok"] is True
        return resp["payload"]

    monkeypatch.setattr(cli_control_plane, "default_endpoint", lambda _cwd=None: sock)
    monkeypatch.setattr(cli_control_plane, "endpoint_exists", lambda p: p == sock)
    monkeypatch.setattr(cli_control_plane, "rpc_request", _fake_rpc_request)
    monkeypatch.setenv("TOAS_RPC_MODE", "auto")

    monkeypatch.setattr("sys.argv", ["toas", "board", "--workdir", str(workdir)])
    cli.main()
    daemon_text = capsys.readouterr().out
    assert "Scope: daemon RPC" in daemon_text
    assert "endpoint=.toas/toas.sock" in daemon_text
    assert "[1 active | 1 attn | 1 ready]" in daemon_text
    assert ".toas/a.md" in daemon_text
    assert ".toas/b.md" in daemon_text
    assert ".toas/c.md" in daemon_text

    monkeypatch.setattr("sys.argv", ["toas", "board", "--workdir", str(workdir), "--json"])
    cli.main()
    daemon_json = json.loads(capsys.readouterr().out)
    assert "envelope" not in daemon_json
    assert daemon_json["observer"]["scope"] == "daemon_rpc"
    assert daemon_json["observer"]["attached"] is True
    assert daemon_json["observer"]["live_runs_source"] == "daemon"
    assert daemon_json["counts"] == {"active": 1, "attention": 1, "ready": 1, "idle": 0}

    # --local bypasses daemon RPC even when endpoint exists.
    with store._RUNS_LOCK:
        saved_runs = dict(store._RUNS)
        store._RUNS.clear()
    try:
        monkeypatch.setattr(
            "sys.argv", ["toas", "board", "--workdir", str(workdir), "--local", "--json"]
        )
        cli.main()
        local_json = json.loads(capsys.readouterr().out)
        assert local_json["observer"]["scope"] == "local_process"
        assert local_json["observer"]["attached"] is False
        assert local_json["counts"] == {"active": 0, "attention": 0, "ready": 0, "idle": 0}
    finally:
        with store._RUNS_LOCK:
            store._RUNS.update(saved_runs)

    # Windows named-pipe branch (str endpoint + toas.pid) and fallback on RpcClientError.
    pipe_endpoint = r"\\.\pipe\toas-test123"
    (workdir / ".toas" / "toas.pid").write_text("999", encoding="utf-8")
    monkeypatch.setattr(cli_control_plane, "default_endpoint", lambda _cwd=None: pipe_endpoint)

    def _fail_rpc(*_args, **_kwargs):
        raise RpcClientError("transport_error: pipe unavailable")

    monkeypatch.setattr(cli_control_plane, "rpc_request", _fail_rpc)
    monkeypatch.setenv("TOAS_RPC_MODE", "on")
    monkeypatch.setattr("sys.argv", ["toas", "board", "--workdir", str(workdir)])
    cli.main()
    fallback_text = capsys.readouterr().out
    assert "Scope: local CLI + journal" in fallback_text
    assert "daemon RPC failed: transport_error: pipe unavailable" in fallback_text

    # Test auto mode on Windows-style str endpoint + external endpoint display.
    monkeypatch.setenv("TOAS_RPC_MODE", "auto")
    monkeypatch.setattr(
        cli_control_plane,
        "rpc_request",
        lambda op, payload=None, *, endpoint=None: {
            "workdir": str(workdir),
            "generated_at": 100.0,
            "counts": {"active": 0, "attention": 0, "ready": 0, "idle": 0},
            "surfaces": [],
            "observer": {"pid": 321},
        },
    )
    monkeypatch.setattr("sys.argv", ["toas", "board", "--workdir", str(workdir)])
    cli.main()
    pipe_text = capsys.readouterr().out
    assert f"endpoint={pipe_endpoint}" in pipe_text

    outside_sock = tmp_path / "outside.sock"
    snap_outside = build_control_plane_snapshot(
        workdir=workdir,
        now=100.0,
        observer=cli_control_plane.build_observer_info(
            scope="daemon_rpc", pid=55, attached=True, endpoint=str(outside_sock)
        ),
    )
    assert f"endpoint={outside_sock}" in render_control_plane_snapshot(snap_outside)


def test_journal_runs_projection_liveness_orphans_and_superseding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from toas.graph import append_nodes
    from toas.graph_record_writers import RunRecordSpec, write_run_spec
    from toas.runtime import control_plane_journal
    from toas.runtime.async_start_adapter import write_run_event

    workdir = (tmp_path / "repo").resolve()
    other_workdir = (tmp_path / "other").resolve()
    (workdir / ".toas").mkdir(parents=True)
    events_path = workdir / ".toas" / "events.jsonl"
    events_path.write_text("", encoding="utf-8")

    monkeypatch.setattr(control_plane_journal, "is_pid_running", lambda pid: pid == 4242)

    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-alive",
            status="started",
            workdir=str(workdir),
            session_path=".toas/a.md",
            host_pid=4242,
            timestamp=100.0,
        ),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-old-orphan",
            status="started",
            workdir=str(workdir),
            session_path=".toas/b.md",
            host_pid=9999,
            timestamp=50.0,
        ),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-newer-ok",
            status="succeeded",
            workdir=str(workdir),
            recovery={"session_path": ".toas/b.md"},
            timestamp=90.0,
        ),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-dead",
            status="started",
            workdir=str(workdir),
            session_path=".toas/c.md",
            host_pid=8888,
            timestamp=80.0,
        ),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-nopid",
            status="running",
            workdir=str(workdir),
            session_path=".toas/d.md",
            timestamp=70.0,
        ),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-blocked",
            status="blocked",
            workdir=str(workdir),
            session_path=".toas/e.md",
            detail="blk_1: grant denied",
            host_pid=4242,
            timestamp=85.0,
        ),
    )
    write_run_spec(
        str(events_path),
        RunRecordSpec(
            run_id="r-failed",
            status="failed",
            workdir=str(workdir),
            session_path=".toas/f.md",
            detail="boom\ntrace",
            timestamp=86.0,
        ),
    )
    append_nodes(
        str(events_path),
        [
            {"kind": "run", "payload": "bad"},
            {"kind": "run", "payload": {"run_id": "", "status": "started"}},
            {
                "kind": "run",
                "payload": {
                    "run_id": "r-other",
                    "status": "started",
                    "workdir": str(other_workdir),
                    "session_path": ".toas/other.md",
                    "host_pid": 4242,
                },
            },
            {
                "kind": "run",
                "payload": {
                    "run_id": "r-unknown",
                    "status": "mystery_state",
                    "workdir": str(workdir),
                    "session_path": ".toas/unknown.md",
                },
            },
            {
                "kind": "run",
                "payload": {
                    "run_id": "r-nosession",
                    "status": "started",
                    "workdir": str(workdir),
                },
            },
        ],
    )
    store.register_run(
        store.AsyncRun(
            run_id="r-live-win",
            workdir=str(workdir),
            process=None,
            status="running",
            started_at=105.0,
            updated_at=110.0,
            meta={"session_path": ".toas/g.md", "phase": "streaming"},
        )
    )
    write_run_event(str(workdir), "r-live-win", "started")
    write_run_event(
        str(workdir),
        "r-rec-only",
        "succeeded",
        recovery={"session_path": ".toas/h.md"},
    )

    snap = build_control_plane_snapshot(workdir=workdir, now=120.0)
    by_path = {row["session_path"]: row for row in snap["surfaces"]}

    assert by_path[".toas/a.md"]["tier"] == "active"
    assert by_path[".toas/a.md"]["run"]["source"] == "journal"
    assert by_path[".toas/a.md"]["run"]["host_pid"] == 4242
    assert "pid=4242, journal" in by_path[".toas/a.md"]["detail"]

    assert by_path[".toas/b.md"]["tier"] == "ready"
    assert by_path[".toas/b.md"]["run"]["run_id"] == "r-newer-ok"

    assert by_path[".toas/c.md"]["tier"] == "attention"
    assert by_path[".toas/c.md"]["run"]["status"] == "orphaned"
    assert "pid=8888 exited" in by_path[".toas/c.md"]["detail"]

    assert by_path[".toas/d.md"]["tier"] == "attention"
    assert by_path[".toas/d.md"]["detail"] == "orphaned (process exited)"

    assert by_path[".toas/e.md"]["tier"] == "attention"
    assert by_path[".toas/e.md"]["detail"] == "blk_1: grant denied"

    assert by_path[".toas/f.md"]["tier"] == "attention"
    assert by_path[".toas/f.md"]["detail"] == "boom"

    assert by_path[".toas/g.md"]["run"]["source"] == "live"
    assert by_path[".toas/g.md"]["detail"] == "streaming"

    assert by_path[".toas/h.md"]["tier"] == "ready"
    assert ".toas/other.md" not in by_path
    assert ".toas/unknown.md" not in by_path

    rendered = render_control_plane_snapshot(snap)
    assert "Scope: local CLI + journal" in rendered
    assert ".toas/a.md" in rendered
    assert ".toas/c.md" in rendered


def test_sync_multiturn_step_writes_run_records_to_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from toas import cli_session_commands
    from toas.graph import read_log
    from toas.runtime.step_options import PreviewOptions, StepRunOptions, StepTargetOptions

    workdir = (tmp_path / "repo").resolve()
    (workdir / ".toas").mkdir(parents=True)
    session = workdir / ".toas" / "session.md"
    session.write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    events_path = workdir / ".toas" / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    monkeypatch.chdir(workdir)

    class _FakeOutcome:
        error = None

    monkeypatch.setattr("toas.operator_api.step_bounded", lambda **_kw: _FakeOutcome())
    cli_session_commands.run_step(
        options=StepRunOptions(
            target=StepTargetOptions(session_path=str(session)),
            preview=PreviewOptions(preview=True),
            max_turns=2,
        )
    )
    assert read_log(str(events_path)) == []

    cli_session_commands.run_step(
        options=StepRunOptions(
            target=StepTargetOptions(session_path=str(session)),
            max_turns=2,
        )
    )
    runs = [r["payload"] for r in read_log(str(events_path)) if r.get("kind") == "run"]
    assert [r["status"] for r in runs] == ["started", "succeeded"]
    assert runs[0]["session_path"] == ".toas/session.md"
    assert runs[0]["host_pid"] > 0

    def _boom(**_kw):
        raise RuntimeError("step crash")

    monkeypatch.setattr("toas.operator_api.step_bounded", _boom)
    with pytest.raises(RuntimeError, match="step crash"):
        cli_session_commands.run_step(
            options=StepRunOptions(
                target=StepTargetOptions(session_path=str(session)),
                max_turns=2,
            )
        )
    runs_after = [r["payload"] for r in read_log(str(events_path)) if r.get("kind") == "run"]
    assert [r["status"] for r in runs_after[-2:]] == ["started", "failed"]
    assert runs_after[-1]["detail"] == "step crash"
