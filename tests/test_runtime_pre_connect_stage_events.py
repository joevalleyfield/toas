from __future__ import annotations

import asyncio
import json
import os
import queue
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from toas.backend_policy import generation_policy_from_config
from toas.cli_demo_async_client import AsyncHostClient
from toas.cli_host_commands import _host_request_handler
from toas.config import OperatorConfig
from toas.llm import PermanentGenerationError, Settings, TransientGenerationError
from toas.runtime import async_activity_store_impl as store
from toas.runtime import async_step_runtime_worker as worker
from toas.runtime.async_start_adapter import write_run_event
from toas.runtime.model_invocation_contracts import ModelInvocationPort, ResolvedModelInvocation
from toas.runtime.session_host_process import HostIo, _serve_loop_sync
from toas.runtime.step_generation_runtime import GenerationRunner, build_step_cli_deps


@pytest.fixture(autouse=True)
def _clear_runs():
    store._RUNS.clear()
    yield
    store._RUNS.clear()


class _SlowHeaderServerState:
    def __init__(self) -> None:
        self.request_received = threading.Event()
        self.allow_headers = threading.Event()
        self.answer_text = "frontier-ok"
        self.stream_mode = True

    def reset(
        self, *, answer_text: str = "frontier-ok", stream_mode: bool = True
    ) -> tuple[threading.Event, threading.Event]:
        self.request_received = threading.Event()
        self.allow_headers = threading.Event()
        self.answer_text = answer_text
        self.stream_mode = stream_mode
        return self.request_received, self.allow_headers


@pytest.fixture(scope="module")
def slow_header_server():
    state = _SlowHeaderServerState()

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0") or 0)
            _ = self.rfile.read(length)
            state.request_received.set()
            assert state.allow_headers.wait(timeout=5.0)
            if not state.stream_mode:
                body = json.dumps(
                    {
                        "id": "chatcmpl-1",
                        "object": "chat.completion",
                        "model": "frontier-test-model",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": state.answer_text},
                                "finish_reason": "stop",
                            }
                        ],
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.flush()
            chunk = {
                "id": "chatcmpl-1",
                "object": "chat.completion.chunk",
                "model": "frontier-test-model",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": state.answer_text},
                        "finish_reason": None,
                    }
                ],
            }
            done_chunk = {
                "id": "chatcmpl-1",
                "object": "chat.completion.chunk",
                "model": "frontier-test-model",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(done_chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield state, f"http://{host}:{port}/v1"
    finally:
        state.allow_headers.set()
        server.shutdown()
        server.server_close()


def test_generation_runner_emits_request_sending_metadata_across_retries(tmp_path: Path) -> None:
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    cfg = OperatorConfig()
    settings = Settings(
        llm_base_url="https://api.example.test/v1",
        llm_api_key="secret-should-not-leak",
        llm_model="frontier-model-v1",
        llm_trace="minimal",
        llm_transport_mode="chat_messages",
        llm_stream_mode="enabled",
        llm_provider="openai",
    )
    stage_events: list[tuple[str, object]] = []
    attempts = {"count": 0}

    def _fake_generate(messages, **kwargs):
        _ = messages
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise TransientGenerationError("transient 503")
        on_stream_open = kwargs.get("on_stream_open")
        if callable(on_stream_open):
            stage_events.append(("stream_open", None))
            on_stream_open(lambda: None)
        return {"role": "assistant", "content": "ok", "response": {"model": "frontier-model-v1"}}

    port = ModelInvocationPort(
        generate=_fake_generate,
        classify_error=lambda exc: exc,
        model_name=lambda s: s.llm_model,
        transient_error=TransientGenerationError,
        permanent_error=PermanentGenerationError,
        stream_presenter=type("SP", (), {}),
        write_audit=lambda *_a, **_k: None,
    )
    runner = GenerationRunner(
        deps=build_step_cli_deps(),
        operator_config=cfg,
        base_settings=settings,
        settings_sources={
            "model": "config",
            "endpoint": "config",
            "api_key": "env",
            "transport": "default",
        },
        policy=generation_policy_from_config(cfg),
        events_path=events_path,
        stream_state={},
        invocation_port=port,
    )
    runner.on_llm_request_sending = lambda meta: stage_events.append(("request_sending", meta))
    runner.on_llm_stream_open = lambda _closer: None

    plan = ResolvedModelInvocation(
        messages=[{"role": "user", "content": "hi"}],
        selected_settings=settings,
        selected_model_source="config",
        selected_endpoint_source="config",
        selected_api_key_source="env",
        transport_source="default",
        attempts=2,
        retry_delay_s=0.0,
        generation=generation_policy_from_config(cfg),
        target_id="frontier",
        endpoint_id="openrouter",
    )
    outcome = runner.execute_with_retry(plan)
    assert outcome.attempt == 2
    assert [kind for kind, _ in stage_events] == [
        "request_sending",
        "request_sending",
        "stream_open",
    ]
    first_meta = stage_events[0][1]
    second_meta = stage_events[1][1]
    assert first_meta == {
        "stage": "llm_request_sending",
        "attempt": 1,
        "max_attempts": 2,
        "stream": True,
        "provider": "openai",
        "model": "frontier-model-v1",
        "target": "frontier",
        "endpoint_id": "openrouter",
        "base_url": "https://api.example.test/v1",
    }
    assert second_meta == {**first_meta, "attempt": 2}
    assert "secret-should-not-leak" not in json.dumps(stage_events)


def _prepare_workspace(tmp_path: Path, base_url: str) -> Path:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (tmp_path / ".toas").mkdir(exist_ok=True)
    (tmp_path / ".toas" / "events.jsonl").write_text("", encoding="utf-8")
    (tmp_path / ".toas" / "config.toml").write_text(
        f'[llm]\nprovider = "openai"\nbase_url = "{base_url}"\nmodel = "frontier-test-model"\napi_key_source = "env"\napi_key_ref = "TOAS_LLM_API_KEY"\n',
        encoding="utf-8",
    )
    session_path = tmp_path / ".toas" / "session.md"
    session_path.write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    return session_path


def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = str(tmp_path / "home")
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv("USERPROFILE", home)
    monkeypatch.setenv("TOAS_LLM_API_KEY", "test-key")
    for key in (
        "TOAS_CONFIG_PATH",
        "TOAS_LLM_BASE_URL",
        "TOAS_LLM_MODEL",
        "TOAS_LLM_PROVIDER",
        "TOAS_LLM_TARGET",
        "TOAS_LLM_STREAM_MODE",
    ):
        monkeypatch.delenv(key, raising=False)


def test_start_async_step_slow_to_header_server_emits_pre_connect_stages_before_llm_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slow_header_server
) -> None:
    state, base_url = slow_header_server
    request_received, allow_headers = state.reset(answer_text="hello frontier", stream_mode=True)
    run_id: str | None = None
    try:
        session_path = _prepare_workspace(tmp_path, base_url)
        _isolate_env(monkeypatch, tmp_path)
        monkeypatch.setattr(worker, "asyncio_runtime_enabled", lambda: False)

        accepted = worker.start_async_step(
            {"workdir": str(tmp_path), "session_path": str(session_path)},
            normalize_workdir_fn=lambda p: p,
            thinking_stream_enabled_fn=lambda _wd: False,
            prompt_progress_stream_enabled_fn=lambda _wd: False,
            stream_process_output_fn=lambda _run: None,
            wait_for_process_fn=lambda _run: None,
            write_run_event_fn=write_run_event,
        )
        run_id = accepted["run_id"]
        assert request_received.wait(timeout=20.0 if sys.platform == "win32" else 10.0)

        # Wait briefly for llm_request_sending to be recorded before HTTP headers arrive.
        deadline = time.time() + (5.0 if sys.platform == "win32" else 2.0)
        pre_connect_events: list[dict] = []
        while time.time() < deadline:
            snapshot = store.watch_async_step(
                {"run_id": run_id, "mode": "poll", "offset": 0, "since_seq": 0}
            )
            pre_connect_events = snapshot.get("events", [])
            if any(e.get("type") == "llm_request_sending" for e in pre_connect_events):
                break
            time.sleep(0.005)

        assert [e["type"] for e in pre_connect_events] == ["syncing", "llm_request_sending"]
        assert pre_connect_events[0]["lane"] == "run"
        assert pre_connect_events[0]["phase"] == "delta"
        assert pre_connect_events[0]["payload"] == {"stage": "syncing"}
        assert pre_connect_events[1]["lane"] == "run"
        assert pre_connect_events[1]["phase"] == "delta"
        assert pre_connect_events[1]["payload"]["stage"] == "llm_request_sending"
        assert pre_connect_events[1]["payload"]["provider"] == "openai"
        assert pre_connect_events[1]["payload"]["model"] == "frontier-test-model"
        assert pre_connect_events[1]["payload"]["base_url"] == base_url
        assert store._RUNS[run_id].meta.get("llm_activity_seen") is None

        allow_headers.set()
        run = store._RUNS[run_id]
        assert run.reader_thread is not None
        run.reader_thread.join(timeout=8.0 if sys.platform == "win32" else 4.0)

        final_snapshot = store.watch_async_step(
            {"run_id": run_id, "mode": "poll", "offset": 0, "since_seq": 0}
        )
        assert final_snapshot["status"] == "succeeded"
        final_types = [e["type"] for e in final_snapshot["events"]]
        assert final_types[:3] == ["syncing", "llm_request_sending", "llm_start"]
        assert "llm_delta" in final_types
        assert final_types[-2:] == ["llm_done", "run_done"]
        seqs = [e["seq"] for e in final_snapshot["events"]]
        assert seqs == list(range(1, len(seqs) + 1))
    finally:
        allow_headers.set()
        if run_id is not None:
            run = store._RUNS.get(run_id)
            if run is not None and run.reader_thread is not None:
                run.reader_thread.join(timeout=5.0)


class _InProcessHostStdin:
    def __init__(self, in_q: queue.Queue[bytes]) -> None:
        self._q = in_q

    def write(self, data: bytes) -> None:
        self._q.put(data)

    async def drain(self) -> None:
        return None


class _InProcessHostProc:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._in_q: queue.Queue[bytes] = queue.Queue()
        self.stdin = _InProcessHostStdin(self._in_q)
        self.stdout = asyncio.StreamReader()
        self.stderr = None
        self.returncode: int | None = None
        self._alive = True
        self._loop = loop
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        def _read_line() -> bytes:
            item = self._in_q.get()
            return item

        def _write_frame(data: bytes) -> None:
            if not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self.stdout.feed_data, data)

        io = HostIo(
            read_line=_read_line,
            write_frame=_write_frame,
            owner_alive_fn=lambda: "ignored" if self._alive else False,
            wire_log_fn=lambda _direction, _data: None,
            request_handler=_host_request_handler,
            write_lock=threading.Lock(),
        )
        _serve_loop_sync(io, os.getpid())
        self.returncode = 0
        if not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self.stdout.feed_eof)

    def stop(self) -> None:
        self._alive = False
        self._in_q.put(b"")
        self._thread.join(timeout=2.0)


def test_host_stdio_stream_subscribe_slow_to_header_delivers_pre_connect_stages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slow_header_server
) -> None:
    state, base_url = slow_header_server
    request_received, allow_headers = state.reset(
        answer_text="host frontier reply", stream_mode=True
    )
    session_path = _prepare_workspace(tmp_path, base_url)
    _isolate_env(monkeypatch, tmp_path)
    monkeypatch.setenv("TOAS_HOST_IGNORE_OWNER_CHECK", "1")
    monkeypatch.setenv("TOAS_HOST_SUBSCRIBE_DEADLINE_CAP_S", "8.0")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")

    async def _run() -> None:
        proc: Any = _InProcessHostProc(asyncio.get_running_loop())
        client = AsyncHostClient(proc, request_timeout_s=8.0)
        try:
            accepted = await client.request(
                "step_async",
                {"workdir": str(tmp_path), "session_path": str(session_path)},
                request_id="req-step",
            )
            run_id = accepted["payload"]["run_id"]
            q = await client.request_stream(
                "stream_subscribe",
                {"run_id": run_id, "mode": "follow", "timeout_s": 8.0},
                request_id="req-sub",
            )

            pre_connect: list[dict] = []
            seen_ack = False
            deadline = time.monotonic() + (10.0 if sys.platform == "win32" else 5.0)
            while time.monotonic() < deadline:
                frame = await asyncio.wait_for(
                    q.get(), timeout=6.0 if sys.platform == "win32" else 3.0
                )
                pl = frame["payload"]
                if pl["kind"] == "push_ack":
                    seen_ack = True
                elif pl["kind"] == "push_event":
                    pre_connect.append(pl["event"])
                    if pl["event"]["type"] == "llm_request_sending":
                        break

            assert seen_ack is True
            assert [e["type"] for e in pre_connect] == ["syncing", "llm_request_sending"]
            assert pre_connect[1]["payload"]["model"] == "frontier-test-model"
            assert await asyncio.to_thread(
                request_received.wait, 5.0 if sys.platform == "win32" else 2.0
            )

            allow_headers.set()
            post_connect: list[dict] = []
            complete_payload: dict | None = None
            while True:
                frame = await asyncio.wait_for(
                    q.get(), timeout=10.0 if sys.platform == "win32" else 5.0
                )
                pl = frame["payload"]
                if pl["kind"] == "push_event":
                    post_connect.append(pl["event"])
                elif pl["kind"] == "push_complete":
                    complete_payload = pl
                    break

            assert complete_payload is not None
            assert complete_payload["complete"] is True
            assert complete_payload["status"] == "succeeded"
            post_types = [e["type"] for e in post_connect]
            assert post_types[0] == "llm_start"
            assert "llm_delta" in post_types
            assert post_types[-2:] == ["llm_done", "run_done"]
        finally:
            allow_headers.set()
            await client.close()
            proc.stop()

    asyncio.run(_run())


def test_start_async_step_cancel_before_headers_terminates_without_llm_done(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slow_header_server
) -> None:
    state, base_url = slow_header_server
    request_received, allow_headers = state.reset(answer_text="frontier-ok", stream_mode=True)
    run_id: str | None = None
    try:
        session_path = _prepare_workspace(tmp_path, base_url)
        _isolate_env(monkeypatch, tmp_path)
        monkeypatch.setattr(worker, "asyncio_runtime_enabled", lambda: False)
        monkeypatch.setenv("TOAS_CANCEL_TERMINAL_TIMEOUT_S", "0.01")

        accepted = worker.start_async_step(
            {"workdir": str(tmp_path), "session_path": str(session_path)},
            normalize_workdir_fn=lambda p: p,
            thinking_stream_enabled_fn=lambda _wd: False,
            prompt_progress_stream_enabled_fn=lambda _wd: False,
            stream_process_output_fn=lambda _run: None,
            wait_for_process_fn=lambda _run: None,
            write_run_event_fn=write_run_event,
        )
        run_id = accepted["run_id"]
        assert request_received.wait(timeout=20.0 if sys.platform == "win32" else 10.0)

        store.cancel_async_step({"run_id": run_id})
        deadline = time.monotonic() + (5.0 if sys.platform == "win32" else 2.0)
        cancelled_view: dict[str, Any] = {}
        while time.monotonic() < deadline:
            cancelled_view = store.watch_async_step(
                {"run_id": run_id, "mode": "poll", "offset": 0, "since_seq": 0}
            )
            if cancelled_view["status"] == "cancelled":
                break
            time.sleep(0.005)
        assert cancelled_view["status"] == "cancelled"
        types = [e["type"] for e in cancelled_view["events"]]
        assert "syncing" in types
        assert "llm_request_sending" in types
        assert "llm_done" not in types
        assert types[-1] == "run_done"
    finally:
        allow_headers.set()
        if run_id is not None:
            run = store._RUNS.get(run_id)
            if run is not None and run.reader_thread is not None:
                run.reader_thread.join(timeout=5.0)


def test_start_async_step_non_streaming_emits_pre_connect_stages_without_llm_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slow_header_server
) -> None:
    state, base_url = slow_header_server
    _request_received, allow_headers = state.reset(answer_text="non-stream ok", stream_mode=False)
    allow_headers.set()
    session_path = _prepare_workspace(tmp_path, base_url)
    _isolate_env(monkeypatch, tmp_path)
    monkeypatch.setattr(worker, "asyncio_runtime_enabled", lambda: False)
    orig_stream_options = worker.StreamOptions
    monkeypatch.setattr(
        worker,
        "StreamOptions",
        lambda s_out, s_think, s_prog, _mode, dbg, dbg_file: orig_stream_options(
            s_out, s_think, s_prog, "disabled", dbg, dbg_file
        ),
    )

    accepted = worker.start_async_step(
        {"workdir": str(tmp_path), "session_path": str(session_path)},
        normalize_workdir_fn=lambda p: p,
        thinking_stream_enabled_fn=lambda _wd: False,
        prompt_progress_stream_enabled_fn=lambda _wd: False,
        stream_process_output_fn=lambda _run: None,
        wait_for_process_fn=lambda _run: None,
        write_run_event_fn=write_run_event,
    )
    run_id = accepted["run_id"]
    run = store._RUNS[run_id]
    assert run.reader_thread is not None
    run.reader_thread.join(timeout=8.0 if sys.platform == "win32" else 4.0)

    snapshot = store.watch_async_step(
        {"run_id": run_id, "mode": "poll", "offset": 0, "since_seq": 0}
    )
    assert snapshot["status"] == "succeeded"
    events = snapshot["events"]
    assert [e["type"] for e in events] == [
        "syncing",
        "llm_request_sending",
        "llm_delta",
        "projection_delta",
        "projection_done",
        "llm_done",
        "run_done",
    ]
    assert events[1]["payload"]["stream"] is False
