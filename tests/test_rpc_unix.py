import socket
import threading
import uuid
from pathlib import Path
from typing import Any

import pytest

from toas.rpc_protocol import decode_message, make_ok_response, make_request
from toas.rpc_unix import (
    RpcTransportError,
    UnixRpcServer,
    UnixRpcSession,
    default_unix_endpoint,
    send_unix_request,
)

HAS_AF_UNIX = hasattr(socket, "AF_UNIX")


def _short_endpoint() -> Path:
    return Path("/tmp") / f"toas-{uuid.uuid4().hex[:8]}.sock"


@pytest.mark.skipif(not HAS_AF_UNIX, reason="AF_UNIX is unavailable on this platform")
def test_unix_rpc_server_round_trip(tmp_path):
    endpoint = _short_endpoint()

    def handler(request):
        assert request["op"] == "step"
        return make_ok_response(request["request_id"], {"stdout": "hello"})

    server = UnixRpcServer(endpoint, handler)
    server.start()
    try:
        thread = threading.Thread(target=server.serve_one, daemon=True)
        thread.start()
        response = send_unix_request(endpoint, make_request("r1", "step"))
        thread.join(timeout=1.0)
    finally:
        server.close()

    assert response == {
        "ok": True,
        "request_id": "r1",
        "payload": {"stdout": "hello"},
    }


@pytest.mark.skipif(not HAS_AF_UNIX, reason="AF_UNIX is unavailable on this platform")
def test_unix_rpc_server_returns_protocol_error_for_bad_request(tmp_path):
    endpoint = _short_endpoint()

    def handler(_request):
        raise AssertionError("handler should not be reached for bad protocol message")

    server = UnixRpcServer(endpoint, handler)
    server.start()
    try:
        thread = threading.Thread(target=server.serve_one, daemon=True)
        thread.start()
        response = send_unix_request(
            endpoint,
            {"protocol_version": 1, "request_id": "r1", "payload": {}},
        )
        thread.join(timeout=1.0)
    finally:
        server.close()

    assert response["ok"] is False
    assert response["request_id"] == "r1"
    assert response["error"]["code"] == "protocol_error"


@pytest.mark.skipif(not HAS_AF_UNIX, reason="AF_UNIX is unavailable on this platform")
def test_send_unix_request_errors_when_endpoint_missing(tmp_path):
    endpoint = _short_endpoint()
    with pytest.raises(RpcTransportError, match="failed to connect rpc endpoint"):
        send_unix_request(endpoint, make_request("r1", "step"), timeout_s=0.1)


@pytest.mark.skipif(not HAS_AF_UNIX, reason="AF_UNIX is unavailable on this platform")
def test_server_close_removes_socket_file(tmp_path):
    endpoint = _short_endpoint()

    def handler(_request):
        return make_ok_response("r1")

    server = UnixRpcServer(endpoint, handler)
    server.start()
    assert Path(endpoint).exists()
    server.close()
    assert not Path(endpoint).exists()


@pytest.mark.skipif(not HAS_AF_UNIX, reason="AF_UNIX is unavailable on this platform")
def test_unix_rpc_session_reuses_connection_for_multiple_requests():
    endpoint = _short_endpoint()
    seen = []

    def handler(request):
        seen.append(request["request_id"])
        return make_ok_response(request["request_id"], {"echo": request["request_id"]})

    server = UnixRpcServer(endpoint, handler)
    server.start()
    try:
        thread = threading.Thread(target=server.serve_one, daemon=True)
        thread.start()

        session = UnixRpcSession(endpoint)
        first = session.send(make_request("r1", "step"))
        second = session.send(make_request("r2", "status"))
        session.close()
    finally:
        server.close()

    assert first == {"ok": True, "request_id": "r1", "payload": {"echo": "r1"}}
    assert second == {"ok": True, "request_id": "r2", "payload": {"echo": "r2"}}
    assert seen == ["r1", "r2"]


def test_default_unix_endpoint_uses_current_working_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert default_unix_endpoint() == tmp_path / ".toas" / "toas.sock"


@pytest.mark.skipif(not HAS_AF_UNIX, reason="AF_UNIX is unavailable on this platform")
def test_unix_rpc_server_start_replaces_existing_endpoint_file():
    endpoint = _short_endpoint()
    endpoint.parent.mkdir(parents=True, exist_ok=True)
    endpoint.write_text("stale")
    assert endpoint.exists()

    server = UnixRpcServer(endpoint, lambda request: make_ok_response(request["request_id"]))
    try:
        server.start()
        assert endpoint.exists()
    finally:
        server.close()


@pytest.mark.skipif(not HAS_AF_UNIX, reason="AF_UNIX is unavailable on this platform")
def test_unix_rpc_server_non_string_request_id_surfaces_mismatch_to_client():
    endpoint = _short_endpoint()
    server = UnixRpcServer(endpoint, lambda request: make_ok_response(request["request_id"]))
    server.start()
    try:
        thread = threading.Thread(target=server.serve_one, daemon=True)
        thread.start()
        with pytest.raises(RpcTransportError, match="response request_id mismatch"):
            send_unix_request(
                endpoint,
                {"protocol_version": 1, "request_id": 123, "op": "step", "payload": {}},
            )
        thread.join(timeout=1.0)
    finally:
        server.close()


@pytest.mark.skipif(not HAS_AF_UNIX, reason="AF_UNIX is unavailable on this platform")
def test_unix_rpc_server_decode_fallback_handles_unparseable_frame():
    endpoint = _short_endpoint()
    server = UnixRpcServer(endpoint, lambda request: make_ok_response(request["request_id"]))
    server.start()
    try:
        thread = threading.Thread(target=server.serve_one, daemon=True)
        thread.start()
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(str(endpoint))
        try:
            client.sendall(b"{bad json}\n")
            response_line = client.recv(4096)
        finally:
            client.close()
        thread.join(timeout=1.0)
    finally:
        server.close()

    response = decode_message(response_line)
    assert response["ok"] is False
    assert response["request_id"] == "unknown"
    assert response["error"]["code"] == "protocol_error"


def test_unix_rpc_server_serve_one_requires_started_socket():
    server = UnixRpcServer(
        _short_endpoint(), lambda request: make_ok_response(request["request_id"])
    )
    with pytest.raises(RuntimeError, match="server not started"):
        server.serve_one()


def test_unix_rpc_server_close_unlinks_endpoint_and_joins_threads(tmp_path):
    endpoint = tmp_path / "x.sock"
    endpoint.parent.mkdir(parents=True, exist_ok=True)
    endpoint.write_text("stale", encoding="utf-8")

    class _Thread:
        def __init__(self):
            self.joined = False

        def join(self, timeout=None):  # noqa: ARG002
            self.joined = True

    thread = _Thread()
    server = UnixRpcServer(endpoint, lambda request: make_ok_response(request["request_id"]))
    server._threads = [thread]
    server.close()
    assert not endpoint.exists()
    assert thread.joined is True


def test_unix_rpc_server_serve_one_accepts_and_starts_thread(monkeypatch):
    endpoint = _short_endpoint()

    class _Sock:
        def accept(self):
            return object(), object()

    started = {"value": False}

    class _Thread:
        def __init__(self, target, args, daemon):
            self._target = target
            self._args = args
            self._daemon = daemon

        def start(self):
            started["value"] = True

        def join(self, timeout=None):  # noqa: ARG002
            return None

    server = UnixRpcServer(endpoint, lambda request: make_ok_response(request["request_id"]))
    server._sock = _Sock()
    monkeypatch.setattr("toas.rpc_unix.threading.Thread", _Thread)
    server.serve_one()
    assert started["value"] is True
    assert len(server._threads) == 1


def test_send_unix_request_wraps_connect_oserror(monkeypatch):
    class _FailClient:
        def settimeout(self, _timeout: float) -> None:
            return None

        def connect(self, _endpoint: str) -> None:
            raise OSError("boom")

        def close(self) -> None:
            return None

    monkeypatch.setattr("toas.rpc_unix.socket.socket", lambda *_args, **_kwargs: _FailClient())
    with pytest.raises(RpcTransportError, match="failed to connect rpc endpoint"):
        send_unix_request(_short_endpoint(), make_request("r1", "step"))


class _ReadEmpty:
    def readline(self) -> bytes:
        return b""

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _ReadBadJson:
    def readline(self) -> bytes:
        return b"{bad json}\n"

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _WriteCapture:
    def __init__(self):
        self.writes: list[bytes] = []

    def write(self, data: bytes) -> int:
        self.writes.append(data)
        return len(data)

    def flush(self) -> None:
        return None

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _FakeClient:
    def __init__(self, reader):
        self.reader = reader
        self.writer = _WriteCapture()
        self.timeout: float | None = None
        self.connected_to: str | None = None
        self.closed = False

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout

    def connect(self, endpoint: str) -> None:
        self.connected_to = endpoint

    def makefile(self, mode: str):
        if mode == "rb":
            return self.reader
        if mode == "wb":
            return self.writer
        raise AssertionError(f"unexpected mode: {mode}")

    def close(self) -> None:
        self.closed = True


class _ReadOk:
    def __init__(self, request_id: str = "r1"):
        self._request_id = request_id

    def readline(self) -> bytes:
        return (
            f'{{"protocol_version":1,"ok":true,"request_id":"{self._request_id}","payload":{{"x":1}}}}\n'
        ).encode()

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


def test_send_unix_request_errors_on_empty_response(monkeypatch):
    fake_client = _FakeClient(_ReadEmpty())
    monkeypatch.setattr("toas.rpc_unix.socket.socket", lambda *_args, **_kwargs: fake_client)

    with pytest.raises(RpcTransportError, match="closed connection without response"):
        send_unix_request(_short_endpoint(), make_request("r1", "step"))


def test_send_unix_request_success_with_mocked_client(monkeypatch):
    fake_client = _FakeClient(_ReadOk("r1"))
    monkeypatch.setattr("toas.rpc_unix.socket.socket", lambda *_args, **_kwargs: fake_client)

    response = send_unix_request(_short_endpoint(), make_request("r1", "step"))

    assert response == {"ok": True, "request_id": "r1", "payload": {"x": 1}}
    assert fake_client.closed is True


def test_unix_rpc_server_start_and_close_with_mocked_socket(monkeypatch, tmp_path):
    endpoint = tmp_path / "mock.sock"
    endpoint.write_text("stale", encoding="utf-8")
    calls: list[tuple[str, str | None]] = []

    class _ServerSock:
        def bind(self, value: str) -> None:
            calls.append(("bind", value))

        def listen(self) -> None:
            calls.append(("listen", None))

        def close(self) -> None:
            calls.append(("close", None))

    monkeypatch.setattr("toas.rpc_unix.socket.socket", lambda *_args, **_kwargs: _ServerSock())

    server = UnixRpcServer(endpoint, lambda request: make_ok_response(request["request_id"]))
    server.start()
    assert ("bind", str(endpoint)) in calls
    assert ("listen", None) in calls
    server.close()
    assert ("close", None) in calls
    assert not endpoint.exists()


def test_send_unix_request_wraps_protocol_decode_error(monkeypatch):
    fake_client = _FakeClient(_ReadBadJson())
    monkeypatch.setattr("toas.rpc_unix.socket.socket", lambda *_args, **_kwargs: fake_client)

    with pytest.raises(RpcTransportError, match="invalid json rpc message"):
        send_unix_request(_short_endpoint(), make_request("r1", "step"))


def test_unix_rpc_session_connect_error_wrapped():
    session = UnixRpcSession(_short_endpoint())

    class _FailingClient:
        def settimeout(self, _timeout: float) -> None:
            return None

        def connect(self, _endpoint: str) -> None:
            raise OSError("boom")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("toas.rpc_unix.socket.socket", lambda *_args, **_kwargs: _FailingClient())
        with pytest.raises(RpcTransportError, match="failed to connect rpc endpoint"):
            session.connect()


def test_unix_rpc_session_connect_is_noop_when_client_already_open():
    session = UnixRpcSession(_short_endpoint())
    session._client = object()  # test seam for early return branch
    session.connect()


def test_unix_rpc_session_send_errors_when_streams_unavailable(monkeypatch):
    session = UnixRpcSession(_short_endpoint())
    session._client = object()
    session._reader = None
    session._writer = None
    monkeypatch.setattr(session, "connect", lambda: None)

    with pytest.raises(RpcTransportError, match="streams are not available"):
        session.send(make_request("r1", "step"))


def test_unix_rpc_session_send_errors_on_empty_response():
    session = UnixRpcSession(_short_endpoint())
    session._client = object()
    session._reader = _ReadEmpty()
    session._writer = _WriteCapture()

    with pytest.raises(RpcTransportError, match="closed connection without response"):
        session.send(make_request("r1", "step"))


def test_unix_rpc_session_send_success_with_mocked_connect(monkeypatch):
    fake_client = _FakeClient(_ReadOk("r1"))
    monkeypatch.setattr("toas.rpc_unix.socket.socket", lambda *_args, **_kwargs: fake_client)

    session = UnixRpcSession(_short_endpoint())
    response = session.send(make_request("r1", "step"))

    assert response == {"ok": True, "request_id": "r1", "payload": {"x": 1}}
    session.close()
    assert fake_client.closed is True


def test_unix_rpc_session_send_wraps_protocol_error():
    session = UnixRpcSession(_short_endpoint())
    session._client = object()
    session._reader = _ReadBadJson()
    session._writer = _WriteCapture()

    with pytest.raises(RpcTransportError, match="invalid json rpc message"):
        session.send(make_request("r1", "step"))


class _FakeConn:
    def __init__(self, reader, writer):
        self._reader = reader
        self._writer = writer
        self.closed = False

    def makefile(self, mode: str):
        if mode == "rb":
            return self._reader
        if mode == "wb":
            return self._writer
        raise AssertionError(f"unexpected mode: {mode}")

    def close(self) -> None:
        self.closed = True


def test_unix_rpc_server_serve_connection_handles_protocol_error_and_closes_conn():
    endpoint = _short_endpoint()
    writer = _WriteCapture()

    class _ReadBadJsonThenEmpty:
        def __init__(self):
            self._done = False

        def readline(self) -> bytes:
            if self._done:
                return b""
            self._done = True
            return b"{bad json}\n"

        def close(self) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

    conn = _FakeConn(_ReadBadJsonThenEmpty(), writer)
    server = UnixRpcServer(endpoint, lambda request: make_ok_response(request["request_id"]))

    server._serve_connection(conn)  # intentional private seam for deterministic branch coverage

    assert conn.closed is True
    assert writer.writes
    response = decode_message(writer.writes[0])
    assert response["ok"] is False
    assert response["request_id"] == "unknown"
    assert response["error"]["code"] == "protocol_error"


def test_unix_rpc_server_serve_connection_success_writes_response_and_closes_conn():
    endpoint = _short_endpoint()
    writer = _WriteCapture()
    request = make_request("r1", "step")

    class _ReadOneThenEmpty:
        def __init__(self):
            self._done = False

        def readline(self) -> bytes:
            if self._done:
                return b""
            self._done = True
            from toas.rpc_protocol import encode_message

            return encode_message(request)

        def close(self) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

    conn = _FakeConn(_ReadOneThenEmpty(), writer)
    server = UnixRpcServer(endpoint, lambda req: make_ok_response(req["request_id"], {"ok": 1}))

    server._serve_connection(conn)  # intentional private seam for deterministic branch coverage

    assert conn.closed is True
    assert writer.writes
    response = decode_message(writer.writes[0])
    assert response == {"protocol_version": 1, "ok": True, "request_id": "r1", "payload": {"ok": 1}}
