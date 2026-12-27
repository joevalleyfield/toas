from __future__ import annotations

import json
import os
import os as _os
import selectors
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

from ..runtime.shell_time_limit import wait_for_process_with_time_limit
from ..runtime.tool_stream_context import current_tool_stream_emitter
from .registry import SCRIPT_SECTIONS, SCRIPT_STREAMS
from .xtrace_progress import XtraceProgress

_STREAM_NAMES: tuple[str, str] = ("stdout", "stderr")


@dataclass(frozen=True)
class _StreamConfig:
    max_bytes: int = 512
    max_latency_s: float = 0.12


def _is_windows() -> bool:
    return os.name == "nt"


@dataclass(frozen=True)
class ShellSpawnSpec:
    """Normalized subprocess spawn contract shared across user and assistant shell lanes."""

    argv: tuple[str, ...]
    cwd: Path
    env: dict[str, str]
    timeout_s: int | None = None
    input_bytes: bytes | None = None
    merge_stderr: bool = field(default_factory=lambda: SCRIPT_STREAMS.get() == "combined")
    unbuffered: bool = False


def build_popen_kwargs(spec: ShellSpawnSpec) -> dict[str, Any]:
    """Build explicit Popen kwargs so neither lane inherits parent stdin or raw env."""
    kwargs: dict[str, Any] = {
        "cwd": str(spec.cwd),
        "stdin": subprocess.PIPE if spec.input_bytes is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT if spec.merge_stderr else subprocess.PIPE,
        "text": False,
        "env": spec.env,
    }
    if spec.unbuffered:
        kwargs["bufsize"] = 0
    return kwargs


def build_captured_run_kwargs(spec: ShellSpawnSpec) -> dict[str, Any]:
    """Build explicit subprocess.run kwargs preserving the same non-policy spawn invariants."""
    return {
        "cwd": str(spec.cwd),
        "stdin": subprocess.DEVNULL if spec.input_bytes is None else None,
        "input": spec.input_bytes,
        **(
            {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
            if spec.merge_stderr
            else {"capture_output": True}
        ),
        "env": spec.env,
        "timeout": spec.timeout_s,
        "check": False,
    }


def spawn_shell_process(spec: ShellSpawnSpec) -> subprocess.Popen:
    # ``spec.env`` is already a complete process environment prepared by
    # ``prepare_launch``. Never merge ``os.environ`` or inherit parent stdin.
    return subprocess.Popen(list(spec.argv), **build_popen_kwargs(spec))


def _emit_stream_chunk(
    *,
    stream_name: str,
    chunk_b: bytes,
    chunks_by_stream: dict[str, list[bytes]],
    chunks_lock: threading.Lock,
    tool_stream_emitter,
) -> None:
    chunk = chunk_b.decode("utf-8", errors="replace").replace("\r\n", "\n")
    _stream_debug(
        "shell_stream_emit",
        {
            "stream": stream_name,
            "chunk_len": len(chunk),
            "chunk_preview": chunk[:40],
        },
    )
    with chunks_lock:
        chunks_by_stream[stream_name].append(chunk_b)
        if tool_stream_emitter is not None:
            tool_stream_emitter("tool_progress", {"text": chunk, "stream": stream_name})
        else:
            target = sys.stderr if stream_name == "stderr" else sys.stdout
            print(chunk, end="", file=target, flush=True)


def _active_process_streams(proc: subprocess.Popen) -> list[tuple[str, Any]]:
    return [
        (name, stream)
        for name in _STREAM_NAMES
        if (stream := getattr(proc, name, None)) is not None
    ]


def _reader_thread_target(
    *,
    proc: subprocess.Popen,
    streams: list[tuple[str, Any]],
    config: _StreamConfig,
    emit_chunk: Callable[[str, bytes], None],
) -> None:
    try:
        with _reader_selector(streams=streams) as (registered, sel):
            _reader_event_loop(
                proc=proc,
                registered=registered,
                sel=sel,
                config=config,
                emit_chunk=emit_chunk,
            )
    finally:
        for _, stream in streams:
            with suppress(Exception):
                stream.close()


def _reader_event_loop_windows(
    *,
    stream_name: str,
    stream,
    config: _StreamConfig,
    emit_chunk: Callable[[str, bytes], None],
) -> None:
    pending = bytearray()
    last_emit = time.monotonic()
    try:
        while True:
            # With bufsize=0 (FileIO), read(4096) maps to a single ReadFile on
            # the pipe and returns as soon as any bytes arrive, avoiding 1-byte
            # syscall overhead on large outputs while streaming incrementally.
            data = stream.read(4096)
            if not data:
                break
            pending.extend(data)
            last_emit = _flush_pending_if_needed(
                stream_name=stream_name,
                pending=pending,
                last_emit=last_emit,
                now=time.monotonic(),
                config=config,
                emit_chunk=emit_chunk,
            )
        if pending:
            emit_chunk(stream_name, bytes(pending))
    finally:
        with suppress(Exception):
            stream.close()


@contextmanager
def _reader_selector(*, streams: list[tuple[str, Any]]):
    sel = selectors.DefaultSelector()
    registered: dict[str, int] = {}
    for name, stream in streams:
        fd = stream.fileno()
        with suppress(Exception):
            _os.set_blocking(fd, False)
        sel.register(fd, selectors.EVENT_READ, data=name)
        registered[name] = fd
    try:
        yield registered, sel
    finally:
        for fd in registered.values():
            with suppress(Exception):
                sel.unregister(fd)
        sel.close()


def _reader_event_loop(
    *,
    proc: subprocess.Popen,
    registered: dict[str, int],
    sel: selectors.BaseSelector,
    config: _StreamConfig,
    emit_chunk: Callable[[str, bytes], None],
) -> None:
    active = dict(registered)
    pending: dict[str, bytearray] = {name: bytearray() for name in active}
    last_emit: dict[str, float] = {name: time.monotonic() for name in active}
    while active:
        events = _select_stream_events(sel=sel, stream_max_latency_s=config.max_latency_s)
        now = time.monotonic()
        for key, _mask in events:
            name = key.data
            if _read_into_pending(fd=active[name], pending=pending[name]):
                if pending[name]:
                    emit_chunk(name, bytes(pending[name]))
                    pending[name].clear()
                with suppress(Exception):
                    sel.unregister(active[name])
                del active[name]
        for name in list(active):
            last_emit[name] = _flush_pending_if_needed(
                stream_name=name,
                pending=pending[name],
                last_emit=last_emit[name],
                now=now,
                config=config,
                emit_chunk=emit_chunk,
            )
        if active and _reader_should_exit(
            proc=proc, pending_any=any(pending.values()), events=events
        ):
            break


def _select_stream_events(*, sel: selectors.BaseSelector, stream_max_latency_s: float):
    return sel.select(timeout=stream_max_latency_s)


def _read_into_pending(*, fd: int, pending: bytearray) -> bool:
    """Read available data into pending buffer.

    Returns True if EOF was reached (read returned b"" on an active event),
    False otherwise.
    """
    try:
        data = _os.read(fd, 4096)
    except BlockingIOError:
        return False
    if not data:
        # Empty read on an active event = EOF; the fd is now exhausted.
        return True
    pending.extend(data)
    return False


def _flush_pending_if_needed(
    *,
    stream_name: str,
    pending: bytearray,
    last_emit: float,
    now: float,
    config: _StreamConfig,
    emit_chunk: Callable[[str, bytes], None],
) -> float:
    should_flush = bool(
        pending
        and (
            b"\n" in pending
            or len(pending) >= config.max_bytes
            or (now - last_emit) >= config.max_latency_s
        )
    )
    if not should_flush:
        return last_emit
    chunk_b = bytes(pending)
    pending.clear()
    emit_chunk(stream_name, chunk_b)
    return now


def _reader_should_exit(*, proc: subprocess.Popen, pending_any: bool, events) -> bool:
    return bool(proc.poll() is not None and not pending_any and not events)


def shell_timeout_error_message(timeout_s: int | float | None) -> str:
    return f"tool shell timed out after {timeout_s}s; set timeout_s to allow more time"


def _wait_for_process(*, proc: subprocess.Popen, timeout_s: int | None) -> int:
    return wait_for_process_with_time_limit(
        proc=proc,
        timeout_s=timeout_s,
        error_message_fn=shell_timeout_error_message,
    )


def _drain_stream_tail(
    *, stream_name: str, stream, emit_chunk: Callable[[str, bytes], None]
) -> None:
    try:
        fd = stream.fileno()
        _os.set_blocking(fd, False)
        remainder = _os.read(fd, 65536)
    except Exception:
        return
    if not remainder:
        return
    remainder_b = (
        remainder if isinstance(remainder, bytes) else remainder.encode("utf-8", errors="replace")
    )
    emit_chunk(stream_name, remainder_b)


def _drain_if_readers_alive(
    *,
    proc: subprocess.Popen,
    readers: list[threading.Thread],
    emit_chunk: Callable[[str, bytes], None],
) -> None:
    for reader in readers:
        reader.join(timeout=1.0)
    if not any(reader.is_alive() for reader in readers):
        return
    if _is_windows():
        _stream_debug(
            "shell_stream_reader_still_alive",
            {"platform": "windows", "pid": getattr(proc, "pid", None)},
        )
        return
    for stream_name, stream in _active_process_streams(proc):
        _drain_stream_tail(stream_name=stream_name, stream=stream, emit_chunk=emit_chunk)


def _decode_stream_chunks(chunks: list[bytes]) -> str:
    return (
        b"".join(chunks).decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    )


def _completed_process(
    *,
    argv: list[str],
    returncode: int,
    stdout_chunks: list[bytes],
    stderr_chunks: list[bytes],
) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        argv,
        returncode,
        stdout=_decode_stream_chunks(stdout_chunks),
        stderr=_decode_stream_chunks(stderr_chunks),
    )


def _make_emit_chunk(
    *,
    chunks_by_stream: dict[str, list[bytes]],
    chunks_lock: threading.Lock,
) -> Callable[[str, bytes], None]:
    tool_stream_emitter = current_tool_stream_emitter()

    if tool_stream_emitter is None and SCRIPT_STREAMS.get() is not None:

        def local_progress(_kind, payload):
            print(payload["text"], end="", file=sys.stderr, flush=True)

        tool_stream_emitter = local_progress

    if SCRIPT_SECTIONS.get() == "xtrace":
        assert tool_stream_emitter is not None
        tool_stream_emitter = XtraceProgress(tool_stream_emitter)

    def _emit(stream_name: str, chunk_b: bytes) -> None:
        _emit_stream_chunk(
            stream_name=stream_name,
            chunk_b=chunk_b,
            chunks_by_stream=chunks_by_stream,
            chunks_lock=chunks_lock,
            tool_stream_emitter=tool_stream_emitter,
        )

    return _emit


def _start_reader_threads(
    *,
    proc: subprocess.Popen,
    config: _StreamConfig,
    emit_chunk: Callable[[str, bytes], None],
) -> list[threading.Thread]:
    streams = _active_process_streams(proc)
    if not streams:
        return []
    if _is_windows():
        readers: list[threading.Thread] = []
        for name, stream in streams:
            reader = threading.Thread(
                target=lambda s_name=name, s=stream: _reader_event_loop_windows(
                    stream_name=s_name,
                    stream=s,
                    config=config,
                    emit_chunk=emit_chunk,
                ),
                daemon=True,
            )
            reader.start()
            readers.append(reader)
        return readers
    reader = threading.Thread(
        target=lambda: _reader_thread_target(
            proc=proc,
            streams=streams,
            config=config,
            emit_chunk=emit_chunk,
        ),
        daemon=True,
    )
    reader.start()
    return [reader]


def _feed_stdin(stream: BinaryIO, data: bytes) -> None:
    # Unbuffered pipe writes can be partial, and the child may close early.
    pending = memoryview(data)
    with suppress(OSError), stream:
        while pending:
            pending = pending[stream.write(pending) :]


def run_streaming_subprocess(
    *,
    argv: list[str],
    cwd: Path,
    timeout_s: int | None,
    env: dict[str, str],
    input: str | None = None,
) -> subprocess.CompletedProcess:
    data = input.encode("utf-8") if input is not None else None
    proc = spawn_shell_process(
        ShellSpawnSpec(
            argv=tuple(argv),
            cwd=cwd,
            env=env,
            timeout_s=timeout_s,
            input_bytes=data,
            unbuffered=True,
        )
    )
    chunks_by_stream: dict[str, list[bytes]] = {"stdout": [], "stderr": []}
    emit_chunk = _make_emit_chunk(chunks_by_stream=chunks_by_stream, chunks_lock=threading.Lock())
    readers = _start_reader_threads(proc=proc, config=_StreamConfig(), emit_chunk=emit_chunk)
    if data is not None and proc.stdin is not None:
        threading.Thread(target=_feed_stdin, args=(proc.stdin, data), daemon=True).start()
    try:
        returncode = _wait_for_process(proc=proc, timeout_s=timeout_s)
    except BaseException:
        for reader in readers:
            reader.join(timeout=0.5)
        raise
    else:
        _drain_if_readers_alive(proc=proc, readers=readers, emit_chunk=emit_chunk)
    finally:
        if SCRIPT_SECTIONS.get() == "xtrace":
            emit_chunk("stdout", b"")
    return _completed_process(
        argv=argv,
        returncode=returncode,
        stdout_chunks=chunks_by_stream["stdout"],
        stderr_chunks=chunks_by_stream["stderr"],
    )


def _collect_pipe(stream: BinaryIO | None, sink: list[bytes]) -> None:
    if stream is None:
        return
    with suppress(OSError), stream:
        sink.append(stream.read())


def run_captured_subprocess_with_time_limit(
    *,
    argv: list[str],
    cwd: Path,
    timeout_s: int | None,
    env: dict[str, str],
    input: str | None = None,
) -> subprocess.CompletedProcess:
    data = input.encode("utf-8") if input is not None else None
    spec = ShellSpawnSpec(
        argv=tuple(argv),
        cwd=cwd,
        env=env,
        timeout_s=timeout_s,
        input_bytes=data,
        unbuffered=False,
    )
    proc = spawn_shell_process(spec)
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    out_thread = threading.Thread(target=_collect_pipe, args=(proc.stdout, out_chunks), daemon=True)
    err_thread = threading.Thread(target=_collect_pipe, args=(proc.stderr, err_chunks), daemon=True)
    out_thread.start()
    err_thread.start()
    if data is not None and proc.stdin is not None:
        threading.Thread(target=_feed_stdin, args=(proc.stdin, data), daemon=True).start()
    returncode = _wait_for_process(proc=proc, timeout_s=timeout_s)
    out_thread.join(timeout=1.0)
    err_thread.join(timeout=1.0)
    stdout = b"".join(out_chunks).decode("utf-8", errors="replace").replace("\r\n", "\n")
    stderr = b"".join(err_chunks).decode("utf-8", errors="replace").replace("\r\n", "\n")
    return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr=stderr)


def _stream_debug_enabled() -> bool:
    return os.environ.get("TOAS_DAEMON_STREAM_DEBUG", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _stream_debug(kind: str, payload: dict) -> None:
    if not _stream_debug_enabled():
        return
    path = os.environ.get("TOAS_DAEMON_STREAM_DEBUG_LOG", "").strip() or ".toas/stream-debug.jsonl"
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    row = {"kind": kind, "ts": time.time(), **payload}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
