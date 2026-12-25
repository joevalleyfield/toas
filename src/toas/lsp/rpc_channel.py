"""Async JSON-RPC transport channel and session-continue payload parser for `toas lsp`."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from .framing import encode_lsp_message


class RpcChannel:
    """JSON-RPC transport for server replies, notifications, and server-initiated requests."""

    def __init__(self, write_bytes: Callable[[bytes], None], *, request_timeout_s: float) -> None:
        self._write_bytes = write_bytes
        self._request_timeout_s = request_timeout_s
        self._write_lock = asyncio.Lock()
        self._next_id = 100
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}

    async def send(self, message: dict[str, Any]) -> None:
        encoded = encode_lsp_message(message)
        async with self._write_lock:
            self._write_bytes(encoded)

    async def notify(self, method: str, params: Any) -> None:
        await self.send({"jsonrpc": "2.0", "method": method, "params": params})

    async def show_error(self, fallback: str, response: dict[str, Any] | None = None) -> None:
        message = ((response or {}).get("error") or {}).get("message") or fallback
        await self.notify("window/showMessage", {"type": 1, "message": f"TOAS: {message}"})

    async def request(self, method: str, params: Any) -> dict[str, Any] | None:
        req_id = self._next_id
        self._next_id += 1
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        await self.send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        try:
            return await asyncio.wait_for(fut, timeout=self._request_timeout_s)
        except TimeoutError:
            self._pending.pop(req_id, None)
            return None

    def resolve_response(self, message: dict[str, Any]) -> None:
        fut = self._pending.pop(int(message["id"]), None)
        if fut is not None and not fut.done():
            fut.set_result(message)


def parse_continue_payload(resp: dict[str, Any]) -> dict[str, Any] | None:
    """Extract the structured JSON payload from a `session_continue` host RPC response."""
    if not resp.get("ok"):
        return None
    payload = resp.get("payload")
    if not isinstance(payload, dict):
        return None
    raw_stdout = payload.get("stdout")
    if isinstance(raw_stdout, str):
        parsed = json.loads(raw_stdout)
        return parsed if isinstance(parsed, dict) else None
    return payload
