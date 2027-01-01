from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

from toas import cli
from toas.runtime.async_activity_store_api import (
    _RUNS,
    cancel_async_step,
    create_and_register_run,
    watch_async_step,
)
from toas.runtime.request_contract import payload_validators, validate_time_limit_payload
from toas.runtime.request_handler_assembly import build_request_handler_runtime
from toas.runtime.shell_time_limit import (
    LiveShellTimeLimit,
    ShellRunCancelled,
    active_shell_run,
    adjust_async_step_time_limit,
    has_active_shell_run,
    register_live_shell_time_limit,
    wait_for_process_with_time_limit,
)
from toas.tools_cluster.shell_ops import execute_shell_call, run_subprocess
from toas.tools_cluster.shell_streaming import (
    _collect_pipe,
    run_captured_subprocess_with_time_limit,
    shell_timeout_error_message,
)


def _sleep_argv(seconds: float, marker: str = "done") -> list[str]:
    code = f"import time; time.sleep({seconds}); print({marker!r}, flush=True)"
    return [sys.executable, "-c", code]


def test_live_shell_time_limit_double_repeated_and_remove():
    now = [100.0]
    ctl = LiveShellTimeLimit(timeout_s=10, clock=lambda: now[0])
    assert ctl.remaining_s() == 10.0

    # At t=105, 5s remain -> doubling makes the new deadline 10s away (t=115).
    now[0] = 105.0
    first = ctl.adjust("double")
    assert first == {"outcome": "doubled", "unlimited": False, "remaining_s": 10.0}
    assert ctl.remaining_s() == 10.0

    # Immediate repeat uses the updated 10s remaining -> 20s away (t=125).
    second = ctl.adjust("double")
    assert second == {"outcome": "doubled", "unlimited": False, "remaining_s": 20.0}
    assert ctl.remaining_s() == 20.0

    # Adjusted timeout label reports elapsed duration rather than initial 10s.
    now[0] = 125.0
    assert ctl.timeout_label() == 25.0

    # Remove time limit before expiry.
    now[0] = 110.0
    removed = ctl.adjust("remove")
    assert removed == {"outcome": "removed", "unlimited": True, "remaining_s": None}
    assert ctl.remaining_s() is None
    assert ctl.mark_timed_out() is False

    # Repeated double or remove on an unlimited run reports no_time_limit.
    assert ctl.adjust("double") == {
        "outcome": "no_time_limit",
        "unlimited": True,
        "remaining_s": None,
    }
    assert ctl.adjust("remove") == {
        "outcome": "no_time_limit",
        "unlimited": True,
        "remaining_s": None,
    }


def test_live_shell_time_limit_timeout_and_finished_guards():
    now = [10.0]
    ctl = LiveShellTimeLimit(timeout_s=5, clock=lambda: now[0])
    assert ctl.timeout_label() == 5
    assert ctl.mark_timed_out() is False

    # Already at deadline even before mark_timed_out is called.
    now[0] = 15.0
    assert ctl.adjust("double") == {
        "outcome": "already_timed_out",
        "unlimited": False,
        "remaining_s": 0.0,
    }
    assert ctl.adjust("remove") == {
        "outcome": "already_timed_out",
        "unlimited": False,
        "remaining_s": 0.0,
    }
    assert ctl.mark_timed_out() is True
    assert ctl.mark_timed_out() is False
    assert ctl.adjust("double") == {
        "outcome": "already_timed_out",
        "unlimited": False,
        "remaining_s": 0.0,
    }

    finished = LiveShellTimeLimit(timeout_s=5, clock=lambda: now[0])
    finished.mark_finished()
    assert finished.adjust("double") == {
        "outcome": "already_finished",
        "unlimited": False,
        "remaining_s": None,
    }


def test_validate_time_limit_payload_contract():
    validators = payload_validators()
    assert validators["time_limit"] is validate_time_limit_payload
    assert validate_time_limit_payload({"run_id": "r1", "action": "double"}) == {
        "run_id": "r1",
        "action": "double",
    }
    assert validate_time_limit_payload({"run_id": "r1", "action": "remove", "workdir": "/tmp"}) == {
        "run_id": "r1",
        "action": "remove",
        "workdir": "/tmp",
    }
    with pytest.raises(RuntimeError, match="run_id must be non-empty string"):
        validate_time_limit_payload({"run_id": "", "action": "double"})
    with pytest.raises(RuntimeError, match="action must be one of: double, remove"):
        validate_time_limit_payload({"run_id": "r1", "action": "triple"})


def test_adjust_async_step_time_limit_states(tmp_path):
    with pytest.raises(RuntimeError, match="unknown run_id"):
        adjust_async_step_time_limit({"run_id": "missing-run", "action": "double"})

    run = create_and_register_run(
        run_id="tl-state-1",
        workdir=str(tmp_path),
        stream_thinking_enabled=False,
        stream_prompt_progress_enabled=False,
        run_mode="cold",
    )
    try:
        # Running with no shell active yet.
        assert (
            adjust_async_step_time_limit({"run_id": run.run_id, "action": "double"})["outcome"]
            == "no_active_shell"
        )

        # Running after a prior shell finished normally.
        done_ctl = LiveShellTimeLimit(timeout_s=5)
        done_ctl.mark_finished()
        run.meta["shell_time_limit"] = done_ctl
        assert (
            adjust_async_step_time_limit({"run_id": run.run_id, "action": "double"})["outcome"]
            == "no_active_shell"
        )

        # Terminal run without timeout.
        run.status = "succeeded"
        assert (
            adjust_async_step_time_limit({"run_id": run.run_id, "action": "remove"})["outcome"]
            == "already_finished"
        )

        # Terminal run whose shell timed out still reports already_timed_out.
        now = [0.0]
        timed_out_ctl = LiveShellTimeLimit(timeout_s=1, clock=lambda: now[0])
        now[0] = 2.0
        assert timed_out_ctl.mark_timed_out() is True
        run.meta["shell_time_limit"] = timed_out_ctl
        res = adjust_async_step_time_limit({"run_id": run.run_id, "action": "double"})
        assert res["outcome"] == "already_timed_out"
        assert res["status"] == "succeeded"
    finally:
        _RUNS.pop(run.run_id, None)


def test_wait_for_process_without_active_run_and_race_recovery(tmp_path):
    assert has_active_shell_run() is False
    assert register_live_shell_time_limit(5) is None

    # No active run: normal completion and timeout fallback.
    proc_ok = subprocess.Popen(_sleep_argv(0.01, "ok"), cwd=str(tmp_path), stdout=subprocess.PIPE)
    assert (
        wait_for_process_with_time_limit(
            proc=proc_ok, timeout_s=5, error_message_fn=shell_timeout_error_message
        )
        == 0
    )
    if proc_ok.stdout is not None:
        proc_ok.stdout.close()

    proc_to = subprocess.Popen(_sleep_argv(5.0), cwd=str(tmp_path), stdout=subprocess.PIPE)
    with pytest.raises(RuntimeError, match="timed out after 0.05s"):
        wait_for_process_with_time_limit(
            proc=proc_to,
            timeout_s=0.05,  # type: ignore[arg-type]
            error_message_fn=shell_timeout_error_message,
        )
    if proc_to.stdout is not None:
        proc_to.stdout.close()

    # Race recovery: remaining_s() <= 0 once, then mark_timed_out() returns False because limit was extended.
    class _RaceController(LiveShellTimeLimit):
        def __init__(self) -> None:
            super().__init__(timeout_s=5)
            self.calls = 0

        def remaining_s(self) -> float | None:
            self.calls += 1
            if self.calls == 1:
                return 0.0
            return 5.0

        def mark_timed_out(self) -> bool:
            return False

    proc_race = subprocess.Popen(
        _sleep_argv(0.01, "race"), cwd=str(tmp_path), stdout=subprocess.PIPE
    )
    assert (
        wait_for_process_with_time_limit(
            proc=proc_race,
            timeout_s=5,
            error_message_fn=shell_timeout_error_message,
            controller=_RaceController(),
        )
        == 0
    )
    if proc_race.stdout is not None:
        proc_race.stdout.close()


def test_captured_subprocess_with_time_limit_and_stdin(tmp_path):
    # Cover _collect_pipe(None, ...) guard.
    sink: list[bytes] = []
    _collect_pipe(None, sink)
    assert sink == []

    run = create_and_register_run(
        run_id="tl-captured-1",
        workdir=str(tmp_path),
        stream_thinking_enabled=False,
        stream_prompt_progress_enabled=False,
        run_mode="cold",
    )
    try:
        with active_shell_run(run):
            assert has_active_shell_run() is True
            closing_run = create_and_register_run(
                run_id="tl-closing-1",
                workdir=str(tmp_path),
                stream_thinking_enabled=False,
                stream_prompt_progress_enabled=False,
                run_mode="cold",
            )
            try:
                closing_run.meta["cancel_closing"] = True
                with active_shell_run(closing_run):
                    closing_ctl = register_live_shell_time_limit(5)
                    assert closing_ctl is not None and closing_ctl.is_cancelled() is True
            finally:
                _RUNS.pop(closing_run.run_id, None)
            completed = run_captured_subprocess_with_time_limit(
                argv=[sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"],
                cwd=tmp_path,
                timeout_s=5,
                env=None,  # type: ignore[arg-type]
                input="hello",
            )
            assert completed.returncode == 0
            assert completed.stdout.strip() == "HELLO"

            # Via run_subprocess with stream_stdout_override=False (captured path).
            result = run_subprocess(
                [sys.executable, "-c", "print('captured-ok')"],
                cwd=tmp_path,
                timeout_s=5,
                stream_stdout_override=False,
            )
            assert result["ok"] is True
            assert "captured-ok" in result["stdout"]
    finally:
        _RUNS.pop(run.run_id, None)


def test_assistant_lane_shell_double_remove_and_cancel(tmp_path):
    # 1) Double remaining time on an assistant shell run, then release the child cleanly.
    run_double = create_and_register_run(
        run_id="tl-asst-double",
        workdir=str(tmp_path),
        stream_thinking_enabled=False,
        stream_prompt_progress_enabled=False,
        run_mode="cold",
    )
    release_file = tmp_path / "release.flag"
    wait_code = (
        "import pathlib, time; "
        f"p = pathlib.Path({str(release_file)!r}); "
        "deadline = time.monotonic() + 5.0\n"
        "while not p.exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
        "print('asst-survived', flush=True)\n"
    )
    out: dict = {}

    def _run_double() -> None:
        with active_shell_run(run_double):
            out["res"] = execute_shell_call(
                {"argv": [sys.executable, "-c", wait_code], "timeout_s": 1},
                context="assistant",
                workspace_path_fn=lambda p: (tmp_path / p).resolve(),
                effective_shell_allowed={sys.executable, Path(sys.executable).name},
            )

    try:
        t = threading.Thread(target=_run_double)
        t.start()
        deadline = time.monotonic() + 3.0
        while "shell_time_limit" not in run_double.meta and time.monotonic() < deadline:
            time.sleep(0.005)
        resp = adjust_async_step_time_limit({"run_id": run_double.run_id, "action": "double"})
        assert resp["outcome"] == "doubled"
        assert resp["remaining_s"] > 1.0
        release_file.write_text("go", encoding="utf-8")
        t.join(timeout=5.0)
        assert not t.is_alive()
        assert out["res"]["ok"] is True
        assert "asst-survived" in out["res"]["stdout"]
    finally:
        release_file.touch(exist_ok=True)
        _RUNS.pop(run_double.run_id, None)

    # 2) Remove time limit on an assistant shell run, then cancel via cancel_async_step.
    run_cancel = create_and_register_run(
        run_id="tl-asst-cancel",
        workdir=str(tmp_path),
        stream_thinking_enabled=False,
        stream_prompt_progress_enabled=False,
        run_mode="cold",
    )
    cancelled_exc: list[BaseException] = []

    def _run_cancel() -> None:
        with active_shell_run(run_cancel):
            try:
                execute_shell_call(
                    {"argv": _sleep_argv(15.0, "never"), "timeout_s": 1},
                    context="assistant",
                    workspace_path_fn=lambda p: (tmp_path / p).resolve(),
                    effective_shell_allowed={sys.executable, Path(sys.executable).name},
                )
            except BaseException as exc:
                cancelled_exc.append(exc)

    try:
        t = threading.Thread(target=_run_cancel)
        t.start()
        deadline = time.monotonic() + 3.0
        while "shell_time_limit" not in run_cancel.meta and time.monotonic() < deadline:
            time.sleep(0.005)
        removed = adjust_async_step_time_limit({"run_id": run_cancel.run_id, "action": "remove"})
        assert removed["outcome"] == "removed"
        assert removed["unlimited"] is True
        # Cancel still works cleanly while unlimited.
        cancel_resp = cancel_async_step({"run_id": run_cancel.run_id})
        assert cancel_resp["status"] == "cancelling"
        t.join(timeout=3.0)
        assert not t.is_alive()
        assert len(cancelled_exc) == 1
        assert isinstance(cancelled_exc[0], ShellRunCancelled)
    finally:
        _RUNS.pop(run_cancel.run_id, None)


def test_user_lane_async_step_double_survives_past_timeout(tmp_path, monkeypatch):
    from toas.runtime import shell_time_limit

    orig_cls = shell_time_limit.LiveShellTimeLimit

    clock_scale = 1.0 if sys.platform == "win32" else 2.0
    tl_s, sleep_s = (3, 3.2) if sys.platform == "win32" else (2, 1.1)

    class _FastClockLimit(orig_cls):
        def __init__(self, *, timeout_s, is_cancelled_fn=None, clock=None):
            super().__init__(
                timeout_s=timeout_s,
                is_cancelled_fn=is_cancelled_fn,
                clock=clock or (lambda: time.monotonic() * clock_scale),
            )

    monkeypatch.setattr(shell_time_limit, "LiveShellTimeLimit", _FastClockLimit)
    monkeypatch.setattr(shell_time_limit, "_WAIT_POLL_SLICE_S", 0.01)

    runtime = build_request_handler_runtime(cli_module=cli)
    session = tmp_path / "session.md"
    py = sys.executable.replace("\\", "/")

    # 1) USER fenced shell block sleeping past timeout_s -> doubled via RPC survives!
    session.write_text(
        f'## TOAS:USER\n\n```sh exec timeout_s={tl_s}\n"{py}" -c "import time; time.sleep({sleep_s}); print(\'user-doubled-ok\')"\n```\n',
        encoding="utf-8",
    )
    started = runtime.handle_request(
        {
            "protocol_version": 1,
            "request_id": "req-user-start",
            "op": "step_async",
            "payload": {"workdir": str(tmp_path), "session": str(session)},
        }
    )
    assert started["ok"] is True
    run_id = started["payload"]["run_id"]

    deadline = time.monotonic() + 5.0
    adjusted = None
    while time.monotonic() < deadline:
        resp = runtime.handle_request(
            {
                "protocol_version": 1,
                "request_id": "req-user-double",
                "op": "time_limit",
                "payload": {"run_id": run_id, "action": "double", "workdir": str(tmp_path)},
            }
        )
        assert resp["ok"] is True
        if resp["payload"]["outcome"] == "doubled":
            adjusted = resp["payload"]
            break
        time.sleep(0.01)
    assert adjusted is not None and adjusted["remaining_s"] > 1.0

    # Wait for run completion.
    end_deadline = time.monotonic() + 10.0
    watched = {}
    while time.monotonic() < end_deadline:
        watched = watch_async_step({"run_id": run_id, "offset": 0, "mode": "poll"})
        if watched["status"] in {"succeeded", "failed", "cancelled"}:
            break
        time.sleep(0.01)
    assert watched["status"] == "succeeded"
    proj_text = "".join(
        e["payload"].get("text", "") for e in watched["events"] if e["type"] == "projection_delta"
    )
    assert "exit=0" in proj_text
    assert "user-doubled-ok" in proj_text


def test_user_lane_async_step_already_timed_out_intact(tmp_path, monkeypatch):
    from toas.runtime import shell_time_limit

    orig_cls = shell_time_limit.LiveShellTimeLimit

    class _FastClockLimit(orig_cls):
        def __init__(self, *, timeout_s, is_cancelled_fn=None, clock=None):
            super().__init__(
                timeout_s=timeout_s,
                is_cancelled_fn=is_cancelled_fn,
                clock=clock or (lambda: time.monotonic() * 10.0),
            )

    monkeypatch.setattr(shell_time_limit, "LiveShellTimeLimit", _FastClockLimit)
    monkeypatch.setattr(shell_time_limit, "_WAIT_POLL_SLICE_S", 0.01)

    runtime = build_request_handler_runtime(cli_module=cli)
    py = sys.executable.replace("\\", "/")

    # 2) USER fenced shell block that times out -> time_limit reports already_timed_out & leaves result intact.
    run2_dir = tmp_path / "run2"
    run2_dir.mkdir()
    session2 = run2_dir / "session.md"
    session2.write_text(
        f'## TOAS:USER\n\n```sh exec timeout_s=1\n"{py}" -c "import time; time.sleep(5)"\n```\n',
        encoding="utf-8",
    )
    started2 = runtime.handle_request(
        {
            "protocol_version": 1,
            "request_id": "req-user-timeout-start",
            "op": "step_async",
            "payload": {"workdir": str(run2_dir), "session": str(session2)},
        }
    )
    assert started2["ok"] is True
    run_id2 = started2["payload"]["run_id"]

    end_deadline = time.monotonic() + 10.0
    watched2 = {}
    while time.monotonic() < end_deadline:
        watched2 = watch_async_step({"run_id": run_id2, "offset": 0, "mode": "poll"})
        if watched2["status"] in {"succeeded", "failed", "cancelled"}:
            break
        time.sleep(0.01)
    before_proj = "".join(
        e["payload"].get("text", "") for e in watched2["events"] if e["type"] == "projection_delta"
    )
    assert "timed out after 1s" in before_proj

    after_to = runtime.handle_request(
        {
            "protocol_version": 1,
            "request_id": "req-user-after-timeout",
            "op": "time_limit",
            "payload": {"run_id": run_id2, "action": "remove", "workdir": str(run2_dir)},
        }
    )
    assert after_to["ok"] is True
    assert after_to["payload"]["outcome"] == "already_timed_out"
    watched2_after = watch_async_step({"run_id": run_id2, "offset": 0, "mode": "poll"})
    assert watched2_after["status"] == watched2["status"]
    assert watched2_after["events"] == watched2["events"]
