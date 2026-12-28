from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

from toas.runtime.tool_stream_context import tool_stream_emitter
from toas.tools_cluster import shell_streaming
from toas.tools_cluster.shell_ops import run_subprocess


@pytest.mark.parametrize(
    "stage", ["no-stream", "fileno", "set-blocking", "would-block", "read-error", "empty", "text"]
)
def test_posix_tail_drain_is_bounded_and_handles_unavailable_or_text_tail(monkeypatch, stage):
    monkeypatch.setattr(shell_streaming, "_is_windows", lambda: False)
    reader = Mock()
    reader.is_alive.return_value = True
    proc = Mock()
    proc.stdout.fileno.return_value = 7
    proc.stderr = None
    if stage == "no-stream":
        proc.stdout = None
    elif stage == "fileno":
        proc.stdout.fileno.side_effect = OSError("closed")
    set_blocking = Mock(side_effect=OSError("unsupported") if stage == "set-blocking" else None)
    read = Mock(return_value="tail" if stage == "text" else b"")
    if stage == "would-block":
        read.side_effect = BlockingIOError()
    elif stage == "read-error":
        read.side_effect = OSError("closed")
    monkeypatch.setattr(shell_streaming._os, "set_blocking", set_blocking)
    monkeypatch.setattr(shell_streaming._os, "read", read)
    emitted: list[tuple[str, bytes]] = []
    shell_streaming._drain_if_readers_alive(
        proc=proc,
        readers=[reader],
        emit_chunk=lambda name, chunk: emitted.append((name, chunk)),
    )
    reader.join.assert_called_once_with(timeout=1.0)
    assert emitted == ([("stdout", b"tail")] if stage == "text" else [])


def test_stream_debug_enabled_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TOAS_DAEMON_STREAM_DEBUG", raising=False)
    assert shell_streaming._stream_debug_enabled() is False
    monkeypatch.setenv("TOAS_DAEMON_STREAM_DEBUG", "true")
    assert shell_streaming._stream_debug_enabled() is True
    monkeypatch.setenv("TOAS_DAEMON_STREAM_DEBUG", "ON")
    assert shell_streaming._stream_debug_enabled() is True
    monkeypatch.setenv("TOAS_DAEMON_STREAM_DEBUG", "0")
    assert shell_streaming._stream_debug_enabled() is False


def test_stream_debug_writes_default_log_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_DAEMON_STREAM_DEBUG", "1")
    monkeypatch.delenv("TOAS_DAEMON_STREAM_DEBUG_LOG", raising=False)
    shell_streaming._stream_debug("probe", {"x": 1})
    log_path = tmp_path / ".toas" / "stream-debug.jsonl"
    assert log_path.exists()
    text = log_path.read_text(encoding="utf-8")
    assert '"kind": "probe"' in text
    assert '"x": 1' in text


def test_stream_debug_disabled_does_not_write_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TOAS_DAEMON_STREAM_DEBUG", raising=False)
    monkeypatch.delenv("TOAS_DAEMON_STREAM_DEBUG_LOG", raising=False)
    shell_streaming._stream_debug("probe", {"x": 1})
    assert not (tmp_path / ".toas" / "stream-debug.jsonl").exists()


def test_run_streaming_subprocess_collects_stdout(tmp_path: Path) -> None:
    completed = shell_streaming.run_streaming_subprocess(
        argv=[sys.executable, "-c", "print('one'); print('two')"],
        cwd=tmp_path,
        timeout_s=5,
        env=os.environ.copy(),
    )
    assert completed.returncode == 0
    assert "one" in completed.stdout
    assert "two" in completed.stdout
    assert completed.stderr == ""


def test_run_streaming_subprocess_preserves_distinct_stdout_and_stderr(
    tmp_path: Path, capsys
) -> None:
    script = (
        "import sys; "
        "sys.stdout.write('out-1\\n'); sys.stdout.flush(); "
        "sys.stderr.write('err-1\\n'); sys.stderr.flush(); "
        "sys.stdout.write('out-2\\n'); sys.stdout.flush(); "
        "sys.stderr.write('err-2\\n'); sys.stderr.flush()"
    )
    completed = shell_streaming.run_streaming_subprocess(
        argv=[sys.executable, "-c", script],
        cwd=tmp_path,
        timeout_s=5,
        env=os.environ.copy(),
    )
    assert completed.returncode == 0
    assert completed.stdout == "out-1\nout-2\n"
    assert completed.stderr == "err-1\nerr-2\n"
    captured = capsys.readouterr()
    assert captured.out == "out-1\nout-2\n"
    assert captured.err == "err-1\nerr-2\n"


def test_run_streaming_subprocess_matches_captured_mode_for_interleaved_streams(
    tmp_path: Path,
) -> None:
    script = (
        "import sys\n"
        "for i in range(5):\n"
        "    sys.stdout.write(f'out-{i}\\n'); sys.stdout.flush()\n"
        "    sys.stderr.write(f'err-{i}\\n'); sys.stderr.flush()\n"
        "sys.exit(3)\n"
    )
    argv = [sys.executable, "-c", script]
    captured = run_subprocess(argv, cwd=tmp_path, timeout_s=5, stream_stdout_override=False)
    streamed = run_subprocess(argv, cwd=tmp_path, timeout_s=5, stream_stdout_override=True)
    assert streamed["exit_code"] == captured["exit_code"] == 3
    assert streamed["ok"] is captured["ok"] is False
    assert streamed["stdout"] == captured["stdout"]
    assert streamed["stderr"] == captured["stderr"]
    assert streamed["content"] == captured["content"]


def test_run_streaming_subprocess_emits_stream_tagged_tool_progress_events(tmp_path: Path) -> None:
    events: list[tuple[str, dict]] = []
    script = (
        "import sys; "
        "sys.stdout.write('alpha\\n'); sys.stdout.flush(); "
        "sys.stderr.write('beta\\n'); sys.stderr.flush()"
    )
    with tool_stream_emitter(lambda event_type, payload: events.append((event_type, payload))):
        completed = shell_streaming.run_streaming_subprocess(
            argv=[sys.executable, "-c", script],
            cwd=tmp_path,
            timeout_s=5,
            env=os.environ.copy(),
        )
    assert completed.returncode == 0
    assert completed.stdout == "alpha\n"
    assert completed.stderr == "beta\n"
    assert all(event_type == "tool_progress" for event_type, _ in events)
    out_text = "".join(
        payload["text"] for _, payload in events if payload.get("stream") == "stdout"
    )
    err_text = "".join(
        payload["text"] for _, payload in events if payload.get("stream") == "stderr"
    )
    assert out_text == "alpha\n"
    assert err_text == "beta\n"


def test_run_streaming_subprocess_large_stderr_and_stdout_do_not_deadlock(tmp_path: Path) -> None:
    chunk_count = 256
    script = (
        "import sys\n"
        f"for i in range({chunk_count}):\n"
        "    sys.stderr.write('E' * 2048 + '\\n')\n"
        "    sys.stdout.write('O' * 2048 + '\\n')\n"
        "sys.stderr.flush()\n"
        "sys.stdout.flush()\n"
    )
    completed = shell_streaming.run_streaming_subprocess(
        argv=[sys.executable, "-c", script],
        cwd=tmp_path,
        timeout_s=10,
        env=os.environ.copy(),
    )
    assert completed.returncode == 0
    assert len(completed.stdout.splitlines()) == chunk_count
    assert len(completed.stderr.splitlines()) == chunk_count
    assert set(completed.stdout.replace("\n", "")) == {"O"}
    assert set(completed.stderr.replace("\n", "")) == {"E"}


def test_run_streaming_subprocess_drains_stderr_after_stdout_eof(tmp_path: Path) -> None:
    script = (
        "import sys, time\n"
        "sys.stdout.write('done-out\\n'); sys.stdout.flush(); sys.stdout.close()\n"
        "time.sleep(0.05)\n"
        "sys.stderr.write('late-err\\n'); sys.stderr.flush()\n"
    )
    completed = shell_streaming.run_streaming_subprocess(
        argv=[sys.executable, "-c", script],
        cwd=tmp_path,
        timeout_s=5,
        env=os.environ.copy(),
    )
    assert completed.returncode == 0
    assert completed.stdout == "done-out\n"
    assert completed.stderr == "late-err\n"


def test_run_streaming_subprocess_timeout_raises_and_joins_readers(tmp_path: Path) -> None:
    script = (
        "import sys, time\n"
        "sys.stdout.write('partial-out\\n'); sys.stdout.flush()\n"
        "sys.stderr.write('partial-err\\n'); sys.stderr.flush()\n"
        "time.sleep(2.0)\n"
    )
    with pytest.raises(RuntimeError, match="timed out after 0s; set timeout_s"):
        shell_streaming.run_streaming_subprocess(
            argv=[sys.executable, "-c", script],
            cwd=tmp_path,
            timeout_s=0,
            env=os.environ.copy(),
        )


def test_run_streaming_subprocess_reader_alive_nonblocking_drain_branch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        def __init__(self, fd: int) -> None:
            self._fd = fd

        def fileno(self) -> int:
            return self._fd

        def close(self) -> None:
            return None

    class _FakeProc:
        def __init__(self) -> None:
            self.stdout = _FakeStream(10)
            self.stderr = _FakeStream(11)
            self.returncode = 0

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        def kill(self) -> None:
            return None

    monkeypatch.setattr(shell_streaming.subprocess, "Popen", lambda *a, **k: _FakeProc())
    monkeypatch.setattr(shell_streaming.threading, "Thread", _FakeThread)
    monkeypatch.setattr(shell_streaming._os, "set_blocking", lambda *a, **k: None)
    monkeypatch.setattr(
        shell_streaming._os,
        "read",
        lambda fd, _n: b"tail-out" if fd == 10 else b"tail-err",
    )

    completed = shell_streaming.run_streaming_subprocess(
        argv=["ignored"],
        cwd=tmp_path,
        timeout_s=1,
        env={},
    )
    assert completed.returncode == 0
    assert completed.stdout == "tail-out"
    assert completed.stderr == "tail-err"


def test_run_streaming_subprocess_reader_handles_none_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _FakeProc:
        stdout = None
        stderr = None

        def wait(self, timeout=None):  # noqa: ARG002
            return 0

    monkeypatch.setattr(shell_streaming.subprocess, "Popen", lambda *a, **k: _FakeProc())
    completed = shell_streaming.run_streaming_subprocess(
        argv=["ignored"],
        cwd=tmp_path,
        timeout_s=1,
        env={},
    )
    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""


def test_windows_two_pipe_reader_path_preserves_distinct_streams(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeThread:
        def __init__(self, *, target, daemon):  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

        def join(self, timeout=None) -> None:  # noqa: ARG002
            return None

        def is_alive(self) -> bool:
            return False

    class _Stream:
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = list(chunks)
            self.read_sizes: list[int] = []
            self.closed = False

        def read(self, size):
            self.read_sizes.append(size)
            return self._chunks.pop(0)

        def close(self) -> None:
            self.closed = True

    out_stream = _Stream([b"a", b"b", b""])
    err_stream = _Stream([b"x", b"y", b""])

    class _FakeProc:
        def __init__(self) -> None:
            self.stdout = out_stream
            self.stderr = err_stream

        def wait(self, timeout=None):  # noqa: ARG002
            return 0

    monkeypatch.setattr(shell_streaming.os, "name", "nt")
    monkeypatch.setattr(shell_streaming.subprocess, "Popen", lambda *a, **k: _FakeProc())
    monkeypatch.setattr(shell_streaming.threading, "Thread", _FakeThread)

    completed = shell_streaming.run_streaming_subprocess(
        argv=["ignored"],
        cwd=tmp_path,
        timeout_s=1,
        env={},
    )
    assert completed.returncode == 0
    assert completed.stdout == "ab"
    assert completed.stderr == "xy"
    assert out_stream.read_sizes == [4096, 4096, 4096]
    assert err_stream.read_sizes == [4096, 4096, 4096]
    assert out_stream.closed is True
    assert err_stream.closed is True


def test_run_streaming_subprocess_reader_tolerates_streaming_exceptions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeThread:
        def __init__(self, *, target, daemon):  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

        def join(self, timeout=None) -> None:  # noqa: ARG002
            return None

        def is_alive(self) -> bool:
            return False

    class _FakeStream:
        def __init__(self, fd: int) -> None:
            self._fd = fd

        def fileno(self) -> int:
            return self._fd

        def close(self) -> None:
            return None

    class _FakeProc:
        def __init__(self) -> None:
            self.stdout = _FakeStream(7)
            self.stderr = _FakeStream(8)

        def wait(self, timeout=None):  # noqa: ARG002
            return 0

        def poll(self):
            return 0

    class _FakeSelector:
        def __init__(self) -> None:
            self._calls = 0

        def register(self, fd, event, data=None):  # noqa: ARG002
            return None

        def select(self, timeout=None):  # noqa: ARG002
            self._calls += 1
            if self._calls == 1:
                return [(types.SimpleNamespace(data="stdout"), 1)]
            return []

        def unregister(self, fd):  # noqa: ARG002
            raise RuntimeError("unregister failure")

        def close(self) -> None:
            return None

    monkeypatch.setattr(shell_streaming, "_is_windows", lambda: False)
    monkeypatch.setattr(shell_streaming.subprocess, "Popen", lambda *a, **k: _FakeProc())
    monkeypatch.setattr(shell_streaming.threading, "Thread", _FakeThread)
    monkeypatch.setattr(shell_streaming.selectors, "DefaultSelector", _FakeSelector)
    monkeypatch.setattr(
        shell_streaming._os, "set_blocking", lambda *a, **k: (_ for _ in ()).throw(OSError("nope"))
    )
    monkeypatch.setattr(
        shell_streaming._os, "read", lambda *a, **k: (_ for _ in ()).throw(BlockingIOError())
    )
    completed = shell_streaming.run_streaming_subprocess(
        argv=["ignored"],
        cwd=tmp_path,
        timeout_s=1,
        env={},
    )
    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""


def test_reader_event_loop_flushes_pending_on_eof(monkeypatch: pytest.MonkeyPatch) -> None:
    emitted: list[tuple[str, bytes]] = []
    reads = {7: [b"out-tail", b""], 8: [b"err-tail", b""]}

    class _Proc:
        def poll(self):
            return None

    class _Sel:
        def unregister(self, fd):  # noqa: ARG002
            return None

    event_batches = [
        [(types.SimpleNamespace(data="stdout"), 1), (types.SimpleNamespace(data="stderr"), 1)],
        [(types.SimpleNamespace(data="stdout"), 1)],
        [(types.SimpleNamespace(data="stderr"), 1)],
    ]
    monkeypatch.setattr(
        shell_streaming, "_select_stream_events", lambda **_kwargs: event_batches.pop(0)
    )
    monkeypatch.setattr(shell_streaming._os, "read", lambda fd, _n: reads[fd].pop(0))
    shell_streaming._reader_event_loop(
        proc=_Proc(),
        registered={"stdout": 7, "stderr": 8},
        sel=_Sel(),
        config=shell_streaming._StreamConfig(max_bytes=99, max_latency_s=999),
        emit_chunk=lambda name, chunk: emitted.append((name, chunk)),
    )
    assert emitted == [("stdout", b"out-tail"), ("stderr", b"err-tail")]


def test_drain_if_readers_alive_skips_blocking_stream_read_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _AliveReader:
        def join(self, timeout=None) -> None:  # noqa: ARG002
            return None

        def is_alive(self) -> bool:
            return True

    class _Stream:
        def read(self):
            raise AssertionError("should not read tail from main thread on windows")

    class _Proc:
        stdout = _Stream()
        stderr = _Stream()
        pid = 123

    monkeypatch.setattr(shell_streaming.os, "name", "nt")
    emitted: list[tuple[str, bytes]] = []
    shell_streaming._drain_if_readers_alive(
        proc=_Proc(),
        readers=[_AliveReader()],
        emit_chunk=lambda name, chunk: emitted.append((name, chunk)),
    )
    assert emitted == []


def test_completed_process_normalizes_crlf_and_cr_stdout_and_stderr() -> None:
    completed = shell_streaming._completed_process(
        argv=["pytest"],
        returncode=0,
        stdout_chunks=[b"collected 2 items\r\n", b"test_a.py .\r\ntest_b.py .\r\n"],
        stderr_chunks=[b"warn 1\r\n", b"warn 2\r"],
    )
    assert completed.stdout == "collected 2 items\ntest_a.py .\ntest_b.py .\n"
    assert completed.stderr == "warn 1\nwarn 2\n"
    assert "\r" not in completed.stdout
    assert "\r" not in completed.stderr


def test_run_streaming_subprocess_normalizes_crlf_in_live_stream_events(tmp_path, capsys) -> None:
    from toas.runtime.tool_stream_context import tool_stream_emitter

    script = "import sys; sys.stdout.buffer.write(b'out\\r\\n'); sys.stdout.buffer.flush(); sys.stderr.buffer.write(b'err\\r\\n'); sys.stderr.buffer.flush()"
    events: list[tuple[str, dict]] = []
    with tool_stream_emitter(lambda kind, payload: events.append((kind, payload))):
        res = shell_streaming.run_streaming_subprocess(
            argv=[sys.executable, "-c", script],
            cwd=tmp_path,
            timeout_s=5,
            env=dict(shell_streaming.os.environ),
        )
    assert res.returncode == 0
    by_stream = {"stdout": "", "stderr": ""}
    for kind, payload in events:
        assert kind == "tool_progress"
        by_stream[payload["stream"]] += payload["text"]
    assert by_stream == {"stdout": "out\n", "stderr": "err\n"}

    res_direct = shell_streaming.run_streaming_subprocess(
        argv=[sys.executable, "-c", script],
        cwd=tmp_path,
        timeout_s=5,
        env=dict(shell_streaming.os.environ),
    )
    assert res_direct.returncode == 0
    captured = capsys.readouterr()
    assert captured.out == "out\n"
    assert captured.err == "err\n"


def test_run_streaming_subprocess_with_input(tmp_path) -> None:
    res = shell_streaming.run_streaming_subprocess(
        argv=[
            sys.executable,
            "-c",
            "import sys; print('x' * (1024 * 1024), flush=True); print(len(sys.stdin.read()))",
        ],
        cwd=tmp_path,
        timeout_s=5,
        env=dict(shell_streaming.os.environ),
        input="y" * (1024 * 1024),
    )
    assert res.returncode == 0
    stdout, stdin_size = res.stdout.splitlines()
    assert stdout == "x" * (1024 * 1024)
    assert stdin_size == str(1024 * 1024)
    assert res.stderr == ""


@pytest.mark.slow
def test_run_streaming_subprocess_times_out_when_child_does_not_read_input(tmp_path) -> None:
    with pytest.raises(RuntimeError, match="timed out after 0.08s"):
        shell_streaming.run_streaming_subprocess(
            argv=[sys.executable, "-c", "import time; time.sleep(10)"],
            cwd=tmp_path,
            timeout_s=0.08,  # type: ignore[arg-type]
            env=dict(shell_streaming.os.environ),
            input="y" * (1024 * 1024),
        )


def test_xtrace_progress_formats_split_marker_without_changing_capture(tmp_path):
    from toas.tools_cluster.registry import SCRIPT_SECTIONS, SCRIPT_STREAMS

    events = []
    script = (
        "import sys,time; "
        "sys.stdout.write('+::toas:'); sys.stdout.flush(); time.sleep(0.05); "
        "sys.stdout.write('xtrace: first\\n++::toas:xtrace: nested\\n'); sys.stdout.flush(); "
        "sys.stderr.write('regular +::toas:xtrace: text\\n+other\\n+'); sys.stderr.flush()"
    )
    sections = SCRIPT_SECTIONS.set("xtrace")
    streams = SCRIPT_STREAMS.set("combined")
    try:
        with tool_stream_emitter(lambda _, payload: events.append(payload["text"])):
            completed = shell_streaming.run_streaming_subprocess(
                argv=[sys.executable, "-c", script],
                cwd=tmp_path,
                timeout_s=5,
                env=os.environ.copy(),
            )
    finally:
        SCRIPT_SECTIONS.reset(sections)
        SCRIPT_STREAMS.reset(streams)
    assert (
        completed.stdout
        == "+::toas:xtrace: first\n++::toas:xtrace: nested\nregular +::toas:xtrace: text\n+other\n+"
    )
    assert "".join(events) == "$ first\n  $ nested\nregular +::toas:xtrace: text\n+other\n+"


def test_xtrace_progress_line_numbered_and_split_tags():
    from toas.tools_cluster.xtrace_progress import XtraceProgress

    seen: list[str] = []
    progress = XtraceProgress(lambda _kind, payload: seen.append(payload["text"]))
    for chunk in (
        "+::toas:xtrace:1",
        "2: find src\n",
        "++::toas:xtrace:$((LINENO-${_toas_l0:-0})): nested\n",
        "+::toas:xtrace:bad tag\n",
        "+::toas:xtrace:99",
    ):
        progress("stdout", {"text": chunk})
    tail = progress.format("")
    assert "".join(seen) == "$ find src\n  $ nested\n+::toas:xtrace:bad tag\n"
    assert tail == "+::toas:xtrace:99"
