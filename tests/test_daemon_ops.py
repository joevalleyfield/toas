import os
import sys
from pathlib import Path

import pytest

from toas.runtime.request_ops import handle_default_op, request_workdir, run_op_capture_stdout


class _CliStub:
    @staticmethod
    def run_step():
        return None

    @staticmethod
    def run_history(limit: int, source_tokens=None, anchor_id=None):
        return None

    @staticmethod
    def run_heads(source_tokens=None):
        return None

    @staticmethod
    def run_prompts(prefix=None):
        return None

    @staticmethod
    def run_transcript(head_id=None, source_tokens=None, **kwargs):
        return None

    @staticmethod
    def run_llm_input(head_id=None, source_tokens=None):
        return None

    @staticmethod
    def run_session_continue(
        *,
        predecessor_path=None,
        accepted_name=None,
        ignore_preceding_graph=False,
        exclude_tail=False,
    ):
        return None

    @staticmethod
    def run_skill(name):
        return None

    @staticmethod
    def run_skills(filter_text=None):
        return None


def test_run_op_capture_stdout_step_and_history():
    calls = []

    def _capture(fn, *args, **kwargs):
        calls.append((fn.__name__, args, kwargs))
        return "ok\n"

    out = run_op_capture_stdout("step", {}, cli_module=_CliStub, capture_stdout=_capture)
    assert out == "ok\n"
    out = run_op_capture_stdout(
        "step", {"max_turns": 4}, cli_module=_CliStub, capture_stdout=_capture
    )
    assert out == "ok\n"
    run_op_capture_stdout(
        "step",
        {"session": "b.md", "host_session_path": "a.md", "max_turns": 2},
        cli_module=_CliStub,
        capture_stdout=_capture,
    )
    out = run_op_capture_stdout(
        "history", {"limit": 3}, cli_module=_CliStub, capture_stdout=_capture
    )
    assert out == "ok\n"
    out = run_op_capture_stdout(
        "history",
        {"limit": 3, "source_tokens": ["segments", "hot"], "anchor_id": "hot:n2"},
        cli_module=_CliStub,
        capture_stdout=_capture,
    )
    assert out == "ok\n"
    assert calls == [
        ("run_step", (), {}),
        ("run_step", (), {"max_turns": 4}),
        ("run_step", (), {"session_path": "b.md", "max_turns": 2}),
        ("run_history", (3,), {}),
        ("run_history", (3,), {"source_tokens": ["segments", "hot"], "anchor_id": "hot:n2"}),
    ]


def test_run_op_capture_stdout_unknown_op_raises():
    with pytest.raises(KeyError):
        run_op_capture_stdout("bogus", {}, cli_module=_CliStub, capture_stdout=lambda *_: "")


@pytest.mark.parametrize(
    ("op", "payload", "expected"),
    [
        ("heads", {}, ("run_heads", ())),
        (
            "heads",
            {"source_tokens": ["segments", "hot"]},
            ("run_heads", (), {"source_tokens": ["segments", "hot"]}),
        ),
        ("prompts", {"prefix": "rpc"}, ("run_prompts", ("rpc",))),
        (
            "transcript",
            {"head_id": "n2", "source_tokens": ["segments", "hot"]},
            ("run_transcript", ("n2",), {"source_tokens": ["segments", "hot"]}),
        ),
        (
            "transcript",
            {
                "head_id": "n2",
                "source_tokens": ["segments", "hot"],
                "snapshots": "key",
                "diffs": "step",
                "projection": "milestones",
                "record": True,
            },
            (
                "run_transcript",
                ("n2",),
                {
                    "source_tokens": ["segments", "hot"],
                    "snapshots": "key",
                    "diffs": "step",
                    "projection": "milestones",
                    "record": True,
                },
            ),
        ),
        (
            "llm_input",
            {"head_id": "n3", "source_tokens": ["segments", "hot"]},
            ("run_llm_input", ("n3",), {"source_tokens": ["segments", "hot"], "envelope": False}),
        ),
        (
            "session_continue",
            {
                "session": ".toas/session.md",
                "accepted_name": "next",
                "handoff_id": "n4",
                "ignore_preceding_graph": True,
                "exclude_tail": True,
            },
            (
                "run_session_continue",
                (),
                {
                    "predecessor_path": ".toas/session.md",
                    "accepted_name": "next",
                    "handoff_id": "n4",
                    "ignore_preceding_graph": True,
                    "exclude_tail": True,
                },
            ),
        ),
        (
            "skill",
            {"name": "record-task"},
            ("run_skill", ("record-task",)),
        ),
        (
            "skills",
            {"filter": "record"},
            ("run_skills", ("record",)),
        ),
    ],
)
def test_run_op_capture_stdout_other_supported_ops(op, payload, expected):
    calls = []

    def _capture(fn, *args, **kwargs):
        call = (fn.__name__, args, kwargs) if kwargs else (fn.__name__, args)
        calls.append(call)
        return "ok\n"

    out = run_op_capture_stdout(op, payload, cli_module=_CliStub, capture_stdout=_capture)
    assert out == "ok\n"
    assert calls == [expected]


def test_request_workdir_switches_and_restores(tmp_path, monkeypatch):
    original = Path.cwd().resolve()
    monkeypatch.delenv("TOAS_RPC_MODE", raising=False)
    with request_workdir({"workdir": str(tmp_path)}):
        assert Path.cwd().resolve() == tmp_path.resolve()
        assert os.environ.get("TOAS_RPC_MODE") == "off"
    assert Path.cwd().resolve() == original
    assert "TOAS_RPC_MODE" not in os.environ

    monkeypatch.setenv("TOAS_RPC_MODE", "on")
    with request_workdir({"workdir": str(tmp_path)}):
        assert os.environ.get("TOAS_RPC_MODE") == "off"
    assert os.environ.get("TOAS_RPC_MODE") == "on"


def test_request_workdir_invalid_path_raises():
    with pytest.raises(RuntimeError, match="invalid workdir"):
        with request_workdir(
            {"workdir": "/definitely/not/a/real/path"},
        ):
            pass


def test_request_workdir_normalizes_msys_path_on_windows(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    drive = tmp_path.drive.strip(":")
    if drive:
        target = tmp_path / "repo"
        msys_path = f"/{drive}{tmp_path.as_posix()[2:]}/repo"
    else:
        target = tmp_path / "c:" / "repo"
        msys_path = "/c/repo"
    target.mkdir(parents=True)

    with request_workdir({"workdir": msys_path}):
        assert Path.cwd().resolve() == target.resolve()

    assert Path.cwd().resolve() == tmp_path.resolve()


def test_handle_default_op_logs_stdout_len(caplog):
    import logging

    def _run(_op, _payload):
        return "abc"

    with caplog.at_level(logging.DEBUG, logger="toas.runtime.request_ops"):
        out = handle_default_op(
            {},
            op="step",
            run_op_capture_stdout_fn=_run,
        )
    assert out == {"stdout": "abc"}
    assert any("step" in r.message and "3" in r.message for r in caplog.records)


def test_request_workdir_tracks_holder_and_notifies_waiters(tmp_path):
    import threading

    from toas.runtime.request_ops import ProcessSlotHolder, current_process_slot_holder

    assert current_process_slot_holder() is None
    entered = threading.Event()
    release = threading.Event()
    waited_on: list[ProcessSlotHolder | None] = []

    def _holder():
        with request_workdir(
            {"workdir": str(tmp_path)},
            owner=ProcessSlotHolder(
                run_id="r-hold", session_path=".toas/a.md", workdir=str(tmp_path), op="step_async"
            ),
        ):
            assert current_process_slot_holder() is not None
            assert current_process_slot_holder().run_id == "r-hold"
            entered.set()
            assert release.wait(3.0)

    t = threading.Thread(target=_holder)
    t.start()
    try:
        assert entered.wait(3.0)

        def _waiter():
            with request_workdir(
                {"workdir": str(tmp_path)},
                on_wait=lambda h: waited_on.append(h),
                owner=ProcessSlotHolder(
                    run_id="r-wait",
                    session_path=".toas/b.md",
                    workdir=str(tmp_path),
                    op="step_async",
                ),
            ):
                pass

        wt = threading.Thread(target=_waiter)
        wt.start()
        import time

        deadline = time.monotonic() + 3.0
        while not waited_on and time.monotonic() < deadline:
            time.sleep(0.005)
        assert len(waited_on) == 1
        assert waited_on[0] is not None and waited_on[0].run_id == "r-hold"
    finally:
        release.set()
        t.join(3.0)
    wt.join(3.0)
    assert current_process_slot_holder() is None
