import logging
import re
import sys
import threading
from io import StringIO

import pytest

import toas.runtime.step_generation_runtime as sgr
from toas.llm import PromptProgress
from toas.runtime import async_step_runtime_worker as dar
from toas.runtime.async_activity_store_api import AsyncRun, stream_read_async_step
from toas.runtime.model_invocation_contracts import GenerationCompletion


def test_emit_tool_events_from_line_emits_prompt_progress():
    run = AsyncRun(run_id="r1", workdir="/tmp", process=None)
    run.stream_prompt_progress_enabled = True
    dar.emit_tool_events_from_line(
        run,
        "prompt 10/20 (50%) | cache=9 | t=7ms\n",
        prompt_progress_line_re=re.compile(
            r"^prompt\s+(\d+)\s*/\s*(\d+)(?:\s*\([^)]+\))?(?:\s*\|\s*cache=(\d+))?(?:\s*\|\s*t=(\d+)ms)?$"
        ),
        tool_status_line_re=re.compile(r"^\[(OK|ERROR)\]\s+([a-zA-Z0-9_]+):"),
    )
    assert run.events[0]["type"] == "prompt_progress"
    assert run.events[0]["payload"] == {"processed": 10, "total": 20, "cache": 9, "time_ms": 7}
    assert run.events[0]["lane"] == "llm_prompt_progress"
    assert run.events[0]["phase"] == "delta"


def test_debug_log_emits_when_debug_enabled(caplog):
    with caplog.at_level(logging.DEBUG, logger="toas.runtime.async_step_runtime_worker"):
        dar._debug_log({"kind": "demo", "value": object()})

    assert any('"kind": "demo"' in record.message for record in caplog.records)


def test_emit_tool_events_from_line_skips_prompt_progress_when_disabled():
    run = AsyncRun(run_id="r1", workdir="/tmp", process=None)
    run.stream_prompt_progress_enabled = False
    dar.emit_tool_events_from_line(
        run,
        "prompt 10/20 (50%) | cache=9 | t=7ms\n",
        prompt_progress_line_re=re.compile(
            r"^prompt\s+(\d+)\s*/\s*(\d+)(?:\s*\([^)]+\))?(?:\s*\|\s*cache=(\d+))?(?:\s*\|\s*t=(\d+)ms)?$"
        ),
        tool_status_line_re=re.compile(r"^\[(OK|ERROR)\]\s+([a-zA-Z0-9_]+):"),
    )
    assert run.events == []


def test_emit_tool_events_from_line_marks_error_tool_done():
    run = AsyncRun(run_id="r1", workdir="/tmp", process=None)

    dar.emit_tool_events_from_line(
        run,
        "[ERROR] shell: failed\n",
        prompt_progress_line_re=re.compile(r"^prompt"),
        tool_status_line_re=re.compile(r"^\[(OK|ERROR)\]\s+([a-zA-Z0-9_]+):"),
    )

    assert run.events[0]["type"] == "tool_done"
    assert run.events[0]["payload"] == {"operation": "shell", "ok": False, "status": "error"}


def test_raise_if_cancel_requested_raises_broken_pipe():
    run = AsyncRun(run_id="r1", workdir="/tmp", process=None)
    run.cancel_requested = True

    with pytest.raises(dar._RunCancelledBrokenPipe):
        dar._raise_if_cancel_requested(run)


def test_stream_process_output_emits_tool_events_without_raw_llm_delta():
    class _DummyStream:
        def __init__(self):
            self.chunks = ["hé", "llo\n[OK] shell: ok\n", ""]

        def readline(self):
            return self.chunks.pop(0)

        def close(self):
            return None

    class _DummyProc:
        def __init__(self):
            self.stdout = _DummyStream()

    run = AsyncRun(run_id="r1", workdir="/tmp", process=_DummyProc())  # type: ignore[arg-type]
    seen_lines = []
    dar.stream_process_output(
        run, emit_tool_events_from_line_fn=lambda _run, line: seen_lines.append(line)
    )
    assert seen_lines == ["héllo\n", "[OK] shell: ok\n"]
    assert run.output_watermark.chars == len("héllo\n[OK] shell: ok\n")
    assert run.output_watermark.utf8_bytes == len("héllo\n[OK] shell: ok\n".encode())
    assert not any(e["type"] == "llm_delta" for e in run.events)


def test_stream_process_output_emits_explicit_tool_progress_for_result_marker():
    class _DummyStream:
        def __init__(self):
            self.chunks = ["## RESULT\n", "line one\n", "[OK] shell: ok\n", ""]

        def readline(self):
            return self.chunks.pop(0)

        def close(self):
            return None

    class _DummyProc:
        def __init__(self):
            self.stdout = _DummyStream()

    run = AsyncRun(run_id="r1", workdir="/tmp", process=_DummyProc())  # type: ignore[arg-type]
    dar.stream_process_output(
        run,
        emit_tool_events_from_line_fn=lambda _run, line: dar.emit_tool_events_from_line(
            _run,
            line,
            prompt_progress_line_re=re.compile(
                r"^prompt\s+(\d+)\s*/\s*(\d+)(?:\s*\([^)]+\))?(?:\s*\|\s*cache=(\d+))?(?:\s*\|\s*t=(\d+)ms)?$"
            ),
            tool_status_line_re=re.compile(r"^\[(OK|ERROR)\]\s+([a-zA-Z0-9_]+):"),
        ),
    )
    assert not any(e["type"] == "llm_delta" for e in run.events)
    assert any(
        e["type"] == "tool_progress" and e["payload"].get("stage") == "result_block"
        for e in run.events
    )
    # Tool text deltas may be buffered/coalesced and are no longer guaranteed
    # to emit as one event per source line in this path.
    assert any(
        e["type"] == "tool_done" and e["payload"].get("operation") == "shell" for e in run.events
    )


def test_stream_process_output_no_stdout_is_noop():
    class _DummyProc:
        stdout = None

    run = AsyncRun(run_id="r1", workdir="/tmp", process=_DummyProc())  # type: ignore[arg-type]
    dar.stream_process_output(run, emit_tool_events_from_line_fn=lambda *_a, **_k: None)
    assert run.output_watermark.chars == run.output_watermark.utf8_bytes == 0


def test_stream_process_output_emits_pending_line_without_newline():
    class _DummyStream:
        def __init__(self):
            self.chunks = ["partial", ""]

        def readline(self):
            return self.chunks.pop(0)

        def close(self):
            return None

    class _DummyProc:
        def __init__(self):
            self.stdout = _DummyStream()

    seen_lines = []
    run = AsyncRun(run_id="r1", workdir="/tmp", process=_DummyProc())  # type: ignore[arg-type]
    dar.stream_process_output(
        run, emit_tool_events_from_line_fn=lambda _run, line: seen_lines.append(line)
    )
    assert seen_lines == ["partial"]
    assert run.output_watermark.chars == run.output_watermark.utf8_bytes == 7


def test_stream_process_output_ignores_pending_when_terminal_already_emitted():
    class _DummyStream:
        def __init__(self):
            self.chunks = ["partial", ""]

        def readline(self):
            return self.chunks.pop(0)

        def close(self):
            return None

    class _DummyProc:
        def __init__(self):
            self.stdout = _DummyStream()

    seen_lines = []
    run = AsyncRun(run_id="r1", workdir="/tmp", process=_DummyProc())  # type: ignore[arg-type]
    run.terminal_event_emitted = True
    dar.stream_process_output(
        run, emit_tool_events_from_line_fn=lambda _run, line: seen_lines.append(line)
    )
    assert seen_lines == []


def test_stream_process_output_close_error_is_swallowed():
    class _DummyStream:
        def __init__(self):
            self.chunks = [""]

        def readline(self):
            return self.chunks.pop(0)

        def close(self):
            raise OSError("close fail")

    class _DummyProc:
        def __init__(self):
            self.stdout = _DummyStream()

    run = AsyncRun(run_id="r1", workdir="/tmp", process=_DummyProc())  # type: ignore[arg-type]
    dar.stream_process_output(run, emit_tool_events_from_line_fn=lambda *_a, **_k: None)


def test_wait_for_process_failed_emits_error_and_terminal():
    class _Proc:
        def wait(self):
            return 3

    writes = []
    run = AsyncRun(run_id="r1", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    dar.wait_for_process(run, write_run_event_fn=lambda *args: writes.append(args))
    assert run.status == "failed"
    assert any(e["type"] == "error" for e in run.events)
    assert any(e["type"] == "run_done" for e in run.events)
    assert any(
        e["type"] == "error" and e.get("lane") == "run" and e.get("phase") == "end"
        for e in run.events
    )
    assert any(
        e["type"] == "run_done" and e.get("lane") == "run" and e.get("phase") == "end"
        for e in run.events
    )
    assert writes


@pytest.mark.parametrize("cancelled", [False, True])
def test_partial_subprocess_output_survives_terminal_reads(cancelled):
    class Process:
        stdout = StringIO("hé🙂")

        def wait(self):
            return 3

    run = AsyncRun(run_id="partial", workdir="/tmp", process=Process())  # type: ignore[arg-type]
    run.cancel_requested = cancelled
    dar.stream_process_output(
        run,
        emit_tool_events_from_line_fn=lambda current, line: dar.emit_tool_events_from_line(
            current,
            line,
            prompt_progress_line_re=re.compile("^prompt"),
            tool_status_line_re=re.compile("^status"),
        ),
    )
    dar.wait_for_process(run, write_run_event_fn=lambda *_args: None)
    prefix = stream_read_async_step(run=run, mode="poll", since_seq=0, initial_event_seq=1)
    assert prefix["status"] == "running" and prefix["err"] is None
    assert prefix["events"][0]["payload"]["text"] == "hé🙂"
    tail = stream_read_async_step(run=run, mode="follow", since_seq=prefix["next_seq"])
    assert tail["status"] == ("cancelled" if cancelled else "failed")
    assert tail["err"] == (None if cancelled else "step exited with code 3")
    assert tail["events"][-1]["type"] == "run_done"
    assert prefix["events"] + tail["events"] == run.events
    for view in (prefix, tail):
        assert "out" not in view
        assert view["next_offset"] == 3
        assert view["health"]["output_bytes"] == 7


def test_run_in_process_worker_converts_system_exit_into_failed_terminal_run(tmp_path):
    writes = []
    run = AsyncRun(run_id="r-system-exit", workdir=str(tmp_path), process=None)

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda *_a, **_k: None,
        write_run_event_fn=lambda *args: writes.append(args),
        runtime_step_fn=lambda: (_ for _ in ()).throw(
            SystemExit("forced llm failure for surfacing test")
        ),
        process_state_lock=threading.Lock(),
    )

    assert run.status == "failed"
    assert "forced llm failure for surfacing test" in (run.error or "")
    assert any(e["type"] == "error" for e in run.events)
    assert any(e["type"] == "run_done" for e in run.events)
    assert writes


def test_wait_for_process_reader_join_is_called():
    class _Proc:
        def wait(self):
            return 0

    joined = {"ok": False}
    run = AsyncRun(run_id="r1", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    run.reader_thread = type(
        "R", (), {"join": lambda self, timeout: joined.__setitem__("ok", timeout == 1.0)}
    )()
    dar.wait_for_process(run, write_run_event_fn=lambda *_a: None)
    assert joined["ok"] is True


def test_wait_for_process_marks_cancelled_after_successful_wait_when_cancel_requested():
    class _Proc:
        def wait(self):
            return 0

    run = AsyncRun(run_id="r1", workdir="/tmp", process=_Proc())  # type: ignore[arg-type]
    run.cancel_requested = True

    dar.wait_for_process(run, write_run_event_fn=lambda *_a: None)

    assert run.status == "cancelled"
    assert run.returncode == 0


def test_start_async_step_builds_stream_env(monkeypatch, tmp_path):
    monkeypatch.setattr(
        dar.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})()
    )
    out = dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: True,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )
    assert out["status"] == "running"
    assert out["stream_policy"]["thinking"] is True
    assert out["stream_policy"]["prompt_progress"] is False
    assert out["run_mode"] == "cold_asyncio"


def test_run_in_process_worker_does_not_parse_stdout_as_tool_stream(tmp_path):
    run = AsyncRun(run_id="r2", workdir=str(tmp_path), process=None)
    seen = {"lines": [], "writes": []}

    def _emit_line(_run, line):
        seen["lines"].append(line)

    def _write(*args):
        seen["writes"].append(args)

    def _cli():
        print("partial", end="")
        run.terminal_event_emitted = True
        print("ignored")

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=_emit_line,
        write_run_event_fn=_write,
        runtime_step_fn=_cli,
        process_state_lock=threading.Lock(),
    )
    assert run.status == "succeeded"
    assert run.returncode == 0
    assert run.output_watermark.chars == run.output_watermark.utf8_bytes == 0
    assert seen["lines"] == []
    assert seen["writes"]


def test_run_in_process_worker_does_not_emit_assistant_projection_stdout_as_tool_progress(tmp_path):
    run = AsyncRun(run_id="r2b", workdir=str(tmp_path), process=None)

    def _cli() -> None:
        print("## TOAS:ASSISTANT\n\nanswer")

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda *_a, **_k: None,
        write_run_event_fn=lambda *_a, **_k: None,
        runtime_step_fn=_cli,
        process_state_lock=threading.Lock(),
    )

    assert run.status == "succeeded"
    assert not any(e["type"] == "tool_progress" for e in run.events)


def test_run_in_process_worker_preserves_typed_cancellation(tmp_path):
    run = AsyncRun(run_id="typed-cancel", workdir=str(tmp_path), process=None)
    run.cancel_requested = True
    run.status = "cancelled"
    writes = []
    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda *_a, **_k: None,
        write_run_event_fn=lambda *args: writes.append(args),
        runtime_step_fn=lambda: (_ for _ in ()).throw(
            dar._RunCancelledBrokenPipe("run cancelled by user")
        ),
        process_state_lock=threading.Lock(),
    )
    assert run.status == "cancelled"
    assert run.returncode == 130
    assert not any(event["type"] == "error" for event in run.events)
    done = [event for event in run.events if event["type"] == "run_done"]
    assert len(done) == 1
    assert done[0]["payload"]["status"] == "cancelled"
    assert writes


def test_run_in_process_worker_exception_path_and_restore_failure(monkeypatch, tmp_path):
    run = AsyncRun(run_id="r3", workdir=str(tmp_path), process=None)
    writes = []
    real_chdir = dar.os.chdir
    calls = {"n": 0}

    def _chdir(path):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("restore failed")
        return real_chdir(path)

    monkeypatch.setattr(dar.os, "chdir", _chdir)

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda *_a, **_k: None,
        write_run_event_fn=lambda *args: writes.append(args),
        runtime_step_fn=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        process_state_lock=threading.Lock(),
    )
    assert run.status == "failed"
    assert run.returncode == 1
    assert isinstance(run.error, str)
    assert "boom" in run.error
    assert "Traceback" in run.error
    assert any(e["type"] == "error" for e in run.events)
    assert any(e["type"] == "run_done" for e in run.events)
    assert writes


def test_start_async_step_uses_stream_fallback_on_discovery_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        dar.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})()
    )

    def _import(name):
        if name == "toas.step":
            return type("M", (), {})()
        if name == "toas.config":

            class _Cfg:
                @staticmethod
                def config_from_discovered_paths(**_kwargs):
                    raise RuntimeError("fail")

            return _Cfg
        if name == "toas.graph":
            return type("G", (), {})()
        if name == "toas.operator_api":
            return type("C", (), {"step_once": staticmethod(lambda **_kwargs: None)})()
        raise AssertionError(name)

    monkeypatch.setattr(dar.importlib, "import_module", _import)
    out = dar.start_async_step(
        {"workdir": str(tmp_path), "session_path": ".toas/session.md"},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )
    assert out["status"] == "running"


def test_start_async_step_uses_shared_asyncio_runtime_policy(monkeypatch, tmp_path):
    calls = {"n": 0}

    def _policy():
        calls["n"] += 1
        return False

    monkeypatch.setattr(dar, "asyncio_runtime_enabled", _policy)
    monkeypatch.setattr(
        dar.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})()
    )


def test_start_async_step_callback_path_emits_reasoning_answer_and_prompt_progress(
    monkeypatch, tmp_path
):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    cli_mod = types.SimpleNamespace()

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_llm_prompt_progress(
            types.SimpleNamespace(total=2, processed=1, cache=0, time_ms=3)
        )
        options.callbacks.on_llm_reasoning_delta("think-1")
        options.callbacks.on_llm_answer_delta("answer-1")

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: True,
        prompt_progress_stream_enabled_fn=lambda _wd: True,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )
    run = created["run"]
    kinds = [(e["type"], e.get("lane"), e.get("phase")) for e in run.events]
    assert ("prompt_progress", "llm_prompt_progress", "delta") in kinds
    assert ("llm_reasoning", "llm_reasoning", "delta") in kinds
    assert ("llm_delta", "llm_answer", "delta") in kinds
    prompt_progress_events = [e for e in run.events if e["type"] == "prompt_progress"]
    assert prompt_progress_events[0]["payload"] == {
        "processed": 1,
        "total": 2,
        "cache": 0,
        "time_ms": 3,
    }


def test_start_async_step_projection_callback_emits_internal_seed_projection(monkeypatch, tmp_path):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    cli_mod = types.SimpleNamespace()
    seed_projection = "## TOAS:SYSTEM\n\nbootstrap\n\n## TOAS:USER\n\n"

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_projection_delta(seed_projection)

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    run = created["run"]
    projection_events = [
        e
        for e in run.events
        if e["type"] == "projection_delta"
        and e.get("lane") == "projection"
        and e.get("payload", {}).get("projection", {}).get("source") == "runtime_step"
    ]
    assert projection_events
    assert projection_events[0]["payload"]["text"] == seed_projection
    assert any(e["type"] == "projection_done" and e.get("lane") == "projection" for e in run.events)
    assert any(e["type"] == "run_done" and e.get("lane") == "run" for e in run.events)


def test_start_async_step_does_not_finalize_while_projection_callback_is_pending(
    monkeypatch, tmp_path
):
    projection_ready = threading.Event()
    release_projection = threading.Event()
    result_persisted = threading.Event()
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    projection_text = "## TOAS:USER\n\n## RESULT\n\n[OK] shell: exit=0\nstdout:\n3 sample.txt\n\n"

    def _step_once(*, options, **_kwargs):
        # Model the real ordering: the durable result exists before rendering
        # invokes the runtime projection callback.
        result_persisted.set()
        projection_ready.set()
        assert release_projection.wait(timeout=2)
        options.callbacks.on_projection_delta(projection_text)

    cli_mod = types.SimpleNamespace(step_once=_step_once)
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    assert result_persisted.wait(timeout=2)
    assert projection_ready.wait(timeout=2)
    run = created["run"]
    with run.lock:
        assert run.status == "running"
        assert run.terminal_event_emitted is False
        assert not any(event["type"] == "run_done" for event in run.events)

    release_projection.set()
    run.reader_thread.join(timeout=2)
    assert run.reader_thread.is_alive() is False

    event_types = [event["type"] for event in run.events]
    assert "projection_delta" in event_types
    assert "projection_done" in event_types
    assert "run_done" in event_types
    assert (
        event_types.index("projection_delta")
        < event_types.index("projection_done")
        < event_types.index("run_done")
    )
    projection_event = next(event for event in run.events if event["type"] == "projection_delta")
    assert projection_event["payload"]["text"] == projection_text


def test_projection_emission_is_rejected_when_terminal_state_overtakes_persisted_result():
    run = AsyncRun(run_id="projection-terminal-race", workdir="/tmp", process=None)
    result_persisted = threading.Event()
    allow_projection = threading.Event()
    projection_attempted = threading.Event()
    projection_text = "## TOAS:USER\n\n## RESULT\n\n[OK] shell: exit=0\nstdout:\n3 sample.txt\n\n"

    def _finish_projection() -> None:
        result_persisted.set()
        assert allow_projection.wait(timeout=2)
        projection_attempted.set()
        dar._emit_projection_delta_event(run, projection_text)

    producer = threading.Thread(target=_finish_projection)
    producer.start()
    assert result_persisted.wait(timeout=2)

    with run.lock:
        run.status = "succeeded"
        dar.finalize_terminal_state(run, write_run_event_fn=lambda *_args: None)

    allow_projection.set()
    producer.join(timeout=2)
    assert producer.is_alive() is False
    assert projection_attempted.is_set()

    event_types = [event["type"] for event in run.events]
    assert event_types == ["run_done"]
    assert run.terminal_event_emitted is True


def test_watch_timeouts_do_not_terminalize_run_stalled_after_tool_result_persistence(
    monkeypatch, tmp_path
):
    import types

    import toas.graph as real_graph
    import toas.runtime.async_activity_store_impl as store
    from toas.runtime.tool_stream_context import emit_tool_done, emit_tool_progress_text

    persistence_stalled = threading.Event()
    release_persistence = threading.Event()
    created = {}
    real_create = dar.create_and_register_run
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    projection_text = "## TOAS:USER\n\n## RESULT\n\n[OK] shell: exit=0\nstdout:\nhi mom\n\n"

    def _step_once(*, options, **_kwargs):
        assert emit_tool_progress_text("hi mom\n") is True
        assert emit_tool_done(operation="shell", ok=True) is True
        real_graph.append_nodes(
            str(events_path),
            [
                {
                    "kind": "tool_result",
                    "related_to": "n1",
                    "payload": {"ok": True, "stdout": "hi mom\n", "content": "hi mom\n"},
                }
            ],
        )
        persistence_stalled.set()
        assert release_persistence.wait(timeout=2)
        options.callbacks.on_projection_delta(projection_text)

    cli_mod = types.SimpleNamespace(step_once=_step_once)
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    assert persistence_stalled.wait(timeout=2)
    run = created["run"]
    initial = store.watch_async_step(
        {"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0}
    )
    assert initial["status"] == "running"
    assert [event["type"] for event in initial["events"]] == [
        "syncing",
        "tool_progress",
        "tool_done",
    ]
    assert '"kind": "tool_result"' in events_path.read_text(encoding="utf-8")

    for _ in range(3):
        timed_out = store.watch_async_step(
            {
                "run_id": run.run_id,
                "mode": "follow",
                "offset": initial["next_offset"],
                "since_seq": initial["next_seq"],
                "timeout_s": 0.02,
            }
        )
        assert timed_out["status"] == "running"
        assert timed_out.get("events", []) == []
        assert run.terminal_event_emitted is False

    release_persistence.set()
    run.reader_thread.join(timeout=2)
    assert run.reader_thread.is_alive() is False

    final = store.watch_async_step(
        {"run_id": run.run_id, "mode": "poll", "offset": 0, "since_seq": 0}
    )
    event_types = [event["type"] for event in final["events"]]
    assert final["status"] == "succeeded"
    assert event_types == [
        "syncing",
        "tool_progress",
        "tool_done",
        "projection_delta",
        "projection_done",
        "run_done",
    ]
    assert final["events"][3]["payload"]["text"] == projection_text


def _completion(content, *, reasoning=None, origin="answer"):
    return GenerationCompletion(
        content=content,
        reasoning_content=reasoning,
        content_origin=origin,
        attempt=1,
        max_attempts=1,
    )


def test_reconcile_typed_completion_emits_unstreamed_answer():
    run = AsyncRun(run_id="r-complete", workdir="/tmp", process=None)

    dar._reconcile_typed_completion(run, _completion("answer"))

    assert run.llm_answer_bytes == len("answer")
    assert [event["payload"]["text"] for event in run.events] == ["answer"]


def test_reconcile_typed_completion_emits_only_missing_answer_suffix():
    run = AsyncRun(run_id="r-suffix", workdir="/tmp", process=None)
    with run.lock:
        dar._emit_answer_text(run, "answer")

    dar._reconcile_typed_completion(run, _completion("answer plus"))

    assert [event["payload"]["text"] for event in run.events] == ["answer", " plus"]


def test_reconcile_typed_completion_fails_closed_on_divergent_answer():
    run = AsyncRun(run_id="r-diverge", workdir="/tmp", process=None)
    with run.lock:
        dar._emit_answer_text(run, "first attempt")

    with pytest.raises(RuntimeError, match="diverges from streamed answer"):
        dar._reconcile_typed_completion(run, _completion("second attempt"))


def test_reconcile_typed_completion_scopes_accumulators_per_turn():
    run = AsyncRun(run_id="r-multi-turn", workdir="/tmp", process=None)
    with run.lock:
        dar._emit_answer_text(run, "turn one answer")

    dar._reconcile_typed_completion(run, _completion("turn one answer"))
    assert run.meta["answer_text_parts"] == []

    # Subsequent turn streams its own answer and reconciles cleanly without false divergence
    with run.lock:
        dar._emit_answer_text(run, "turn two answer")

    dar._reconcile_typed_completion(run, _completion("turn two answer"))
    assert run.meta["answer_text_parts"] == []
    assert [event["payload"]["text"] for event in run.events if event["type"] == "llm_delta"] == [
        "turn one answer",
        "turn two answer",
    ]


def test_reconcile_typed_reasoning_uses_typed_user_command_to_trim_tail():
    run = AsyncRun(run_id="r-reasoning", workdir="/tmp", process=None)
    dar._reconcile_typed_completion(
        run,
        _completion(
            "I will inspect the cwd.\n$ pwd",
            reasoning="I will inspect the cwd.\n$ pwd",
            origin="reasoning_fallback",
        ),
    )

    dar._reconcile_typed_projection_nodes(run, [{"role": "user", "content": "$ pwd"}])

    assert [event["payload"]["text"] for event in run.events] == ["I will inspect the cwd."]
    assert "typed reasoning" in run.meta["pending_completion_note"]


def test_reconcile_visible_typed_reasoning_does_not_synthesize_answer():
    run = AsyncRun(run_id="r-visible", workdir="/tmp", process=None, stream_thinking_enabled=True)
    run.meta["reasoning_text_parts"] = ["visible reasoning"]
    dar._reconcile_typed_completion(
        run,
        _completion(
            "visible reasoning", reasoning="visible reasoning", origin="reasoning_fallback"
        ),
    )

    dar._reconcile_typed_projection_nodes(
        run, [{"role": "assistant", "content": "visible reasoning"}]
    )

    assert run.meta["allow_reasoning_only_success"] is True
    assert run.meta["suppress_next_assistant_projection"] is True
    assert not any(event["type"] == "llm_delta" for event in run.events)


def test_reconcile_typed_completion_rejects_invalid_completion_state():
    run = AsyncRun(run_id="r-invalid", workdir="/tmp", process=None)
    with pytest.raises(RuntimeError, match="no answer content"):
        dar._reconcile_typed_completion(run, _completion(""))
    with pytest.raises(RuntimeError, match="unknown generation content origin"):
        dar._reconcile_typed_completion(run, _completion("answer", origin="mystery"))
    with pytest.raises(RuntimeError, match="differs from typed reasoning"):
        dar._reconcile_typed_completion(
            run, _completion("answer", reasoning="thought", origin="reasoning_fallback")
        )
    with run.lock:
        dar._emit_answer_text(run, "")
    assert (
        dar._typed_projected_command(
            [{"role": "assistant", "content": "$ pwd"}, {"role": "user", "content": None}]
        )
        is None
    )


def test_reconcile_typed_completion_ignores_late_terminal_completion():
    run = AsyncRun(run_id="r-terminal", workdir="/tmp", process=None, terminal_event_emitted=True)

    dar._reconcile_typed_completion(run, _completion("answer"))

    assert run.events == []


def test_start_async_step_projection_callback_recovers_reasoning_only_answer(monkeypatch, tmp_path):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    cli_mod = types.SimpleNamespace()

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_llm_reasoning_delta("thinking only")
        options.callbacks.on_llm_completion(
            _completion("thinking only", reasoning="thinking only", origin="reasoning_fallback")
        )
        options.callbacks.on_projection_nodes([{"role": "assistant", "content": "thinking only"}])
        options.callbacks.on_projection_delta("## TOAS:ASSISTANT\n\nthinking only\n")

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: True,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    run = created["run"]
    assert run.status == "succeeded"
    llm_deltas = [
        e for e in run.events if e["type"] == "llm_delta" and e.get("lane") == "llm_answer"
    ]
    assert llm_deltas == []
    projection_events = [e for e in run.events if e["type"] == "projection_delta"]
    assert projection_events
    assert projection_events[0]["payload"]["text"] == dar._recovery_note_text(
        visible_reasoning=True
    )
    assert run.meta["allow_reasoning_only_success"] is True
    assert any(
        e["type"] == "llm_done" and e.get("payload", {}).get("status") == "succeeded"
        for e in run.events
    )
    assert not any(
        e["type"] == "error"
        and "missing llm_answer payload" in str(e.get("payload", {}).get("message", ""))
        for e in run.events
    )


def test_start_async_step_projection_callback_preserves_tool_result_with_assistant_marker(
    monkeypatch, tmp_path
):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    projection = (
        "## TOAS:USER\n\n## RESULT\n\n[OK] shell: exit=0\nstdout:\n"
        "```text toas-output kind=stdout source=tool.shell potency=inert\n"
        "## TOAS:ASSISTANT\nold transcript answer\n```\n"
    )
    markers = [{"role": "user", "marker": "## TOAS:USER [alpha *012abcd]", "content": "$ pwd"}]

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_marker_decorations(markers)
        options.callbacks.on_projection_delta(projection)

    cli_mod = types.SimpleNamespace(step_once=_step_once)

    monkeypatch.setattr(
        dar.importlib,
        "import_module",
        lambda name: cli_mod if name == "toas.operator_api" else __import__(name, fromlist=["*"]),
    )

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    run = created["run"]
    assert run.status == "succeeded"
    assert run.llm_answer_bytes == 0
    assert run.meta.get("llm_activity_seen") is not True
    assert not any(event["type"] == "llm_delta" for event in run.events)
    projection_events = [event for event in run.events if event["type"] == "projection_delta"]
    assert [event["payload"]["text"] for event in projection_events] == [projection]
    (marker_event,) = (event for event in run.events if event["type"] == "marker_decorations")
    assert marker_event["payload"] == {"markers": markers}
    assert marker_event["seq"] < projection_events[0]["seq"]


def test_start_async_step_projection_callback_recovers_reasoning_answer_before_projected_command(
    monkeypatch, tmp_path
):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    cli_mod = types.SimpleNamespace()

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_llm_reasoning_delta("I will inspect the cwd.\n$ pwd")
        options.callbacks.on_llm_completion(
            _completion(
                "I will inspect the cwd.\n$ pwd",
                reasoning="I will inspect the cwd.\n$ pwd",
                origin="reasoning_fallback",
            )
        )
        options.callbacks.on_projection_nodes([{"role": "user", "content": "$ pwd"}])
        options.callbacks.on_projection_delta("## TOAS:USER\n\n$ pwd\n")

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: True,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    run = created["run"]
    llm_deltas = [
        e for e in run.events if e["type"] == "llm_delta" and e.get("lane") == "llm_answer"
    ]
    assert llm_deltas == []
    projection_events = [e for e in run.events if e["type"] == "projection_delta"]
    assert projection_events
    assert projection_events[0]["payload"]["text"].startswith("## TOAS:USER\n\n$ pwd\n")
    assert (
        "[WARN] no answer arrived; using already-streamed reasoning as the substantive completion"
        in projection_events[0]["payload"]["text"]
    )
    assert run.meta["allow_reasoning_only_success"] is True


def test_start_async_step_projection_callback_returns_when_recovery_consumes_all_projection(
    monkeypatch, tmp_path
):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    cli_mod = types.SimpleNamespace()

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_llm_reasoning_delta("thinking only")
        options.callbacks.on_llm_completion(
            _completion("thinking only", reasoning="thinking only", origin="reasoning_fallback")
        )
        options.callbacks.on_projection_nodes([{"role": "assistant", "content": "thinking only"}])
        options.callbacks.on_projection_delta("## TOAS:ASSISTANT\n\nthinking only\n")

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: True,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    run = created["run"]
    projection_events = [e for e in run.events if e["type"] == "projection_delta"]
    assert projection_events
    assert projection_events[0]["payload"]["text"] == dar._recovery_note_text(
        visible_reasoning=True
    )
    assert not any(e["type"] == "llm_delta" and e.get("lane") == "llm_answer" for e in run.events)
    assert run.meta["allow_reasoning_only_success"] is True


def test_start_async_step_projection_callback_hidden_command_only_reasoning_preserves_command_projection(
    monkeypatch, tmp_path
):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    cli_mod = types.SimpleNamespace()

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_llm_completion(
            _completion("$ pwd", reasoning="$ pwd", origin="reasoning_fallback")
        )
        options.callbacks.on_projection_nodes([{"role": "user", "content": "$ pwd"}])
        options.callbacks.on_projection_delta("## TOAS:USER\n\n$ pwd\n")

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    run = dar.create_and_register_run(
        run_id="manual-hidden-command",
        workdir=str(tmp_path),
        stream_thinking_enabled=False,
        stream_prompt_progress_enabled=False,
        run_mode="cold",
    )
    run.meta["reasoning_text_parts"] = ["$ pwd"]
    monkeypatch.setattr(dar, "create_and_register_run", lambda **_kwargs: run)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    projection_events = [e for e in run.events if e["type"] == "projection_delta"]
    assert projection_events
    assert projection_events[0]["payload"]["text"].startswith("## TOAS:USER\n\n$ pwd\n")
    assert run.meta["allow_reasoning_only_success"] is True
    assert not any(e["type"] == "llm_delta" and e.get("lane") == "llm_answer" for e in run.events)


def test_start_async_step_projection_callback_emits_canonical_answer_projection(
    monkeypatch, tmp_path
):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_llm_answer_delta("answer")
        options.callbacks.on_llm_completion(_completion("answer"))
        options.callbacks.on_projection_nodes([{"role": "assistant", "content": "answer"}])
        options.callbacks.on_projection_delta("## TOAS:ASSISTANT\n\nanswer\n")

    cli_mod = types.SimpleNamespace(step_once=_step_once)
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    run = created["run"]
    projection_events = [
        e for e in run.events if e["type"] == "projection_delta" and e.get("lane") == "projection"
    ]
    assert len(projection_events) == 1
    assert projection_events[0]["payload"]["text"] == "## TOAS:ASSISTANT\n\nanswer\n"


def test_start_async_step_projection_emits_canonical_projection_on_projection_lane(
    monkeypatch, tmp_path
):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    cli_mod = types.SimpleNamespace()
    assistant_projection = "## TOAS:ASSISTANT\n\n```yaml\noperation: pwd\n```\n\n"

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_llm_answer_delta("```yaml\noperation: pwd\n```")
        options.callbacks.on_projection_nodes(
            [{"role": "assistant", "projection_replaces_answer": True}]
        )
        options.callbacks.on_projection_delta(assistant_projection)

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    run = created["run"]
    assert any(e["type"] == "llm_delta" and e.get("lane") == "llm_answer" for e in run.events)
    projection_events = [
        e
        for e in run.events
        if e["type"] == "projection_delta"
        and e.get("lane") == "projection"
        and e.get("payload", {}).get("projection", {}).get("source") == "runtime_step"
    ]
    assert len(projection_events) == 1
    assert projection_events[0]["payload"]["text"] == assistant_projection
    assert projection_events[0]["payload"]["projection"]["replaces_answer"] is True
    assert run.output_watermark.chars == len(assistant_projection)
    assert run.output_watermark.utf8_bytes == len(assistant_projection.encode())


def test_start_async_step_asyncio_mode_when_flag_enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO", "1")
    monkeypatch.setattr(
        dar.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})()
    )
    out = dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )
    assert out["run_mode"] == "cold_asyncio"


def test_run_in_process_worker_async_bridges_via_to_thread():
    run = AsyncRun(run_id="ra", workdir="/tmp", process=None)
    called = {"to_thread": 0}

    async def _fake_to_thread(fn, *args, **kwargs):
        called["to_thread"] += 1
        return None

    original = dar.asyncio.to_thread
    dar.asyncio.to_thread = _fake_to_thread
    try:
        dar.asyncio.run(
            dar._run_in_process_worker_async(
                run,
                emit_tool_events_from_line_fn=lambda *_a, **_k: None,
                write_run_event_fn=lambda *_a, **_k: None,
                runtime_step_fn=lambda: print("answer"),
                process_state_lock=threading.Lock(),
            )
        )
    finally:
        dar.asyncio.to_thread = original
    assert called["to_thread"] == 1


def test_start_async_step_asyncio_mode_invokes_asyncio_run(monkeypatch, tmp_path):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO", "1")
    called = {"run": 0}

    class _T:
        def __init__(self, target=None, daemon=None):
            self.target = target

        def start(self):
            self.target()

    def _fake_run(coro):
        called["run"] += 1
        coro.close()

    monkeypatch.setattr(dar.threading, "Thread", _T)
    monkeypatch.setattr(dar.asyncio, "run", _fake_run)
    monkeypatch.setattr(
        dar.importlib,
        "import_module",
        lambda name: (
            type("C", (), {"step_once": staticmethod(lambda **_kwargs: None)})()
            if name == "toas.operator_api"
            else __import__(name, fromlist=["*"])
        ),
    )

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )
    assert called["run"] == 1


@pytest.mark.parametrize(
    ("flag_value", "expected_mode"),
    [("off", "cold"), ("1", "cold_asyncio")],
)
def test_start_async_step_protocol_shape_parity_across_runtime_flag(
    monkeypatch, tmp_path, flag_value, expected_mode
):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO", flag_value)
    monkeypatch.setattr(
        dar.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})()
    )
    out = dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )
    assert set(out.keys()) == {"run_id", "status", "run_mode", "stream_policy", "envelope"}
    assert out["status"] == "running"
    assert out["run_mode"] == expected_mode
    assert out["envelope"]["kind"] == "accepted"
    assert out["envelope"]["payload"]["status"] == "running"


def test_start_async_step_sync_mode_invokes_sync_worker(monkeypatch, tmp_path):
    monkeypatch.setenv("TOAS_DAEMON_ASYNCIO", "off")
    called = {"sync": 0}

    class _T:
        def __init__(self, target=None, daemon=None):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(dar.threading, "Thread", _T)
    monkeypatch.setattr(
        dar,
        "_run_in_process_worker",
        lambda *_args, **_kwargs: called.__setitem__("sync", called["sync"] + 1),
    )
    monkeypatch.setattr(
        dar.importlib,
        "import_module",
        lambda name: (
            type("C", (), {"step_once": staticmethod(lambda **_kwargs: None)})()
            if name == "toas.operator_api"
            else __import__(name, fromlist=["*"])
        ),
    )
    out = dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )
    assert out["run_mode"] == "cold"
    assert called["sync"] == 1


def test_run_in_process_worker_emits_terminal_done_without_stream_env_mutation(
    tmp_path, monkeypatch
):
    run = AsyncRun(run_id="r4", workdir=str(tmp_path), process=None)
    writes = []
    stream_env = {
        "TOAS_STREAM_STDOUT": "stdout",
        "TOAS_STREAM_THINKING": "thinking",
        "TOAS_STREAM_PROMPT_PROGRESS": "progress",
        "TOAS_LLM_STREAM_MODE": "disabled",
        "TOAS_DEBUG_PROMPT_PROGRESS": "debug",
        "TOAS_DEBUG_PROMPT_PROGRESS_FILE": "debug.log",
    }
    for key, value in stream_env.items():
        monkeypatch.setenv(key, value)

    seen: dict[str, str | None] = {}

    def _runtime_step() -> None:
        for key in stream_env:
            seen[key] = dar.os.environ.get(key)

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda *_a, **_k: None,
        write_run_event_fn=lambda *args: writes.append(args),
        runtime_step_fn=_runtime_step,
        process_state_lock=threading.Lock(),
    )
    assert run.status == "succeeded"
    assert run.error is None
    assert any(e["type"] == "run_done" for e in run.events)
    assert writes
    assert seen == stream_env
    assert {key: dar.os.environ.get(key) for key in stream_env} == stream_env


def test_run_in_process_worker_leaves_shell_stream_policy_out_of_worker_env(tmp_path, monkeypatch):
    run = AsyncRun(run_id="r4b", workdir=str(tmp_path), process=None)
    seen: dict[str, str | None] = {"value": None}
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "ambient")

    def _cli():
        seen["value"] = dar.os.environ.get("TOAS_STREAM_STDOUT")

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda *_a, **_k: None,
        write_run_event_fn=lambda *_a, **_k: None,
        runtime_step_fn=_cli,
        process_state_lock=threading.Lock(),
    )
    assert seen["value"] == "ambient"
    assert dar.os.environ.get("TOAS_STREAM_STDOUT") == "ambient"


def test_start_async_step_threads_stream_policy_without_stream_env_mutation(monkeypatch, tmp_path):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    monkeypatch.setenv("TOAS_STREAM_THINKING", "1")
    monkeypatch.setenv("TOAS_STREAM_PROMPT_PROGRESS", "1")
    monkeypatch.setenv("TOAS_LLM_STREAM_MODE", "disabled")
    monkeypatch.setenv("TOAS_DEBUG_PROMPT_PROGRESS", "1")
    monkeypatch.setenv("TOAS_DEBUG_PROMPT_PROGRESS_FILE", str(tmp_path / "progress-debug.log"))

    import types

    seen = {}
    operator_mod = types.SimpleNamespace(step_once=lambda **kwargs: seen.update(kwargs))
    operator_config = types.SimpleNamespace(
        runtime=types.SimpleNamespace(streaming_mode="disabled")
    )
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_kwargs: operator_config,
        apply_overrides=lambda _config, _overrides: operator_config,
    )
    graph_mod = types.SimpleNamespace(
        read_log=lambda _path: [],
        active_config_overrides=lambda _events: {},
        message_view=lambda _events: [],
    )
    step_mod = types.SimpleNamespace(
        resolve_effective_env_modifiers=lambda _messages: {},
        resolve_effective_shell_stream_stdout_with_source=lambda _config, _env_modifiers: (
            False,
            "config",
        ),
    )

    def _import(name):
        if name == "toas.operator_api":
            return operator_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )

    assert seen["options"].stream.stream_stdout_enabled is False
    assert seen["options"].stream.stream_thinking_enabled is False
    assert seen["options"].stream.stream_prompt_progress_enabled is False
    assert seen["options"].stream.llm_stream_mode == "enabled"
    assert seen["options"].stream.debug_prompt_progress_enabled is True
    assert seen["options"].stream.debug_prompt_progress_file == str(tmp_path / "progress-debug.log")
    assert seen["options"].callbacks.on_llm_reasoning_delta is None
    assert seen["options"].callbacks.on_llm_prompt_progress is None
    assert dar.os.environ.get("TOAS_STREAM_STDOUT") == "1"
    assert dar.os.environ.get("TOAS_STREAM_THINKING") == "1"
    assert dar.os.environ.get("TOAS_STREAM_PROMPT_PROGRESS") == "1"
    assert dar.os.environ.get("TOAS_LLM_STREAM_MODE") == "disabled"


@pytest.mark.parametrize(
    ("thinking_enabled", "prompt_progress_enabled"),
    [(True, True), (False, False)],
)
def test_start_async_step_composes_stream_policy_through_generation_runner(
    monkeypatch,
    tmp_path,
    thinking_enabled,
    prompt_progress_enabled,
):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "0")
    monkeypatch.setenv("TOAS_STREAM_THINKING", "1" if not thinking_enabled else "0")
    monkeypatch.setenv("TOAS_STREAM_PROMPT_PROGRESS", "1" if not prompt_progress_enabled else "0")
    monkeypatch.setenv("TOAS_LLM_STREAM_MODE", "disabled")
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas" / "events.jsonl").write_text("", encoding="utf-8")
    session_path = tmp_path / ".toas" / "session.md"
    session_path.write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    def _fake_generate(
        messages,
        *,
        settings=None,
        extra_body=None,
        on_delta=None,
        on_reasoning_delta=None,
        on_prompt_progress=None,
    ):
        assert settings.llm_stream_mode == "enabled"
        assert on_delta is not None
        on_delta("answer-1")
        if on_reasoning_delta is not None:
            on_reasoning_delta("think-1")
        if on_prompt_progress is not None:
            on_prompt_progress(PromptProgress(total=4, processed=2, cache=1, time_ms=5))
        return {
            "role": "assistant",
            "content": "answer-1",
            "response": {"content": "answer-1", "model": "m"},
        }

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)
    monkeypatch.setattr(sgr, "generate_assistant_message", _fake_generate)

    dar.start_async_step(
        {"workdir": str(tmp_path), "session_path": str(session_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: thinking_enabled,
        prompt_progress_stream_enabled_fn=lambda _wd: prompt_progress_enabled,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args, **_kwargs: None,
    )

    run = created["run"]
    event_types = [(e["type"], e.get("lane"), e.get("phase")) for e in run.events]
    assert ("llm_delta", "llm_answer", "delta") in event_types
    assert (("llm_reasoning", "llm_reasoning", "delta") in event_types) is thinking_enabled
    assert (
        ("prompt_progress", "llm_prompt_progress", "delta") in event_types
    ) is prompt_progress_enabled


def test_start_async_step_registers_cancel_closer_for_live_stream(monkeypatch, tmp_path):
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas" / "events.jsonl").write_text("", encoding="utf-8")
    session_path = tmp_path / ".toas" / "session.md"
    session_path.write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    captured = {}
    real_clear = dar.clear_cancel_closer

    def _capture_clear(run, closer=None):
        captured["before_clear"] = run.meta.get("cancel_closer")
        return real_clear(run, closer)

    def _fake_generate(
        messages,
        *,
        settings=None,
        extra_body=None,
        on_delta=None,
        on_reasoning_delta=None,
        on_prompt_progress=None,
        on_stream_open=None,
    ):
        closer = lambda: None
        if on_stream_open is not None:
            on_stream_open(closer)
            captured["registered"] = closer
        if on_delta is not None:
            on_delta("answer-1")
        return {
            "role": "assistant",
            "content": "answer-1",
            "response": {"content": "answer-1", "model": "m"},
        }

    monkeypatch.setattr(dar, "clear_cancel_closer", _capture_clear)
    monkeypatch.setattr(sgr, "generate_assistant_message", _fake_generate)

    dar.start_async_step(
        {"workdir": str(tmp_path), "session_path": str(session_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args, **_kwargs: None,
    )

    assert captured["before_clear"] is captured["registered"]


def test_run_in_process_worker_terminal_event_ordering_no_post_terminal_delta(tmp_path):
    run = AsyncRun(run_id="r5", workdir=str(tmp_path), process=None)

    def _cli():
        print("first")
        with run.lock:
            run.terminal_event_emitted = True
        print("second")

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda *_a, **_k: None,
        write_run_event_fn=lambda *_a, **_k: None,
        runtime_step_fn=_cli,
        process_state_lock=threading.Lock(),
    )
    deltas = [e["payload"]["text"] for e in run.events if e["type"] == "llm_delta"]
    assert deltas == []
    assert sum(1 for e in run.events if e["type"] == "llm_done") == 0


@pytest.mark.parametrize("late_failure", [False, True])
def test_integration_cancel_with_llm_like_standin_keeps_partial_answer(
    monkeypatch, tmp_path, late_failure
):
    import toas.runtime.async_activity_store_impl as store

    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)

    created = {}
    writes = []
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    import types

    cli_mod = types.SimpleNamespace()

    def _step_once(*, options, **_kwargs):
        options.callbacks.on_llm_answer_delta("partial-1")
        run = created["run"]
        if late_failure:
            assert store.cancel_async_step({"run_id": run.run_id})["status"] == "cancelling"
            assert store.cancel_async_step({"run_id": run.run_id})["status"] == "cancelled"
            raise RuntimeError("provider failed after terminal cancellation")
        with run.lock:
            run.cancel_requested = True
            run.status = "cancelling"

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(resolve_effective_env_modifiers=lambda _v: {})
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(read_log=lambda _p: [], message_view=lambda _e: [])

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: True,
        prompt_progress_stream_enabled_fn=lambda _wd: True,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: writes.append(_args),
    )
    run = created["run"]
    assert run.status == "cancelled"
    deltas = [e["payload"]["text"] for e in run.events if e["type"] == "llm_delta"]
    assert deltas == ["partial-1"]
    done = [e for e in run.events if e["type"] == "llm_done"]
    assert done
    assert done[-1]["payload"]["status"] == "cancelled"
    assert [e["payload"]["status"] for e in run.events if e["type"] == "run_done"] == ["cancelled"]
    assert not any(e["type"] == "error" for e in run.events)
    assert [write[2] for write in writes if write[2] != "started"] == ["cancelled"]
    # Exercise the real run-store cancel/watch shape on the finalized run.
    out_cancel = store.cancel_async_step({"run_id": run.run_id})
    assert out_cancel["status"] == "cancelled"
    assert out_cancel["envelope"]["kind"] == "cancelled"


def test_integration_subprocess_path_emits_tool_progress_and_terminal_event(tmp_path):
    import toas.runtime.async_activity_store_impl as store
    from toas.tools_cluster.shell_ops import run_subprocess

    run = store.AsyncRun(run_id="subproc-int", workdir=str(tmp_path), process=None)
    writes = []

    def _runtime_step() -> None:
        run_subprocess(
            [
                sys.executable,
                "-c",
                "import sys,time; print('line-1'); time.sleep(0.01); print('line-2')",
            ],
            cwd=tmp_path,
            timeout_s=1,
            stream_stdout_override=True,
        )

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda _run, line: dar.emit_tool_events_from_line(
            _run,
            line,
            prompt_progress_line_re=dar.re.compile(
                r"^prompt\s+(\d+)\s*/\s*(\d+)(?:\s*\([^)]+\))?(?:\s*\|\s*cache=(\d+))?(?:\s*\|\s*t=(\d+)ms)?$"
            ),
            tool_status_line_re=dar.re.compile(r"^\[(OK|ERROR)\]\s+([a-zA-Z0-9_]+):"),
        ),
        write_run_event_fn=lambda *args: writes.append(args),
        runtime_step_fn=_runtime_step,
        process_state_lock=threading.Lock(),
    )

    assert run.status == "succeeded"
    progress = "".join(e["payload"]["text"] for e in run.events if e["type"] == "tool_progress")
    assert progress.splitlines() == ["line-1", "line-2"]
    assert run.output_watermark.chars == run.output_watermark.utf8_bytes == len(progress)
    assert any(e["type"] == "run_done" for e in run.events)
    assert writes


def test_run_in_process_worker_finalizes_when_windows_stream_reader_stays_alive(
    tmp_path, monkeypatch
):
    import os
    import types

    import toas.runtime.async_activity_store_impl as store
    from toas.tools_cluster import shell_streaming
    from toas.tools_cluster.shell_ops import run_subprocess

    class _FakeThread:
        def __init__(self, *, target, daemon):  # type: ignore[no-untyped-def]
            self._target = target
            self._daemon = daemon

        def start(self) -> None:
            return None

        def join(self, timeout=None) -> None:  # noqa: ARG002
            return None

        def is_alive(self) -> bool:
            return True

    class _FakeStream:
        def __init__(self) -> None:
            self._fd = 0

        def fileno(self) -> int:
            return self._fd

        def read(self, _size=None):
            raise AssertionError("worker should not block on main-thread tail read on windows")

        def close(self) -> None:
            return None

    class _FakeProc:
        def __init__(self) -> None:
            self.stdout = _FakeStream()
            self.pid = 4321

        def wait(self, timeout=None):  # noqa: ARG002
            return 0

        def poll(self):
            return 0

        def kill(self) -> None:
            return None

    monkeypatch.setattr(
        shell_streaming,
        "os",
        types.SimpleNamespace(name="nt", environ=os.environ),
    )
    monkeypatch.setattr(shell_streaming.subprocess, "Popen", lambda *a, **k: _FakeProc())
    monkeypatch.setattr(shell_streaming.threading, "Thread", _FakeThread)

    run = store.AsyncRun(run_id="subproc-win-stall", workdir=str(tmp_path), process=None)
    writes = []

    def _runtime_step() -> None:
        run_subprocess(
            ["echo"],
            cwd=tmp_path,
            timeout_s=1,
            stream_stdout_override=True,
        )

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda _run, line: dar.emit_tool_events_from_line(
            _run,
            line,
            prompt_progress_line_re=dar.re.compile(
                r"^prompt\s+(\d+)\s*/\s*(\d+)(?:\s*\([^)]+\))?(?:\s*\|\s*cache=(\d+))?(?:\s*\|\s*t=(\d+)ms)?$"
            ),
            tool_status_line_re=dar.re.compile(r"^\[(OK|ERROR)\]\s+([a-zA-Z0-9_]+):"),
        ),
        write_run_event_fn=lambda *args: writes.append(args),
        runtime_step_fn=_runtime_step,
        process_state_lock=threading.Lock(),
    )

    assert run.status == "succeeded"
    assert any(e["type"] == "run_done" for e in run.events)
    assert writes


def test_run_in_process_worker_finalizes_when_posix_stream_reader_stays_alive(
    tmp_path, monkeypatch
):
    import toas.runtime.async_activity_store_impl as store
    from toas.tools_cluster import shell_streaming
    from toas.tools_cluster.shell_ops import run_subprocess

    monkeypatch.setattr(shell_streaming, "_is_windows", lambda: False)

    class _FakeThread:
        def __init__(self, *, target, daemon):  # type: ignore[no-untyped-def]
            self._target = target
            self._daemon = daemon

        def start(self) -> None:
            return None

        def join(self, timeout=None) -> None:  # noqa: ARG002
            return None

        def is_alive(self) -> bool:
            return True

    class _FakeStream:
        def __init__(self) -> None:
            self._fd = 0

        def fileno(self) -> int:
            return self._fd

        def read(self, _size=None):
            raise AssertionError("worker should not block on stream.read() tail drain")

        def close(self) -> None:
            return None

    class _FakeProc:
        def __init__(self) -> None:
            self.stdout = _FakeStream()
            self.pid = 5678

        def wait(self, timeout=None):  # noqa: ARG002
            return 0

        def poll(self):
            return 0

        def kill(self) -> None:
            return None

    monkeypatch.setattr(shell_streaming.subprocess, "Popen", lambda *a, **k: _FakeProc())
    monkeypatch.setattr(shell_streaming.threading, "Thread", _FakeThread)
    monkeypatch.setattr(shell_streaming._os, "set_blocking", lambda *a, **k: None)
    monkeypatch.setattr(shell_streaming._os, "read", lambda _fd, _n: b"tail-posix")

    run = store.AsyncRun(run_id="subproc-posix-stall", workdir=str(tmp_path), process=None)
    writes = []

    def _runtime_step() -> None:
        run_subprocess(
            ["echo"],
            cwd=tmp_path,
            timeout_s=1,
            stream_stdout_override=True,
        )

    dar._run_in_process_worker(
        run,
        emit_tool_events_from_line_fn=lambda _run, line: dar.emit_tool_events_from_line(
            _run,
            line,
            prompt_progress_line_re=dar.re.compile(
                r"^prompt\s+(\d+)\s*/\s*(\d+)(?:\s*\([^)]+\))?(?:\s*\|\s*cache=(\d+))?(?:\s*\|\s*t=(\d+)ms)?$"
            ),
            tool_status_line_re=dar.re.compile(r"^\[(OK|ERROR)\]\s+([a-zA-Z0-9_]+):"),
        ),
        write_run_event_fn=lambda *args: writes.append(args),
        runtime_step_fn=_runtime_step,
        process_state_lock=threading.Lock(),
    )

    assert run.status == "succeeded"
    assert [e["payload"]["text"] for e in run.events if e["type"] == "tool_progress"] == [
        "tail-posix"
    ]
    assert run.output_watermark.chars == run.output_watermark.utf8_bytes == len("tail-posix")
    assert any(e["type"] == "run_done" for e in run.events)
    assert writes


def test_async_step_runtime_worker_additional_coverage(monkeypatch, tmp_path):
    import os
    import sys
    import threading
    import time
    import types

    import pytest

    import toas.runtime.async_activity_store_impl as store
    import toas.runtime.async_step_runtime_worker as dar

    # 1. emit_tool_events_from_line edge cases
    run_flush = store.AsyncRun(run_id="test-flush", workdir=str(tmp_path), process=None)
    run_flush.meta["tool_stream_buffer"] = 123  # not a string
    run_flush.meta["tool_stream_buffer_started_at"] = time.monotonic() - 1000.0  # old buffer
    dar.emit_tool_events_from_line(
        run_flush,
        "some line",
        prompt_progress_line_re=dar.re.compile(r"abc"),
        tool_status_line_re=dar.re.compile(r"def"),
    )
    assert run_flush.meta["tool_stream_buffer"] == ""
    assert any(e["type"] == "tool_progress" for e in run_flush.events)

    # 2. _tool_flush_bytes and _tool_flush_ms invalid env vars
    monkeypatch.setenv("TOAS_TOOL_STREAM_FLUSH_BYTES", "invalid")
    assert dar._tool_flush_bytes() == 64 * 1024
    monkeypatch.setenv("TOAS_TOOL_STREAM_FLUSH_BYTES", "500")
    assert dar._tool_flush_bytes() == 500

    monkeypatch.setenv("TOAS_TOOL_STREAM_FLUSH_MS", "invalid")
    assert dar._tool_flush_ms() == 42.0
    monkeypatch.setenv("TOAS_TOOL_STREAM_FLUSH_MS", "150.0")
    assert dar._tool_flush_ms() == 150.0

    # 3. _split_control_lines empty
    assert dar._split_control_lines("") == ([], "")

    # 4. wait_for_process cancellation
    class DummyProcessBroken:
        def wait(self):
            raise dar._RunCancelledBrokenPipe("cancelled")

    run_cancel = store.AsyncRun(
        run_id="test-cancel-broken", workdir=str(tmp_path), process=DummyProcessBroken()
    )
    dar.wait_for_process(run_cancel, write_run_event_fn=lambda *args: None)
    assert run_cancel.status == "cancelled"
    assert run_cancel.returncode == 130

    # 5. wait_for_process wait exception
    class DummyProcessErr:
        def wait(self):
            raise RuntimeError("some wait error")

    run_err = store.AsyncRun(
        run_id="test-proc-err", workdir=str(tmp_path), process=DummyProcessErr()
    )
    dar.wait_for_process(run_err, write_run_event_fn=lambda *args: None)
    assert run_err.status == "failed"
    assert "some wait error" in run_err.error

    # 6. _terminal_error_lane when llm_activity_seen is True
    run_lane = store.AsyncRun(run_id="test-err-lane", workdir=str(tmp_path), process=None)
    run_lane.meta["llm_activity_seen"] = True
    assert dar._terminal_error_lane(run_lane) == "llm_answer"

    # 7. _emit_explicit_tool_stream_event invalid event type and terminal_event_emitted
    run_event = store.AsyncRun(run_id="test-event-errors", workdir=str(tmp_path), process=None)
    start_ev = dar._emit_explicit_tool_stream_event(
        run_event, "tool_start", {"operation": "read_file", "index": 1, "total": 2}
    )
    assert start_ev is not None
    assert start_ev["type"] == "tool_start"
    assert start_ev["lane"] == "tool"
    assert start_ev["phase"] == "start"
    with pytest.raises(RuntimeError, match="invalid tool stream event type"):
        dar._emit_explicit_tool_stream_event(run_event, "invalid_type", {})
    run_event.terminal_event_emitted = True
    assert dar._emit_explicit_tool_stream_event(run_event, "tool_progress", {}) is None

    # 8. _emit_projection_delta_event empty text and terminal_event_emitted
    assert dar._emit_projection_delta_event(run_event, None) is None
    assert dar._emit_projection_delta_event(run_event, "") is None
    assert (
        dar._emit_projection_delta_event(run_event, "text") is None
    )  # since terminal_event_emitted is True

    # 9. _RunStdoutProxy write bytes, write after terminal_event_emitted, and flush
    run_proxy = store.AsyncRun(run_id="test-proxy", workdir=str(tmp_path), process=None)

    def _runtime_step() -> None:
        # write bytes
        sys.stdout.buffer.write(b"hello bytes\n")
        # flush
        sys.stdout.flush()
        # terminal event emitted check
        run_proxy.terminal_event_emitted = True
        sys.stdout.write("ignored output")

    # Set env to Auto to check env restoration
    monkeypatch.setenv("TOAS_RPC_MODE", "auto")
    dar._run_in_process_worker(
        run_proxy,
        emit_tool_events_from_line_fn=lambda _r, _l: None,
        write_run_event_fn=lambda *args: None,
        runtime_step_fn=_runtime_step,
        process_state_lock=threading.Lock(),
    )
    assert os.environ.get("TOAS_RPC_MODE") == "auto"

    # 9b. env restoration when TOAS_RPC_MODE was absent (pop branch)
    monkeypatch.delenv("TOAS_RPC_MODE")
    run_pop = store.AsyncRun(run_id="test-env-pop", workdir=str(tmp_path), process=None)
    dar._run_in_process_worker(
        run_pop,
        emit_tool_events_from_line_fn=lambda _r, _l: None,
        write_run_event_fn=lambda *args: None,
        runtime_step_fn=lambda: None,
        process_state_lock=threading.Lock(),
    )
    assert "TOAS_RPC_MODE" not in os.environ

    # 10. start_async_step inner callback edge cases
    class _InlineThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(dar.threading, "Thread", _InlineThread)
    monkeypatch.setattr(dar, "asyncio_runtime_enabled", lambda: False)
    created = {}
    real_create = dar.create_and_register_run

    def _capture_create(**kwargs):
        run = real_create(**kwargs)
        created["run"] = run
        return run

    monkeypatch.setattr(dar, "create_and_register_run", _capture_create)

    cli_mod = types.SimpleNamespace()

    def _step_once(*, options, **_kwargs):
        # dict progress
        options.callbacks.on_llm_prompt_progress(
            {"processed": 1, "total": 2, "cache": 3, "time_ms": 4}
        )
        # empty/no payload progress
        options.callbacks.on_llm_prompt_progress({})
        # empty llm answer delta
        options.callbacks.on_llm_answer_delta("")
        options.callbacks.on_llm_answer_delta(None)
        # empty llm reasoning delta
        options.callbacks.on_llm_reasoning_delta("")
        options.callbacks.on_llm_reasoning_delta(None)
        # empty projection delta
        options.callbacks.on_projection_delta("")
        options.callbacks.on_projection_delta(None)

        # terminal_event_emitted delta triggers
        run_obj = created["run"]
        run_obj.terminal_event_emitted = True
        options.callbacks.on_llm_request_sending({"stage": "llm_request_sending"})
        options.callbacks.on_llm_stream_open(lambda: None)
        options.callbacks.on_llm_answer_delta("ignored delta")
        options.callbacks.on_llm_reasoning_delta("ignored reasoning")
        options.callbacks.on_llm_prompt_progress({"processed": 1})

    cli_mod.step_once = _step_once
    step_mod = types.SimpleNamespace(
        resolve_effective_env_modifiers=lambda _v: {},
        resolve_effective_shell_stream_stdout_with_source=lambda _c, _e: (True, "mock"),
    )
    config_mod = types.SimpleNamespace(
        config_from_discovered_paths=lambda **_k: (_ for _ in ()).throw(RuntimeError("skip"))
    )
    graph_mod = types.SimpleNamespace(
        read_log=lambda _p: [], message_view=lambda _e: [], active_config_overrides=lambda _e: {}
    )

    def _import(name):
        if name == "toas.operator_api":
            return cli_mod
        if name == "toas.step":
            return step_mod
        if name == "toas.config":
            return config_mod
        if name == "toas.graph":
            return graph_mod
        return __import__(name, fromlist=["*"])

    monkeypatch.setattr(dar.importlib, "import_module", _import)

    dar.start_async_step(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: True,
        prompt_progress_stream_enabled_fn=lambda _wd: True,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=lambda *_args: None,
    )


def test_resolve_async_step_start_options_parses_max_turns(tmp_path):
    from toas.runtime.async_step_runtime_worker import _resolve_async_step_start_options

    options = _resolve_async_step_start_options(
        {"workdir": str(tmp_path), "max_turns": 8},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
    )
    assert options.max_turns == 8

    options_none = _resolve_async_step_start_options(
        {"workdir": str(tmp_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
    )
    assert options_none.max_turns is None


def test_step_target_precedence(tmp_path, monkeypatch):
    from toas.runtime.request_ops import step_request_kwargs

    def target(payload):
        return step_request_kwargs(payload, normalize_path=str, workdir=tmp_path)["session_path"]

    monkeypatch.setenv("TOAS_HOST_SESSION_PATH", ".toas/leaked.md")
    host = {"host_session_path": ".toas/session-docs.md"}
    assert target(host) == ".toas/session-docs.md"
    assert target({**host, "session": "manual.md"}) == "manual.md"
    assert target({**host, "session_path": "a.md"}) == "a.md"
    assert target({"session_path": 42}) == ".toas/session.md"
    assert target({}) == ".toas/session.md"


def test_append_frontier_debug_logs_when_debug_enabled(caplog):
    import logging

    import toas.runtime.step_context_runtime as sct

    record = {"kind": "test", "value": 1}
    with caplog.at_level(logging.DEBUG, logger="toas.runtime.step_context_runtime"):
        sct.append_frontier_debug(record)
    assert any("test" in m for m in caplog.messages)


def test_tool_progress_stream_tag_preserved_through_watch_envelopes_and_subscribe_bridge(tmp_path):
    from toas.runtime import async_activity_store_impl as store
    from toas.runtime.session_host_stream_bridge import bridge_stream_subscribe_request

    run_id = "r-stream-tag-e2e"
    run = AsyncRun(run_id=run_id, workdir=str(tmp_path), process=None, status="running")
    with store._RUNS_LOCK:
        store._RUNS[run_id] = run
    try:
        dar._emit_explicit_tool_stream_event(run, "tool_start", {"operation": "shell"})
        dar._emit_explicit_tool_stream_event(
            run, "tool_progress", {"text": "out-1\n", "stream": "stdout"}
        )
        dar._emit_explicit_tool_stream_event(
            run, "tool_progress", {"text": "err-1\n", "stream": "stderr"}
        )
        dar._emit_explicit_tool_stream_event(run, "tool_progress", {"text": "untagged-1\n"})
        dar._emit_explicit_tool_stream_event(run, "tool_done", {"operation": "shell", "ok": True})
        with run.lock:
            run.status = "succeeded"
            store.emit_stream_event(
                run, "run_done", {"status": "succeeded"}, lane="run", phase="end"
            )
            run.terminal_event_emitted = True

        watch_resp = store.watch_async_step(
            {"run_id": run_id, "offset": 0, "since_seq": 0, "mode": "poll", "timeout_s": 0.1}
        )
        progress_events = [e for e in watch_resp["events"] if e["type"] == "tool_progress"]
        assert [e["payload"] for e in progress_events] == [
            {"text": "out-1\n", "stream": "stdout"},
            {"text": "err-1\n", "stream": "stderr"},
            {"text": "untagged-1\n"},
        ]

        progress_envelopes = [e for e in watch_resp["envelopes"] if e["kind"] == "tool_progress"]
        assert [e["payload"].get("stream") for e in progress_envelopes] == [
            "stdout",
            "stderr",
            None,
        ]
        assert [e["payload"].get("text") for e in progress_envelopes] == [
            "out-1\n",
            "err-1\n",
            "untagged-1\n",
        ]

        frames: list[dict] = []

        def _handle_runtime(req: dict) -> dict:
            assert req["op"] == "stream_subscribe"
            return {
                "protocol_version": 1,
                "request_id": req["request_id"],
                "ok": True,
                "payload": store.watch_async_step(req["payload"]),
            }

        bridge_stream_subscribe_request(
            {
                "request_id": "sub-stream-tag-1",
                "payload": {
                    "run_id": run_id,
                    "offset": 0,
                    "since_seq": 0,
                    "timeout_s": 1.0,
                    "idle_timeout_s": 1.0,
                },
            },
            _handle_runtime,
            frames.append,
            deadline_cap_s_fn=lambda: 5.0,
            debug_log_fn=lambda *_args, **_kwargs: None,
        )
        push_progress = [
            f["payload"]["event"]["payload"]
            for f in frames
            if f.get("payload", {}).get("kind") == "push_event"
            and f["payload"]["event"].get("type") == "tool_progress"
        ]
        assert push_progress == [
            {"text": "out-1\n", "stream": "stdout"},
            {"text": "err-1\n", "stream": "stderr"},
            {"text": "untagged-1\n"},
        ]
    finally:
        with store._RUNS_LOCK:
            store._RUNS.pop(run_id, None)


def test_real_streaming_subprocess_emits_tagged_stdout_and_stderr_through_subscribe_bridge(
    tmp_path,
):
    from toas.runtime import async_activity_store_impl as store
    from toas.runtime.session_host_stream_bridge import bridge_stream_subscribe_request
    from toas.runtime.tool_stream_context import tool_stream_emitter
    from toas.tools_cluster.shell_streaming import run_streaming_subprocess

    run_id = "r-real-stream-subproc"
    run = AsyncRun(run_id=run_id, workdir=str(tmp_path), process=None, status="running")
    with store._RUNS_LOCK:
        store._RUNS[run_id] = run
    try:
        script = (
            "import sys\n"
            "sys.stdout.write('alpha-out\\n'); sys.stdout.flush()\n"
            "sys.stderr.write('beta-err\\n'); sys.stderr.flush()\n"
        )
        with tool_stream_emitter(
            lambda event_type, payload: dar._emit_explicit_tool_stream_event(
                run, event_type, payload
            )
        ):
            completed = run_streaming_subprocess(
                argv=[sys.executable, "-c", script],
                cwd=tmp_path,
                timeout_s=10,
                env=None,
            )
        assert completed.returncode == 0
        assert completed.stdout == "alpha-out\n"
        assert completed.stderr == "beta-err\n"

        with run.lock:
            run.status = "succeeded"
            store.emit_stream_event(
                run, "run_done", {"status": "succeeded"}, lane="run", phase="end"
            )
            run.terminal_event_emitted = True

        frames: list[dict] = []

        def _handle_runtime(req: dict) -> dict:
            return {
                "protocol_version": 1,
                "request_id": req["request_id"],
                "ok": True,
                "payload": store.watch_async_step(req["payload"]),
            }

        bridge_stream_subscribe_request(
            {
                "request_id": "sub-real-1",
                "payload": {
                    "run_id": run_id,
                    "offset": 0,
                    "since_seq": 0,
                    "timeout_s": 1.0,
                    "idle_timeout_s": 1.0,
                },
            },
            _handle_runtime,
            frames.append,
            deadline_cap_s_fn=lambda: 5.0,
            debug_log_fn=lambda *_args, **_kwargs: None,
        )
        by_stream: dict[str, str] = {"stdout": "", "stderr": ""}
        for frame in frames:
            payload = frame.get("payload", {})
            if payload.get("kind") != "push_event":
                continue
            event = payload.get("event", {})
            if event.get("type") != "tool_progress":
                continue
            stream_name = event["payload"].get("stream")
            assert stream_name in by_stream
            by_stream[stream_name] += event["payload"].get("text", "")
        assert by_stream["stdout"] == "alpha-out\n"
        assert by_stream["stderr"] == "beta-err\n"
    finally:
        with store._RUNS_LOCK:
            store._RUNS.pop(run_id, None)
