"""Async bridge from `toas lsp` to `toas host serve --stdio-json`."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any, Protocol

from ..cli_demo_async_client import AsyncHostClient


class HostBridge(Protocol):
    """Minimal async contract between LspServer and a TOAS session host."""

    async def start_step(self, *, session_path: Path, session_text: str) -> dict[str, Any]: ...

    async def subscribe(
        self,
        *,
        run_id: str,
        since_seq: int,
        timeout_s: float,
        request_id: str,
    ) -> asyncio.Queue[dict[str, Any]]: ...

    async def cancel(self, *, run_id: str, session_path: Path) -> dict[str, Any]: ...

    async def session_continue(
        self,
        *,
        session_path: Path,
        accepted_name: str | None = None,
    ) -> dict[str, Any]: ...

    async def close(self) -> None: ...


def resolve_workdir_for_session(session_path: Path) -> Path:
    """Infer workspace root for a transcript path (handles `.toas/<name>.md`)."""
    resolved = session_path.expanduser().resolve()
    if resolved.parent.name == ".toas":
        return resolved.parent.parent
    return resolved.parent


class SubprocessHostBridge:
    """Manages a single lazily-spawned `toas host serve --stdio-json` subprocess."""

    def __init__(self, *, request_timeout_s: float = 10.0) -> None:
        self._request_timeout_s = request_timeout_s
        self._proc: asyncio.subprocess.Process | None = None
        self._client: AsyncHostClient | None = None
        self._workdir: Path | None = None

    async def _ensure_client(self, session_path: Path) -> tuple[AsyncHostClient, Path]:
        workdir = resolve_workdir_for_session(session_path)
        if self._client is not None and self._proc is not None and self._proc.returncode is None:
            return self._client, (self._workdir or workdir)
        env = dict(os.environ)
        env["TOAS_HOST_STDIO_JSON"] = "1"
        env["TOAS_HOST_IGNORE_OWNER_CHECK"] = "1"
        env["TOAS_RPC_MODE"] = "off"
        self._workdir = workdir
        self._proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "toas",
            "host",
            "serve",
            "--owner-pid",
            str(os.getpid()),
            "--stdio-json",
            "--session",
            str(session_path),
            cwd=str(workdir),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._client = AsyncHostClient(self._proc, request_timeout_s=self._request_timeout_s)
        return self._client, workdir

    async def warm(self, session_path: Path) -> None:
        """Pre-spawn the host subprocess so the first step does not pay cold start."""
        await self._ensure_client(session_path)

    async def start_step(self, *, session_path: Path, session_text: str) -> dict[str, Any]:
        client, workdir = await self._ensure_client(session_path)
        return await client.request(
            "step_async",
            {
                "workdir": str(workdir),
                "session_path": str(session_path),
                "session_text": session_text,
            },
            request_id=f"lsp-step-{int(time.time() * 1000)}",
        )

    async def subscribe(
        self,
        *,
        run_id: str,
        since_seq: int,
        timeout_s: float,
        request_id: str,
    ) -> asyncio.Queue[dict[str, Any]]:
        if self._client is None:
            raise RuntimeError("host client is not connected")
        return await self._client.request_stream(
            "stream_subscribe",
            {"run_id": run_id, "since_seq": since_seq, "timeout_s": timeout_s},
            request_id=request_id,
        )

    async def cancel(self, *, run_id: str, session_path: Path) -> dict[str, Any]:
        client, workdir = await self._ensure_client(session_path)
        return await client.request(
            "cancel",
            {"run_id": run_id, "workdir": str(workdir)},
            request_id=f"lsp-cancel-{int(time.time() * 1000)}",
        )

    async def session_continue(
        self,
        *,
        session_path: Path,
        accepted_name: str | None = None,
    ) -> dict[str, Any]:
        client, workdir = await self._ensure_client(session_path)
        payload: dict[str, Any] = {"workdir": str(workdir), "session": str(session_path)}
        if accepted_name is not None:
            payload["accepted_name"] = accepted_name
        return await client.request(
            "session_continue",
            payload,
            request_id=f"lsp-continue-{int(time.time() * 1000)}",
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
        if self._proc is not None and self._proc.returncode is None:
            self._proc.terminate()
            await self._proc.wait()
        self._proc = None
