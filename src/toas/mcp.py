"""MCP resources and policy-gated dispatch tools over newline-framed JSON-RPC on stdio."""

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .cli_control_plane import resolve_board_snapshot
from .operator_api import mcp_dispatch_manager, mcp_tool_definitions
from .runtime.intention_outline import build_transcript_outline
from .runtime.request_ops import normalize_workdir
from .runtime.session_file_edges import SavedTranscript
from .runtime.workspace_inspection import inspection_journal, recorded_claims, saved_sessions

_VERSION = "2025-11-25"
_JSON = "application/json"
_BOARD = {"uri": "toas://board", "name": "Workspace board", "mimeType": _JSON}
_VIEWS = {"session": "text/markdown", "outline": _JSON, "claims": _JSON}


def _resources(root: Path) -> Iterator[tuple[dict, SavedTranscript, str]]:
    for session in saved_sessions(root):
        for view, mime in _VIEWS.items():
            resource = {
                "uri": f"toas://{view}/{quote(session.path)}",
                "name": f"{view} {session.path}",
                "mimeType": mime,
            }
            yield resource, session, view


def _read(root: Path, uri: str) -> dict:
    if uri == _BOARD["uri"]:
        inspection_journal(root)
        data = resolve_board_snapshot(workdir=root, local_only=False)
        return {"uri": uri, "mimeType": _JSON, "text": json.dumps(data)}
    for resource, session, view in _resources(root):
        if uri != resource["uri"]:
            continue
        if view == "session":
            text = session.text
        elif view == "outline":
            text = json.dumps(build_transcript_outline(session.text))
        else:
            text = json.dumps(recorded_claims(root, session))
        return {"uri": uri, "mimeType": resource["mimeType"], "text": text}
    raise FileNotFoundError


def _error(code: int, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def _initialize(params: dict) -> dict:
    info = params.get("clientInfo")
    if (
        not isinstance(params.get("protocolVersion"), str)
        or not isinstance(params.get("capabilities"), dict)
        or not isinstance(info, dict)
        or not all(isinstance(info.get(key), str) for key in ("name", "version"))
    ):
        return _error(-32602, "Invalid initialize parameters")
    return {
        "result": {
            "protocolVersion": _VERSION,
            "capabilities": {"resources": {}, "tools": {}},
            "serverInfo": {"name": "toas", "version": "1"},
        }
    }


def _tool_result(payload: dict[str, Any], *, is_error: bool = False) -> dict:
    return {
        "result": {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "structuredContent": payload,
            "isError": is_error,
        }
    }


_TOOL_KEYS: dict[str, tuple[set[str], set[str]]] = {
    "toas_offline_run": ({"task"}, {"task", "session_path", "max_turns"}),
    "toas_run_status": ({"run_id"}, {"run_id"}),
    "toas_cancel": ({"run_id"}, {"run_id"}),
}


class _Server:
    def __init__(self, root: Path):
        self.root = root
        self.manager = mcp_dispatch_manager(root)
        self.initialized = False
        self.ready = False

    def request(self, method: str, params: dict) -> dict:
        if method == "ping":
            return {"result": {}}
        if method == "initialize" and not self.initialized:
            response = _initialize(params)
            self.initialized = "result" in response
            return response
        if not self.ready:
            return _error(-32002, "Server not initialized")
        if method.startswith("tools/"):
            return self.tools(method, params)
        return self.resources(method, params)

    def tools(self, method: str, params: dict) -> dict:
        if method == "tools/list":
            if "cursor" in params:
                return _error(-32602, "No further pages")
            return {"result": {"tools": mcp_tool_definitions()}}
        if method != "tools/call":
            return _error(-32601, "Method not found")
        return self._call_tool(params)

    def _call_tool(self, params: dict) -> dict:
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _error(-32602, "Expected tool name and object arguments")
        spec = _TOOL_KEYS.get(name)
        if spec is None:
            return _error(-32602, f"Unknown tool: {name}")
        required, allowed = spec
        if not required.issubset(arguments) or not set(arguments).issubset(allowed):
            return _error(-32602, f"Invalid arguments for tool: {name}")
        try:
            dispatch = {
                "toas_offline_run": self.manager.submit_offline_run,
                "toas_run_status": self.manager.run_status,
                "toas_cancel": self.manager.cancel_run,
            }
            payload = dispatch[name](**arguments)
        except (ValueError, RuntimeError, OSError) as exc:
            return _tool_result({"ok": False, "error": str(exc)}, is_error=True)
        return _tool_result(payload, is_error=not payload.get("ok", True))

    def resources(self, method: str, params: dict) -> dict:
        if method in {"resources/list", "resources/templates/list"}:
            if "cursor" in params:
                return _error(-32602, "No further pages")
            if method == "resources/templates/list":
                return {"result": {"resourceTemplates": []}}
            resources = [_BOARD, *(item for item, _, _ in _resources(self.root))]
            return {"result": {"resources": resources}}
        if method != "resources/read":
            return _error(-32601, "Method not found")
        uri = params.get("uri")
        if not isinstance(uri, str):
            return _error(-32602, "Expected resource URI")
        return {"result": {"contents": [_read(self.root, uri)]}}

    def dispatch(self, message: Any) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(-32600, "Invalid request")
        method = message.get("method")
        params = message.get("params", {})
        if "id" not in message and isinstance(method, str):
            if (
                method == "notifications/initialized"
                and self.initialized
                and isinstance(params, dict)
            ):
                self.ready = True
            return None
        if type(message.get("id")) not in (int, str) or not isinstance(method, str):
            return _error(-32600, "Invalid request")
        if not isinstance(params, dict):
            return _error(-32602, "Expected object parameters")
        return self.request(method, params)


def _serve(root: Path) -> None:
    server = _Server(root)
    try:
        for line in sys.stdin.buffer:
            request_id = None
            response: dict | None
            try:
                message = json.loads(line.decode("utf-8"))
            except ValueError:
                response = _error(-32700, "Parse error")
            else:
                if isinstance(message, dict) and type(message.get("id")) in (int, str):
                    request_id = message["id"]
                try:
                    response = server.dispatch(message)
                except FileNotFoundError:
                    response = _error(-32002, "Resource not found")
                except (OSError, ValueError, RuntimeError, TypeError, KeyError):
                    response = _error(-32603, "Resource unavailable")
            if response is not None:
                payload = {"jsonrpc": "2.0", "id": request_id, **response}
                sys.stdout.buffer.write(json.dumps(payload).encode("utf-8") + b"\n")
                sys.stdout.buffer.flush()
    finally:
        server.manager.shutdown()


def run_mcp_cli(args: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="toas mcp serve", allow_abbrev=False)
    parser.add_argument("--workdir", default=".")
    if not args or args[0] != "serve":
        parser.error("expected serve")
    root = Path(normalize_workdir(parser.parse_args(args[1:]).workdir)).resolve()
    if not root.is_dir():
        parser.error("workspace must be a directory")
    try:
        inspection_journal(root)
    except OSError:
        parser.error("unsafe workspace state path")
    _serve(root)
