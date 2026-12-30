from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
from typing import Any

import pytest

from toas import cli_dispatch
from toas.cli_usage import get_subcommand_help
from toas.lsp import LspServer, LspTimingConfig, run_lsp_cli
from toas.lsp.documents import (
    apply_incremental_change,
    build_document_symbols,
    find_run_region,
    make_append_run_edit,
    make_finalize_run_edit,
    make_replace_run_body_edit,
)
from toas.lsp.framing import encode_lsp_message, read_lsp_message, uri_to_path
from toas.lsp.host_bridge import SubprocessHostBridge, resolve_workdir_for_session
from toas.lsp.server import parse_lsp_argv


def _decode_frames(raw: bytes) -> list[dict[str, Any]]:
    stream = io.BytesIO(raw)
    frames: list[dict[str, Any]] = []
    while True:
        msg = read_lsp_message(stream)
        if msg is None:
            break
        frames.append(msg)
    return frames


class _FakeHost:
    def __init__(
        self,
        *,
        step_resp: dict[str, Any] | None = None,
        batches: list[list[dict[str, Any]]] | None = None,
        continue_resps: list[dict[str, Any]] | None = None,
        snapshots: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.step_resp = (
            step_resp if step_resp is not None else {"ok": True, "payload": {"run_id": "run_1"}}
        )
        self.batches = list(batches or [])
        self.continue_resps = list(continue_resps or [])
        self.snapshots = dict(snapshots or {})
        self.step_calls: list[dict[str, Any]] = []
        self.sub_calls: list[dict[str, Any]] = []
        self.cancel_calls: list[dict[str, Any]] = []
        self.continue_calls: list[dict[str, Any]] = []
        self.snapshot_calls: list[Path] = []
        self.closed = False

    async def start_step(self, *, session_path: Path, session_text: str) -> dict[str, Any]:
        self.step_calls.append({"session_path": session_path, "session_text": session_text})
        return self.step_resp

    async def subscribe(
        self,
        *,
        run_id: str,
        since_seq: int,
        timeout_s: float,
        request_id: str,
        session_path: Path,
    ) -> asyncio.Queue[dict[str, Any]]:
        self.sub_calls.append(
            {
                "run_id": run_id,
                "since_seq": since_seq,
                "timeout_s": timeout_s,
                "request_id": request_id,
                "session_path": session_path,
            }
        )
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        if self.batches:
            for item in self.batches.pop(0):
                queue.put_nowait(item)
        return queue

    async def cancel(self, *, run_id: str, session_path: Path) -> dict[str, Any]:
        self.cancel_calls.append({"run_id": run_id, "session_path": session_path})
        return {"ok": True, "payload": {"run_id": run_id, "status": "cancelling"}}

    async def session_continue(
        self,
        *,
        session_path: Path,
        accepted_name: str | None = None,
        session_text: str | None = None,
        handoff_id: str | None = None,
    ) -> dict[str, Any]:
        self.continue_calls.append(
            {
                "session_path": session_path,
                "accepted_name": accepted_name,
                "session_text": session_text,
                "handoff_id": handoff_id,
            }
        )
        return (
            self.continue_resps.pop(0)
            if self.continue_resps
            else {"ok": False, "error": {"message": "none"}}
        )

    async def control_plane_snapshot(self, *, workdir: Path) -> dict[str, Any]:
        resolved = str(workdir.expanduser().resolve())
        self.snapshot_calls.append(Path(resolved))
        if resolved in self.snapshots:
            return self.snapshots[resolved]
        return {
            "ok": True,
            "payload": {
                "status": "ok",
                "workdir": resolved,
                "generated_at": 1000.0,
                "counts": {"attention": 0, "active": 0, "ready": 0, "idle": 0},
                "surfaces": [],
            },
        }

    async def close(self) -> None:
        self.closed = True


def test_framing_roundtrip_and_edge_cases() -> None:
    msg = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
    raw = encode_lsp_message(msg)
    assert read_lsp_message(io.BytesIO(raw)) == msg
    assert read_lsp_message(io.BytesIO(b"")) is None
    assert read_lsp_message(io.BytesIO(b"X-Other: 1\r\n\r\n")) is None
    assert read_lsp_message(io.BytesIO(b"Content-Length: 50\r\n\r\n{}")) is None
    bad = b"Content-Length: 2\r\n\r\n[]"
    with pytest.raises(ValueError, match="JSON object"):
        read_lsp_message(io.BytesIO(bad))


def test_uri_to_path_variants() -> None:
    assert uri_to_path("file:///tmp/my%20session.md").name == "my session.md"
    assert uri_to_path("relative/session.md") == Path("relative/session.md")
    unc = uri_to_path("file://fileserver/share/session.md")
    assert "session.md" in str(unc)


def test_document_helpers_and_outline_symbols() -> None:
    assert apply_incremental_change("abc", {"text": "xyz"}) == "xyz"
    edited = apply_incremental_change(
        "hello\nworld\n",
        {
            "range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 5}},
            "text": "toas",
        },
    )
    assert edited == "hello\ntoas\n"
    clamped = apply_incremental_change(
        "one\n",
        {
            "range": {"start": {"line": 9, "character": 0}, "end": {"line": 9, "character": 0}},
            "text": "two\n",
        },
    )
    assert clamped == "one\ntwo\n"

    text = "## TOAS:USER\n\nHi\n\n## TOAS:RUN r1\nbody\n## /TOAS:RUN r1\n"
    assert find_run_region(text, "r1") == (4, 6)
    assert find_run_region(text, "r2") is None

    assert make_append_run_edit("no-nl", "r1")["newText"].startswith("\n\n## TOAS:RUN r1\n")
    assert make_append_run_edit("one-nl\n", "r1")["newText"].startswith("\n## TOAS:RUN r1\n")
    assert make_append_run_edit("two-nl\n\n", "r1")["newText"].startswith("## TOAS:RUN r1\n")

    rep = make_replace_run_body_edit(text, "r1", "new body")
    assert rep is not None and rep["newText"] == "new body\n"
    assert make_replace_run_body_edit(text, "missing", "x") is None

    fin = make_finalize_run_edit(text, "r1", "## TOAS:ASSISTANT\n\ndone")
    assert fin is not None and fin["newText"] == "## TOAS:ASSISTANT\n\ndone\n"
    assert make_finalize_run_edit(text, "missing", "x") is None

    symbols = build_document_symbols("## TOAS:USER\n\nFirst\n\n## TOAS:ASSISTANT\n\nSecond\n")
    assert len(symbols) == 2
    assert "USER" in symbols[0]["name"]
    assert build_document_symbols("") == []
    streaming = (
        "## TOAS:USER\n\nFirst\n\n## TOAS:RUN abc123\nstreaming...\n## /TOAS:RUN abc123\n\n"
        "## TOAS:ASSISTANT\n\nTail\n"
    )
    streaming_symbols = build_document_symbols(streaming)
    assert len(streaming_symbols) == 2
    assert streaming_symbols[1]["range"]["start"]["line"] == 8
    assert build_document_symbols("## TOAS:BOGUS\n\nhello\n") == []


def test_resolve_workdir_and_subprocess_host_bridge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    nested = tmp_path / ".toas" / "session.md"
    assert resolve_workdir_for_session(nested) == tmp_path.resolve()
    standalone = tmp_path / "notes.md"
    assert resolve_workdir_for_session(standalone) == tmp_path.resolve()

    async def scenario() -> None:
        bridge = SubprocessHostBridge(request_timeout_s=2.0)
        with pytest.raises(RuntimeError, match="not connected"):
            await bridge.subscribe(
                run_id="r1", since_seq=0, timeout_s=1.0, request_id="sub-1", session_path=nested
            )

        spawn_count = 0
        spawn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        monkeypatch.delenv("TOAS_HOST_IGNORE_OWNER_CHECK", raising=False)

        class _FakeProc:
            returncode: int | None = None
            terminated = False

            def terminate(self) -> None:
                self.terminated = True
                self.returncode = 0

            async def wait(self) -> int:
                return 0

        class _FakeClient:
            def __init__(self, _proc: Any, *, request_timeout_s: float) -> None:
                self.request_timeout_s = request_timeout_s
                self.requests: list[tuple[str, dict[str, Any]]] = []
                self.closed = False

            async def request(
                self, op: str, payload: dict[str, Any], *, request_id: str
            ) -> dict[str, Any]:
                self.requests.append((op, payload))
                return {"ok": True, "payload": {"run_id": "r1"}, "request_id": request_id}

            async def request_stream(
                self,
                op: str,
                payload: dict[str, Any],
                *,
                request_id: str,
            ) -> asyncio.Queue[dict[str, Any]]:
                self.requests.append((op, payload))
                return asyncio.Queue()

            async def close(self) -> None:
                self.closed = True

        fake_proc = _FakeProc()

        async def _fake_exec(*args: Any, **kwargs: Any) -> _FakeProc:
            nonlocal spawn_count
            spawn_count += 1
            spawn_calls.append((args, kwargs))
            return fake_proc

        monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
        monkeypatch.setattr("toas.lsp.host_bridge.AsyncHostClient", _FakeClient)

        await bridge.warm(nested)
        resp = await bridge.start_step(session_path=nested, session_text="## TOAS:USER\n\nhi\n")
        assert resp["ok"] is True
        q = await bridge.subscribe(
            run_id="r1", since_seq=0, timeout_s=1.0, request_id="sub-1", session_path=nested
        )
        assert isinstance(q, asyncio.Queue)
        cancel_resp = await bridge.cancel(run_id="r1", session_path=nested)
        assert cancel_resp["ok"] is True
        cont_suggest = await bridge.session_continue(session_path=nested)
        cont_commit = await bridge.session_continue(
            session_path=nested, accepted_name="261225-next", session_text="text", handoff_id="m_2"
        )
        assert cont_suggest["ok"] is True and cont_commit["ok"] is True
        assert spawn_count == 1
        spawn_args, spawn_kwargs = spawn_calls[0]
        owner_idx = spawn_args.index("--owner-pid")
        assert spawn_args[owner_idx + 1] == str(os.getpid())
        spawn_env = spawn_kwargs["env"]
        assert "TOAS_HOST_IGNORE_OWNER_CHECK" not in spawn_env
        assert spawn_env["TOAS_HOST_STDIO_JSON"] == "1"
        assert spawn_env["TOAS_RPC_MODE"] == "off"

        # The host client keys outstanding replies by request ID. Two requests
        # of the same kind can share a wall-clock tick in the same workspace.
        with monkeypatch.context() as clock:
            clock.setattr("time.time", lambda: 100.0)
            replies = await asyncio.gather(
                bridge.start_step(session_path=nested, session_text="a"),
                bridge.start_step(session_path=standalone, session_text="b"),
                bridge.cancel(run_id="a", session_path=nested),
                bridge.cancel(run_id="b", session_path=standalone),
                bridge.session_continue(session_path=nested),
                bridge.session_continue(session_path=standalone),
                bridge.control_plane_snapshot(workdir=tmp_path),
                bridge.control_plane_snapshot(workdir=tmp_path),
            )
        assert len({reply["request_id"] for reply in replies}) == len(replies)
        await bridge.close()
        assert fake_proc.terminated is True

    asyncio.run(scenario())


def test_lsp_server_lifecycle_stream_debounce_retry_and_symbols(tmp_path: Path) -> None:
    session_path = tmp_path / ".toas" / "session.md"
    uri = session_path.as_uri()
    now = [10.0]

    def fake_clock() -> float:
        return now[0]

    batches = [
        [
            {"payload": {"kind": "push_ack", "run_id": "run_1"}},
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 1,
                        "type": "llm_delta",
                        "lane": "llm_answer",
                        "payload": {"text": "Hel"},
                    },
                }
            },
            {
                "payload": {
                    "kind": "push_complete",
                    "complete": False,
                    "reason": "idle_timeout",
                    "observer": {"last_seq": 1},
                }
            },
        ],
        [
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 2,
                        "type": "llm_delta",
                        "lane": "llm_answer",
                        "payload": {"text": "lo!"},
                    },
                }
            },
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 3,
                        "type": "projection_delta",
                        "lane": "projection",
                        "payload": {"text": "\n## TOAS:ASSISTANT\n\nHello!\n"},
                    },
                }
            },
            {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}},
        ],
    ]
    host = _FakeHost(batches=batches)
    out = bytearray()
    edit_attempts = {"count": 0}
    server = LspServer(
        host=host,
        timing=LspTimingConfig(
            debounce_s=0.3,
            coalesce_s=0.05,
            retry_delay_s=0.005,
            max_edit_retries=3,
            poll_interval_s=0.01,
        ),
        write_bytes=out.extend,
        clock=fake_clock,
    )

    def _auto_reply_client(chunk: bytes) -> None:
        out.extend(chunk)
        for msg in _decode_frames(chunk):
            if "id" in msg and "method" in msg:
                method = msg["method"]
                if method == "window/workDoneProgress/create":
                    asyncio.get_running_loop().create_task(
                        server.handle_message({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                    )
                elif method == "workspace/applyEdit":
                    edit_attempts["count"] += 1
                    # Simulate one version-conflict rejection on the 2nd edit to exercise retry
                    if edit_attempts["count"] == 2:
                        asyncio.get_running_loop().create_task(
                            server.handle_message(
                                {"jsonrpc": "2.0", "id": msg["id"], "result": {"applied": False}}
                            )
                        )
                        continue
                    doc_change = msg["params"]["edit"]["documentChanges"][0]
                    target_uri = doc_change["textDocument"]["uri"]
                    doc = server._docs[target_uri]
                    changes = [
                        {"range": edit["range"], "text": edit["newText"]}
                        for edit in doc_change["edits"]
                    ]
                    next_version = doc.version + 1
                    asyncio.get_running_loop().create_task(
                        server.handle_message(
                            {
                                "jsonrpc": "2.0",
                                "method": "textDocument/didChange",
                                "params": {
                                    "textDocument": {"uri": target_uri, "version": next_version},
                                    "contentChanges": changes,
                                },
                            }
                        )
                    )
                    asyncio.get_running_loop().create_task(
                        server.handle_message(
                            {"jsonrpc": "2.0", "id": msg["id"], "result": {"applied": True}}
                        )
                    )

    server._rpc._write_bytes = _auto_reply_client

    async def scenario() -> None:
        assert await server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        )
        assert await server.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\nHi\n"}
                },
            }
        )
        # didChange sets last_change_ts = 10.0 so debounce holds while now == 10.1
        assert await server.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didChange",
                "params": {
                    "textDocument": {"uri": uri, "version": 2},
                    "contentChanges": [{"text": "## TOAS:USER\n\nHi there\n"}],
                },
            }
        )
        now[0] = 10.1
        assert await server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.step", "arguments": [uri]},
            }
        )
        # Advance clock past debounce so pending deltas flush, then wait for stream task
        for _ in range(30):
            await asyncio.sleep(0.01)
            now[0] += 0.1
            if not server._active_runs and host.sub_calls:
                break
        assert "## TOAS:ASSISTANT\n\nHello!\n" in server._docs[uri].text
        assert "TOAS:RUN" not in server._docs[uri].text
        assert len(host.sub_calls) == 2
        assert host.sub_calls[1]["since_seq"] == 1

        # Second step using Helix's empty arguments=[] (single open document) with delayed live flush + coalesce
        q_live: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def _sub_live(**_kwargs: Any) -> asyncio.Queue[dict[str, Any]]:
            return q_live

        host.subscribe = _sub_live  # type: ignore[method-assign]
        now[0] = 50.0
        assert await server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 20,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.step", "arguments": []},
            }
        )
        # Let poll timeout fire once while not dirty, then emit two deltas within coalesce_s
        q_live.put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "type": "marker_decorations",
                        "payload": {
                            "markers": [
                                {
                                    "role": "user",
                                    "content": "Hi there",
                                    "marker": "## TOAS:USER [alpha 12:00:00 5 tok m_x*abcdef]",
                                },
                                {
                                    "role": "user",
                                    "content": "missing",
                                    "marker": "## TOAS:USER [bravo]",
                                },
                                {"role": "user", "content": "Hi there", "marker": None},
                            ]
                        },
                    },
                }
            }
        )
        for _ in range(50):
            active = server._active_runs.get(uri)
            if active is not None and active.pending.markers:
                break
            await asyncio.sleep(0.02)
        hint_request = {
            "id": 21,
            "method": "textDocument/inlayHint",
            "params": {
                "textDocument": {"uri": uri},
                "range": {
                    "start": {"line": 0, "character": 0},
                    "end": {"line": 15, "character": 0},
                },
            },
        }
        await server.handle_message(hint_request)
        pending = _decode_frames(bytes(out))[-1]["result"]
        assert len(pending) == 1 and pending[0]["label"] == "alpha 5 tok"
        submitted = server._docs[uri].text
        for version, text in enumerate((submitted.replace("Hi there", "Edited"), submitted), 50):
            await server.handle_message(
                {
                    "method": "textDocument/didChange",
                    "params": {
                        "textDocument": {"uri": uri, "version": version},
                        "contentChanges": [{"text": text}],
                    },
                }
            )
            await server.handle_message(hint_request)
            assert _decode_frames(bytes(out))[-1]["result"] == (
                [] if text != submitted else pending
            )
        now[0] += 1.0  # Let the restored input pass the debounce window before coalescing.
        q_live.put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 1,
                        "type": "llm_delta",
                        "lane": "llm_answer",
                        "payload": {"text": "A"},
                    },
                }
            }
        )
        await asyncio.sleep(0.02)
        q_live.put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 2,
                        "type": "llm_delta",
                        "lane": "llm_answer",
                        "payload": {"text": "B"},
                    },
                }
            }
        )
        await asyncio.sleep(0.02)
        q_live.put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}}
        )
        for _ in range(30):
            await asyncio.sleep(0.01)
            if not server._active_runs:
                break
        assert "## TOAS:ASSISTANT\n\nAB\n" in server._docs[uri].text

        # documentSymbol now sees USER + ASSISTANT
        assert await server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "textDocument/documentSymbol",
                "params": {"textDocument": {"uri": uri}},
            }
        )
        # Unknown request returns null result; unknown didChange does not open a document
        assert await server.handle_message(
            {"jsonrpc": "2.0", "id": 4, "method": "custom/ping", "params": {}}
        )
        other_uri = (tmp_path / "other.md").as_uri()
        assert await server.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didChange",
                "params": {
                    "textDocument": {"uri": other_uri, "version": 1},
                    "contentChanges": [{"text": "x"}],
                },
            }
        )
        assert await server.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didClose",
                "params": {"textDocument": {"uri": other_uri}},
            }
        )
        assert await server.handle_message(
            {"jsonrpc": "2.0", "id": 5, "method": "shutdown", "params": {}}
        )
        assert await server.handle_message({"jsonrpc": "2.0", "method": "exit"}) is False
        assert host.closed is True

    asyncio.run(scenario())
    frames = _decode_frames(bytes(out))
    sym_reply = next(f for f in frames if f.get("id") == 3)
    assert len(sym_reply["result"]) == 3
    ping_reply = next(f for f in frames if f.get("id") == 4)
    assert ping_reply["result"] is None


def test_lsp_server_error_cancel_damaged_markers_and_timeouts(tmp_path: Path) -> None:
    uri = (tmp_path / "session.md").as_uri()

    async def scenario() -> None:
        # 1) step_async failure notifies window/showMessage
        out_err = bytearray()
        fail_host = _FakeHost(step_resp={"ok": False, "error": {"message": "backend down"}})
        srv_err = LspServer(host=fail_host, write_bytes=out_err.extend)
        await srv_err.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\nhi\n"}
                },
            }
        )
        await srv_err.start_step(uri)
        await srv_err.start_step("file:///missing.md")
        await srv_err.cancel_active(uri)
        msgs = _decode_frames(bytes(out_err))
        assert any(
            m.get("method") == "window/showMessage" and "backend down" in m["params"]["message"]
            for m in msgs
        )

        # 2) Request timeout + damaged markers + fallback formatting + incomplete reason + cancel
        out2 = bytearray()
        batches2 = [
            [
                {
                    "payload": {
                        "kind": "push_event",
                        "event": {
                            "seq": 1,
                            "type": "llm_delta",
                            "lane": "llm_answer",
                            "payload": {"text": "partial"},
                        },
                    }
                },
                {
                    "payload": {
                        "kind": "push_complete",
                        "complete": False,
                        "reason": "upstream_error",
                    }
                },
            ]
        ]
        host2 = _FakeHost(batches=batches2)
        srv2 = LspServer(
            host=host2,
            timing=LspTimingConfig(
                debounce_s=0.0,
                coalesce_s=0.0,
                retry_delay_s=0.001,
                max_edit_retries=2,
                request_timeout_s=0.005,
                poll_interval_s=0.002,
            ),
            write_bytes=out2.extend,
            clock=lambda: 100.0,
        )
        await srv2.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\nhi\n"}
                },
            }
        )
        # No client replies -> request() times out and returns None -> _apply_versioned_edit exhausts retries ("failed")
        await srv2.start_step(uri)
        # Second start_step while active is a no-op
        await srv2.start_step(uri)
        # Two-stage cancel via executeCommand
        await srv2.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.cancel"},
            }
        )
        await srv2.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.cancel"},
            }
        )
        if active2 := srv2._active_runs.get(uri):
            if active2.task is not None:
                await asyncio.wait_for(active2.task, 1.0)
        assert len(host2.cancel_calls) == 2
        await srv2.close()

        # 3) Damaged markers mid-stream: RUN block missing when flush runs -> damaged_markers=True
        out3 = bytearray()
        host3 = _FakeHost(
            batches=[
                [
                    {
                        "payload": {
                            "kind": "push_event",
                            "event": {
                                "seq": 1,
                                "type": "llm_delta",
                                "lane": "llm_answer",
                                "payload": {"text": "chunk"},
                            },
                        }
                    },
                    {
                        "payload": {
                            "kind": "push_complete",
                            "complete": True,
                            "status": "failed",
                            "error": "boom",
                        }
                    },
                ]
            ]
        )
        srv3 = LspServer(
            host=host3,
            timing=LspTimingConfig(
                debounce_s=0.0,
                coalesce_s=0.0,
                retry_delay_s=0.005,
                max_edit_retries=2,
                request_timeout_s=0.5,
                poll_interval_s=0.01,
            ),
            write_bytes=out3.extend,
            clock=lambda: 100.0,
        )

        def _reply_ok_no_insert(chunk: bytes) -> None:
            out3.extend(chunk)
            for msg in _decode_frames(chunk):
                if "id" in msg and "method" in msg:
                    result: Any = (
                        {"applied": True} if msg["method"] == "workspace/applyEdit" else None
                    )
                    asyncio.get_running_loop().create_task(
                        srv3.handle_message({"jsonrpc": "2.0", "id": msg["id"], "result": result})
                    )

        srv3._rpc._write_bytes = _reply_ok_no_insert
        await srv3.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\nhi\n"}
                },
            }
        )
        # Because _reply_ok_no_insert does not insert the RUN markers into doc.text, flush detects missing_anchor
        await srv3.start_step(uri)
        if active3 := srv3._active_runs.get(uri):
            if active3.task is not None:
                await asyncio.wait_for(active3.task, 1.0)
        msgs3 = _decode_frames(bytes(out3))
        assert any(
            m.get("method") == "$/progress"
            and "damaged" in str(m.get("params", {}).get("value", {}).get("message", ""))
            for m in msgs3
        )
        await srv3.close()

        # 4) Closing a document mid-stream causes flush and finalize to return cleanly without crashing
        q_close: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        host4 = _FakeHost()

        async def _sub_close(**_kwargs: Any) -> asyncio.Queue[dict[str, Any]]:
            return q_close

        host4.subscribe = _sub_close  # type: ignore[method-assign]
        srv4 = LspServer(
            host=host4,
            timing=LspTimingConfig(
                debounce_s=0.0,
                coalesce_s=0.0,
                retry_delay_s=0.005,
                max_edit_retries=2,
                request_timeout_s=0.05,
                poll_interval_s=0.01,
            ),
            write_bytes=lambda _: None,
            clock=lambda: 100.0,
        )
        await srv4.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\nhi\n"}
                },
            }
        )
        await srv4.start_step(uri)
        await srv4.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didClose",
                "params": {"textDocument": {"uri": uri}},
            }
        )
        q_close.put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 1,
                        "type": "llm_delta",
                        "lane": "llm_answer",
                        "payload": {"text": "late"},
                    },
                }
            }
        )
        q_close.put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}}
        )
        if active4 := srv4._active_runs.get(uri):
            if active4.task is not None:
                await asyncio.wait_for(active4.task, 1.0)
        await srv4.close()

    asyncio.run(scenario())


def test_lsp_server_run_stdio_and_close_active_task(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    uri = (tmp_path / "session.md").as_uri()
    # Build a framed stdin stream: initialize -> didOpen -> exit (uses default stdout writer)
    payload = (
        encode_lsp_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        + encode_lsp_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "version": 1, "text": ""}},
            }
        )
        + encode_lsp_message({"jsonrpc": "2.0", "method": "exit"})
    )
    fake_stdout_buf = io.BytesIO()

    class _FakeStdout:
        buffer = fake_stdout_buf

    monkeypatch.setattr("toas.lsp.server.sys.stdout", _FakeStdout())
    host = _FakeHost()
    server = LspServer(host=host)
    asyncio.run(server.run_stdio(io.BytesIO(payload)))
    frames = _decode_frames(fake_stdout_buf.getvalue())
    assert frames[0]["id"] == 1
    assert host.closed is True

    # Also test EOF termination and closing an active infinite stream task
    async def eof_and_cancel_task() -> None:
        h2 = _FakeHost(batches=[[]])  # empty queue blocks until cancelled
        s2 = LspServer(
            host=h2,
            timing=LspTimingConfig(poll_interval_s=0.05, request_timeout_s=0.01),
            write_bytes=lambda _: None,
        )
        await s2.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\nhi\n"}
                },
            }
        )
        await s2.start_step(uri)
        await asyncio.sleep(0.02)
        await s2.run_stdio(io.BytesIO(b""))
        assert h2.closed is True

    asyncio.run(eof_and_cancel_task())


def test_format_final_block_branches() -> None:
    from toas.lsp.progress import StreamBuffer as _StreamBuffer
    from toas.lsp.progress import format_final_block as _format_final_block

    assert (
        _format_final_block(_StreamBuffer("r", "u", answer="hi", terminal=("succeeded", "")))
        == "## TOAS:ASSISTANT\n\nhi\n"
    )
    assert _format_final_block(_StreamBuffer("r", "u", answer="", terminal=("succeeded", ""))) == ""
    assert (
        _format_final_block(_StreamBuffer("r", "u", answer="part", terminal=("cancelled", "")))
        == "## TOAS:ASSISTANT\n\npart\n\n[cancelled]\n"
    )
    assert (
        _format_final_block(
            _StreamBuffer(
                "r", "u", answer="", terminal=("cancelled", "cancel escalated by operator")
            )
        )
        == "## TOAS:ASSISTANT\n\n[cancelled]\n"
    )
    assert (
        _format_final_block(_StreamBuffer("r", "u", answer="", terminal=("failed", "oops")))
        == "## TOAS:ASSISTANT\n\n[error: oops]\n"
    )
    assert (
        _format_final_block(
            _StreamBuffer(
                "r",
                "u",
                answer='{"state_patch": broken',
                projected="\n\n## TOAS:USER\n\n## RESULT\n\n[ERROR] invalid state-step JSON response\n",
                terminal=("failed", "invalid state-step JSON response"),
            )
        )
        == "## TOAS:USER\n\n## RESULT\n\n[ERROR] invalid state-step JSON response\n"
    )
    assert (
        _format_final_block(
            _StreamBuffer(
                "r",
                "u",
                answer="partial raw",
                projected="\n## TOAS:USER\n\n## RESULT\n\n[cancelled]\n",
                terminal=("cancelled", ""),
            )
        )
        == "## TOAS:USER\n\n## RESULT\n\n[cancelled]\n"
    )


def test_parse_lsp_argv_and_cli_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = parse_lsp_argv(["--stdio", "--debounce-ms", "400", "--coalesce-ms", "50"])
    assert cfg.debounce_s == 0.4
    assert cfg.coalesce_s == 0.05

    with pytest.raises(ValueError, match="missing value"):
        parse_lsp_argv(["--debounce-ms"])
    with pytest.raises(ValueError, match="must be >= 0"):
        parse_lsp_argv(["--coalesce-ms", "-1"])
    with pytest.raises(ValueError, match="unknown lsp option"):
        parse_lsp_argv(["--nope"])

    assert get_subcommand_help("lsp") is not None
    assert "toas lsp" in (get_subcommand_help("lsp") or "")

    called: list[list[str]] = []

    def _fake_run(argv: list[str]) -> None:
        called.append(argv)

    monkeypatch.setattr("toas.lsp.run_lsp_cli", _fake_run)
    deps = cli_dispatch.DispatchDeps(
        **{f: (lambda *_a, **_k: None) for f in cli_dispatch.DispatchDeps.__dataclass_fields__}
    )
    cli_dispatch.dispatch_main(["lsp", "--debounce-ms", "200"], deps=deps)
    assert called == [["--debounce-ms", "200"]]

    def _raise_val(_argv: list[str]) -> None:
        raise ValueError("bad arg")

    monkeypatch.setattr("toas.lsp.run_lsp_cli", _raise_val)
    with pytest.raises(SystemExit, match="bad arg"):
        cli_dispatch.dispatch_main(["lsp", "--bad"], deps=deps)

    # Exercise run_lsp_cli wiring with mocked run_stdio
    ran_cfg: list[LspTimingConfig] = []

    async def _fake_run_stdio(self: LspServer, stdin: Any = None) -> None:
        ran_cfg.append(self._timing)

    monkeypatch.setattr(LspServer, "run_stdio", _fake_run_stdio)
    run_lsp_cli(["--debounce-ms", "123"])
    assert ran_cfg[0].debounce_s == 0.123


def test_progress_tracker_and_server_phase_reports(tmp_path: Path) -> None:
    from toas.lsp.progress import ProgressTracker

    tracker = ProgressTracker()
    assert tracker.tick_ttft(1.0) is None
    assert tracker.on_event({"type": "llm_start", "payload": {}}, answer_chars=0, now=10.0) == (
        "connected - awaiting first token",
        None,
    )
    assert tracker.tick_ttft(10.5) is None
    assert tracker.tick_ttft(12.2) == ("awaiting first token (2s)", None)
    assert tracker.tick_ttft(12.8) is None
    assert tracker.on_event(
        {"type": "waiting", "payload": {"session_path": ".toas/a.md"}}, answer_chars=0, now=12.9
    ) == ("waiting for .toas/a.md...", None)
    assert tracker.on_event({"type": "syncing"}, answer_chars=0, now=13.0) == ("syncing...", None)
    assert tracker.tick_ttft(20.0) is None
    assert tracker.on_event({"type": "llm_start"}, answer_chars=0, now=20.0)
    assert tracker.on_event(
        {
            "type": "llm_request_sending",
            "payload": {
                "attempt": 2,
                "max_attempts": 3,
                "base_url": "https://secret@example.test",
                "model": "local",
            },
        },
        answer_chars=0,
        now=21.0,
    ) == ("sending to local... (attempt 2/3)", None)
    assert tracker.tick_ttft(24.0) is None
    assert tracker.on_event({"type": "llm_request_sending"}, answer_chars=0, now=24.0) == (
        "sending to model...",
        None,
    )
    assert tracker.on_event(
        {"type": "llm_request_sending", "payload": {"model": "https://name:secret@example.test"}},
        answer_chars=0,
        now=24.5,
    ) == ("sending to model...", None)
    assert tracker.on_event({"type": "llm_start"}, answer_chars=0, now=25.0)
    assert tracker.tick_ttft(26.1) == ("awaiting first token (1s)", None)
    assert (
        tracker.on_event(
            {"type": "prompt_progress", "payload": {"processed": 50, "total": 0}},
            answer_chars=0,
            now=13.0,
        )
        is None
    )
    assert tracker.on_event(
        {"type": "prompt_progress", "payload": {"processed": 640, "total": 1000, "cache": 200}},
        answer_chars=0,
        now=13.1,
    ) == ("prompt 640/1000 (cache 200)", 64)
    assert (
        tracker.on_event(
            {"type": "llm_reasoning", "payload": {"text": ""}}, answer_chars=0, now=13.2
        )
        is None
    )
    assert tracker.on_event(
        {"type": "llm_reasoning", "payload": {"text": "hmm"}}, answer_chars=0, now=13.3
    ) == (
        "thinking... 3 chars",
        None,
    )
    assert tracker.on_event(
        {"type": "tool_start", "payload": {"operation": "shell"}}, answer_chars=0, now=13.4
    ) == (
        "tool: shell...",
        None,
    )
    assert tracker.on_event(
        {"type": "tool_progress", "payload": {"stage": "result_block"}}, answer_chars=0, now=13.5
    ) == (
        "tool: collecting result...",
        None,
    )
    assert tracker.on_event(
        {"type": "tool_progress", "payload": {"text": "out"}}, answer_chars=0, now=13.6
    ) == (
        "running tool...",
        None,
    )
    assert tracker.on_event(
        {"type": "tool_done", "payload": {"operation": "shell", "ok": False}},
        answer_chars=0,
        now=13.7,
    ) == (
        "tool: shell error",
        None,
    )
    assert tracker.on_event({"type": "unknown_ev", "payload": {}}, answer_chars=0, now=13.8) is None

    # End-to-end through LspServer: llm_start -> TTFT tick -> prompt_progress -> reasoning -> answer -> complete
    uri = (tmp_path / "session.md").as_uri()
    now = [100.0]
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    host = _FakeHost()

    async def _sub(**_kwargs: Any) -> asyncio.Queue[dict[str, Any]]:
        return q

    host.subscribe = _sub  # type: ignore[method-assign]
    out = bytearray()
    srv = LspServer(
        host=host,
        timing=LspTimingConfig(
            debounce_s=0.0,
            coalesce_s=0.0,
            retry_delay_s=0.005,
            max_edit_retries=2,
            request_timeout_s=0.2,
            poll_interval_s=0.01,
        ),
        write_bytes=out.extend,
        clock=lambda: now[0],
    )

    def _reply(chunk: bytes) -> None:
        out.extend(chunk)
        for msg in _decode_frames(chunk):
            if "id" in msg and "method" in msg:
                res: Any = {"applied": True} if msg["method"] == "workspace/applyEdit" else None
                asyncio.get_running_loop().create_task(
                    srv.handle_message({"jsonrpc": "2.0", "id": msg["id"], "result": res})
                )

    srv._rpc._write_bytes = _reply

    async def scenario() -> None:
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\nhi\n"}
                },
            }
        )
        await srv.start_step(uri)
        for ev in (
            {"type": "syncing", "payload": {"stage": "syncing"}},
            {
                "type": "llm_request_sending",
                "payload": {"model": "local", "attempt": 1, "max_attempts": 1},
            },
        ):
            q.put_nowait({"payload": {"kind": "push_event", "event": ev}})
        q.put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {"seq": 1, "type": "llm_start", "lane": "llm_answer", "payload": {}},
                }
            }
        )
        await asyncio.sleep(0.02)
        now[0] = 102.5
        for _ in range(50):
            if any(
                f.get("method") == "$/progress"
                and f["params"]["value"].get("message") == "awaiting first token (2s)"
                for f in _decode_frames(bytes(out))
            ):
                break
            await asyncio.sleep(0.02)
        q.put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 2,
                        "type": "prompt_progress",
                        "lane": "llm_prompt_progress",
                        "payload": {"processed": 50, "total": 100},
                    },
                }
            }
        )
        q.put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 3,
                        "type": "llm_reasoning",
                        "lane": "llm_reasoning",
                        "payload": {"text": "plan"},
                    },
                }
            }
        )
        q.put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}}
        )
        await asyncio.sleep(0.05)
        await srv.close()

    asyncio.run(scenario())
    progress_vals = [
        f["params"]["value"] for f in _decode_frames(bytes(out)) if f.get("method") == "$/progress"
    ]
    assert [v["message"] for v in progress_vals[:4]] == [
        "running run_1...",
        "syncing...",
        "sending to local...",
        "connected - awaiting first token",
    ]
    assert any(v.get("message") == "awaiting first token (2s)" for v in progress_vals)
    assert any(
        v.get("percentage") == 50 and "prompt 50/100" in str(v.get("message"))
        for v in progress_vals
    )
    assert any(v.get("message") == "thinking... 4 chars" for v in progress_vals)


def test_code_actions_preserve_unsaved_named_run_edits(tmp_path: Path) -> None:
    from toas.lsp.code_actions import build_code_actions

    state = tmp_path / ".toas"
    state.mkdir()
    (state / "config.toml").write_text(
        '[session]\nturn_namespace_mode="role_partitioned"\nturn_assistant_namespace="numeric"\n',
        encoding="utf-8",
    )
    uri = (state / "session.md").as_uri()
    prefix = (
        "## TOAS:USER\n\nInspect\n\n"
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args: {path: before.txt}\n```\n\n"
        "## TOAS:ASSISTANT\n\n```bash exec\nprintf WRONG\n```\n\n"
        "## TOAS:USER\n\n"
    )

    def actions(body: str):
        rows = build_code_actions(
            uri=uri,
            text=prefix + body,
            version=8,
            cursor_line_0=len((prefix + body).splitlines()) - 1,
        )
        return {
            row["title"].split(" -> ")[1].split()[0]: row["edit"]["documentChanges"][0]["edits"][0]
            for row in rows
            if "edit" in row
        }

    choices = actions("/run a1.p1 --bounded")
    assert choices["yaml"]["range"]["start"]["line"] == len(prefix.splitlines())
    body = choices["yaml"]["newText"]
    assert "before.txt" in body and "WRONG" not in body
    assert actions(body)["bounded"]["newText"] == "/run a1.p1 --bounded"
    diff = actions(body)["diff"]["newText"]
    assert actions(diff)["bounded"]["newText"] == "/run a1.p1 --bounded"
    assert actions(diff)["run"]["newText"] == "/run a1.p1"
    edited = actions(body.replace("before.txt", "after.txt"))
    assert set(edited) == {"json", "mixed", "python", "diff"}
    assert "after.txt" in edited["python"]["newText"]


def test_code_actions_preserve_channels_and_recovery_suffix(tmp_path: Path) -> None:
    from toas.lsp.code_actions import build_code_actions

    uri = (tmp_path / ".toas" / "session.md").as_uri()
    prefix = "## TOAS:ASSISTANT [bravo]\n```bash exec\nprintf hello\n```\n## TOAS:USER\n"
    channel = "## TOAS:CHANNEL help\n### TOAS:USER\nSide note\n## /TOAS:CHANNEL\n"
    retry = (
        "Retry failed operation (edit directly, then step):\n\n"
        "```yaml\n- tool_name: read_file\n  args: {path: note.txt}\n```\n\n"
        "Remaining referenced assistant source (bounded):\n\n/run bravo.p1 --bounded\n"
    )

    def edits(text, cursor):
        actions = build_code_actions(uri=uri, text=text, version=1, cursor_line_0=cursor)
        return [a["edit"]["documentChanges"][0]["edits"][0] for a in actions if "edit" in a]

    text = prefix + retry + channel
    assert not edits(text, len(text.splitlines()) - 2)
    edit = edits(text, 7)[0]
    flipped = apply_incremental_change(text, {"range": edit["range"], "text": edit["newText"]})
    assert flipped.startswith(prefix + "Retry failed operation")
    assert "json exec" in flipped
    assert flipped.endswith(retry[retry.index("Remaining") :] + channel)
    assert not edits(prefix + retry + channel + "more text\n", 7)
    assert not edits(prefix + channel, 4)


def test_code_actions_flip_view_and_step_here(tmp_path: Path) -> None:
    from toas.lsp.code_actions import build_code_actions

    uri = (tmp_path / ".toas" / "session.md").as_uri()
    assert build_code_actions(uri=uri, text="", version=1, cursor_line_0=0) == []

    # Preamble before any turn header -> stepHere; malformed marker -> graceful stepHere
    preamble = build_code_actions(
        uri=uri, text="note\n\n## TOAS:USER\n\nhi\n", version=1, cursor_line_0=0
    )
    assert preamble[0]["command"]["command"] == "toas.stepHere"
    malformed = build_code_actions(uri=uri, text="## TOAS:BADMARKER\n", version=1, cursor_line_0=0)
    assert malformed[0]["command"]["command"] == "toas.stepHere"

    # A tail step submits the full live document, including trailing whitespace.
    prose_doc = "## TOAS:USER\n\nhi\n\n## TOAS:ASSISTANT\n\njust prose\n"
    prose_actions = build_code_actions(uri=uri, text=prose_doc, version=1, cursor_line_0=6)
    assert prose_actions[0]["command"] == {
        "title": "TOAS: Step",
        "command": "toas.step",
        "arguments": [uri],
    }

    # Disallow USER frontier at tail (`ge`) -> grant-session / grant-workspace flip actions at top
    disallow_doc = (
        "## TOAS:USER\n\ncheck git\n\n"
        "## TOAS:ASSISTANT\n\n"
        "```json exec\n"
        '{"operation": "shell", "args": {"command": "git status"}}\n'
        "```\n\n"
        "## TOAS:USER\n\n"
        "### RESULT [m_abc.p1.o1]\n"
        "[ERROR] shell: tool shell disallows command: git\n\n"
        "## TOAS:USER\n\n"
        "/run\n\n"
    )
    disallow_lines = disallow_doc.splitlines()
    disallow_actions = build_code_actions(
        uri=uri, text=disallow_doc, version=3, cursor_line_0=len(disallow_lines) - 1
    )
    titles = [a["title"] for a in disallow_actions]
    assert titles[0] == "TOAS: Flip view -> grant-session (next)"
    assert any("grant-workspace" in t for t in titles)
    # Apply the grant-session WorkspaceEdit directly onto the live buffer text
    edit = disallow_actions[0]["edit"]["documentChanges"][0]["edits"][0]
    flipped = apply_incremental_change(
        disallow_doc, {"range": edit["range"], "text": edit["newText"]}
    )
    assert "/shell add git\n/run\n" in flipped

    # Staged ASSISTANT tool turn at tail (`ge`) vs mid-transcript (not at `ge`)
    assistant_tool_doc = (
        "## TOAS:USER\n\nread a file\n\n"
        "## TOAS:ASSISTANT\n\n"
        "```json exec\n"
        '{"operation": "read_file", "args": {"path": "README.md"}}\n'
        "```\n"
    )
    asst_tail = build_code_actions(
        uri=uri,
        text=assistant_tool_doc,
        version=2,
        cursor_line_0=len(assistant_tool_doc.splitlines()) - 1,
    )
    assert asst_tail[0]["title"].startswith("TOAS: Flip view -> python")
    assert asst_tail[-1]["command"]["arguments"] == [uri]
    assert asst_tail[-1]["command"]["command"] == "toas.step"
    asst_with_tail = assistant_tool_doc + "\n## TOAS:USER\n\nlater note\n"
    mid_actions = build_code_actions(uri=uri, text=asst_with_tail, version=2, cursor_line_0=6)
    assert mid_actions[0]["command"]["command"] == "toas.stepHere"
    assert any(a["title"].startswith("TOAS: Flip view -> python") for a in mid_actions[1:])
    assert mid_actions[-1]["command"]["command"] == "toas.step"

    policy_disallow_doc = (
        "## TOAS:USER\n\nread file\n\n"
        "## TOAS:ASSISTANT\n\n```bash exec\ncat sample.txt\n```\n\n"
        "## TOAS:USER\n\n### RESULT [m_abc.p1.o1]\n"
        "[ERROR] shell_script: tool shell_script disallows runtime: cat (grant policy default)\n\n"
        "## TOAS:USER\n\n/run\n\n"
    )
    policy_actions = build_code_actions(
        uri=uri,
        text=policy_disallow_doc,
        version=4,
        cursor_line_0=len(policy_disallow_doc.splitlines()) - 1,
    )
    policy_titles = [a["title"] for a in policy_actions]
    assert policy_titles == [
        "TOAS: Flip view -> bounded (next)",
        "TOAS: Flip view -> edit",
        "TOAS: Step",
    ]


def test_lsp_server_code_action_and_step_here_preserves_tail(tmp_path: Path) -> None:
    uri = (tmp_path / ".toas" / "session.md").as_uri()
    host = _FakeHost(
        batches=[
            [
                {
                    "payload": {
                        "kind": "push_event",
                        "event": {
                            "seq": 1,
                            "type": "llm_delta",
                            "lane": "llm_answer",
                            "payload": {"text": "Branched answer."},
                        },
                    }
                },
                {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}},
            ]
        ]
    )
    out = bytearray()
    srv = LspServer(
        host=host,
        timing=LspTimingConfig(
            debounce_s=0.0,
            coalesce_s=0.0,
            retry_delay_s=0.005,
            max_edit_retries=2,
            poll_interval_s=0.01,
        ),
        write_bytes=out.extend,
        clock=lambda: 100.0,
    )

    def _reply(chunk: bytes) -> None:
        out.extend(chunk)
        for msg in _decode_frames(chunk):
            if "id" in msg and "method" in msg:
                if msg["method"] == "workspace/applyEdit":
                    dc = msg["params"]["edit"]["documentChanges"][0]
                    doc = srv._docs[dc["textDocument"]["uri"]]
                    for ed in dc["edits"]:
                        doc.text = apply_incremental_change(
                            doc.text, {"range": ed["range"], "text": ed["newText"]}
                        )
                    doc.version += 1
                    asyncio.get_running_loop().create_task(
                        srv.handle_message(
                            {"jsonrpc": "2.0", "id": msg["id"], "result": {"applied": True}}
                        )
                    )
                else:
                    asyncio.get_running_loop().create_task(
                        srv.handle_message({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                    )

    srv._rpc._write_bytes = _reply

    async def scenario() -> None:
        # codeAction on unknown doc returns []
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "textDocument/codeAction",
                "params": {
                    "textDocument": {"uri": uri},
                    "range": {
                        "start": {"line": 0, "character": 0},
                        "end": {"line": 0, "character": 0},
                    },
                },
            }
        )
        initial = "## TOAS:USER\n\nBranch here.\n\n## TOAS:USER\n\nUntouched tail below.\n"
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "version": 1, "text": initial}},
            }
        )
        # Request codeAction at line 2 ("Branch here.")
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/codeAction",
                "params": {
                    "textDocument": {"uri": uri},
                    "range": {
                        "start": {"line": 2, "character": 0},
                        "end": {"line": 2, "character": 0},
                    },
                },
            }
        )
        # Execute toas.stepHere at line 2
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.stepHere", "arguments": [uri, 2]},
            }
        )
        for _ in range(40):
            await asyncio.sleep(0.01)
            if not srv._active_runs and host.step_calls:
                break
        await srv.close()

    asyncio.run(scenario())
    frames = _decode_frames(bytes(out))
    assert next(f for f in frames if f.get("id") == 1)["result"] == []
    actions = next(f for f in frames if f.get("id") == 2)["result"]
    assert actions[0]["command"]["command"] == "toas.stepHere"
    assert actions[0]["command"]["arguments"] == [uri, 2]
    # step_async received ONLY lines 0..2, NOT the tail!
    assert host.step_calls[0]["session_text"] == "## TOAS:USER\n\nBranch here.\n"
    # Final buffer has the branched assistant turn inserted ABOVE the untouched tail!
    final_text = srv._docs[uri].text
    assert "## TOAS:ASSISTANT\n\nBranched answer.\n" in final_text
    assert "## TOAS:USER\n\nUntouched tail below.\n" in final_text
    assert final_text.index("Branched answer.") < final_text.index("Untouched tail below.")
    assert "TOAS:RUN" not in final_text


def test_live_turn_inspection(tmp_path: Path) -> None:
    session = tmp_path / ".toas/session.md"
    session.parent.mkdir()
    session.write_text("## TOAS:USER\n\nold\n", encoding="utf-8")
    journal = session.with_name("events.jsonl")
    user = {
        "id": "m_abc12345",
        "parent": "n0",
        "role": "user",
        "content": "prompt",
        "metadata": {"marker": "## TOAS:USER [alpha 14:00:00 10 tok m_a*bc1234]"},
        "provenance": {"source": "user_authored"},
    }
    answer = {
        "id": "m_def12345",
        "parent": user["id"],
        "role": "assistant",
        "content": "answer",
        "provenance": {"source": "llm_generated"},
    }
    call: dict[str, Any] = {
        "kind": "llm_call",
        "payload": {
            "message_id": answer["id"],
            "response_model": "local",
            "endpoint_base_url": "secret",
            "response": {
                "reasoning_content": "first reasoning\n```\n[link](https://example.test)",
                "reasoning_items": ["secret"],
            },
        },
    }
    other = {**user, "id": "m_ghi12345", "content": "old"}
    other_answer = {**answer, "id": "m_jkl12345", "parent": other["id"]}
    other_call = {
        "kind": "llm_call",
        "payload": {
            **call["payload"],
            "message_id": other_answer["id"],
            "response": {"reasoning_content": "second reasoning"},
        },
    }
    events = [
        user,
        answer,
        call,
        other,
        other_answer,
        other_call,
        {
            "kind": "tool_result",
            "related_to": answer["id"],
            "payload": {"ok": False, "error": "secret"},
        },
    ]

    def write_events() -> None:
        journal.write_text("".join(json.dumps(item) + "\n" for item in events), encoding="utf-8")

    write_events()
    doc = "# title\n## TOAS:USER\n\nprompt\n\n## TOAS:ASSISTANT\n\nanswer\n"
    result = bytearray()
    host = _FakeHost()
    srv = LspServer(host=host, write_bytes=result.extend)
    td = {"uri": session.as_uri()}

    async def request(method: str, **params: Any) -> Any:
        result.clear()
        await srv.handle_message({"id": 1, "method": method, "params": params})
        return _decode_frames(bytes(result))[0]["result"]

    async def hover(line: int) -> Any:
        return await request(
            "textDocument/hover", textDocument=td, position={"line": line, "character": 0}
        )

    async def hints(start: int = 0, end: int = 9) -> Any:
        return await request(
            "textDocument/inlayHint",
            textDocument=td,
            range={"start": {"line": start, "character": 0}, "end": {"line": end, "character": 0}},
        )

    async def change(text: str) -> None:
        await srv.handle_message(
            {
                "method": "textDocument/didChange",
                "params": {
                    "textDocument": {**td, "version": 2},
                    "contentChanges": [{"text": text}],
                },
            }
        )

    async def scenario() -> None:
        caps = (await request("initialize"))["capabilities"]
        assert caps["hoverProvider"] and caps["inlayHintProvider"]
        assert await hover(5) is None and await hints() == []
        await srv.handle_message(
            {
                "method": "textDocument/didOpen",
                "params": {"textDocument": {**td, "version": 1, "text": doc}},
            }
        )
        journal.unlink()
        assert await hints() == [] and await hover(5) is None
        write_events()
        before = journal.read_bytes()
        visible = await hints()
        assert [h["position"]["line"] for h in visible] == [1, 5]
        assert "alpha" in visible[0]["label"] and "m_a*bc1234" in visible[0]["label"]
        assert "local" in visible[1]["label"] and "m_d*ef1234" in visible[1]["label"]
        assert "ERROR" in visible[1]["label"] and "secret" not in visible[1]["label"]
        assert await hints(2, 6) == visible[1:]
        assert await hints(0, 5) == visible[:1]
        await change(f"{doc}\n## TOAS:USER\n\ndraft")
        assert await hints(0, 15) == visible
        await change(f"{doc}\n## TOAS:USER\n\ndraft typing more")
        assert await hints(0, 15) == visible
        await change(doc)
        from toas.lsp.inspection import PendingDecorations
        from toas.lsp.server import _ActiveRun

        await change(f"{doc}## TOAS:RUN r_stream\nhello\n## /TOAS:RUN r_stream\n")
        srv._active_runs[td["uri"]] = _ActiveRun(
            uri=td["uri"], run_id="r_stream", pending=PendingDecorations("r_stream", doc, [])
        )
        journal.write_bytes(before + b"\n")
        assert await hints(0, 15) == visible
        srv._active_runs.clear()
        await change(doc)
        # Verified tail-append fast path, in-place rewrite/expunge fallback, and partial JSON fallback
        with journal.open("ab") as fh:
            fh.write(
                (json.dumps({"kind": "run", "payload": {"status": "started"}}) + "\n").encode()
            )
        assert await hints(0, 15) == visible
        # In-place rewrite (same inode, larger size, changed tail bytes) must fall back cleanly
        with journal.open("r+b") as fh:
            fh.seek(0)
            fh.write(
                b" "
                + before
                + (
                    json.dumps({"kind": "run", "payload": {"status": "rewritten_longer"}}) + "\n"
                ).encode()
            )
            fh.truncate()
        assert await hints(0, 15) == visible
        # Partial/invalid JSON line appended falls back cleanly without crashing
        with journal.open("ab") as fh:
            fh.write(b"{not-json\n")
        assert await hints(0, 15) == []
        journal.write_bytes(before)
        await change(doc)
        assert await hover(0) is None and await hover(10) is None
        assert "user_authored" in (await hover(3))["contents"]["value"]
        info = (await hover(7))["contents"]["value"]
        assert "llm_generated" in info and "first reasoning" in info and "local" in info
        assert "secret" not in info and "second reasoning" not in info
        assert info.startswith("````text")
        assert "first reasoning" in (await hover(5))["contents"]["value"]
        await change(doc.replace("prompt", "changed"))
        assert await hover(5) is None and await hints() == []
        await change(doc.replace("answer", "edited"))
        assert await hover(5) is None and await hints() == visible[:1]
        await change(doc)
        assert await hover(7) == {"contents": {"kind": "markdown", "value": info}}
        assert await hints() == visible
        await change(doc + "\n## TOAS:ASSISTANT\n\nanswer\n")
        assert await hover(9) is None
        await change(doc.replace("prompt", "old"))
        assert "second reasoning" in (await hover(7))["contents"]["value"]
        await change("## TOAS:BAD\n")
        assert await hover(0) is None and await hints() == []
        await change(doc)
        assert journal.read_bytes() == before and not host.step_calls
        assert session.read_text(encoding="utf-8") == "## TOAS:USER\n\nold\n"
        answer["metadata"] = {"marker": "## TOAS:ASSISTANT [status=OK]"}
        events.append({"kind": "tool_result", "related_to": answer["id"], "payload": {"ok": True}})
        write_events()
        assert (await hints())[1]["label"] == "m_d*ef1234 local"
        assert "llm_generated" in (await hover(7))["contents"]["value"]
        events.pop()
        answer.pop("metadata")
        events.append({"kind": "tool_result", "related_to": other["id"], "payload": {"ok": True}})
        write_events()
        await change(doc.replace("prompt", "old"))
        assert "OK" in (await hints())[0]["label"]
        await change(doc)
        events.pop()
        events.append(
            {**call, "payload": {**call["payload"], "response": {"reasoning_content": "ambiguous"}}}
        )
        write_events()
        assert "first reasoning" not in (await hover(7))["contents"]["value"]
        events.pop()
        events.append({**answer, "id": "m_xyz12345"})
        write_events()
        assert await hover(7) is None
        events.pop()
        call["payload"]["response"] = {"reasoning_items": ["secret"]}
        write_events()
        assert "opaque" in (await hover(7))["contents"]["value"]
        assert "secret" not in (await hover(7))["contents"]["value"]
        call["payload"]["response"] = {}
        call["payload"]["response_has_reasoning_content"] = True
        write_events()
        assert "not retained" in (await hover(7))["contents"]["value"]
        call["payload"]["response_has_reasoning_content"] = False
        write_events()
        assert "no reasoning recorded" in (await hover(7))["contents"]["value"]
        user["provenance"] = {"source": "user_correction", "corrects": "m_abc12345"}
        write_events()
        assert "corrects m_abc12345" in (await hover(1))["contents"]["value"]
        journal.write_text("{", encoding="utf-8")
        assert await hover(7) is None and await hints() == []
        await srv.close()

    asyncio.run(scenario())


def test_rollover_code_action_and_toas_continue_command(tmp_path: Path) -> None:
    import json

    from toas.lsp.code_actions import build_code_actions
    from toas.lsp.rpc_channel import parse_continue_payload

    assert parse_continue_payload({"ok": False}) is None
    assert parse_continue_payload({"ok": True, "payload": "bad"}) is None
    assert parse_continue_payload({"ok": True, "payload": {"stdout": "[]"}}) is None
    assert parse_continue_payload({"ok": True, "payload": {"suggested_name": "direct"}}) == {
        "suggested_name": "direct"
    }

    (tmp_path / ".toas").mkdir(parents=True)
    session_path = tmp_path / ".toas" / "session.md"
    uri = session_path.as_uri()
    events_path = tmp_path / ".toas" / "events.jsonl"
    compacted_events = [
        {"id": "m_1", "parent": None, "role": "user", "content": "/compact"},
        {"id": "m_2", "parent": "m_1", "role": "assistant", "content": "handoff summary"},
        {
            "kind": "compaction_projection",
            "payload": {
                "selected": True,
                "projection_message_id": "m_2",
                "source_head_id": "m_1",
                "source_message_ids": ["m_1"],
            },
        },
    ]
    compacted_events.append({"id": "m_3", "parent": "n0", "role": "user", "content": "B"})
    events_path.write_text(
        "\n".join(json.dumps(e) for e in compacted_events) + "\n", encoding="utf-8"
    )
    doc_text = "## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\nhandoff summary\n"
    actions = build_code_actions(
        uri=uri,
        text=doc_text,
        version=1,
        cursor_line_0=len(doc_text.splitlines()) - 1,
        events_path=events_path,
    )
    assert actions[0]["title"] == "TOAS: Rollover to new session"
    assert actions[0]["command"] == {
        "title": "TOAS: Rollover to new session",
        "command": "toas.continue",
        "arguments": [uri],
    }

    assert (
        build_code_actions(
            uri=uri, text="## TOAS:USER\n\nB\n", version=1, cursor_line_0=2, events_path=events_path
        )[0]["command"]["command"]
        == "toas.step"
    )
    # Active run blocker suppresses rollover codeAction
    blocked_events = [
        *compacted_events,
        {"kind": "run", "payload": {"run_id": "r_live", "status": "running"}},
    ]
    events_path.write_text(
        "\n".join(json.dumps(e) for e in blocked_events) + "\n", encoding="utf-8"
    )
    blocked_actions = build_code_actions(
        uri=uri,
        text=doc_text,
        version=1,
        cursor_line_0=len(doc_text.splitlines()) - 1,
        events_path=events_path,
    )
    assert actions[-1]["command"]["command"] == "toas.step"
    assert all(a["title"] != "TOAS: Rollover to new session" for a in blocked_actions)

    # LspServer toas.continue: happy path (relative + absolute), active-run refusal, suggest failure, commit failure
    abs_successor = tmp_path / ".toas" / "session-261225-abs.md"
    host = _FakeHost(
        continue_resps=[
            {
                "ok": True,
                "payload": {
                    "stdout": json.dumps({"handoff_id": "m_2", "suggested_name": "261225-next"})
                },
            },
            {
                "ok": True,
                "payload": {
                    "stdout": json.dumps(
                        {"status": "continued", "successor_path": ".toas/session-261225-next.md"}
                    )
                },
            },
            {
                "ok": True,
                "payload": {
                    "stdout": json.dumps({"handoff_id": "m_2", "suggested_name": "261225-abs"})
                },
            },
            {
                "ok": True,
                "payload": {
                    "stdout": json.dumps(
                        {"status": "continued", "successor_path": str(abs_successor)}
                    )
                },
            },
            {"ok": False, "error": {"message": "no handoff"}},
            {
                "ok": True,
                "payload": {
                    "stdout": json.dumps({"handoff_id": "m_2", "suggested_name": "261225-fail"})
                },
            },
            {"ok": True, "payload": {"stdout": json.dumps({"status": "failed"})}},
            {"ok": True, "payload": {"suggested_name": "edited", "handoff_id": "m_2"}},
        ]
    )
    out = bytearray()
    warmed: list[Path] = []

    async def _warm(session_path: Path) -> None:
        warmed.append(session_path)

    host.warm = _warm  # type: ignore[attr-defined]
    srv = LspServer(
        host=host, timing=LspTimingConfig(request_timeout_s=0.2), write_bytes=out.extend
    )

    def _reply(chunk: bytes) -> None:
        out.extend(chunk)
        for msg in _decode_frames(chunk):
            if "id" in msg and msg.get("method") == "window/showDocument":
                asyncio.get_running_loop().create_task(
                    srv.handle_message(
                        {"jsonrpc": "2.0", "id": msg["id"], "result": {"success": True}}
                    )
                )

    srv._rpc._write_bytes = _reply

    async def scenario() -> None:
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "version": 1, "text": doc_text}},
            }
        )
        # 1) Relative successor_path via executeCommand toas.continue
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.continue", "arguments": []},
            }
        )
        await asyncio.sleep(0.05)
        # 2) Absolute successor_path
        await srv.continue_session(uri)
        # 3) Suggest failure
        await srv.continue_session(uri)
        # 4) Commit failure
        await srv.continue_session(uri)
        # 5) Active run refusal
        from toas.lsp.inspection import PendingDecorations
        from toas.lsp.server import _ActiveRun

        srv._active_runs[uri] = _ActiveRun(
            uri=uri,
            run_id="r_busy",
            pending=PendingDecorations(run_id="r_busy", submitted=(), markers=()),
        )
        await srv.continue_session(uri)
        srv._active_runs.clear()
        # A change between suggestion and commit must stop the rollover.
        original = host.session_continue

        async def edit_during_suggestion(**kwargs: Any) -> dict[str, Any]:
            reply = await original(**kwargs)
            await srv.handle_message(
                {
                    "method": "textDocument/didChange",
                    "params": {
                        "textDocument": {"uri": uri, "version": 2},
                        "contentChanges": [{"text": doc_text + "new tail"}],
                    },
                }
            )
            return reply

        host.session_continue = edit_during_suggestion  # type: ignore[method-assign]
        await srv.continue_session(uri)
        assert host.continue_calls[-1]["accepted_name"] is None
        await srv.handle_message(
            {"method": "textDocument/didClose", "params": {"textDocument": {"uri": uri}}}
        )
        await srv.continue_session(uri)
        await srv.close()

    asyncio.run(scenario())
    frames = _decode_frames(bytes(out))
    show_docs = [f for f in frames if f.get("method") == "window/showDocument"]
    assert len(show_docs) == 2
    assert host.continue_calls[:2] == [
        {
            "session_path": session_path,
            "accepted_name": None,
            "session_text": doc_text,
            "handoff_id": None,
        },
        {
            "session_path": session_path,
            "accepted_name": "261225-next",
            "session_text": doc_text,
            "handoff_id": "m_2",
        },
    ]
    assert show_docs[0]["params"] == {
        "uri": (tmp_path / ".toas" / "session-261225-next.md").resolve().as_uri(),
        "takeFocus": True,
    }
    assert show_docs[1]["params"] == {"uri": abs_successor.as_uri(), "takeFocus": True}
    show_msgs = [f["params"]["message"] for f in frames if f.get("method") == "window/showMessage"]
    assert any("no handoff" in m for m in show_msgs)
    assert any("commit failed" in m for m in show_msgs)
    assert any("changed during rollover" in m for m in show_msgs)
    assert any("active" in m for m in show_msgs)


def test_lsp_multi_uri_concurrent_runs_cancel_and_continue(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    (ws / ".toas").mkdir(parents=True)
    path_a = ws / ".toas" / "alpha.md"
    path_b = ws / ".toas" / "beta.md"
    path_c = ws / ".toas" / "gamma.md"
    uri_a = path_a.as_uri()
    uri_b = path_b.as_uri()
    uri_c = path_c.as_uri()

    queues: dict[str, asyncio.Queue[dict[str, Any]]] = {
        "run_alpha": asyncio.Queue(),
        "run_beta": asyncio.Queue(),
    }
    run_for_path = {path_a: "run_alpha", path_b: "run_beta"}

    class _MultiRunHost(_FakeHost):
        async def start_step(self, *, session_path: Path, session_text: str) -> dict[str, Any]:
            self.step_calls.append({"session_path": session_path, "session_text": session_text})
            return {"ok": True, "payload": {"run_id": run_for_path[session_path]}}

        async def subscribe(
            self,
            *,
            run_id: str,
            since_seq: int,
            timeout_s: float,
            request_id: str,
            session_path: Path,
        ) -> asyncio.Queue[dict[str, Any]]:
            self.sub_calls.append(
                {
                    "run_id": run_id,
                    "since_seq": since_seq,
                    "timeout_s": timeout_s,
                    "request_id": request_id,
                    "session_path": session_path,
                }
            )
            return queues[run_id]

    host = _MultiRunHost(
        continue_resps=[
            {
                "ok": True,
                "payload": {
                    "stdout": json.dumps({"handoff_id": "m_2", "suggested_name": "261225-gamma2"})
                },
            },
            {
                "ok": True,
                "payload": {
                    "stdout": json.dumps(
                        {
                            "status": "continued",
                            "successor_path": ".toas/session-261225-gamma2.md",
                        }
                    )
                },
            },
        ]
    )
    out = bytearray()
    srv = LspServer(
        host=host,
        timing=LspTimingConfig(
            debounce_s=0.0,
            coalesce_s=0.0,
            retry_delay_s=0.005,
            max_edit_retries=2,
            poll_interval_s=0.01,
        ),
        write_bytes=out.extend,
        clock=lambda: 100.0,
    )

    def _reply(chunk: bytes) -> None:
        out.extend(chunk)
        for msg in _decode_frames(chunk):
            if "id" in msg and "method" in msg:
                if msg["method"] == "workspace/applyEdit":
                    dc = msg["params"]["edit"]["documentChanges"][0]
                    doc = srv._docs[dc["textDocument"]["uri"]]
                    for ed in dc["edits"]:
                        doc.text = apply_incremental_change(
                            doc.text, {"range": ed["range"], "text": ed["newText"]}
                        )
                    doc.version += 1
                    asyncio.get_running_loop().create_task(
                        srv.handle_message(
                            {"jsonrpc": "2.0", "id": msg["id"], "result": {"applied": True}}
                        )
                    )
                elif msg["method"] == "window/showDocument":
                    asyncio.get_running_loop().create_task(
                        srv.handle_message(
                            {"jsonrpc": "2.0", "id": msg["id"], "result": {"success": True}}
                        )
                    )
                else:
                    asyncio.get_running_loop().create_task(
                        srv.handle_message({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                    )

    srv._rpc._write_bytes = _reply

    async def scenario() -> None:
        # Command with no open docs returns cleanly without error
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.cancel", "arguments": []},
            }
        )
        for idx, (uri, text) in enumerate(
            [
                (uri_a, "## TOAS:USER\n\nAlpha prompt\n"),
                (uri_b, "## TOAS:USER\n\nBeta prompt\n"),
                (uri_c, "## TOAS:USER\n\nGamma handoff\n"),
            ],
            start=1,
        ):
            await srv.handle_message(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {"textDocument": {"uri": uri, "version": idx, "text": text}},
                }
            )

        # Start both alpha and beta concurrently
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.step", "arguments": [uri_a]},
            }
        )
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.step", "arguments": [uri_b]},
            }
        )
        for _ in range(30):
            await asyncio.sleep(0.01)
            if len(srv._active_runs) == 2 and len(host.sub_calls) == 2:
                break
        assert set(srv._active_runs) == {uri_a, uri_b}
        assert "## TOAS:RUN run_alpha" in srv._docs[uri_a].text
        assert "## TOAS:RUN run_beta" in srv._docs[uri_b].text

        # Route independent marker_decorations to each URI's PendingDecorations
        queues["run_alpha"].put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "type": "marker_decorations",
                        "payload": {
                            "markers": [
                                {
                                    "role": "user",
                                    "content": "Alpha prompt",
                                    "marker": "## TOAS:USER [alpha-tag]",
                                }
                            ]
                        },
                    },
                }
            }
        )
        queues["run_beta"].put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "type": "marker_decorations",
                        "payload": {
                            "markers": [
                                {
                                    "role": "user",
                                    "content": "Beta prompt",
                                    "marker": "## TOAS:USER [beta-tag]",
                                }
                            ]
                        },
                    },
                }
            }
        )
        await asyncio.sleep(0.03)
        for req_id, target_uri in ((10, uri_a), (11, uri_b)):
            await srv.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "textDocument/inlayHint",
                    "params": {
                        "textDocument": {"uri": target_uri},
                        "range": {
                            "start": {"line": 0, "character": 0},
                            "end": {"line": 10, "character": 0},
                        },
                    },
                }
            )

        # Roll over idle gamma while alpha & beta are streaming; busy beta rollover refuses
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.continue", "arguments": [uri_c]},
            }
        )
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 13,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.continue", "arguments": [uri_b]},
            }
        )
        await asyncio.sleep(0.04)

        # Cancel only alpha; beta keeps streaming and completes normally
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 14,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.cancel", "arguments": [uri_a]},
            }
        )
        await asyncio.sleep(0.02)
        assert host.cancel_calls == [{"run_id": "run_alpha", "session_path": path_a}]
        queues["run_alpha"].put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 1,
                        "type": "llm_delta",
                        "lane": "llm_answer",
                        "payload": {"text": "Partial A"},
                    },
                }
            }
        )
        queues["run_alpha"].put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "cancelled"}}
        )
        queues["run_beta"].put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 1,
                        "type": "llm_delta",
                        "lane": "llm_answer",
                        "payload": {"text": "Complete B"},
                    },
                }
            }
        )
        queues["run_beta"].put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}}
        )
        for _ in range(40):
            await asyncio.sleep(0.01)
            if not srv._active_runs:
                break
        await srv.close()

    asyncio.run(scenario())
    frames = _decode_frames(bytes(out))
    hints_a = next(f for f in frames if f.get("id") == 10)["result"]
    hints_b = next(f for f in frames if f.get("id") == 11)["result"]
    assert hints_a[0]["label"] == "alpha-tag"
    assert hints_b[0]["label"] == "beta-tag"
    assert "[cancelled]" in srv._docs[uri_a].text
    assert "## TOAS:ASSISTANT\n\nComplete B\n" in srv._docs[uri_b].text
    show_docs = [f["params"]["uri"] for f in frames if f.get("method") == "window/showDocument"]
    assert show_docs == [(ws / ".toas" / "session-261225-gamma2.md").resolve().as_uri()]
    changed_reasons = [
        (f["params"]["uri"], f["params"]["reason"])
        for f in frames
        if f.get("method") == "toas/controlPlaneChanged"
    ]
    assert (uri_a, "started") in changed_reasons
    assert (uri_b, "started") in changed_reasons
    assert (uri_c, "continued") in changed_reasons
    assert (uri_a, "cancelling") in changed_reasons
    assert (uri_a, "completed") in changed_reasons
    assert (uri_b, "completed") in changed_reasons


def test_subprocess_host_bridge_multi_workdir_isolation_and_respawn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ws1 = tmp_path / "ws1"
    ws2 = tmp_path / "ws2"
    ws1_a = ws1 / ".toas" / "a.md"
    ws1_b = ws1 / ".toas" / "b.md"
    ws2_c = ws2 / ".toas" / "c.md"

    class _FakeProc:
        def __init__(self, cwd: str) -> None:
            self.cwd = cwd
            self.returncode: int | None = None
            self.terminated = False

        def terminate(self) -> None:
            self.terminated = True
            self.returncode = 0

        async def wait(self) -> int:
            return 0

    class _FakeClient:
        def __init__(self, proc: _FakeProc, *, request_timeout_s: float) -> None:
            self.proc = proc
            self.request_timeout_s = request_timeout_s
            self.requests: list[tuple[str, dict[str, Any]]] = []
            self.closed = False

        async def request(
            self, op: str, payload: dict[str, Any], *, request_id: str
        ) -> dict[str, Any]:
            self.requests.append((op, payload))
            return {"ok": True, "payload": {"cwd": self.proc.cwd}, "request_id": request_id}

        async def request_stream(
            self, op: str, payload: dict[str, Any], *, request_id: str
        ) -> asyncio.Queue[dict[str, Any]]:
            self.requests.append((op, payload))
            return asyncio.Queue()

        async def close(self) -> None:
            self.closed = True

    spawned: list[_FakeProc] = []

    async def _fake_exec(*_args: Any, **kwargs: Any) -> _FakeProc:
        await asyncio.sleep(0.01)
        proc = _FakeProc(str(kwargs["cwd"]))
        spawned.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setattr("toas.lsp.host_bridge.AsyncHostClient", _FakeClient)

    async def scenario() -> None:
        bridge = SubprocessHostBridge(request_timeout_s=2.0)
        # Concurrent warm calls for two URIs in the same workspace spawn only one host
        await asyncio.gather(bridge.warm(ws1_a), bridge.warm(ws1_b))
        assert len(spawned) == 1
        # Second workspace spawns a second distinct host
        await bridge.warm(ws2_c)
        assert len(spawned) == 2
        assert bridge.known_workdirs() == [ws1.resolve(), ws2.resolve()]

        await bridge.start_step(session_path=ws1_b, session_text="## TOAS:USER\n\nhi\n")
        await bridge.subscribe(
            run_id="r1", since_seq=0, timeout_s=1.0, request_id="s1", session_path=ws1_b
        )
        await bridge.subscribe(
            run_id="r2", since_seq=0, timeout_s=1.0, request_id="s2", session_path=ws2_c
        )
        snap = await bridge.control_plane_snapshot(workdir=ws1)
        assert snap["payload"]["cwd"] == str(ws1.resolve())
        assert len(spawned) == 2

        # Dead host causes subscribe failure, and next control_plane_snapshot respawns cleanly
        spawned[1].returncode = 1
        with pytest.raises(RuntimeError, match="not connected"):
            await bridge.subscribe(
                run_id="r2", since_seq=0, timeout_s=1.0, request_id="s3", session_path=ws2_c
            )
        snap2 = await bridge.control_plane_snapshot(workdir=ws2)
        assert snap2["ok"] is True
        assert len(spawned) == 3

        await bridge.close()
        assert all(p.terminated for p in spawned if p.returncode == 0)

    asyncio.run(scenario())


def test_lsp_control_plane_snapshot_and_board_command(tmp_path: Path) -> None:
    ws1 = (tmp_path / "ws1").resolve()
    ws2 = (tmp_path / "ws2").resolve()
    abs_outside = (tmp_path / "external.md").resolve()
    snap_ws1 = {
        "ok": True,
        "payload": {
            "status": "ok",
            "workdir": str(ws1),
            "generated_at": 2000.0,
            "counts": {"attention": 1, "active": 2, "ready": 0, "idle": 0},
            "surfaces": [
                {
                    "session_path": ".toas/w.md",
                    "surface_id": "waiter",
                    "tier": "active",
                    "run": {
                        "run_id": "r_w",
                        "status": "running",
                        "execution_state": "waiting",
                        "elapsed_s": 1.0,
                        "updated_at": 200.0,
                    },
                    "coordination": None,
                    "detail": "waiting for .toas/a.md (alpha) [r_a]",
                },
                {
                    "session_path": ".toas/a.md",
                    "surface_id": "alpha",
                    "tier": "active",
                    "run": {
                        "run_id": "r_a",
                        "status": "running",
                        "execution_state": "executing",
                        "holding_host_slot": True,
                        "elapsed_s": 5.0,
                        "updated_at": 100.0,
                    },
                    "coordination": None,
                    "detail": "[host slot] streaming",
                },
                {
                    "session_path": str(abs_outside),
                    "surface_id": None,
                    "tier": "attention",
                    "run": {
                        "run_id": "r_ext",
                        "status": "failed",
                        "elapsed_s": 2.0,
                        "updated_at": 90.0,
                    },
                    "coordination": None,
                    "detail": "boom",
                },
            ],
        },
    }
    snap_ws2 = {
        "ok": True,
        "payload": {
            "status": "ok",
            "workdir": str(ws2),
            "generated_at": 2000.0,
            "counts": {"attention": 0, "active": 0, "ready": 1, "idle": 0},
            "surfaces": [
                {
                    "session_path": ".toas/b.md",
                    "surface_id": "beta",
                    "tier": "ready",
                    "run": {
                        "run_id": "r_b",
                        "status": "succeeded",
                        "elapsed_s": 12.0,
                        "updated_at": 110.0,
                    },
                    "coordination": None,
                    "detail": "updated 12s ago",
                }
            ],
        },
    }
    host = _FakeHost(snapshots={str(ws1): snap_ws1, str(ws2): snap_ws2})
    out = bytearray()
    srv = LspServer(host=host, write_bytes=out.extend)

    async def req(req_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
        out.clear()
        await srv.handle_message(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        )
        return _decode_frames(bytes(out))[-1]

    async def scenario() -> None:
        # 1) Initialize with rootUri fallback and empty snapshot/board
        await req(1, "initialize", {"rootUri": ws1.as_uri()})
        assert srv._workspace_folders == [ws1]
        await req(2, "initialize", {})
        empty_board = await req(3, "workspace/executeCommand", {"command": "toas.board"})
        assert "no active or open workspaces" in empty_board["result"]["rendered"]

        # 1b) Single workspace snapshot preserves host observer metadata
        snap_ws1["payload"]["observer"] = {
            "scope": "session_host",
            "pid": 4321,
            "attached": True,
            "live_runs_source": "session_host",
            "endpoint": "stdio",
            "cross_host_visible": False,
        }
        single_ws1 = (await req(13, "toas/controlPlaneSnapshot", {"workdir": str(ws1)}))["result"]
        assert single_ws1["observer"]["scope"] == "session_host"
        assert single_ws1["observer"]["pid"] == 4321

        # 2) Initialize with workspaceFolders covering ws1 and ws2
        await req(
            4,
            "initialize",
            {"workspaceFolders": [{"uri": ws1.as_uri()}, {"uri": ws2.as_uri()}]},
        )
        agg = (await req(5, "toas/controlPlaneSnapshot", {}))["result"]
        assert agg["counts"] == {"attention": 1, "active": 2, "ready": 1, "idle": 0}
        assert [s["tier"] for s in agg["surfaces"]] == ["attention", "active", "active", "ready"]
        assert agg["surfaces"][0]["uri"] == abs_outside.as_uri()
        assert agg["surfaces"][1]["uri"] == (ws1 / ".toas" / "a.md").resolve().as_uri()
        assert agg["surfaces"][2]["uri"] == (ws1 / ".toas" / "w.md").resolve().as_uri()

        # 3) Explicit workdir and uri targeting
        only_ws2 = (await req(6, "toas/controlPlaneSnapshot", {"workdir": str(ws2)}))["result"]
        assert only_ws2["workdir"] == str(ws2)
        assert len(only_ws2["surfaces"]) == 1
        only_ws1 = (
            await req(7, "toas/controlPlaneSnapshot", {"uri": (ws1 / ".toas" / "a.md").as_uri()})
        )["result"]
        assert only_ws1["workdir"] == str(ws1)

        # 4) toas.board emits window/showMessage and rendered result via render_control_plane_snapshot
        out.clear()
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.board", "arguments": []},
            }
        )
        frames = _decode_frames(bytes(out))
        show_msg = next(f for f in frames if f.get("method") == "window/showMessage")
        assert show_msg["params"]["type"] == 3
        assert "TOAS Control Plane (ws1)" in show_msg["params"]["message"]
        assert "TOAS Control Plane (ws2)" in show_msg["params"]["message"]
        board_res = next(f for f in frames if f.get("id") == 8)["result"]
        assert board_res["ok"] is True
        assert board_res["rendered"] == show_msg["params"]["message"]

        # Targeted toas.board by uri
        targeted_board = await req(
            9,
            "workspace/executeCommand",
            {"command": "toas.board", "arguments": [(ws2 / ".toas" / "b.md").as_uri()]},
        )
        assert "ws2" in targeted_board["result"]["rendered"]
        assert "ws1" not in targeted_board["result"]["rendered"]

        # 5) Host error propagation for both toas/controlPlaneSnapshot and toas.board
        host.snapshots[str(ws1)] = {"ok": False, "error": {"message": "snapshot boom"}}
        err_rpc = await req(10, "toas/controlPlaneSnapshot", {"workdir": str(ws1)})
        assert err_rpc["error"]["message"] == "snapshot boom"
        out.clear()
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.board", "arguments": [str(ws1)]},
            }
        )
        err_frames = _decode_frames(bytes(out))
        assert any(
            f.get("method") == "window/showMessage" and "snapshot boom" in f["params"]["message"]
            for f in err_frames
        )
        assert next(f for f in err_frames if f.get("id") == 11)["result"]["ok"] is False

        # Verify open-document and known_workdirs discovery work without workspaceFolders
        await req(12, "initialize", {})
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {
                        "uri": (ws1 / ".toas" / "a.md").as_uri(),
                        "version": 1,
                        "text": "## TOAS:USER\n\nhi\n",
                    }
                },
            }
        )
        host.known_workdirs = lambda: [ws2]  # type: ignore[attr-defined]
        assert srv._snapshot_workdirs({}) == [ws1, ws2]
        await srv.close()

    asyncio.run(scenario())


def test_document_actions_ignore_background_activity_and_reject_unsafe_targets(
    tmp_path: Path,
) -> None:
    path_a, path_b = (tmp_path / ".toas" / "a.md", tmp_path / ".toas" / "b.md")
    uri_a, uri_b = path_a.as_uri(), path_b.as_uri()
    host = _FakeHost()
    out = bytearray()
    server = LspServer(host=host, write_bytes=out.extend)
    point = {"line": 2, "character": 0}
    span = {"start": point, "end": point}

    async def send(method: str, **params: Any) -> dict[str, Any]:
        out.clear()
        await server.handle_message({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        frames = _decode_frames(out)
        reply = next(frame for frame in frames if frame.get("id") == 1)
        if "error" in reply:
            assert any(
                frame.get("method") == "window/showMessage" and "URI" in frame["params"]["message"]
                for frame in frames
            )
        return reply

    async def execute(command: str, *args: object) -> dict[str, Any]:
        return await send("workspace/executeCommand", command=command, arguments=list(args))

    async def scenario() -> None:
        for uri in (uri_b, uri_a):
            await server.handle_message(
                {
                    "method": "textDocument/didOpen",
                    "params": {
                        "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\na\n"}
                    },
                }
            )
        actions = await send("textDocument/codeAction", textDocument={"uri": uri_a}, range=span)
        step = actions["result"][0]["command"]
        await send("textDocument/inlayHint", textDocument={"uri": uri_b}, range=span)
        await server.handle_message(
            {
                "method": "textDocument/didChange",
                "params": {
                    "textDocument": {"uri": uri_b, "version": 2},
                    "contentChanges": [{"text": "edited B"}],
                },
            }
        )
        for command in ("toas.step", "toas.stepHere", "toas.cancel", "toas.continue"):
            assert "error" in await execute(command)
        assert not host.step_calls and not host.continue_calls and not host.cancel_calls
        assert (await send("workspace/executeCommand", **step))["result"]["ok"]
        await asyncio.sleep(0)
        assert host.step_calls == [{"session_path": path_a, "session_text": "## TOAS:USER\n\na\n"}]
        actions = await send("textDocument/codeAction", textDocument={"uri": uri_a}, range=span)
        cancel = actions["result"][0]["command"]
        assert cancel["command"] == "toas.cancel"
        await server.handle_message(
            {"method": "textDocument/didClose", "params": {"textDocument": {"uri": uri_a}}}
        )
        for command in ("toas.step", "toas.continue", "toas.cancel"):
            assert "error" in await execute(command)
        await server.handle_message(
            {"method": "textDocument/didClose", "params": {"textDocument": {"uri": uri_b}}}
        )
        assert "error" in await execute("toas.cancel")
        assert "error" in await execute("toas.cancel", uri_a, "old_run")
        assert (await send("workspace/executeCommand", **cancel))["result"]["ok"]
        await asyncio.sleep(0)
        assert host.cancel_calls == [{"run_id": "run_1", "session_path": path_a}]
        await server.close()

    asyncio.run(scenario())


def test_single_document_rejects_invalid_arguments_without_falling_back(tmp_path: Path) -> None:
    uri = (tmp_path / "session.md").as_uri()
    host = _FakeHost()
    out = bytearray()
    server = LspServer(host=host, write_bytes=out.extend)

    async def scenario() -> None:
        await server.handle_message(
            {
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": "## TOAS:USER\n\na\n"}
                },
            }
        )
        for command, args in (
            ("toas.step", [None]),
            ("toas.step", ["untitled:session.md"]),
            ("toas.step", [uri, 1]),
            ("toas.step", "file:///wrong.md"),
            ("toas.continue", [(tmp_path / "closed.md").as_uri()]),
            ("toas.cancel", [uri]),
            ("toas.stepHere", [uri]),
            ("toas.stepHere", [uri, True]),
            ("toas.stepHere", [uri, 100]),
        ):
            out.clear()
            await server.handle_message(
                {
                    "method": "workspace/executeCommand",
                    "id": 1,
                    "params": {"command": command, "arguments": args},
                }
            )
            assert _decode_frames(out)[-1]["error"]["code"] == -32602
        await asyncio.sleep(0)
        assert not host.step_calls and not host.continue_calls and not host.cancel_calls
        await server.close()

    asyncio.run(scenario())


def test_recover_closed_document_with_version_guard(tmp_path: Path) -> None:
    from toas.graph import write_run_record

    path = tmp_path / ".toas/a.md"
    uri = path.as_uri()
    submitted = "## TOAS:USER\n\nunsaved 💡"
    suffix = "\n\n## TOAS:ASSISTANT\n\nanswer\n"
    host = _FakeHost()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def subscribe(**kwargs: Any) -> asyncio.Queue[dict[str, Any]]:
        return queue

    host.subscribe = subscribe  # type: ignore[method-assign]
    frames: list[dict[str, Any]] = []
    applied = asyncio.Event()
    reject = False
    close_on_reject = False

    def reply(data: bytes) -> None:
        frame = _decode_frames(data)[0]
        frames.append(frame)
        if "method" not in frame or "id" not in frame:
            return
        if frame["method"] == "workspace/applyEdit":
            edit = frame["params"]["edit"]["documentChanges"][0]
            doc = server._docs[uri]
            assert edit["textDocument"]["version"] == doc.version
            if not reject:
                change = edit["edits"][0]
                doc.text = apply_incremental_change(
                    doc.text, {"range": change["range"], "text": change["newText"]}
                )
                doc.version += 1
            if close_on_reject:
                asyncio.create_task(
                    server.handle_message(
                        {
                            "method": "textDocument/didClose",
                            "params": {"textDocument": {"uri": uri}},
                        }
                    )
                )
            applied.set()
        server._rpc.resolve_response({"id": frame["id"], "result": {"applied": not reject}})

    server = LspServer(
        host=host,
        write_bytes=reply,
        timing=LspTimingConfig(max_edit_retries=2, retry_delay_s=0.002),
    )

    async def open_doc(text: str) -> None:
        await server.handle_message(
            {
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "version": 1, "text": text}},
            }
        )

    async def command(name: str) -> None:
        await server.handle_message(
            {
                "method": "workspace/executeCommand",
                "id": 1,
                "params": {"command": name, "arguments": [uri]},
            }
        )
        await asyncio.sleep(0)

    async def scenario() -> None:
        nonlocal reject, close_on_reject
        await open_doc(submitted)
        await command("toas.recover")
        message = frames[-1]["params"]["message"]
        assert "No completed step" in message
        assert "toas board --local --json" in message and "verify effects" in message
        await server.start_step(uri)
        active = server._active_runs[uri]
        await server.handle_message(
            {"method": "textDocument/didClose", "params": {"textDocument": {"uri": uri}}}
        )
        await open_doc(submitted)
        await asyncio.sleep(0)
        write_run_record(
            str(path.with_name("events.jsonl")),
            run_id=active.run_id,
            status="succeeded",
            recovery={"session_path": ".toas/a.md", "submitted": submitted, "suffix": suffix},
        )
        queue.put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}}
        )
        assert active.task
        await asyncio.wait_for(active.task, 1)
        assert any("Recover completed step" in str(frame) for frame in frames)
        assert server._docs[uri].text == submitted
        await server.handle_message(
            {"method": "textDocument/codeAction", "id": 2, "params": {"textDocument": {"uri": uri}}}
        )
        assert frames[-1]["result"][0]["command"]["command"] == "toas.recover"
        await command("toas.boardStep")
        await command("toas.step")
        assert len(host.step_calls) == 1
        await open_doc("divergent")
        await command("toas.recover")
        await command("toas.boardStep")
        assert len(host.step_calls) == 1 and server._docs[uri].text == "divergent"
        await open_doc(submitted)
        reject = True
        applied.clear()
        await command("toas.recover")
        await asyncio.wait_for(applied.wait(), 1)
        for _ in range(5):
            if "message" in frames[-1].get("params", {}):
                break
            await asyncio.sleep(0.005)
        assert "edit declined" in frames[-1]["params"]["message"]
        close_on_reject = True
        applied.clear()
        await command("toas.recover")
        await asyncio.wait_for(applied.wait(), 1)
        for _ in range(5):
            if "message" in frames[-1].get("params", {}):
                break
            await asyncio.sleep(0.005)
        assert "edit declined" in frames[-1]["params"]["message"]
        assert uri not in server._docs
        await open_doc(submitted)
        close_on_reject = False
        reject = False
        applied.clear()
        await command("toas.recover")
        await asyncio.wait_for(applied.wait(), 1)
        await command("toas.recover")
        assert "already present" in frames[-1]["params"]["message"]
        assert server._docs[uri].text == submitted + suffix
        await open_doc(submitted + suffix)
        assert not path.exists()
        await server.close()

    asyncio.run(scenario())


def test_lsp_abridge_rewritten_projection_adopts_unsaved_and_refuses_divergence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from toas.graph import write_run_record

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    path = tmp_path / ".toas/unsaved.md"
    uri = path.as_uri()
    submitted = (
        "## TOAS:USER\n\n$ echo hi\n\n### RESULT\n\nverbose output\n\n"
        "## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\n/abridge --threshold 0\n"
    )
    rewritten = (
        "## TOAS:USER\n\n$ echo hi\n\n### RESULT\n\n[RESULT: 14 chars, collapsed]\n"
        "## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\n/abridge --threshold 0\n"
    )
    ack = "\n### TOAS:USER\n\n### RESULT\n\nabridge: collapsed 1 RESULT block(s) above threshold=0\n\n"
    full_transcript = rewritten + ack

    host = _FakeHost()
    queues: list[asyncio.Queue[dict[str, Any]]] = []

    async def subscribe(**kwargs: Any) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        queues.append(q)
        return q

    host.subscribe = subscribe  # type: ignore[method-assign]
    frames: list[dict[str, Any]] = []
    detach_on_apply: list[Any] = []

    def reply(data: bytes) -> None:
        frame = _decode_frames(data)[0]
        frames.append(frame)
        if frame.get("method") == "workspace/applyEdit":
            if detach_on_apply:
                detach_on_apply.pop().detached = True
                server._rpc.resolve_response({"id": frame["id"], "result": {"applied": False}})
                return
            edit = frame["params"]["edit"]["documentChanges"][0]
            doc = server._docs[uri]
            change = edit["edits"][0]
            doc.text = apply_incremental_change(
                doc.text, {"range": change["range"], "text": change["newText"]}
            )
            doc.version += 1
            server._rpc.resolve_response({"id": frame["id"], "result": {"applied": True}})
        elif "method" in frame and "id" in frame:
            server._rpc.resolve_response({"id": frame["id"], "result": {}})

    server = LspServer(host=host, write_bytes=reply)

    async def open_doc(text: str) -> None:
        await server.handle_message(
            {
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "version": 1, "text": text}},
            }
        )

    async def run_stream_abridge(
        *,
        record_recovery: bool,
        edit_after_start: str | None = None,
        detach_mid_apply: bool = False,
    ) -> None:
        await server.start_step(uri)
        await asyncio.sleep(0)
        active = server._active_runs[uri]
        if detach_mid_apply:
            detach_on_apply.append(active)
        q = queues[-1]
        if edit_after_start is not None:
            server._docs[uri].text = edit_after_start.replace("__RUN_ID__", active.run_id)
        if record_recovery:
            write_run_record(
                str(path.with_name("events.jsonl")),
                run_id=active.run_id,
                status="succeeded",
                recovery={
                    "session_path": f".toas/{path.name}",
                    "submitted": submitted,
                    "rewritten": rewritten,
                    "transcript": full_transcript,
                },
            )
        q.put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "type": "projection_delta",
                        "lane": "projection",
                        "phase": "delta",
                        "seq": 1,
                        "payload": {
                            "text": ack.lstrip("\n"),
                            "projection": {
                                "target": "transcript",
                                "source": "runtime_step",
                                "format": "rendered_transcript",
                                "mode": "append",
                                "session_rewritten": True,
                            },
                        },
                    },
                }
            }
        )
        q.put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}}
        )
        assert active.task
        await asyncio.wait_for(active.task, 1)

    async def scenario() -> None:
        async def open_fresh(name: str, text: str) -> str:
            nonlocal path, uri
            path = tmp_path / ".toas" / name
            uri = path.as_uri()
            await open_doc(text)
            return uri

        # 1. Undiverged unsaved buffer adopts full abridged projection + acknowledgement.
        await open_fresh("u1.md", submitted)
        await run_stream_abridge(record_recovery=True)
        assert server._docs[uri].text == full_transcript
        assert not path.exists()

        # 2. Mid-run edit refuses automatic replacement and warns about divergence.
        await open_fresh("u2.md", submitted)
        frames.clear()
        await run_stream_abridge(
            record_recovery=True,
            edit_after_start=submitted.replace("verbose output", "operator edited")
            + "\n## TOAS:RUN __RUN_ID__\n## /TOAS:RUN __RUN_ID__\n",
        )
        assert "operator edited" in server._docs[uri].text
        assert any("Buffer differs" in str(frame) for frame in frames)

        # 3. Tail after RUN or missing RUN markers also refuses replacement.
        await open_fresh("u3.md", submitted)
        await run_stream_abridge(
            record_recovery=True,
            edit_after_start=submitted
            + "\n## TOAS:RUN __RUN_ID__\n## /TOAS:RUN __RUN_ID__\n\ntail\n",
        )
        assert "tail" in server._docs[uri].text

        await open_fresh("u4.md", submitted)
        await run_stream_abridge(record_recovery=True, edit_after_start=submitted)
        assert server._docs[uri].text == submitted

        # 4. When no matching journal recovery exists, falls back cleanly to RUN finalization.
        await open_fresh("u5.md", submitted)
        await run_stream_abridge(record_recovery=False)
        assert "abridge: collapsed 1 RESULT block(s)" in server._docs[uri].text

        await open_fresh("u5b.md", submitted)
        await run_stream_abridge(record_recovery=False, detach_mid_apply=True)
        assert server._docs[uri].text.startswith(submitted)

        # 5. Recovery of an exact saved rewrite adopts full_transcript via toas.recover.
        u6_path = tmp_path / ".toas" / "u6.md"
        write_run_record(
            str(u6_path.with_name("events.jsonl")),
            run_id="run_u6",
            status="succeeded",
            recovery={
                "session_path": ".toas/u6.md",
                "submitted": submitted,
                "rewritten": rewritten,
                "transcript": full_transcript,
            },
        )
        await open_fresh("u6.md", rewritten)
        await server.handle_message(
            {
                "method": "workspace/executeCommand",
                "id": 99,
                "params": {"command": "toas.recover", "arguments": [uri]},
            }
        )
        await asyncio.sleep(0.05)
        assert server._docs[uri].text == full_transcript
        await server.close()

    asyncio.run(scenario())


def test_lsp_waiting_run_board_cancel_and_recovery(tmp_path: Path) -> None:
    from toas.graph import write_run_record

    ws = (tmp_path / "repo").resolve()
    (ws / ".toas").mkdir(parents=True)
    path_a = ws / ".toas" / "a.md"
    path_b = ws / ".toas" / "b.md"
    path_b2 = ws / ".toas" / "b2.md"
    uri_a, uri_b, uri_b2 = path_a.as_uri(), path_b.as_uri(), path_b2.as_uri()
    submitted_a = "## TOAS:USER\n\nPrompt A\n"
    suffix_a = "\n## TOAS:ASSISTANT\n\nReply A\n"
    submitted_b = "## TOAS:USER\n\nPrompt B\n"
    submitted_b2 = "## TOAS:USER\n\nPrompt B2\n"

    queues: dict[str, asyncio.Queue[dict[str, Any]]] = {
        "run_a": asyncio.Queue(),
        "run_b": asyncio.Queue(),
        "run_b2": asyncio.Queue(),
    }
    run_for_path = {path_a: "run_a", path_b: "run_b", path_b2: "run_b2"}

    class _WaitingHost(_FakeHost):
        def __init__(self) -> None:
            super().__init__(
                continue_resps=[
                    {
                        "ok": True,
                        "payload": {
                            "stdout": json.dumps(
                                {"handoff_id": "h_a", "suggested_name": "261229-a-next"}
                            )
                        },
                    },
                    {
                        "ok": True,
                        "payload": {
                            "stdout": json.dumps(
                                {"status": "continued", "successor_path": ".toas/a-next.md"}
                            )
                        },
                    },
                ]
            )
            self.snapshot_payload: dict[str, Any] = {
                "status": "ok",
                "workdir": str(ws),
                "generated_at": 2000.0,
                "counts": {"attention": 0, "active": 2, "ready": 0, "idle": 0},
                "surfaces": [
                    {
                        "session_path": ".toas/a.md",
                        "surface_id": None,
                        "tier": "active",
                        "run": {
                            "run_id": "run_a",
                            "status": "running",
                            "execution_state": "executing",
                            "holding_host_slot": True,
                            "elapsed_s": 3.0,
                        },
                        "coordination": None,
                        "detail": "[host slot] llm_answer (progressing)",
                    },
                    {
                        "session_path": ".toas/b.md",
                        "surface_id": None,
                        "tier": "active",
                        "run": {
                            "run_id": "run_b",
                            "status": "running",
                            "execution_state": "waiting",
                            "elapsed_s": 1.0,
                        },
                        "coordination": None,
                        "detail": "waiting for .toas/a.md [run_a]",
                    },
                ],
            }

        async def start_step(self, *, session_path: Path, session_text: str) -> dict[str, Any]:
            self.step_calls.append({"session_path": session_path, "session_text": session_text})
            return {"ok": True, "payload": {"run_id": run_for_path[session_path]}}

        async def subscribe(
            self,
            *,
            run_id: str,
            since_seq: int,
            timeout_s: float,
            request_id: str,
            session_path: Path,
        ) -> asyncio.Queue[dict[str, Any]]:
            return queues[run_id]

        async def control_plane_snapshot(self, *, workdir: Path) -> dict[str, Any]:
            return {"ok": True, "payload": self.snapshot_payload}

    host = _WaitingHost()
    frames: list[dict[str, Any]] = []

    def _reply(chunk: bytes) -> None:
        for msg in _decode_frames(chunk):
            frames.append(msg)
            if "id" in msg and "method" in msg:
                if msg["method"] == "workspace/applyEdit":
                    dc = msg["params"]["edit"]["documentChanges"][0]
                    doc = srv._docs[dc["textDocument"]["uri"]]
                    for ed in dc["edits"]:
                        doc.text = apply_incremental_change(
                            doc.text, {"range": ed["range"], "text": ed["newText"]}
                        )
                    doc.version += 1
                    asyncio.get_running_loop().create_task(
                        srv.handle_message(
                            {"jsonrpc": "2.0", "id": msg["id"], "result": {"applied": True}}
                        )
                    )
                elif msg["method"] == "window/showDocument":
                    asyncio.get_running_loop().create_task(
                        srv.handle_message(
                            {"jsonrpc": "2.0", "id": msg["id"], "result": {"success": True}}
                        )
                    )
                else:
                    asyncio.get_running_loop().create_task(
                        srv.handle_message({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                    )

    srv = LspServer(
        host=host,
        timing=LspTimingConfig(
            debounce_s=0.0, coalesce_s=0.0, retry_delay_s=0.005, poll_interval_s=0.01
        ),
        write_bytes=_reply,
        clock=lambda: 100.0,
    )

    async def scenario() -> None:
        await srv.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"rootUri": ws.as_uri()}}
        )
        for idx, (uri, text) in enumerate(
            [(uri_a, submitted_a), (uri_b, submitted_b), (uri_b2, submitted_b2)], start=1
        ):
            await srv.handle_message(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {"textDocument": {"uri": uri, "version": idx, "text": text}},
                }
            )

        for req_id, uri in ((2, uri_a), (3, uri_b), (4, uri_b2)):
            await srv.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "workspace/executeCommand",
                    "params": {"command": "toas.step", "arguments": [uri]},
                }
            )
        await asyncio.sleep(0.03)
        assert set(srv._active_runs) == {uri_a, uri_b, uri_b2}

        # Emit repeated waiting then syncing on run_b (dedupes consecutive identical stage).
        queues["run_b"].put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 1,
                        "type": "waiting",
                        "lane": "run",
                        "phase": "delta",
                        "payload": {"stage": "waiting", "session_path": ".toas/a.md"},
                    },
                }
            }
        )
        queues["run_b"].put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 2,
                        "type": "waiting",
                        "lane": "run",
                        "phase": "delta",
                        "payload": {"stage": "waiting", "session_path": ".toas/a.md"},
                    },
                }
            }
        )
        queues["run_b"].put_nowait(
            {
                "payload": {
                    "kind": "push_event",
                    "event": {
                        "seq": 3,
                        "type": "syncing",
                        "lane": "run",
                        "phase": "delta",
                        "payload": {"stage": "syncing"},
                    },
                }
            }
        )
        await asyncio.sleep(0.03)

        # Snapshot and board command distinguish [host slot] vs waiting.
        await srv.handle_message(
            {"jsonrpc": "2.0", "id": 5, "method": "toas/controlPlaneSnapshot", "params": {}}
        )
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.board", "arguments": []},
            }
        )
        snap_res = next(f for f in frames if f.get("id") == 5)["result"]
        assert snap_res["surfaces"][0]["run"]["holding_host_slot"] is True
        assert snap_res["surfaces"][1]["run"]["execution_state"] == "waiting"
        board_rendered = next(f for f in frames if f.get("id") == 6)["result"]["rendered"]
        assert "[host slot]" in board_rendered
        assert "waiting for .toas/a.md [run_a]" in board_rendered

        # Cancel open waiting b.md and detached/closed waiting b2.md without touching a.md.
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didClose",
                "params": {"textDocument": {"uri": uri_b2}},
            }
        )
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.cancel", "arguments": [uri_b]},
            }
        )
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.cancel", "arguments": [uri_b2]},
            }
        )
        await asyncio.sleep(0.02)
        assert host.cancel_calls == [
            {"run_id": "run_b", "session_path": path_b},
            {"run_id": "run_b2", "session_path": path_b2},
        ]
        queues["run_b"].put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "cancelled"}}
        )
        queues["run_b2"].put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "cancelled"}}
        )
        await asyncio.sleep(0.04)
        assert "[cancelled]" in srv._docs[uri_b].text
        assert uri_b not in srv._active_runs and uri_b2 not in srv._active_runs
        assert uri_a in srv._active_runs

        # Close a.md mid-run, complete run_a, reopen a.md, recover explicitly, and continue.
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didClose",
                "params": {"textDocument": {"uri": uri_a}},
            }
        )
        write_run_record(
            str(path_a.with_name("events.jsonl")),
            run_id="run_a",
            status="succeeded",
            recovery={"session_path": ".toas/a.md", "submitted": submitted_a, "suffix": suffix_a},
        )
        queues["run_a"].put_nowait(
            {"payload": {"kind": "push_complete", "complete": True, "status": "succeeded"}}
        )
        await asyncio.sleep(0.04)
        assert uri_a not in srv._active_runs

        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri_a, "version": 10, "text": submitted_a}},
            }
        )
        # Step is refused while un-adopted recovery is ready; recover adopts A; continue rolls over A.
        step_calls_before = len(host.step_calls)
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.step", "arguments": [uri_a]},
            }
        )
        await asyncio.sleep(0.02)
        assert len(host.step_calls) == step_calls_before
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.recover", "arguments": [uri_a]},
            }
        )
        await asyncio.sleep(0.04)
        assert srv._docs[uri_a].text == submitted_a + suffix_a
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.continue", "arguments": [uri_a]},
            }
        )
        await asyncio.sleep(0.04)

        # Cancelled B recovery never surfaces A's result.
        await srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "workspace/executeCommand",
                "params": {"command": "toas.recover", "arguments": [uri_b]},
            }
        )
        await asyncio.sleep(0.02)
        assert "Reply A" not in srv._docs[uri_b].text
        await srv.close()

    asyncio.run(scenario())

    changed = [
        (f["params"]["uri"], f["params"]["reason"])
        for f in frames
        if f.get("method") == "toas/controlPlaneChanged"
    ]
    assert changed.count((uri_b, "waiting")) == 1
    assert (uri_b, "syncing") in changed
    assert (uri_b, "cancelling") in changed
    assert (uri_b, "completed") in changed
    assert (uri_b2, "cancelling") in changed
    assert (uri_b2, "completed") in changed
    assert (uri_a, "continued") in changed
    assert any(
        f.get("method") == "window/showDocument"
        and f["params"]["uri"] == (ws / ".toas" / "a-next.md").resolve().as_uri()
        for f in frames
    )
    assert any(
        f.get("method") == "window/showMessage"
        and "No completed step" in str(f["params"].get("message", ""))
        for f in frames
    )
