"""Async bridge from `toas lsp` to per-workspace `toas host serve --stdio-json` processes."""

from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import Any, Protocol

from ..cli_demo_async_client import AsyncHostClient


class HostBridge(Protocol):
    """Minimal async contract between LspServer and TOAS workspace hosts."""

    async def start_step(self, *, session_path: Path, session_text: str) -> dict[str, Any]: ...

    async def subscribe(
        self,
        *,
        run_id: str,
        since_seq: int,
        timeout_s: float,
        request_id: str,
        session_path: Path,
    ) -> asyncio.Queue[dict[str, Any]]: ...

    async def cancel(self, *, run_id: str, session_path: Path) -> dict[str, Any]: ...

    async def session_continue(
        self,
        *,
        session_path: Path,
        accepted_name: str | None = None,
        session_text: str | None = None,
        handoff_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def control_plane_snapshot(self, *, workdir: Path) -> dict[str, Any]: ...

    async def close(self) -> None: ...


def resolve_workdir_for_session(session_path: Path) -> Path:
    """Infer workspace root for a transcript path (handles `.toas/<name>.md`)."""
    resolved = session_path.expanduser().resolve()
    if resolved.parent.name == ".toas":
        return resolved.parent.parent
    return resolved.parent


@dataclass
class _WorkspaceHost:
    workdir: Path
    proc: asyncio.subprocess.Process | None = None
    client: AsyncHostClient | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class SubprocessHostBridge:
    """Manages lazily-spawned `toas host serve --stdio-json` subprocesses keyed by workdir."""

    def __init__(self, *, request_timeout_s: float = 10.0) -> None:
        self._request_timeout_s = request_timeout_s
        self._request_ids = count(1)
        self._hosts: dict[Path, _WorkspaceHost] = {}

    def known_workdirs(self) -> list[Path]:
        """Return resolved workspace roots that currently have a host entry."""
        return list(self._hosts)

    async def _ensure_client_for_workdir(
        self, workdir: Path, *, session_path: Path | None = None
    ) -> tuple[AsyncHostClient, Path]:
        resolved_workdir = workdir.expanduser().resolve()
        entry = self._hosts.setdefault(resolved_workdir, _WorkspaceHost(workdir=resolved_workdir))
        async with entry.lock:
            if (
                entry.client is not None
                and entry.proc is not None
                and entry.proc.returncode is None
            ):
                return entry.client, entry.workdir
            if entry.client is not None:
                await entry.client.close()
                entry.client = None
            env = dict(os.environ)
            env["TOAS_HOST_STDIO_JSON"] = "1"
            env["TOAS_HOST_IGNORE_OWNER_CHECK"] = "1"
            env["TOAS_RPC_MODE"] = "off"
            cmd = [
                sys.executable,
                "-m",
                "toas",
                "host",
                "serve",
                "--owner-pid",
                str(os.getpid()),
                "--stdio-json",
            ]
            if session_path is not None:
                cmd.extend(["--session", str(session_path)])
            entry.proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(resolved_workdir),
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            entry.client = AsyncHostClient(entry.proc, request_timeout_s=self._request_timeout_s)
            return entry.client, entry.workdir

    async def _ensure_client(self, session_path: Path) -> tuple[AsyncHostClient, Path]:
        return await self._ensure_client_for_workdir(
            resolve_workdir_for_session(session_path), session_path=session_path
        )

    async def warm(self, session_path: Path) -> None:
        """Pre-spawn the workspace host subprocess so the first step avoids cold start."""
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
            request_id=f"lsp-step-{next(self._request_ids)}",
        )

    async def subscribe(
        self,
        *,
        run_id: str,
        since_seq: int,
        timeout_s: float,
        request_id: str,
        session_path: Path,
    ) -> asyncio.Queue[dict[str, Any]]:
        workdir = resolve_workdir_for_session(session_path)
        entry = self._hosts.get(workdir)
        if (
            entry is None
            or entry.client is None
            or entry.proc is None
            or entry.proc.returncode is not None
        ):
            raise RuntimeError("host client is not connected")
        return await entry.client.request_stream(
            "stream_subscribe",
            {"run_id": run_id, "since_seq": since_seq, "timeout_s": timeout_s},
            request_id=request_id,
        )

    async def cancel(self, *, run_id: str, session_path: Path) -> dict[str, Any]:
        client, workdir = await self._ensure_client(session_path)
        return await client.request(
            "cancel",
            {"run_id": run_id, "workdir": str(workdir)},
            request_id=f"lsp-cancel-{next(self._request_ids)}",
        )

    async def session_continue(
        self,
        *,
        session_path: Path,
        accepted_name: str | None = None,
        session_text: str | None = None,
        handoff_id: str | None = None,
    ) -> dict[str, Any]:
        client, workdir = await self._ensure_client(session_path)
        payload: dict[str, Any] = {"workdir": str(workdir), "session": str(session_path)}
        if session_text is not None:
            payload["session_text"] = session_text
        if handoff_id is not None:
            payload["handoff_id"] = handoff_id
        if accepted_name is not None:
            payload["accepted_name"] = accepted_name
        return await client.request(
            "session_continue",
            payload,
            request_id=f"lsp-continue-{next(self._request_ids)}",
        )

    async def control_plane_snapshot(self, *, workdir: Path) -> dict[str, Any]:
        client, resolved_workdir = await self._ensure_client_for_workdir(workdir)
        return await client.request(
            "control_plane_snapshot",
            {"workdir": str(resolved_workdir)},
            request_id=f"lsp-snap-{next(self._request_ids)}",
        )

    async def close(self) -> None:
        entries = list(self._hosts.values())
        self._hosts.clear()
        for entry in entries:
            if entry.client is not None:
                await entry.client.close()
                entry.client = None
            if entry.proc is not None and entry.proc.returncode is None:
                entry.proc.terminate()
                await entry.proc.wait()
            entry.proc = None
