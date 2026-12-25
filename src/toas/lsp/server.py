"""Stdio LSP server bridging editor commands to `toas host`."""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from .documents import (
    DocumentState,
    apply_incremental_change,
    make_append_run_edit,
    make_finalize_run_edit,
    make_replace_run_body_edit,
)
from .framing import read_lsp_message, uri_to_path
from .host_bridge import HostBridge, SubprocessHostBridge, resolve_workdir_for_session
from .inspection import PendingDecorations, document_request
from .progress import ProgressTracker, StreamBuffer, format_final_block
from .rpc_channel import RpcChannel, parse_continue_payload

_LSP_COMMANDS = ["toas.step", "toas.stepHere", "toas.cancel", "toas.continue"]


@dataclass(frozen=True)
class LspTimingConfig:
    """Timing knobs for chunk coalescing, typing debounce, and edit retries."""

    debounce_s: float = 0.35
    coalesce_s: float = 0.08
    retry_delay_s: float = 0.03
    max_edit_retries: int = 4
    subscribe_timeout_s: float = 3.0
    request_timeout_s: float = 5.0
    poll_interval_s: float = 0.05


@dataclass
class _ActiveRun:
    uri: str
    run_id: str
    pending: PendingDecorations
    cancelling: bool = False
    task: asyncio.Task[None] | None = None


def _default_stdout_writer(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


class LspServer:
    """Thin LSP 3.17 server wrapping `toas host` and `build_transcript_outline`."""

    def __init__(
        self,
        *,
        host: HostBridge | None = None,
        timing: LspTimingConfig | None = None,
        write_bytes: Callable[[bytes], None] = _default_stdout_writer,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._timing = timing or LspTimingConfig()
        self._host: HostBridge = host or SubprocessHostBridge()
        self._rpc = RpcChannel(write_bytes, request_timeout_s=self._timing.request_timeout_s)
        self._clock = clock
        self._docs: dict[str, DocumentState] = {}
        self._last_uri: str | None = None
        self._active_run: _ActiveRun | None = None
        self._handlers: dict[str, Callable[[dict[str, Any], Any], Any]] = {
            "initialize": self._on_initialize,
            "textDocument/didOpen": self._on_did_open,
            "textDocument/didChange": self._on_did_change,
            "textDocument/didClose": self._on_did_close,
            "workspace/executeCommand": self._on_execute_command,
            "shutdown": self._on_shutdown,
        }

    async def handle_message(self, message: dict[str, Any]) -> bool:
        """Process one decoded LSP JSON-RPC message. Returns False on `exit`."""
        if "method" not in message and "id" in message:
            self._rpc.resolve_response(message)
            return True
        method = str(message.get("method") or "")
        if method == "exit":
            return False
        req_id = message.get("id")
        params = message.get("params") or {}
        handler = self._handlers.get(method)
        if handler is not None:
            await handler(params, req_id)
        elif method in {
            "textDocument/documentSymbol",
            "textDocument/codeAction",
            "textDocument/inlayHint",
            "textDocument/hover",
        }:
            doc = self._docs.get(params["textDocument"]["uri"])
            active = self._active_run
            pending = (
                active.pending if active and active.uri == params["textDocument"]["uri"] else None
            )
            result = document_request(method, doc, params, pending)
            await self._rpc.send({"jsonrpc": "2.0", "id": req_id, "result": result})
        elif req_id is not None:
            await self._rpc.send({"jsonrpc": "2.0", "id": req_id, "result": None})
        return True

    async def run_stdio(self, stdin: BinaryIO | None = None) -> None:
        """Serve LSP messages from `stdin` until EOF or `exit`."""
        stream = stdin if stdin is not None else sys.stdin.buffer
        loop = asyncio.get_running_loop()
        try:
            while True:
                message = await loop.run_in_executor(None, read_lsp_message, stream)
                if message is None:
                    break
                if not await self.handle_message(message):
                    break
        finally:
            await self.close()

    async def close(self) -> None:
        """Cancel any active stream task and shut down the host bridge."""
        if self._active_run is not None and self._active_run.task is not None:
            self._active_run.task.cancel()
            try:
                await self._active_run.task
            except asyncio.CancelledError:
                pass
            self._active_run = None
        await self._host.close()

    async def _on_initialize(self, _params: dict[str, Any], req_id: Any) -> None:
        await self._rpc.send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "capabilities": {
                        "textDocumentSync": {"openClose": True, "change": 2, "save": True},
                        "executeCommandProvider": {"commands": list(_LSP_COMMANDS)},
                        "documentSymbolProvider": True,
                        "codeActionProvider": True,
                        "hoverProvider": True,
                        "inlayHintProvider": True,
                    },
                    "serverInfo": {"name": "toas-lsp", "version": "0.1"},
                },
            }
        )

    async def _on_did_open(self, params: dict[str, Any], _req_id: Any) -> None:
        td = params["textDocument"]
        uri = str(td["uri"])
        self._docs[uri] = DocumentState(uri=uri, text=str(td["text"]), version=int(td["version"]))
        self._last_uri = uri
        warm = getattr(self._host, "warm", None)
        if callable(warm):
            asyncio.create_task(warm(uri_to_path(uri)))

    async def _on_did_change(self, params: dict[str, Any], _req_id: Any) -> None:
        td = params["textDocument"]
        uri = str(td["uri"])
        doc = self._docs.get(uri)
        if doc is None:
            doc = DocumentState(uri=uri, text="", version=0)
            self._docs[uri] = doc
        for change in params.get("contentChanges", []):
            doc.text = apply_incremental_change(doc.text, change)
        doc.version = int(td["version"])
        if doc.expected_self_text is not None and doc.text == doc.expected_self_text:
            doc.expected_self_text = None
        else:
            doc.expected_self_text = None
            doc.last_change_ts = self._clock()
        self._last_uri = uri

    async def _on_did_close(self, params: dict[str, Any], _req_id: Any) -> None:
        uri = str(params["textDocument"]["uri"])
        self._docs.pop(uri, None)
        if self._last_uri == uri:
            self._last_uri = next(reversed(self._docs), None)

    async def _on_execute_command(self, params: dict[str, Any], req_id: Any) -> None:
        command = str(params.get("command") or "")
        await self._rpc.send(
            {"jsonrpc": "2.0", "id": req_id, "result": {"ok": True, "command": command}}
        )
        args = params.get("arguments")
        if command == "toas.step":
            target_uri = self._resolve_target_uri(args)
            if target_uri is not None:
                asyncio.create_task(self.start_step(target_uri))
        elif command == "toas.stepHere":
            target_uri = self._resolve_target_uri(args)
            after_line = (
                args[1]
                if (isinstance(args, list) and len(args) >= 2 and isinstance(args[1], int))
                else None
            )
            if target_uri is not None:
                asyncio.create_task(self.start_step(target_uri, after_line=after_line))
        elif command == "toas.cancel":
            asyncio.create_task(self.cancel_active())
        elif command == "toas.continue":
            target_uri = self._resolve_target_uri(args)
            if target_uri is not None:
                asyncio.create_task(self.continue_session(target_uri))

    async def _on_shutdown(self, _params: dict[str, Any], req_id: Any) -> None:
        await self.close()
        await self._rpc.send({"jsonrpc": "2.0", "id": req_id, "result": None})

    def _resolve_target_uri(self, arguments: Any) -> str | None:
        if isinstance(arguments, list) and arguments and isinstance(arguments[0], str):
            return arguments[0]
        return self._last_uri

    async def _apply_versioned_edit(
        self,
        uri: str,
        build_edit: Callable[[str], dict[str, Any] | None],
    ) -> str:
        """Apply a versioned TextDocumentEdit with bounded retry on version conflict.

        Returns one of: `"applied"`, `"missing_anchor"`, `"failed"`.
        """
        for _ in range(self._timing.max_edit_retries):
            doc = self._docs.get(uri)
            if doc is None:
                return "missing_anchor"
            text_edit = build_edit(doc.text)
            if text_edit is None:
                return "missing_anchor"
            doc.expected_self_text = apply_incremental_change(
                doc.text, {"range": text_edit["range"], "text": text_edit["newText"]}
            )
            payload = {
                "label": "toas.stream",
                "edit": {
                    "documentChanges": [
                        {"textDocument": {"uri": uri, "version": doc.version}, "edits": [text_edit]}
                    ]
                },
            }
            resp = await self._rpc.request("workspace/applyEdit", payload)
            if (
                resp
                and isinstance(resp.get("result"), dict)
                and resp["result"].get("applied") is True
            ):
                return "applied"
            await asyncio.sleep(self._timing.retry_delay_s)
        return "failed"

    async def start_step(self, uri: str, *, after_line: int | None = None) -> None:
        """Start an async TOAS step for `uri` (optionally branching after `after_line`)."""
        doc = self._docs.get(uri)
        if doc is None or self._active_run is not None:
            return
        session_text = doc.text
        if after_line is not None:
            session_text = "".join(doc.text.splitlines(keepends=True)[: after_line + 1])
        resp = await self._host.start_step(session_path=uri_to_path(uri), session_text=session_text)
        run_id = str((resp.get("payload") or {}).get("run_id") or "")
        if not resp.get("ok") or not run_id:
            err = (resp.get("error") or {}).get("message") or "step_async failed"
            await self._rpc.notify("window/showMessage", {"type": 1, "message": f"TOAS: {err}"})
            return
        active = _ActiveRun(
            uri=uri, run_id=run_id, pending=PendingDecorations(run_id, session_text, [])
        )
        self._active_run = active
        await self._apply_versioned_edit(
            uri, lambda text: make_append_run_edit(text, run_id, after_line=after_line)
        )
        active.task = asyncio.create_task(self._stream_run(active))

    async def cancel_active(self) -> None:
        """Cancel the active run (two-stage: graceful first, force on repeat)."""
        active = self._active_run
        if active is None:
            return
        active.cancelling = True
        await self._host.cancel(run_id=active.run_id, session_path=uri_to_path(active.uri))

    async def continue_session(self, uri: str) -> None:
        """Roll over the session via `session_continue` and open the successor in the editor."""
        if self._active_run is not None:
            await self._rpc.notify("window/showMessage", {"type": 1, "message": "TOAS: cannot rollover while a run is active"})
            return
        session_path = uri_to_path(uri)
        suggest_resp = await self._host.session_continue(session_path=session_path)
        suggest = parse_continue_payload(suggest_resp)
        suggested_name = str((suggest or {}).get("suggested_name") or "").strip()
        if not suggested_name:
            err = (suggest_resp.get("error") or {}).get("message") or "session rollover failed to suggest a name"
            await self._rpc.notify("window/showMessage", {"type": 1, "message": f"TOAS: {err}"})
            return
        commit_resp = await self._host.session_continue(session_path=session_path, accepted_name=suggested_name)
        commit = parse_continue_payload(commit_resp)
        successor_rel = str((commit or {}).get("successor_path") or "").strip()
        if not commit or commit.get("status") != "continued" or not successor_rel:
            err = (commit_resp.get("error") or {}).get("message") or "session rollover commit failed"
            await self._rpc.notify("window/showMessage", {"type": 1, "message": f"TOAS: {err}"})
            return
        workdir = resolve_workdir_for_session(session_path)
        target_path = Path(successor_rel)
        if not target_path.is_absolute():
            target_path = (workdir / target_path).resolve()
        await self._rpc.request("window/showDocument", {"uri": target_path.as_uri(), "takeFocus": True})

    async def _stream_run(self, active: _ActiveRun) -> None:
        buf = StreamBuffer(run_id=active.run_id, uri=active.uri)
        await self._rpc.request("window/workDoneProgress/create", {"token": buf.token})
        await self._send_progress(
            buf.token, kind="begin", title="TOAS", message=f"running {buf.run_id[:8]}..."
        )
        try:
            await self._consume_stream(buf)
            await self._finalize_run(buf)
        finally:
            await self._send_progress(buf.token, kind="end", message=buf.terminal[0])
            if self._active_run is active:
                self._active_run = None

    async def _consume_stream(self, buf: StreamBuffer) -> None:
        progress = ProgressTracker()
        queue = await self._open_subscription(buf)
        while True:
            try:
                frame = await asyncio.wait_for(queue.get(), timeout=self._timing.poll_interval_s)
            except TimeoutError:
                await self._flush_run_body(buf)
                ttft = progress.tick_ttft(self._clock())
                if ttft is not None:
                    await self._send_progress(
                        buf.token, kind="report", message=ttft[0], percentage=ttft[1]
                    )
                continue
            payload = frame.get("payload") or {}
            kind = payload.get("kind")
            if kind == "push_event":
                await self._handle_push_event(buf, payload.get("event") or {}, progress)
            elif kind == "push_complete":
                if await self._handle_push_complete(buf, payload):
                    return
                queue = await self._open_subscription(buf)

    async def _open_subscription(self, buf: StreamBuffer) -> asyncio.Queue[dict[str, Any]]:
        req_id = f"lsp-sub-{buf.run_id}-{buf.renewals}"
        return await self._host.subscribe(
            run_id=buf.run_id,
            since_seq=buf.since_seq,
            timeout_s=self._timing.subscribe_timeout_s,
            request_id=req_id,
        )

    async def _handle_push_event(
        self,
        buf: StreamBuffer,
        event: dict[str, Any],
        progress: ProgressTracker,
    ) -> None:
        seq = event.get("seq")
        if isinstance(seq, int):
            buf.since_seq = max(buf.since_seq, seq)
        ev_type = event.get("type")
        ev_payload = event.get("payload") or {}
        if ev_type == "llm_delta" and event.get("lane") == "llm_answer":
            chunk = ev_payload.get("text")
            if isinstance(chunk, str) and chunk:
                buf.answer += chunk
                buf.dirty = True
                update = progress.on_event(event, answer_chars=len(buf.answer), now=self._clock())
                if update is not None:
                    await self._send_progress(
                        buf.token, kind="report", message=update[0], percentage=update[1]
                    )
                await self._flush_run_body(buf)
            return
        if ev_type == "marker_decorations" and self._active_run:
            self._active_run.pending.markers.extend(ev_payload.get("markers", []))
            return
        if ev_type == "projection_delta":
            chunk = ev_payload.get("text")
            if isinstance(chunk, str) and chunk:
                buf.projected += chunk
            return
        update = progress.on_event(event, answer_chars=len(buf.answer), now=self._clock())
        if update is not None:
            await self._send_progress(
                buf.token, kind="report", message=update[0], percentage=update[1]
            )

    async def _handle_push_complete(self, buf: StreamBuffer, payload: dict[str, Any]) -> bool:
        if payload.get("complete") is True:
            buf.terminal = (
                str(payload.get("status") or "unknown"),
                str(payload.get("error") or ""),
            )
            return True
        reason = str(payload.get("reason") or "unknown")
        if reason in {"idle_timeout", "request_deadline"}:
            observer = payload.get("observer") or {}
            last_seq = observer.get("last_seq")
            if isinstance(last_seq, int):
                buf.since_seq = max(buf.since_seq, last_seq)
            buf.renewals += 1
            return False
        buf.terminal = (f"incomplete:{reason}", "")
        return True

    async def _flush_run_body(self, buf: StreamBuffer) -> None:
        if not buf.dirty or buf.damaged_markers:
            return
        doc = self._docs.get(buf.uri)
        if doc is None:
            return
        now = self._clock()
        if (now - doc.last_change_ts) < self._timing.debounce_s:
            return
        if (now - buf.last_flush_ts) < self._timing.coalesce_s:
            return
        status = await self._apply_versioned_edit(
            buf.uri,
            lambda text: make_replace_run_body_edit(text, buf.run_id, buf.answer),
        )
        if status == "applied":
            buf.dirty = False
            buf.last_flush_ts = self._clock()
        elif status == "missing_anchor":
            buf.damaged_markers = True
            await self._send_progress(
                buf.token, kind="report", message="RUN markers damaged; pausing edits"
            )

    async def _finalize_run(self, buf: StreamBuffer) -> None:
        if buf.damaged_markers:
            return
        final_block = format_final_block(buf)
        await self._apply_versioned_edit(
            buf.uri,
            lambda text: make_finalize_run_edit(text, buf.run_id, final_block),
        )

    async def _send_progress(
        self,
        token: str,
        *,
        kind: str,
        message: str = "",
        title: str = "",
        percentage: int | None = None,
    ) -> None:
        value: dict[str, Any] = {"kind": kind}
        if title:
            value["title"] = title
        if message:
            value["message"] = message
        if percentage is not None:
            value["percentage"] = percentage
        await self._rpc.notify("$/progress", {"token": token, "value": value})


def parse_lsp_argv(argv: list[str]) -> LspTimingConfig:
    """Parse CLI options for `toas lsp`."""
    debounce_s = 0.35
    coalesce_s = 0.08
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--stdio":
            i += 1
        elif tok in {"--debounce-ms", "--coalesce-ms"}:
            if i + 1 >= len(argv):
                raise ValueError(f"missing value for {tok}")
            raw_ms = int(argv[i + 1])
            if raw_ms < 0:
                raise ValueError(f"{tok} must be >= 0")
            if tok == "--debounce-ms":
                debounce_s = raw_ms / 1000.0
            else:
                coalesce_s = raw_ms / 1000.0
            i += 2
        else:
            raise ValueError(f"unknown lsp option: {tok}")
    return LspTimingConfig(debounce_s=debounce_s, coalesce_s=coalesce_s)


def run_lsp_cli(argv: list[str]) -> None:
    """Entrypoint for `toas lsp`."""
    timing = parse_lsp_argv(argv)
    asyncio.run(LspServer(timing=timing).run_stdio())
