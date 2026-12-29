"""Stdio LSP server bridging editor commands to `toas host`."""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlparse

from .board import (
    fetch_control_plane_snapshots,
    format_board_snapshots,
    resolve_snapshot_workdirs,
)
from .documents import (
    DocumentState,
    apply_incremental_change,
    make_append_run_edit,
)
from .framing import read_lsp_message, uri_to_path
from .host_bridge import HostBridge, SubprocessHostBridge, resolve_workdir_for_session
from .inspection import PendingDecorations, document_request
from .recovery import offer_recovery, recover_document
from .rpc_channel import RpcChannel, parse_continue_payload
from .stream_runner import (
    ActiveRun as _ActiveRun,
)
from .stream_runner import (
    LspTimingConfig,
    StreamContext,
    apply_versioned_edit,
    stream_run,
)

_LSP_COMMANDS = [
    "toas.step",
    "toas.stepHere",
    "toas.cancel",
    "toas.continue",
    "toas.board",
    "toas.recover",
    "toas.boardStep",
]
_DOCUMENT_METHODS = {
    "textDocument/documentSymbol",
    "textDocument/codeAction",
    "textDocument/inlayHint",
    "textDocument/hover",
}


def _file_document_uri(uri: object) -> str:
    if not isinstance(uri, str) or not uri.strip():
        raise ValueError("invalid document URI")
    parsed = urlparse(uri)
    if (
        parsed.scheme != "file"
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/")
    ):
        raise ValueError("expected a file URI for the transcript")
    return uri


def _default_stdout_writer(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def _extract_workspace_folders(params: dict[str, Any]) -> list[Path]:
    folders: list[Path] = []
    raw_folders = params.get("workspaceFolders")
    if isinstance(raw_folders, list):
        for item in raw_folders:
            if isinstance(item, dict) and isinstance(item.get("uri"), str) and item["uri"]:
                folders.append(uri_to_path(item["uri"]).resolve())
    elif isinstance(params.get("rootUri"), str) and params["rootUri"]:
        folders.append(uri_to_path(str(params["rootUri"])).resolve())
    return folders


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
        self._active_runs: dict[str, _ActiveRun] = {}
        self._starting_uris: set[str] = set()
        self._workspace_folders: list[Path] = []
        self._stream_context = StreamContext(
            self._host,
            self._rpc,
            self._docs,
            self._timing,
            self._clock,
            self._on_stream_complete,
            on_stage=self._on_stream_stage,
        )
        self._handlers: dict[str, Callable[[dict[str, Any], Any], Any]] = {
            "initialize": self._on_initialize,
            "textDocument/didOpen": self._on_did_open,
            "textDocument/didChange": self._on_did_change,
            "textDocument/didClose": self._on_did_close,
            "workspace/executeCommand": self._on_execute_command,
            "toas/controlPlaneSnapshot": self._on_control_plane_snapshot,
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
        elif method in _DOCUMENT_METHODS:
            uri = params["textDocument"]["uri"]
            active = self._active_runs.get(uri)
            result = document_request(
                method, self._docs.get(uri), params, active.pending if active else None
            )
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
        """Cancel all active stream tasks and shut down all workspace hosts."""
        runs = list(self._active_runs.values())
        self._active_runs.clear()
        for active in runs:
            if active.task is not None:
                active.task.cancel()
        for active in runs:
            if active.task is not None:
                try:
                    await active.task
                except asyncio.CancelledError:
                    pass
        await self._host.close()

    async def _on_initialize(self, params: dict[str, Any], req_id: Any) -> None:
        self._workspace_folders = _extract_workspace_folders(params)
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
        if uri not in self._active_runs:
            await offer_recovery(self._stream_context, uri)
        warm = getattr(self._host, "warm", None)
        if callable(warm):
            asyncio.create_task(warm(uri_to_path(uri)))

    async def _on_did_change(self, params: dict[str, Any], _req_id: Any) -> None:
        td = params["textDocument"]
        uri = str(td["uri"])
        doc = self._docs.get(uri)
        if doc is None:
            return
        for change in params.get("contentChanges", []):
            doc.text = apply_incremental_change(doc.text, change)
        doc.version = int(td["version"])
        if doc.expected_self_text is not None and doc.text == doc.expected_self_text:
            doc.expected_self_text = None
        else:
            doc.expected_self_text = None
            doc.last_change_ts = self._clock()

    async def _on_did_close(self, params: dict[str, Any], _req_id: Any) -> None:
        uri = str(params["textDocument"]["uri"])
        self._docs.pop(uri, None)
        if uri in self._active_runs:
            self._active_runs[uri].detached = True

    def _snapshot_workdirs(self, params: Any) -> list[Path]:
        known_fn = getattr(self._host, "known_workdirs", None)
        known = known_fn() if callable(known_fn) else ()
        return resolve_snapshot_workdirs(
            params,
            doc_uris=self._docs.keys(),
            active_uris=self._active_runs.keys(),
            workspace_folders=self._workspace_folders,
            known_workdirs=known,
        )

    async def _on_control_plane_snapshot(self, params: dict[str, Any], req_id: Any) -> None:
        workdirs = self._snapshot_workdirs(params)
        aggregated, _, err_resp = await fetch_control_plane_snapshots(self._host, workdirs)
        if err_resp is not None:
            msg = ((err_resp.get("error") or {}).get("message")) or "control_plane_snapshot failed"
            await self._rpc.send(
                {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(msg)}}
            )
            return
        await self._rpc.send({"jsonrpc": "2.0", "id": req_id, "result": aggregated})

    async def _execute_board_command(self, args: Any, req_id: Any) -> None:
        params: dict[str, Any] = {}
        if isinstance(args, list) and args and isinstance(args[0], str) and args[0].strip():
            raw = args[0].strip()
            key = "uri" if (raw.startswith("file:") or raw.endswith(".md")) else "workdir"
            params[key] = raw
        aggregated, workspaces, err_resp = await fetch_control_plane_snapshots(
            self._host, self._snapshot_workdirs(params)
        )
        if err_resp is not None:
            await self._rpc.show_error("control_plane_snapshot failed", err_resp)
            await self._rpc.send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "ok": False,
                        "command": "toas.board",
                        "error": err_resp.get("error"),
                    },
                }
            )
            return
        rendered = format_board_snapshots(workspaces)
        await self._rpc.notify("window/showMessage", {"type": 3, "message": rendered})
        await self._rpc.send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "ok": True,
                    "command": "toas.board",
                    "rendered": rendered,
                    "snapshot": aggregated,
                },
            }
        )

    async def _on_execute_command(self, params: dict[str, Any], req_id: Any) -> None:
        command = str(params.get("command") or "")
        args = params.get("arguments", [])
        if command == "toas.board":
            await self._execute_board_command(args, req_id)
            return
        try:
            uri, after_line = self._command_target(command, args)
        except ValueError as exc:
            message = f"{command}: {exc}. Use a document code action or pass the target URI."
            await self._rpc.show_error(message)
            await self._rpc.send(
                {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": message}}
            )
            return
        await self._rpc.send(
            {"jsonrpc": "2.0", "id": req_id, "result": {"ok": True, "command": command}}
        )
        if command == "toas.cancel":
            asyncio.create_task(self.cancel_active(uri))
        elif command == "toas.recover":
            asyncio.create_task(recover_document(self._stream_context, self._docs[uri]))
        elif command == "toas.continue":
            asyncio.create_task(self.continue_session(uri))
        else:
            asyncio.create_task(
                self.start_step(uri, after_line=after_line, board=command == "toas.boardStep")
            )

    async def _on_shutdown(self, _params: dict[str, Any], req_id: Any) -> None:
        await self.close()
        await self._rpc.send({"jsonrpc": "2.0", "id": req_id, "result": None})

    def _command_target(self, command: str, args: Any) -> tuple[str, int | None]:
        if command not in _LSP_COMMANDS or not isinstance(args, list):
            raise ValueError("invalid command or arguments")
        if not args:
            candidates = self._docs.keys() | self._active_runs.keys() | self._starting_uris
            if len(candidates) != 1 or not self._docs:
                raise ValueError("expected exactly one open transcript and no other runs")
            args = [next(iter(candidates))]
        uri, *rest = args
        uri = _file_document_uri(uri)
        if command == "toas.cancel":
            run = self._active_runs.get(uri)
            if run is None or (rest and rest != [run.run_id]):
                raise ValueError("no matching active run")
            return uri, None
        doc = self._docs.get(uri)
        if doc is None:
            raise ValueError("open the target transcript first")
        if uri in self._active_runs or uri in self._starting_uris:
            raise ValueError("a run is active on this transcript")
        if command == "toas.stepHere":
            if (
                len(rest) != 1
                or type(rest[0]) is not int
                or not 0 <= rest[0] <= doc.text.count("\n")
            ):
                raise ValueError("expected a current zero-based cursor line after the URI")
            return uri, rest[0]
        if rest:
            raise ValueError("unexpected extra arguments")
        return uri, None

    async def _emit_control_plane_changed(self, *, uri: str, reason: str) -> None:
        await self._rpc.notify(
            "toas/controlPlaneChanged",
            {
                "uri": uri,
                "workdir": str(resolve_workdir_for_session(uri_to_path(uri))),
                "reason": reason,
            },
        )

    async def _on_stream_stage(self, active: _ActiveRun, stage: str) -> None:
        if self._active_runs.get(active.uri) is active:
            await self._emit_control_plane_changed(uri=active.uri, reason=stage)

    async def _on_stream_complete(self, active: _ActiveRun) -> None:
        if self._active_runs.get(active.uri) is active:
            self._active_runs.pop(active.uri, None)
            if active.detached and active.uri in self._docs:
                await offer_recovery(self._stream_context, active.uri)
            await self._emit_control_plane_changed(uri=active.uri, reason="completed")

    async def start_step(
        self, uri: str, *, after_line: int | None = None, board: bool = False
    ) -> None:
        """Start an async TOAS step for `uri` (optionally branching after `after_line`)."""
        doc = self._docs.get(uri)
        if doc is None or uri in self._active_runs or uri in self._starting_uris:
            return
        if after_line is None and await offer_recovery(self._stream_context, uri, board=board):
            return
        session_text = doc.text
        if after_line is not None:
            session_text = "".join(doc.text.splitlines(keepends=True)[: after_line + 1])
        self._starting_uris.add(uri)
        try:
            resp = await self._host.start_step(
                session_path=uri_to_path(uri), session_text=session_text
            )
            run_id = str((resp.get("payload") or {}).get("run_id") or "")
            if not resp.get("ok") or not run_id:
                await self._rpc.show_error("step_async failed", resp)
                return
            active = _ActiveRun(
                uri=uri, run_id=run_id, pending=PendingDecorations(run_id, session_text, [])
            )
            active.detached = self._docs.get(uri) is not doc
            self._active_runs[uri] = active
        finally:
            self._starting_uris.discard(uri)
        await self._emit_control_plane_changed(uri=uri, reason="started")
        ctx = self._stream_context
        await apply_versioned_edit(
            ctx,
            uri,
            lambda text: (
                None
                if active.detached
                else make_append_run_edit(text, run_id, after_line=after_line)
            ),
        )
        active.task = asyncio.create_task(stream_run(active, ctx))

    async def cancel_active(self, uri: str) -> None:
        """Cancel the active run for `uri` (two-stage: graceful first, force on repeat)."""
        active = self._active_runs.get(uri)
        if active is None:
            return
        active.cancelling = True
        await self._host.cancel(run_id=active.run_id, session_path=uri_to_path(active.uri))
        await self._emit_control_plane_changed(uri=active.uri, reason="cancelling")

    async def continue_session(self, uri: str) -> None:
        """Roll over the session via `session_continue` and open the successor in the editor."""
        if uri in self._active_runs:
            await self._rpc.show_error("cannot rollover while a run is active")
            return
        doc = self._docs.get(uri)
        if doc is None:
            await self._rpc.show_error("open the target transcript before rollover")
            return
        session_path = uri_to_path(uri)
        text = doc.text
        suggest_resp = await self._host.session_continue(
            session_path=session_path, session_text=text
        )
        suggest = parse_continue_payload(suggest_resp)
        suggested_name = str((suggest or {}).get("suggested_name") or "").strip()
        handoff_id = str((suggest or {}).get("handoff_id") or "").strip()
        if not suggested_name or not handoff_id:
            await self._rpc.show_error(
                "session rollover requires a recorded handoff and suggested name", suggest_resp
            )
            return
        if self._docs.get(uri) is not doc or doc.text != text:
            await self._rpc.show_error("transcript changed during rollover. Save and retry")
            return
        commit_resp = await self._host.session_continue(
            session_path=session_path,
            accepted_name=suggested_name,
            session_text=text,
            handoff_id=handoff_id,
        )
        commit = parse_continue_payload(commit_resp)
        successor_rel = str((commit or {}).get("successor_path") or "").strip()
        if not commit or commit.get("status") != "continued" or not successor_rel:
            await self._rpc.show_error("session rollover commit failed", commit_resp)
            return
        workdir = resolve_workdir_for_session(session_path)
        target_path = Path(successor_rel)
        if not target_path.is_absolute():
            target_path = (workdir / target_path).resolve()
        await self._emit_control_plane_changed(uri=uri, reason="continued")
        await self._rpc.request(
            "window/showDocument", {"uri": target_path.as_uri(), "takeFocus": True}
        )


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
