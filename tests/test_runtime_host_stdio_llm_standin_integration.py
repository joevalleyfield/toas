from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from toas.cli_demo_async_client import AsyncHostClient

pytestmark = pytest.mark.slow

_STREAM_GATE = threading.Event()
_FIRST_CHUNK_SENT = threading.Event()
_STREAM_TOKEN_COUNT = 60
_STREAM_DELAY_S = 0.03
_STREAM_SCRIPT: list[dict[str, object]] | None = None
_REJECT_NULL_MAX_TOKENS = False
_FORCED_ERROR_RESPONSE: dict[str, object] | None = None
_STREAM_SCRIPT_RESOLVER: object = None


class _ResubscribingStream:
    """Keep observing across normal bounded host subscriptions."""

    def __init__(self, client, payload, request_id, queue):
        self.client = client
        self.payload = dict(payload)
        self.request_id = request_id
        self.queue = queue
        self.renewals = 0

    async def get(self):
        while True:
            frame = await self.queue.get()
            payload = frame.get("payload") or {}
            if (
                payload.get("kind") != "push_complete"
                or payload.get("complete") is True
                or payload.get("reason") not in {"idle_timeout", "request_deadline"}
            ):
                return frame
            observer = payload.get("observer") or {}
            self.payload["since_seq"] = max(
                self.payload.get("since_seq", 0), observer.get("last_seq", 0)
            )
            self.renewals += 1
            self.queue = await self.client.request_stream(
                "stream_subscribe",
                self.payload,
                request_id=f"{self.request_id}-renew-{self.renewals}",
            )


async def _subscribe(client, payload, *, request_id):
    queue = await client.request_stream("stream_subscribe", payload, request_id=request_id)
    return _ResubscribingStream(client, payload, request_id, queue)


def test_subscription_renews_from_last_sequence_and_preserves_terminal_frames():
    async def scenario():
        calls = []
        batches = [
            [
                {
                    "payload": {
                        "kind": "push_complete",
                        "complete": False,
                        "reason": "idle_timeout",
                        "observer": {"last_seq": 42},
                    }
                }
            ],
            [
                {"payload": {"kind": "push_event", "event": {"seq": 43}}},
                {"payload": {"kind": "push_complete", "complete": True}},
            ],
        ]

        class Client:
            async def request_stream(self, op, payload, *, request_id):
                calls.append((op, dict(payload), request_id))
                queue = asyncio.Queue()
                for frame in batches.pop(0):
                    queue.put_nowait(frame)
                return queue

        stream = await _subscribe(Client(), {"run_id": "r1"}, request_id="observe")
        assert (await stream.get())["payload"]["event"]["seq"] == 43
        assert (await stream.get())["payload"]["complete"] is True
        assert calls == [
            ("stream_subscribe", {"run_id": "r1"}, "observe"),
            ("stream_subscribe", {"run_id": "r1", "since_seq": 42}, "observe-renew-1"),
        ]
        error = {
            "payload": {"kind": "push_complete", "complete": False, "reason": "upstream_error"}
        }
        stream.queue.put_nowait(error)
        assert await stream.get() == error
        assert stream.renewals == 1

    asyncio.run(scenario())


def _host_env() -> dict[str, str]:
    env = dict(os.environ)
    project_root = Path(__file__).resolve().parents[1]
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(project_root / "src"), existing]))
    return env


def _stream_chunk(
    *,
    content: str | None = None,
    reasoning: str | None = None,
    wait_for_gate: bool = False,
    delay_s: float = 0.0,
) -> dict[str, object]:
    delta: dict[str, str] = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    return {
        "kind": "chunk",
        "delta": delta,
        "wait_for_gate": wait_for_gate,
        "delay_s": delay_s,
    }


def _default_stream_script() -> list[dict[str, object]]:
    script: list[dict[str, object]] = []
    for i in range(_STREAM_TOKEN_COUNT):
        script.append(
            _stream_chunk(
                content=f" tok{i:02d}",
                wait_for_gate=(i == 1),
                delay_s=_STREAM_DELAY_S,
            )
        )
    script.append({"kind": "done"})
    return script


def _active_stream_script(raw_body: bytes = b"") -> list[dict[str, object]]:
    if callable(_STREAM_SCRIPT_RESOLVER):
        return list(_STREAM_SCRIPT_RESOLVER(raw_body))
    return list(_STREAM_SCRIPT) if _STREAM_SCRIPT is not None else _default_stream_script()


class _FakeLlmHandler(BaseHTTPRequestHandler):
    server_version = "FakeLLM/1.0"
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:  # noqa: N802
        gemini = self.path == "/v1beta/models/fake-model:streamGenerateContent?alt=sse"
        if self.path != "/v1/chat/completions" and not gemini:
            self.send_response(404)
            self.end_headers()
            return
        content_len = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(content_len)
        if _FORCED_ERROR_RESPONSE is not None:
            encoded = json.dumps(_FORCED_ERROR_RESPONSE).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
            self.wfile.flush()
            return
        if _REJECT_NULL_MAX_TOKENS:
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                body = None
            if isinstance(body, dict) and "max_tokens" in body and body["max_tokens"] is None:
                payload = {
                    "error": {
                        "code": 400,
                        "message": "Field 'max_tokens': [json.exception.type_error.302] type must be number, but is null",
                        "type": "invalid_request_error",
                    }
                }
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                self.wfile.flush()
                return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        first_chunk_sent = False
        for action in _active_stream_script(raw):
            kind = action.get("kind")
            if kind == "chunk":
                if action.get("wait_for_gate"):
                    _STREAM_GATE.wait(timeout=5.0)
                payload = {
                    "id": "chatcmpl-fake",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": "fake-model",
                    "choices": [
                        {"index": 0, "delta": action.get("delta") or {}, "finish_reason": None}
                    ],
                }
                if gemini:
                    delta = action.get("delta") or {}
                    payload = {"candidates": [{"content": {"parts": [{"text": delta["content"]}]}}]}
                try:
                    self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
                    self.wfile.flush()
                except OSError:
                    return
                if not first_chunk_sent:
                    _FIRST_CHUNK_SENT.set()
                    first_chunk_sent = True
                delay_s = action.get("delay_s")
                if isinstance(delay_s, (int, float)) and delay_s > 0:
                    time.sleep(delay_s)
                continue
            if kind == "done":
                if gemini:
                    self.close_connection = True
                    return
                try:
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except OSError:
                    return
                return
            if kind == "invalid_json":
                self.wfile.write(b"data: {not-json}\n\n")
                self.wfile.flush()
                self.close_connection = True
                return
            if kind == "close":
                self.close_connection = True
                return

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return


def _start_fake_llm_server() -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeLlmHandler)
    # poll_interval=0.01 so shutdown() returns quickly instead of waiting
    # up to 500ms for the default 0.5s select timeout
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    host, port = server.server_address
    return server, thread, f"http://{host}:{port}/v1"


class _SharedHostSession:
    """Module-scoped host stdio subprocess + fake LLM server on a dedicated event loop."""

    def __init__(self, host_dir: Path) -> None:
        self.host_dir = host_dir
        self.debug_log = host_dir / "host-stream-debug.jsonl"
        (host_dir / "toas.toml").write_text(
            f'[diagnostics]\nlog_level = "DEBUG"\nlog_file = {str(self.debug_log)!r}\n',
            encoding="utf-8",
        )
        self.llm_server, self.llm_thread, self.llm_base_url = _start_fake_llm_server()
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self.proc: asyncio.subprocess.Process | None = None
        self.client: AsyncHostClient | None = None
        self.run(self._start_host())

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    async def _start_host(self) -> None:
        env = _host_env()
        for key in list(env):
            if key.startswith("TOAS_LLM_"):
                env.pop(key, None)
        fake_home = self.host_dir / "home"
        fake_home.mkdir(exist_ok=True)
        env["HOME"] = str(fake_home)
        env["USERPROFILE"] = str(fake_home)
        env["XDG_CONFIG_HOME"] = str(fake_home / ".config")
        env["TOAS_HOST_STDIO_JSON"] = "1"
        env["TOAS_HOST_IGNORE_OWNER_CHECK"] = "1"
        env["TOAS_RPC_MODE"] = "off"
        env["TOAS_LLM_MODEL"] = "fake-model"
        env["TOAS_LLM_API_KEY"] = "not-needed"
        env["TOAS_STREAM_THINKING"] = "1"
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "toas",
            "host",
            "serve",
            "--owner-pid",
            str(os.getpid()),
            "--stdio-json",
            cwd=str(self.host_dir),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self.client = AsyncHostClient(
            self.proc, request_timeout_s=25.0 if sys.platform == "win32" else 10.0
        )

    def write_workdir_config(
        self,
        workdir: Path,
        *,
        provider: str = "openai",
        extra_toml: str | None = None,
    ) -> None:
        base_url = (
            self.llm_base_url.removesuffix("/v1")
            if provider == "gemini-rest"
            else self.llm_base_url
        )
        parts = [f'[llm]\nprovider = "{provider}"\nbase_url = "{base_url}"\nmodel = "fake-model"\n']
        if extra_toml:
            parts.append(extra_toml)
        (workdir / "toas.toml").write_text("\n".join(parts), encoding="utf-8")

    def debug_log_offset(self) -> int:
        return self.debug_log.stat().st_size if self.debug_log.exists() else 0

    def slice_debug_log(self, start_offset: int, dest: Path) -> Path:
        data = self.debug_log.read_bytes()[start_offset:] if self.debug_log.exists() else b""
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return dest

    def run(self, coro):
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return future.result(timeout=40.0 if sys.platform == "win32" else 20.0)
        except BaseException:
            future.cancel()
            raise

    async def _shutdown_host(self) -> None:
        if self.client is not None:
            await self.client.close()
        if self.proc is not None and self.proc.returncode is None:
            self.proc.terminate()
            await self.proc.wait()

    def close(self) -> None:
        try:
            self.run(self._shutdown_host())
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self._thread.join(timeout=2.0)
            self.loop.close()
            self.llm_server.shutdown()
            self.llm_server.server_close()
            self.llm_thread.join(timeout=1.0)


@pytest.fixture(scope="module")
def shared_host(tmp_path_factory: pytest.TempPathFactory):
    session = _SharedHostSession(tmp_path_factory.mktemp("shared-host"))
    try:
        yield session
    finally:
        session.close()


async def _run_scenario(
    shared_host: _SharedHostSession, tmp_path: Path, *, provider: str = "openai"
) -> None:
    global _STREAM_TOKEN_COUNT, _STREAM_DELAY_S, _STREAM_SCRIPT
    _STREAM_TOKEN_COUNT = 60
    _STREAM_DELAY_S = 0.03
    _STREAM_SCRIPT = None
    if provider == "gemini-rest":
        _STREAM_SCRIPT = [
            _stream_chunk(content="First chunk."),
            _stream_chunk(content=" Released chunk.", wait_for_gate=True),
            {"kind": "done"},
        ]
    _STREAM_GATE.clear()
    _FIRST_CHUNK_SENT.clear()
    (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".toas" / "session.md").write_text(
        "## TOAS:USER\n\nstream a response\n", encoding="utf-8"
    )
    shared_host.write_workdir_config(tmp_path, provider=provider)
    client = shared_host.client
    assert client is not None
    try:
        step = await client.request(
            "step_async", {"workdir": str(tmp_path)}, request_id=f"llm-step-{provider}"
        )
        assert step.get("ok") is True
        run_id = (step.get("payload") or {}).get("run_id")
        assert isinstance(run_id, str) and run_id

        q = await _subscribe(
            client,
            {"run_id": run_id, "timeout_s": 3.0},
            request_id=f"llm-subscribe-{provider}",
        )

        frame = await asyncio.wait_for(q.get(), timeout=8.0)
        assert (frame.get("payload") or {}).get("kind") == "push_ack"

        saw_delta = False
        delta_count = 0
        while not saw_delta:
            frame = await asyncio.wait_for(q.get(), timeout=8.0)
            payload = frame.get("payload") or {}
            if payload.get("kind") != "push_event":
                continue
            event = payload.get("event") or {}
            if event.get("lane") == "llm_answer" and event.get("phase") == "delta":
                saw_delta = True
                delta_count += 1
                break

        assert _FIRST_CHUNK_SENT.is_set()
        cancel = await client.request(
            "cancel", {"run_id": run_id}, request_id=f"llm-cancel-{provider}"
        )
        assert (cancel.get("payload") or {}).get("status") == "cancelling"
        forced_cancel = await client.request(
            "cancel",
            {"run_id": run_id},
            request_id=f"llm-cancel-force-{provider}",
        )
        assert (forced_cancel.get("payload") or {}).get("status") == "cancelled"
        if provider == "gemini-rest":
            # The worker is still blocked in the provider, even though the host
            # has published the terminal cancellation.
            early_watch = await client.request(
                "watch", {"run_id": run_id}, request_id="early-watch"
            )
            assert early_watch["payload"]["status"] == "cancelled"
        _STREAM_GATE.set()

        terminal_statuses: list[str] = []
        saw_complete = False
        completion_payload: dict[str, object] = {}
        while not saw_complete:
            frame = await asyncio.wait_for(q.get(), timeout=8.0)
            payload = frame.get("payload") or {}
            kind = payload.get("kind")
            if kind == "push_event":
                event = payload.get("event") or {}
                if event.get("lane") == "llm_answer" and event.get("phase") == "delta":
                    delta_count += 1
                if event.get("phase") == "end":
                    status = (event.get("payload") or {}).get("status")
                    if isinstance(status, str) and status:
                        terminal_statuses.append(status)
            if kind == "push_complete":
                if payload.get("complete") is True:
                    completion_payload = payload
                    saw_complete = True
                else:
                    q = await _subscribe(
                        client,
                        {"run_id": run_id, "timeout_s": 3.0},
                        request_id=f"llm-subscribe-catchup-{provider}",
                    )
        assert completion_payload.get("complete") is True
        assert completion_payload.get("status") == "cancelled"
        assert "succeeded" not in terminal_statuses
        # Evidence of truncation: full stream would emit 60 deltas.
        assert delta_count < 60
        if provider == "gemini-rest":
            journal = tmp_path / ".toas" / "events.jsonl"

            def read_records():
                if not journal.exists():
                    return []
                return [json.loads(line) for line in journal.read_text().splitlines()]

            async def wait_for_run_audit():
                while True:
                    records = read_records()
                    run_statuses = [
                        record["payload"]["status"]
                        for record in records
                        if record.get("kind") == "run" and record["payload"]["run_id"] == run_id
                    ]
                    if any(status != "started" for status in run_statuses):
                        return records, run_statuses
                    await asyncio.sleep(0.01)

            records, run_statuses = await asyncio.wait_for(wait_for_run_audit(), timeout=5)
            assert run_statuses == ["started", "cancelled"]
            assert any(
                record.get("kind") == "llm_call"
                and "run cancelled by user" in record["payload"].get("error", "")
                for record in records
            )
            assert all(record.get("role") != "assistant" for record in records)
            assert all(
                record.get("kind") not in {"tool_request", "tool_result"} for record in records
            )
            settled_watch = await client.request(
                "watch", {"run_id": run_id}, request_id="settled-watch"
            )
            assert settled_watch["payload"]["status"] == "cancelled"
            events = settled_watch["payload"]["events"]
            assert [
                event["payload"]["status"] for event in events if event["type"] == "run_done"
            ] == ["cancelled"]
            assert all(event["type"] != "error" for event in events)

            late = await _subscribe(
                client, {"run_id": run_id, "timeout_s": 3.0}, request_id="late-subscribe"
            )
            while True:
                payload = (await asyncio.wait_for(late.get(), timeout=8.0))["payload"]
                if payload["kind"] == "push_complete":
                    assert payload["complete"] is True
                    assert payload["status"] == "cancelled"
                    break
    finally:
        _STREAM_GATE.set()
        _STREAM_SCRIPT = None


def test_host_stdio_with_llm_standin_cancel_stream_shape(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    shared_host.run(_run_scenario(shared_host, tmp_path))


def test_host_stdio_gemini_late_packet_preserves_terminal_cancel(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    shared_host.run(_run_scenario(shared_host, tmp_path, provider="gemini-rest"))


async def _run_scenario_time_ally(shared_host: _SharedHostSession, tmp_path: Path) -> None:
    global _STREAM_TOKEN_COUNT, _STREAM_DELAY_S, _STREAM_SCRIPT
    _STREAM_GATE.set()
    _FIRST_CHUNK_SENT.clear()
    _STREAM_TOKEN_COUNT = 400
    _STREAM_DELAY_S = 0.02
    _STREAM_SCRIPT = None
    (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".toas" / "session.md").write_text(
        "## TOAS:USER\n\nstream a response\n", encoding="utf-8"
    )
    shared_host.write_workdir_config(tmp_path)
    log_offset = shared_host.debug_log_offset()
    client = shared_host.client
    assert client is not None
    try:
        step = await client.request(
            "step_async", {"workdir": str(tmp_path)}, request_id="llm-step-time"
        )
        assert step.get("ok") is True
        run_id = (step.get("payload") or {}).get("run_id")
        assert isinstance(run_id, str) and run_id

        q = await _subscribe(
            client,
            {"run_id": run_id, "timeout_s": 3.0},
            request_id="llm-subscribe-time",
        )
        frame = await asyncio.wait_for(q.get(), timeout=8.0)
        assert (frame.get("payload") or {}).get("kind") == "push_ack"

        saw_delta = False
        delta_count = 0
        while not saw_delta:
            frame = await asyncio.wait_for(q.get(), timeout=8.0)
            payload = frame.get("payload") or {}
            if payload.get("kind") != "push_event":
                continue
            event = payload.get("event") or {}
            if event.get("lane") == "llm_answer" and event.get("phase") == "delta":
                saw_delta = True
                delta_count += 1
                break

        # The first cancel records observation intent while tokens keep flowing.
        # Escalate explicitly, then measure terminal cancellation against the
        # remaining ~8s stream rather than mistaking subscription expiry for EOF.
        cancel_started = time.monotonic()
        cancel = await client.request("cancel", {"run_id": run_id}, request_id="llm-cancel-time")
        assert (cancel.get("payload") or {}).get("status") in {"cancelling", "cancelled"}
        forced = await client.request(
            "cancel", {"run_id": run_id}, request_id="llm-cancel-time-force"
        )
        assert (forced.get("payload") or {}).get("status") == "cancelled"

        terminal_statuses: list[str] = []
        saw_complete = False
        while not saw_complete:
            frame = await asyncio.wait_for(q.get(), timeout=4.0)
            payload = frame.get("payload") or {}
            kind = payload.get("kind")
            if kind == "push_event":
                event = payload.get("event") or {}
                if event.get("lane") == "llm_answer" and event.get("phase") == "delta":
                    delta_count += 1
                if event.get("phase") == "end":
                    status = (event.get("payload") or {}).get("status")
                    if isinstance(status, str) and status:
                        terminal_statuses.append(status)
            if kind == "push_complete":
                assert payload.get("complete") is True
                assert payload.get("status") == "cancelled"
                complete_at = time.monotonic()
                saw_complete = True
        if terminal_statuses:
            assert "succeeded" not in terminal_statuses
        else:
            # Accept the race where cancellation reaches terminal completion
            # before a terminal end-status event is observed on the stream.
            assert saw_complete
        assert delta_count < _STREAM_TOKEN_COUNT
        full_stream_s = _STREAM_TOKEN_COUNT * _STREAM_DELAY_S
        # Cancel should terminate well before natural stream completion.
        # Keep this relative to configured stream duration for CI stability.
        assert (complete_at - cancel_started) < (full_stream_s * 0.6)
    finally:
        _STREAM_SCRIPT = None
    from toas.runtime.stream_pacing_summary import summarize_stream_pacing_file

    debug_path = shared_host.slice_debug_log(
        log_offset, tmp_path / ".toas" / "host-stream-debug.jsonl"
    )
    summary = summarize_stream_pacing_file(debug_path)
    emit_count = summary["emit_events"]["count"]
    assert emit_count >= 1
    # Guardrail: when cancellation leaves enough batches to measure, we should
    # not degrade to coarse burst cadence.
    p95_ms = summary["inter_emit_ms"]["p95_ms"]
    if emit_count >= 2 and p95_ms is not None:
        assert p95_ms < 250.0


def test_host_stdio_with_llm_standin_cancel_stream_shape_time_ally(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    shared_host.run(_run_scenario_time_ally(shared_host, tmp_path))


async def _run_terminal_shape_scenario(
    tmp_path: Path,
    *,
    script: list[dict[str, object]],
    prompt: str = "stream a response",
    stream_thinking: bool = False,
    env_extra: dict[str, str] | None = None,
    config_text: str | None = None,
    shared_host: _SharedHostSession | None = None,
) -> dict[str, object]:
    global _STREAM_SCRIPT
    _STREAM_GATE.set()
    _FIRST_CHUNK_SENT.clear()
    _STREAM_SCRIPT = script
    session_path = tmp_path / ".toas" / "session.md"
    session_path.parent.mkdir(parents=True, exist_ok=True)
    session_path.write_text(f"## TOAS:USER\n\n{prompt}\n", encoding="utf-8")

    own_proc: asyncio.subprocess.Process | None = None
    own_client: AsyncHostClient | None = None
    llm_server: ThreadingHTTPServer | None = None
    llm_thread: threading.Thread | None = None
    if shared_host is not None and not env_extra:
        shared_host.write_workdir_config(tmp_path, extra_toml=config_text)
        client = shared_host.client
        assert client is not None
    else:
        if config_text is not None:
            (tmp_path / "toas.toml").write_text(config_text, encoding="utf-8")
        llm_server, llm_thread, llm_base_url = _start_fake_llm_server()
        env = _host_env()
        env["TOAS_HOST_STDIO_JSON"] = "1"
        env["TOAS_HOST_IGNORE_OWNER_CHECK"] = "1"
        env["TOAS_RPC_MODE"] = "off"
        env["TOAS_LLM_BASE_URL"] = llm_base_url
        env["TOAS_LLM_MODEL"] = "fake-model"
        env["TOAS_LLM_API_KEY"] = "not-needed"
        if stream_thinking:
            env["TOAS_STREAM_THINKING"] = "1"
        if env_extra:
            env.update(env_extra)
        own_proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "toas",
            "host",
            "serve",
            "--owner-pid",
            str(os.getpid()),
            "--stdio-json",
            cwd=str(tmp_path),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        own_client = AsyncHostClient(own_proc, request_timeout_s=8.0)
        client = own_client

    frames: list[dict] = []
    req_tag = tmp_path.name
    try:
        step = await client.request(
            "step_async", {"workdir": str(tmp_path)}, request_id=f"shape-step-{req_tag}"
        )
        assert step.get("ok") is True
        run_id = (step.get("payload") or {}).get("run_id")
        assert isinstance(run_id, str) and run_id
        q = await _subscribe(
            client,
            {"run_id": run_id, "timeout_s": 3.0},
            request_id=f"shape-subscribe-{req_tag}",
        )
        while True:
            frame = await asyncio.wait_for(q.get(), timeout=8.0)
            frames.append(frame)
            payload = frame.get("payload") or {}
            if payload.get("kind") == "push_complete":
                break
        deadline = time.monotonic() + 8.0
        payload = {}
        while True:
            final = await client.request(
                "watch",
                {"run_id": run_id, "offset": 0, "since_seq": 0, "mode": "poll"},
                request_id=f"shape-watch-{req_tag}",
            )
            payload = final.get("payload") or {}
            if payload.get("status") in {"succeeded", "failed", "cancelled"}:
                break
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.01)
        return {
            "run_id": run_id,
            "frames": frames,
            "watch": payload,
            "session_text": session_path.read_text(encoding="utf-8"),
            "events_text": (tmp_path / ".toas" / "events.jsonl").read_text(encoding="utf-8"),
            "error_log_text": (
                (tmp_path / ".toas" / "error.log").read_text(encoding="utf-8")
                if (tmp_path / ".toas" / "error.log").exists()
                else ""
            ),
            "wire_log_text": (
                (tmp_path / ".toas" / "host-stdio-wire.log").read_text(encoding="utf-8")
                if (tmp_path / ".toas" / "host-stdio-wire.log").exists()
                else ""
            ),
        }
    finally:
        if own_client is not None:
            await own_client.close()
        if own_proc is not None and own_proc.returncode is None:
            own_proc.terminate()
            await own_proc.wait()
        if llm_server is not None:
            llm_server.shutdown()
            llm_server.server_close()
        if llm_thread is not None:
            llm_thread.join(timeout=1.0)
        _STREAM_SCRIPT = None


def test_host_stdio_streams_user_marker_before_model_answer(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    prompt = "Stream this from an undecorated turn."
    out = shared_host.run(
        _run_terminal_shape_scenario(
            tmp_path,
            script=[_stream_chunk(content="Done."), {"kind": "done"}],
            prompt=prompt,
            config_text='[session]\ntelemetry_decorations = "compact"\n',
            shared_host=shared_host,
        )
    )
    events = [
        frame["payload"]["event"]
        for frame in out["frames"]
        if frame["payload"]["kind"] == "push_event"
    ]

    assert out["watch"]["status"] == "succeeded"
    (marker_event,) = (event for event in events if event["type"] == "marker_decorations")
    (marker,) = marker_event["payload"]["markers"]
    assert marker["role"] == "user"
    assert marker["content"] == prompt
    assert marker["marker"].startswith("## TOAS:USER [alpha ")
    assert "*" in marker["marker"]
    answer = next(event for event in events if event["type"] == "llm_delta")
    assert marker_event["seq"] < answer["seq"]
    assert out["session_text"] == f"## TOAS:USER\n\n{prompt}\n"


def test_host_stdio_explicit_shell_projects_after_provisional_output(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    out = shared_host.run(
        _run_terminal_shape_scenario(
            tmp_path,
            script=[],
            prompt="$ echo /path/to/working-director",
            shared_host=shared_host,
        )
    )

    events = [
        (frame.get("payload") or {}).get("event") or {}
        for frame in out["frames"]
        if (frame.get("payload") or {}).get("kind") == "push_event"
    ]
    event_types = [event.get("type") for event in events]
    assert "tool_progress" in event_types
    assert "tool_done" in event_types
    assert "projection_delta" in event_types
    assert "run_done" in event_types
    projection_index = event_types.index("projection_delta")
    run_done_index = event_types.index("run_done")
    assert projection_index < run_done_index
    projection_text = "".join(
        str((event.get("payload") or {}).get("text") or "")
        for event in events
        if event.get("type") == "projection_delta"
    )
    assert projection_text.count("## RESULT") == 1
    assert "/path/to/working-director" in projection_text
    assert out["watch"]["status"] == "succeeded"


def test_host_stdio_timed_explicit_shell_keeps_provisional_and_final_projection(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    out = shared_host.run(
        _run_terminal_shape_scenario(
            tmp_path,
            script=[],
            prompt="$ printf provisional\\n; sleep 0.02; printf final\\n",
            shared_host=shared_host,
        )
    )

    events = [
        (frame.get("payload") or {}).get("event") or {}
        for frame in out["frames"]
        if (frame.get("payload") or {}).get("kind") == "push_event"
    ]
    tool_text = "".join(
        str((event.get("payload") or {}).get("text") or "")
        for event in events
        if event.get("type") == "tool_progress"
    )
    projection_text = "".join(
        str((event.get("payload") or {}).get("text") or "")
        for event in events
        if event.get("type") == "projection_delta"
    )
    assert "provisional" in tool_text
    assert "final" in projection_text
    assert projection_text.count("## RESULT") == 1
    assert [event.get("type") for event in events].index("projection_delta") < [
        event.get("type") for event in events
    ].index("run_done")


def test_host_stdio_multi_tool_plan_projects_ordered_results(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    out = shared_host.run(
        _run_terminal_shape_scenario(
            tmp_path,
            script=[],
            prompt=(
                "```yaml\n"
                "- operation: echo\n"
                "  arguments:\n"
                "    text: alpha\n"
                "- operation: echo\n"
                "  arguments:\n"
                "    text: beta\n"
                "```"
            ),
            shared_host=shared_host,
        )
    )

    projection_text = "".join(
        str(((frame.get("payload") or {}).get("event") or {}).get("payload", {}).get("text") or "")
        for frame in out["frames"]
        if (frame.get("payload") or {}).get("kind") == "push_event"
        and ((frame.get("payload") or {}).get("event") or {}).get("type") == "projection_delta"
    )
    assert projection_text.count("## RESULT") == 2
    assert projection_text.index("[OK] echo: alpha") < projection_text.index("[OK] echo: beta")
    assert out["watch"]["status"] == "succeeded"


def test_host_stdio_llm_request_shape_failure_surfaces_error(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    global _FORCED_ERROR_RESPONSE
    _FORCED_ERROR_RESPONSE = {
        "error": {
            "code": 400,
            "message": "forced llm failure for surfacing test",
            "type": "invalid_request_error",
        }
    }
    try:
        out = shared_host.run(
            _run_terminal_shape_scenario(
                tmp_path,
                script=[{"kind": "done"}],
                prompt="force llm backend failure",
                shared_host=shared_host,
            )
        )
    finally:
        _FORCED_ERROR_RESPONSE = None

    watch = out["watch"]
    assert watch["status"] == "failed", {
        "watch": watch,
        "frames": out["frames"],
        "wire_log_text": out["wire_log_text"],
        "error_log_text": out["error_log_text"],
    }
    assert "forced llm failure" in (watch.get("error") or "")
    push_events = [
        (frame.get("payload") or {}).get("event") or {}
        for frame in out["frames"]
        if (frame.get("payload") or {}).get("kind") == "push_event"
    ]
    error_events = [event for event in push_events if event.get("type") == "error"]
    assert error_events
    assert "forced llm failure" in (((error_events[-1].get("payload") or {}).get("message")) or "")
    push_complete = next(
        (frame.get("payload") or {})
        for frame in out["frames"]
        if (frame.get("payload") or {}).get("kind") == "push_complete"
    )
    assert push_complete.get("status") == "failed"
    assert "forced llm failure" in (push_complete.get("error") or "")


def test_host_stdio_llm_standin_reasoning_only_clean_eof_shape(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    out = shared_host.run(
        _run_terminal_shape_scenario(
            tmp_path,
            script=[
                _stream_chunk(reasoning="thinking line 1\n"),
                _stream_chunk(reasoning="thinking line 2\n"),
                {"kind": "done"},
            ],
            prompt="emit reasoning only then stop cleanly",
            stream_thinking=True,
            shared_host=shared_host,
        )
    )

    watch = out["watch"]
    assert watch["status"] == "succeeded"
    event_types = [
        ((frame.get("payload") or {}).get("event") or {}).get("type")
        for frame in out["frames"]
        if (frame.get("payload") or {}).get("kind") == "push_event"
    ]
    assert "llm_reasoning" in event_types
    assert "llm_done" in event_types
    assert "llm_delta" not in event_types
    assert "projection_delta" in event_types
    assert watch.get("error") in {None, ""}
    projection_text = "".join(
        str((event.get("payload") or {}).get("text") or "")
        for frame in out["frames"]
        if (frame.get("payload") or {}).get("kind") == "push_event"
        for event in [(frame.get("payload") or {}).get("event") or {}]
        if event.get("lane") == "projection" and event.get("phase") == "delta"
    )
    assert (
        "[WARN] no answer arrived; using already-streamed reasoning as the substantive completion"
        in projection_text
    )
    assert '"role": "assistant"' in out["events_text"]
    assert "thinking line 1" in out["events_text"]
    assert "thinking line 2" in out["events_text"]


def test_host_stdio_llm_standin_partial_answer_abrupt_close_shape(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    out = shared_host.run(
        _run_terminal_shape_scenario(
            tmp_path,
            script=[
                _stream_chunk(content="partial answer"),
                {"kind": "invalid_json"},
            ],
            prompt="emit partial answer then drop connection",
            shared_host=shared_host,
        )
    )

    watch = out["watch"]
    assert watch["status"] == "succeeded"
    assert any(e.get("type") == "llm_delta" for e in watch.get("events", []))
    assert '"role": "assistant"' in out["events_text"]
    assert "partial answer" in out["events_text"]


async def _run_reasoning_cancel_scenario(
    shared_host: _SharedHostSession, tmp_path: Path
) -> dict[str, object]:
    global _STREAM_SCRIPT
    _STREAM_GATE.clear()
    _FIRST_CHUNK_SENT.clear()
    _STREAM_SCRIPT = [
        _stream_chunk(reasoning="thinking before cancel\n"),
        _stream_chunk(reasoning="should not fully drain\n", wait_for_gate=True, delay_s=0.03),
        _stream_chunk(reasoning="extra trailing reasoning\n", delay_s=0.03),
        {"kind": "done"},
    ]
    session_path = tmp_path / ".toas" / "session.md"
    session_path.parent.mkdir(parents=True, exist_ok=True)
    session_path.write_text("## TOAS:USER\n\nreasoning cancel case\n", encoding="utf-8")
    shared_host.write_workdir_config(tmp_path)
    client = shared_host.client
    assert client is not None
    frames: list[dict] = []
    try:
        step = await client.request(
            "step_async", {"workdir": str(tmp_path)}, request_id="reasoning-cancel-step"
        )
        run_id = (step.get("payload") or {}).get("run_id")
        assert isinstance(run_id, str) and run_id
        q = await _subscribe(
            client,
            {"run_id": run_id, "timeout_s": 3.0},
            request_id="reasoning-cancel-subscribe",
        )
        while True:
            frame = await asyncio.wait_for(q.get(), timeout=8.0)
            frames.append(frame)
            payload = frame.get("payload") or {}
            if payload.get("kind") == "push_event":
                event = payload.get("event") or {}
                if event.get("lane") == "llm_reasoning" and event.get("phase") == "delta":
                    break
        cancel = await client.request("cancel", {"run_id": run_id}, request_id="reasoning-cancel")
        assert (cancel.get("payload") or {}).get("status") == "cancelling"
        forced_cancel = await client.request(
            "cancel",
            {"run_id": run_id},
            request_id="reasoning-cancel-force",
        )
        assert (forced_cancel.get("payload") or {}).get("status") == "cancelled"
        _STREAM_GATE.set()
        while True:
            frame = await asyncio.wait_for(q.get(), timeout=8.0)
            frames.append(frame)
            payload = frame.get("payload") or {}
            if payload.get("kind") == "push_complete":
                break
        final = await client.request(
            "watch",
            {"run_id": run_id, "offset": 0, "since_seq": 0, "mode": "poll"},
            request_id="reasoning-cancel-watch",
        )
        return {"frames": frames, "watch": (final.get("payload") or {})}
    finally:
        _STREAM_GATE.set()
        _STREAM_SCRIPT = None


def test_host_stdio_llm_standin_reasoning_cancel_shape(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    out = shared_host.run(_run_reasoning_cancel_scenario(shared_host, tmp_path))
    watch = out["watch"]
    assert watch["status"] == "cancelled"
    reasoning_events = [
        (frame.get("payload") or {}).get("event")
        for frame in out["frames"]
        if (frame.get("payload") or {}).get("kind") == "push_event"
    ]
    reasoning_texts = [
        (event.get("payload") or {}).get("text")
        for event in reasoning_events
        if isinstance(event, dict) and event.get("lane") == "llm_reasoning"
    ]
    assert reasoning_texts
    assert len(reasoning_texts) < 3


async def _run_user_lane_tool_pacing_scenario(
    shared_host: _SharedHostSession, tmp_path: Path
) -> dict:
    # Emit 12 paced tool lines in one Python process (avoids shell `sleep` forks on macOS).
    py = Path(sys.executable).as_posix()
    cmd = (
        f'$ "{py}" -c "import time; '
        "[print(f'tool-delta-{i:03d}-padding-to-reach-400-bytes', flush=True) or time.sleep(0.01) "
        'for i in range(1, 13)]"'
    )
    (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".toas" / "session.md").write_text(f"## TOAS:USER\n\n{cmd}\n", encoding="utf-8")
    shared_host.write_workdir_config(tmp_path)
    log_offset = shared_host.debug_log_offset()
    client = shared_host.client
    assert client is not None
    tool_delta_ts: list[float] = []
    tool_bytes = 0
    step = await client.request("step_async", {"workdir": str(tmp_path)}, request_id="tool-step")
    assert step.get("ok") is True
    run_id = (step.get("payload") or {}).get("run_id")
    assert isinstance(run_id, str) and run_id
    q = await _subscribe(
        client,
        {"run_id": run_id, "timeout_s": 5.0},
        request_id="tool-subscribe",
    )
    saw_complete = False
    started = time.monotonic()
    deadline = started + 8.0
    while not saw_complete and time.monotonic() < deadline:
        remaining = max(0.05, deadline - time.monotonic())
        try:
            frame = await asyncio.wait_for(q.get(), timeout=min(1.0, remaining))
        except TimeoutError:
            continue
        payload = frame.get("payload") or {}
        kind = payload.get("kind")
        if kind == "push_event":
            event = payload.get("event") or {}
            if event.get("lane") == "tool" and event.get("phase") == "delta":
                text = (event.get("payload") or {}).get("text")
                if isinstance(text, str):
                    tool_delta_ts.append(time.monotonic())
                    tool_bytes += len(text.encode("utf-8"))
        elif kind == "push_complete" and payload.get("complete") is True:
            saw_complete = True
    ended = time.monotonic()
    from toas.runtime.stream_pacing_summary import summarize_stream_pacing_file

    debug_path = shared_host.slice_debug_log(
        log_offset, tmp_path / ".toas" / "host-stream-debug.jsonl"
    )
    summary = summarize_stream_pacing_file(debug_path)
    gaps_ms = [
        (tool_delta_ts[i] - tool_delta_ts[i - 1]) * 1000.0 for i in range(1, len(tool_delta_ts))
    ]
    gaps_sorted = sorted(gaps_ms)
    p95 = gaps_sorted[int(0.95 * (len(gaps_sorted) - 1))] if gaps_sorted else None
    duration_s = max(1e-9, ended - started)
    return {
        "tool_delta_count": len(tool_delta_ts),
        "tool_bytes": tool_bytes,
        "duration_s": duration_s,
        "saw_complete": saw_complete,
        "tool_deltas_per_s": len(tool_delta_ts) / duration_s,
        "tool_bytes_per_s": tool_bytes / duration_s,
        "tool_delta_gap_p95_ms": p95,
        "emit_events_count": summary["emit_events"]["count"],
        "emit_avg_batch_count": summary["emit_events"]["avg_batch_count"],
        "emit_gap_p95_ms": summary["inter_emit_ms"]["p95_ms"],
        "debug_tail": debug_path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:],
    }


def test_host_stdio_user_lane_tool_pacing_shape(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    out = shared_host.run(_run_user_lane_tool_pacing_scenario(shared_host, tmp_path))
    assert out["tool_bytes"] >= 200, out
    assert out["tool_delta_count"] >= 5, out
    assert out["emit_events_count"] >= 5, out


def test_host_stdio_openai_first_token_wait_single_cancel_sibling_and_retry(
    shared_host: _SharedHostSession, tmp_path: Path
) -> None:
    async def scenario() -> None:
        global _FORCED_ERROR_RESPONSE, _STREAM_SCRIPT_RESOLVER
        _STREAM_GATE.clear()
        _FIRST_CHUNK_SENT.clear()
        _FORCED_ERROR_RESPONSE = None
        captured_requests: list[list[dict]] = []

        def _resolve_script(raw_body: bytes) -> list[dict[str, object]]:
            body = json.loads(raw_body.decode("utf-8"))
            captured_requests.append(body.get("messages", []))
            prompt_blob = json.dumps(body.get("messages", []))
            if "Say beta." in prompt_blob:
                return [
                    _stream_chunk(reasoning="thinking ", wait_for_gate=True),
                    _stream_chunk(content="beta"),
                    {"kind": "done"},
                ]
            if "Say gamma." in prompt_blob:
                return [_stream_chunk(content="gamma"), {"kind": "done"}]
            return [_stream_chunk(content="alpha", delay_s=0.02), {"kind": "done"}]

        _STREAM_SCRIPT_RESOLVER = _resolve_script
        (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
        path_a = tmp_path / ".toas" / "a.md"
        path_b = tmp_path / ".toas" / "b.md"
        raw_a = "## TOAS:USER\n\nSay alpha.\n"
        raw_b = "## TOAS:USER\n\nSay beta.\n"
        path_a.write_text(raw_a, encoding="utf-8")
        path_b.write_text(raw_b, encoding="utf-8")
        shared_host.write_workdir_config(tmp_path, provider="openai")
        client = shared_host.client
        assert client is not None
        try:
            step_a = await client.request(
                "step_async",
                {"workdir": str(tmp_path), "session_path": str(path_a), "session_text": raw_a},
                request_id="step-a",
            )
            step_b = await client.request(
                "step_async",
                {"workdir": str(tmp_path), "session_path": str(path_b), "session_text": raw_b},
                request_id="step-b",
            )
            run_a = step_a["payload"]["run_id"]
            run_b = step_b["payload"]["run_id"]
            q_a = await _subscribe(client, {"run_id": run_a, "timeout_s": 5.0}, request_id="sub-a")
            q_b = await _subscribe(client, {"run_id": run_b, "timeout_s": 5.0}, request_id="sub-b")

            # Wait until B enters the post-headers first-token wait (`llm_start`).
            b_frames: list[dict] = []
            while True:
                frame = await asyncio.wait_for(q_b.get(), timeout=8.0)
                b_frames.append(frame)
                pl = frame.get("payload") or {}
                if (
                    pl.get("kind") == "push_event"
                    and (pl.get("event") or {}).get("type") == "llm_start"
                ):
                    break

            # One cancel during the first-token wait starts cooperative cancellation;
            # release the held SSE frame immediately (cancel already recorded intent).
            cancel_resp = await client.request("cancel", {"run_id": run_b}, request_id="cancel-b")
            assert (cancel_resp.get("payload") or {}).get("status") == "cancelling"
            _STREAM_GATE.set()

            b_complete: dict[str, object] = {}
            while True:
                frame = await asyncio.wait_for(q_b.get(), timeout=8.0)
                b_frames.append(frame)
                pl = frame.get("payload") or {}
                if pl.get("kind") == "push_complete" and pl.get("complete") is True:
                    b_complete = pl
                    break

            a_complete: dict[str, object] = {}
            while True:
                frame = await asyncio.wait_for(q_a.get(), timeout=8.0)
                pl = frame.get("payload") or {}
                if pl.get("kind") == "push_complete" and pl.get("complete") is True:
                    a_complete = pl
                    break

            assert a_complete.get("status") == "succeeded"
            assert b_complete.get("status") == "cancelled"
            assert b_complete.get("error") is None

            b_pushed_events = [
                (fr.get("payload") or {}).get("event") or {}
                for fr in b_frames
                if (fr.get("payload") or {}).get("kind") == "push_event"
            ]
            assert all(
                ev.get("type") not in {"error", "llm_reasoning", "llm_delta", "projection_delta"}
                for ev in b_pushed_events
            )
            assert [
                ev["payload"]["status"] for ev in b_pushed_events if ev.get("type") == "run_done"
            ] == ["cancelled"]

            watch_b = await client.request(
                "watch",
                {"run_id": run_b, "offset": 0, "since_seq": 0, "mode": "poll"},
                request_id="watch-b",
            )
            assert watch_b["payload"]["status"] == "cancelled"
            assert "error" not in watch_b["payload"]

            late_sub = await _subscribe(
                client, {"run_id": run_b, "timeout_s": 3.0}, request_id="late-sub-b"
            )
            while True:
                pl = (await asyncio.wait_for(late_sub.get(), timeout=5.0))["payload"]
                if pl["kind"] == "push_complete":
                    assert pl["complete"] is True
                    assert pl["status"] == "cancelled"
                    break

            board = await client.request(
                "control_plane_snapshot", {"workdir": str(tmp_path)}, request_id="board"
            )
            surfaces = {row["session_path"]: row for row in board["payload"]["surfaces"]}
            assert surfaces[".toas/a.md"]["tier"] == "ready"
            assert surfaces[".toas/a.md"]["run"]["status"] == "succeeded"
            assert surfaces[".toas/b.md"]["tier"] == "attention"
            assert surfaces[".toas/b.md"]["run"]["status"] == "cancelled"
            assert surfaces[".toas/b.md"]["detail"] == "cancelled"

            journal_path = tmp_path / ".toas" / "events.jsonl"
            journal_before_retry = journal_path.read_bytes()
            records = [
                json.loads(line) for line in journal_before_retry.decode("utf-8").splitlines()
            ]
            b_run_statuses = [
                rec["payload"]["status"]
                for rec in records
                if rec.get("kind") == "run" and rec["payload"]["run_id"] == run_b
            ]
            assert b_run_statuses == ["started", "cancelled"]
            assert any(
                rec.get("kind") == "llm_call"
                and rec["payload"].get("error_class") == "cancelled"
                and "run cancelled by user" in rec["payload"].get("error", "")
                for rec in records
            )
            assert not any(
                rec.get("role") == "assistant" and rec.get("content") == "beta" for rec in records
            )
            assert not any(rec.get("kind") in {"tool_request", "tool_result"} for rec in records)
            assert path_a.read_text(encoding="utf-8") == raw_a
            assert path_b.read_text(encoding="utf-8") == raw_b

            # Genuine provider error (HTTP 400) still reports failed cleanly.
            _FORCED_ERROR_RESPONSE = {
                "error": {
                    "code": 400,
                    "message": "bad upstream request",
                    "type": "invalid_request_error",
                }
            }
            step_err = await client.request(
                "step_async",
                {"workdir": str(tmp_path), "session_path": str(path_b), "session_text": raw_b},
                request_id="step-err",
            )
            run_err = step_err["payload"]["run_id"]
            q_err = await _subscribe(
                client, {"run_id": run_err, "timeout_s": 5.0}, request_id="sub-err"
            )
            while True:
                pl = (await asyncio.wait_for(q_err.get(), timeout=8.0))["payload"]
                if pl.get("kind") == "push_complete" and pl.get("complete") is True:
                    assert pl["status"] == "failed"
                    break
            _FORCED_ERROR_RESPONSE = None

            # Fresh retry from edited text submits only the edited turn and preserves prior journal prefix.
            journal_before_gamma = journal_path.read_bytes()
            edited_b = "## TOAS:USER\n\nSay gamma.\n"
            step_retry = await client.request(
                "step_async",
                {"workdir": str(tmp_path), "session_path": str(path_b), "session_text": edited_b},
                request_id="step-retry",
            )
            run_retry = step_retry["payload"]["run_id"]
            q_retry = await _subscribe(
                client, {"run_id": run_retry, "timeout_s": 5.0}, request_id="sub-retry"
            )
            while True:
                pl = (await asyncio.wait_for(q_retry.get(), timeout=8.0))["payload"]
                if pl.get("kind") == "push_complete" and pl.get("complete") is True:
                    assert pl["status"] == "succeeded"
                    break
            assert journal_path.read_bytes().startswith(journal_before_gamma)
            assert path_b.read_text(encoding="utf-8") == raw_b
            gamma_req = next(req for req in captured_requests if "Say gamma." in json.dumps(req))
            assert "Say beta." not in json.dumps(gamma_req)
            assert "beta" not in json.dumps(gamma_req)
        finally:
            _STREAM_GATE.set()
            _FORCED_ERROR_RESPONSE = None
            _STREAM_SCRIPT_RESOLVER = None

    shared_host.run(scenario())
