from __future__ import annotations

import sys

import pytest

from toas import cli_host_commands as chc
from toas.rpc_protocol import make_request


def test_run_host_serve_calls_runtime(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        chc,
        "serve_session_host",
        lambda owner_pid, request_handler: seen.update(
            owner_pid=owner_pid, request_handler=request_handler
        ),
    )
    monkeypatch.setattr(chc, "_parse_serve_opts", lambda _args: (42, False, None))
    chc.run_host(["serve", "--owner-pid", "42"])
    assert seen["owner_pid"] == 42
    assert seen["request_handler"] is chc._host_request_handler


def test_host_request_handler_builds_without_importing_cli_or_daemon(monkeypatch):
    import toas

    class _Runtime:
        @staticmethod
        def handle_request(request):
            return {"ok": True, "request": request}

    seen = {}

    def _build_runtime(*, cli_module, **_kwargs):
        seen["cli_module"] = cli_module
        return _Runtime()

    monkeypatch.setattr(chc, "_HOST_REQUEST_RUNTIME", None)
    monkeypatch.setattr(chc, "build_request_handler_runtime", _build_runtime)
    monkeypatch.delitem(sys.modules, "toas.cli", raising=False)
    monkeypatch.delitem(sys.modules, "toas.daemon", raising=False)
    monkeypatch.delattr(toas, "cli", raising=False)
    monkeypatch.delattr(toas, "daemon", raising=False)

    out = chc._host_request_handler({"request_id": "r1"})

    assert out == {"ok": True, "request": {"request_id": "r1"}}
    assert seen["cli_module"].__name__ == "toas.cli_commands"
    assert "toas.cli" not in sys.modules
    assert "toas.daemon" not in sys.modules


def test_host_request_handler_exposes_session_continue_through_cli_commands(monkeypatch, tmp_path):
    seen = {}

    def fake_rotate(*, predecessor_path=None, accepted_name=None):
        seen.update(predecessor_path=predecessor_path, accepted_name=accepted_name)
        print('{"status":"continued","successor_path":".toas/session-next.md"}')

    monkeypatch.setattr(chc, "_HOST_REQUEST_RUNTIME", None)
    monkeypatch.setattr(chc.cli_commands, "run_session_continue", fake_rotate)

    response = chc._host_request_handler(
        make_request(
            "continue-1",
            "session_continue",
            {
                "workdir": str(tmp_path),
                "session": ".toas/session.md",
                "accepted_name": "next",
            },
        )
    )

    assert response["ok"] is True
    assert seen == {"predecessor_path": ".toas/session.md", "accepted_name": "next"}
    assert response["payload"]["stdout"].strip() == (
        '{"status":"continued","successor_path":".toas/session-next.md"}'
    )


def test_host_backend_lifecycle_wired_into_runtime(monkeypatch):
    """backend lifecycle fns passed to local runtime builder call through to _HOST_BACKEND_LIFECYCLE."""
    from toas.runtime.model_backend_lifecycle import BackendLifecycleResult

    external_result = BackendLifecycleResult(mode="external", status="external")
    monkeypatch.setattr(chc._HOST_BACKEND_LIFECYCLE, "status", lambda req: external_result)
    monkeypatch.setattr(chc, "_HOST_REQUEST_RUNTIME", None)

    seen_kwargs: dict = {}

    def _build_runtime(*, cli_module, **kwargs):
        seen_kwargs.update(kwargs)

        class _R:
            def handle_request(self, req):
                return {}

        return _R()

    monkeypatch.setattr(chc, "build_request_handler_runtime", _build_runtime)
    chc._host_request_handler({"request_id": "x"})

    assert "managed_backend_status_fn" in seen_kwargs
    result = seen_kwargs["managed_backend_status_fn"]({"mode": "external", "workdir": "/tmp"})
    assert result["mode"] == "external"
    assert result["status"] == "external"


def test_run_host_serve_stdio_json_sets_env(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        chc,
        "serve_session_host",
        lambda owner_pid, request_handler: seen.setdefault("owner_pid", owner_pid),
    )
    monkeypatch.setattr(chc, "_parse_serve_opts", lambda _args: (42, True, None))
    monkeypatch.delenv("TOAS_HOST_STDIO_JSON", raising=False)
    chc.run_host(["serve", "--owner-pid", "42", "--stdio-json"])
    assert seen["owner_pid"] == 42
    assert chc.os.environ["TOAS_HOST_STDIO_JSON"] == "1"


def test_run_host_usage_and_unknown():
    with pytest.raises(
        SystemExit, match="usage: toas host \\[serve\\|stop\\] \\[--owner-pid <pid>\\]"
    ):
        chc.run_host([])
    with pytest.raises(SystemExit, match="unknown host command: bad"):
        chc.run_host(["bad"])


def test_parse_serve_opts_defaults_to_parent(monkeypatch):
    monkeypatch.setattr(chc.os, "getppid", lambda: 77)
    assert chc._parse_serve_opts([]) == (77, False, None)


def test_parse_serve_opts_rejects_unknown_option():
    with pytest.raises(SystemExit, match="unknown option: --bad"):
        chc._parse_serve_opts(["--bad"])


def test_parse_serve_opts_rejects_non_positive(monkeypatch):
    monkeypatch.setattr(chc.os, "getppid", lambda: 0)
    with pytest.raises(SystemExit, match="owner pid must be > 0"):
        chc._parse_serve_opts([])


def test_parse_serve_opts_requires_value():
    with pytest.raises(SystemExit, match="usage: toas host serve --owner-pid <pid>"):
        chc._parse_serve_opts(["--owner-pid"])


def test_parse_serve_opts_parses_stdio_json():
    assert chc._parse_serve_opts(["--owner-pid", "12", "--stdio-json"]) == (12, True, None)


def test_parse_serve_opts_parses_session_path():
    assert chc._parse_serve_opts(["--owner-pid", "12", "--session", ".toas/session-docs.md"]) == (
        12,
        False,
        ".toas/session-docs.md",
    )


def test_run_host_serve_sets_session_env(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        chc,
        "serve_session_host",
        lambda owner_pid, request_handler: seen.setdefault("owner_pid", owner_pid),
    )
    monkeypatch.setattr(
        chc, "_parse_serve_opts", lambda _args: (42, False, ".toas/session-docs.md")
    )
    monkeypatch.setattr(chc.os, "environ", {})
    monkeypatch.setattr(chc, "_HOST_DEFAULT_SESSION_PATH", None)
    chc.run_host(["serve", "--owner-pid", "42", "--session", ".toas/session-docs.md"])
    assert seen["owner_pid"] == 42
    assert "TOAS_HOST_SESSION_PATH" not in chc.os.environ
    assert chc._HOST_DEFAULT_SESSION_PATH == ".toas/session-docs.md"


def test_host_request_handler_applies_host_default_session_path(monkeypatch):
    seen = {}

    class _Runtime:
        @staticmethod
        def handle_request(request):
            seen["request"] = request
            return {"ok": True}

    monkeypatch.setattr(chc, "_HOST_REQUEST_RUNTIME", _Runtime())
    monkeypatch.setattr(chc, "_HOST_DEFAULT_SESSION_PATH", ".toas/session-docs.md")

    out = chc._host_request_handler({"op": "step_async", "payload": {"workdir": "/tmp"}})

    assert out == {"ok": True}
    assert seen["request"]["payload"]["host_session_path"] == ".toas/session-docs.md"


def test_host_request_handler_preserves_explicit_session_override(monkeypatch):
    seen = {}

    class _Runtime:
        @staticmethod
        def handle_request(request):
            seen["request"] = request
            return {"ok": True}

    monkeypatch.setattr(chc, "_HOST_REQUEST_RUNTIME", _Runtime())
    monkeypatch.setattr(chc, "_HOST_DEFAULT_SESSION_PATH", ".toas/session-docs.md")

    out = chc._host_request_handler(
        {"op": "step_async", "payload": {"session_path": ".toas/manual.md"}}
    )

    assert out == {"ok": True}
    assert seen["request"]["payload"] == {"session_path": ".toas/manual.md"}


def test_with_host_session_default_returns_request_when_not_dict(monkeypatch):
    monkeypatch.setattr(chc, "_HOST_DEFAULT_SESSION_PATH", ".toas/session-docs.md")
    request = ["not", "a", "dict"]

    assert chc._with_host_session_default(request) is request


def test_with_host_session_default_returns_request_when_default_missing(monkeypatch):
    monkeypatch.setattr(chc, "_HOST_DEFAULT_SESSION_PATH", None)
    request = {"payload": {"workdir": "/tmp"}}

    assert chc._with_host_session_default(request) is request


def test_run_host_stop_uses_recorded_pid_and_clears(monkeypatch, tmp_path):
    from toas.runtime.session_host_state import SessionHostRecord, write_session_host_record

    write_session_host_record(
        workdir=tmp_path,
        record=SessionHostRecord(
            host_id="h1",
            pid=1234,
            owner_pid=999,
            started_at=1.0,
            transport="stdio",
            endpoint="pipe://stdio",
        ),
    )
    seen = {}
    monkeypatch.setattr(chc, "stop_session_host", lambda pid: seen.setdefault("pid", pid))
    monkeypatch.setattr(
        chc,
        "_parse_stop_opts",
        lambda _args: chc.HostStopOpts(workdir=tmp_path, owner_kind="", owner_id=""),
    )
    chc.run_host(["stop"])
    assert seen["pid"] == 1234
    assert chc.read_session_host_record(workdir=tmp_path) is None


def test_run_host_stop_ignores_stop_errors_and_clears(monkeypatch, tmp_path):
    from toas.runtime.session_host_state import SessionHostRecord, write_session_host_record

    write_session_host_record(
        workdir=tmp_path,
        record=SessionHostRecord(
            host_id="h1",
            pid=1234,
            owner_pid=999,
            started_at=1.0,
            transport="stdio",
            endpoint="pipe://stdio",
        ),
    )
    monkeypatch.setattr(
        chc,
        "_parse_stop_opts",
        lambda _args: chc.HostStopOpts(workdir=tmp_path, owner_kind="", owner_id=""),
    )

    def _boom(pid):
        raise OSError("nope")

    monkeypatch.setattr(chc, "stop_session_host", _boom)
    chc.run_host(["stop"])
    assert chc.read_session_host_record(workdir=tmp_path) is None


def test_parse_stop_opts_defaults_to_cwd(monkeypatch, tmp_path):
    monkeypatch.delenv("TOAS_OWNER_KIND", raising=False)
    monkeypatch.delenv("TOAS_OWNER_ID", raising=False)
    monkeypatch.setattr(chc.Path, "cwd", lambda: tmp_path)
    out = chc._parse_stop_opts([])

    assert out.workdir == tmp_path.resolve()
    assert out.owner_kind == ""
    assert out.owner_id == ""


def test_parse_stop_opts_usage_and_unknown():
    with pytest.raises(SystemExit, match="usage: toas host stop \\[--workdir <path>\\]"):
        chc._parse_stop_opts(["--workdir"])
    with pytest.raises(SystemExit, match="unknown option: --bad"):
        chc._parse_stop_opts(["--bad"])


def test_parse_stop_opts_parses_explicit_path(tmp_path):
    raw = str(tmp_path / ".")
    out = chc._parse_stop_opts(["--workdir", raw])
    assert out.workdir == tmp_path.resolve()


def test_parse_stop_opts_parses_owner_fields():
    out = chc._parse_stop_opts(["--owner-kind", "editor", "--owner-id", "vim-1"])
    assert out.owner_kind == "editor"
    assert out.owner_id == "vim-1"


def test_parse_stop_opts_owner_usage():
    with pytest.raises(
        SystemExit, match="usage: toas host stop \\[--owner-kind <editor\\|shell>\\]"
    ):
        chc._parse_stop_opts(["--owner-kind"])
    with pytest.raises(SystemExit, match="usage: toas host stop \\[--owner-id <id>\\]"):
        chc._parse_stop_opts(["--owner-id"])


def test_stop_host_recorded_for_workdir_no_record_is_noop(tmp_path):
    chc._stop_host_recorded_for_workdir(tmp_path)


def test_stop_host_recorded_for_workdir_owner_mismatch_noop(monkeypatch, tmp_path):
    from toas.runtime.session_host_state import SessionHostRecord, write_session_host_record

    write_session_host_record(
        workdir=tmp_path,
        record=SessionHostRecord(
            host_id="h1",
            pid=1234,
            owner_pid=999,
            owner_kind="editor",
            owner_id="vim-1",
            started_at=1.0,
            transport="stdio",
            endpoint="pipe://stdio",
        ),
    )
    seen = {"called": False}
    monkeypatch.setattr(chc, "stop_session_host", lambda pid: seen.__setitem__("called", True))
    chc._stop_host_recorded_for_workdir(tmp_path, owner_kind="editor", owner_id="vim-2")
    assert seen["called"] is False
    assert chc.read_session_host_record(workdir=tmp_path) is not None


def test_stop_host_recorded_for_workdir_owner_kind_mismatch_noop(monkeypatch, tmp_path):
    from toas.runtime.session_host_state import SessionHostRecord, write_session_host_record

    write_session_host_record(
        workdir=tmp_path,
        record=SessionHostRecord(
            host_id="h1",
            pid=1234,
            owner_pid=999,
            owner_kind="editor",
            owner_id="vim-1",
            started_at=1.0,
            transport="stdio",
            endpoint="pipe://stdio",
        ),
    )
    seen = {"called": False}
    monkeypatch.setattr(chc, "stop_session_host", lambda pid: seen.__setitem__("called", True))
    chc._stop_host_recorded_for_workdir(tmp_path, owner_kind="shell")
    assert seen["called"] is False
    assert chc.read_session_host_record(workdir=tmp_path) is not None


def test_parse_serve_opts_session_missing_arg():
    from toas.cli_host_commands import _parse_serve_opts

    with pytest.raises(SystemExit, match="usage"):
        _parse_serve_opts(["--session"])


def test_run_host_serve_import_error(monkeypatch):
    import sys

    import toas.cli_host_commands as chc

    # Mock serve_session_host to be a no-op
    monkeypatch.setattr(chc, "serve_session_host", lambda owner_pid, request_handler: None)

    # Force "openai" import to fail by setting it to None in sys.modules
    monkeypatch.setitem(sys.modules, "openai", None)

    # This should run and suppress the ImportError
    chc.run_host(["serve", "--owner-pid", "42"])


def test_parse_serve_opts_allows_explicit_owner_pid_one():
    assert chc._parse_serve_opts(["--owner-pid", "1"]) == (1, False, None)


def test_run_host_serve_exits_when_implicit_ppid_is_one_on_posix(monkeypatch):
    called = []
    monkeypatch.setattr(chc.os, "name", "posix")
    monkeypatch.setattr(chc.os, "getppid", lambda: 1)
    monkeypatch.delenv("TOAS_HOST_IGNORE_OWNER_CHECK", raising=False)
    monkeypatch.setattr(
        chc,
        "serve_session_host",
        lambda owner_pid, request_handler: called.append(owner_pid),
    )
    chc.run_host(["serve"])
    assert called == []


def test_run_host_serve_implicit_ppid_one_respects_ignore_owner_check(monkeypatch):
    called = []
    monkeypatch.setattr(chc.os, "name", "posix")
    monkeypatch.setattr(chc.os, "getppid", lambda: 1)
    monkeypatch.setenv("TOAS_HOST_IGNORE_OWNER_CHECK", "1")
    monkeypatch.setattr(
        chc,
        "serve_session_host",
        lambda owner_pid, request_handler: called.append(owner_pid),
    )
    chc.run_host(["serve"])
    assert called == [1]


def test_run_host_serve_explicit_owner_pid_one_passes_through(monkeypatch):
    called = []
    monkeypatch.setattr(chc.os, "name", "posix")
    monkeypatch.delenv("TOAS_HOST_IGNORE_OWNER_CHECK", raising=False)
    monkeypatch.setattr(
        chc,
        "serve_session_host",
        lambda owner_pid, request_handler: called.append(owner_pid),
    )
    chc.run_host(["serve", "--owner-pid", "1"])
    assert called == [1]


def test_host_request_handler_backend_status_preserves_fingerprint(monkeypatch, tmp_path):
    from unittest.mock import MagicMock

    from toas.runtime.model_backend_lifecycle import ModelBackendLifecycle

    procs = []
    for pid in (301, 402):
        proc = MagicMock()
        proc.pid = pid
        proc.poll.return_value = None
        procs.append(proc)
    spawned = iter(procs)
    lc = ModelBackendLifecycle(
        spawn_fn=lambda *a, **k: next(spawned),
        health_probe_fn=lambda *_a: True,
        event_writer_fn=lambda *_a, **_k: None,
        active_runs_fn=lambda: False,
    )
    monkeypatch.setattr(chc, "_HOST_BACKEND_LIFECYCLE", lc)
    monkeypatch.setattr(chc, "_HOST_REQUEST_RUNTIME", None)

    base = {"mode": "managed-local", "workdir": str(tmp_path), "command": ["sleep", "15"]}

    def call(op: str, payload: dict) -> dict:
        resp = chc._host_request_handler(
            {"protocol_version": 1, "request_id": op, "op": op, "payload": payload}
        )
        assert resp["ok"] is True
        return resp["payload"]

    started = call("backend_start", {**base, "fingerprint": "fp-a"})
    assert started["status"] == "running"
    assert started["pid"] == 301

    unchanged = call("backend_status", {**base, "fingerprint": "fp-a"})
    assert unchanged["status"] == "running"
    assert unchanged["envelope"]["payload"]["status"] == "running"
    assert unchanged["pid"] == 301

    changed = call("backend_status", {**base, "fingerprint": "fp-b"})
    assert changed["status"] == "stale"
    assert changed["envelope"]["payload"]["status"] == "stale"
    assert changed["pid"] == 301
    assert "restart required" in changed["detail"]

    repeated_start = call("backend_start", {**base, "fingerprint": "fp-b"})
    assert repeated_start["status"] == "stale"
    assert repeated_start["pid"] == 301

    # Read-only status keeps original running state when queried with original or legacy payload.
    assert call("backend_status", {**base, "fingerprint": "fp-a"})["status"] == "running"
    assert (
        call("backend_status", {"mode": "managed-local", "workdir": str(tmp_path)})["status"]
        == "running"
    )
    assert call("backend_status", {"mode": "external", "workdir": str(tmp_path)})["status"] == (
        "external"
    )

    restarted = call("backend_restart", {**base, "fingerprint": "fp-b"})
    assert restarted["status"] == "running"
    assert restarted["pid"] == 402
    assert call("backend_status", {**base, "fingerprint": "fp-b"})["status"] == "running"

    stopped = call("backend_stop", {"mode": "managed-local", "workdir": str(tmp_path)})
    assert stopped["status"] == "stopped"
    assert call("backend_status", {**base, "fingerprint": "fp-b"})["status"] == "stopped"


def test_run_host_serve_ipc_options_and_validation(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="usage: toas host serve --endpoint <endpoint>"):
        chc.run_host(["serve", "--endpoint"])
    with pytest.raises(SystemExit, match="usage: toas host serve --idle-timeout <seconds>"):
        chc.run_host(["serve", "--idle-timeout"])
    with pytest.raises(SystemExit, match="idle timeout must be >= 0"):
        chc.run_host(["serve", "--idle-timeout", "bad"])
    with pytest.raises(SystemExit, match="idle timeout must be >= 0"):
        chc.run_host(["serve", "--idle-timeout", "-1"])
    with pytest.raises(SystemExit, match="require --endpoint"):
        chc.run_host(["serve", "--detached"])
    with pytest.raises(SystemExit, match="cannot combine --stdio-json and --endpoint"):
        chc.run_host(["serve", "--endpoint", str(tmp_path / "h.sock"), "--stdio-json"])

    seen = {}

    def _fake_serve_ipc(**kwargs):
        seen.update(kwargs)
        seen["rpc_mode_during_serve"] = chc.os.environ.get("TOAS_RPC_MODE")
        seen["stdio_during_serve"] = chc.os.environ.get("TOAS_HOST_STDIO_JSON")

    monkeypatch.setenv("TOAS_RPC_MODE", "auto")
    monkeypatch.setenv("TOAS_HOST_STDIO_JSON", "1")
    monkeypatch.setattr(chc, "serve_session_host_ipc", _fake_serve_ipc)
    endpoint = r"\\.\pipe\toas-host-test" if chc.os.name == "nt" else tmp_path / "h.sock"
    chc.run_host(
        [
            "serve",
            "--endpoint",
            str(endpoint),
            "--detached",
            "--idle-timeout",
            "1.5",
            "--session",
            ".toas/other.md",
        ]
    )
    assert seen["endpoint"] == endpoint
    assert seen["owner_pid"] is None
    assert seen["idle_timeout_s"] == 1.5
    assert seen["rpc_mode_during_serve"] == "off"
    assert seen["stdio_during_serve"] is None
    assert chc.os.environ.get("TOAS_RPC_MODE") == "auto"
    assert chc.os.environ.get("TOAS_HOST_STDIO_JSON") == "1"

    monkeypatch.delenv("TOAS_RPC_MODE", raising=False)
    chc.run_host(["serve", "--endpoint", str(tmp_path / "h2.sock"), "--owner-pid", "99"])
    assert seen["owner_pid"] == 99
    assert "TOAS_RPC_MODE" not in chc.os.environ
