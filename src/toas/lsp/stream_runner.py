"""Per-URI async stream consumption and versioned editor edit flushing for `toas lsp`."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .documents import (
    DocumentState,
    apply_incremental_change,
    make_finalize_run_edit,
    make_replace_run_body_edit,
)
from .framing import uri_to_path
from .host_bridge import HostBridge
from .progress import ProgressTracker, StreamBuffer, format_final_block
from .recovery import make_active_rewritten_edit
from .rpc_channel import RpcChannel

if TYPE_CHECKING:
    from .inspection import PendingDecorations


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
class ActiveRun:
    """State for one active streaming step attached to a document URI."""

    uri: str
    run_id: str
    pending: PendingDecorations
    cancelling: bool = False
    detached: bool = False
    session_rewritten: bool = False
    task: asyncio.Task[None] | None = None


@dataclass(frozen=True)
class StreamContext:
    """Shared server services passed to each per-URI stream runner."""

    host: HostBridge
    rpc: RpcChannel
    docs: dict[str, DocumentState]
    timing: LspTimingConfig
    clock: Callable[[], float]
    on_complete: Callable[[ActiveRun], Awaitable[None]]


async def apply_versioned_edit(
    ctx: StreamContext,
    uri: str,
    build_edit: Callable[[str], dict[str, Any] | None],
) -> str:
    """Apply a versioned TextDocumentEdit with bounded retry on version conflict.

    Returns one of: `"applied"`, `"missing_anchor"`, `"failed"`.
    """
    for _ in range(ctx.timing.max_edit_retries):
        doc = ctx.docs.get(uri)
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
        resp = await ctx.rpc.request("workspace/applyEdit", payload)
        if resp and isinstance(resp.get("result"), dict) and resp["result"].get("applied") is True:
            return "applied"
        await asyncio.sleep(ctx.timing.retry_delay_s)
    return "failed"


async def send_progress(
    rpc: RpcChannel,
    token: str,
    *,
    kind: str,
    message: str = "",
    title: str = "",
    percentage: int | None = None,
) -> None:
    """Emit an LSP `$/progress` notification."""
    value: dict[str, Any] = {"kind": kind}
    if title:
        value["title"] = title
    if message:
        value["message"] = message
    if percentage is not None:
        value["percentage"] = percentage
    await rpc.notify("$/progress", {"token": token, "value": value})


async def _open_subscription(
    ctx: StreamContext, buf: StreamBuffer
) -> asyncio.Queue[dict[str, Any]]:
    req_id = f"lsp-sub-{buf.run_id}-{buf.renewals}"
    return await ctx.host.subscribe(
        run_id=buf.run_id,
        since_seq=buf.since_seq,
        timeout_s=ctx.timing.subscribe_timeout_s,
        request_id=req_id,
        session_path=uri_to_path(buf.uri),
    )


async def _flush_run_body(ctx: StreamContext, buf: StreamBuffer) -> None:
    if not buf.dirty or buf.damaged_markers:
        return
    doc = ctx.docs[buf.uri]
    now = ctx.clock()
    if (now - doc.last_change_ts) < ctx.timing.debounce_s:
        return
    if (now - buf.last_flush_ts) < ctx.timing.coalesce_s:
        return
    status = await apply_versioned_edit(
        ctx,
        buf.uri,
        lambda text: make_replace_run_body_edit(text, buf.run_id, buf.answer),
    )
    if status == "applied":
        buf.dirty = False
        buf.last_flush_ts = ctx.clock()
    elif status == "missing_anchor":
        buf.damaged_markers = True
        await send_progress(
            ctx.rpc, buf.token, kind="report", message="RUN markers damaged; pausing edits"
        )


async def _handle_push_event(
    ctx: StreamContext,
    active: ActiveRun,
    buf: StreamBuffer,
    *,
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
            update = progress.on_event(event, answer_chars=len(buf.answer), now=ctx.clock())
            if update is not None:
                await send_progress(
                    ctx.rpc, buf.token, kind="report", message=update[0], percentage=update[1]
                )
            if not active.detached:
                await _flush_run_body(ctx, buf)
        return
    if ev_type == "marker_decorations":
        active.pending.markers.extend(ev_payload.get("markers", []))
        return
    if ev_type == "projection_delta":
        chunk = ev_payload.get("text")
        if isinstance(chunk, str) and chunk:
            buf.projected += chunk
        if (ev_payload.get("projection") or {}).get("session_rewritten") is True:
            active.session_rewritten = True
        return
    update = progress.on_event(event, answer_chars=len(buf.answer), now=ctx.clock())
    if update is not None:
        await send_progress(
            ctx.rpc, buf.token, kind="report", message=update[0], percentage=update[1]
        )


def _handle_push_complete(buf: StreamBuffer, payload: dict[str, Any]) -> bool:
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


async def _consume_stream(ctx: StreamContext, active: ActiveRun, buf: StreamBuffer) -> None:
    progress = ProgressTracker()
    queue = await _open_subscription(ctx, buf)
    while True:
        try:
            frame = await asyncio.wait_for(queue.get(), timeout=ctx.timing.poll_interval_s)
        except TimeoutError:
            if not active.detached:
                await _flush_run_body(ctx, buf)
            ttft = progress.tick_ttft(ctx.clock())
            if ttft is not None:
                await send_progress(
                    ctx.rpc, buf.token, kind="report", message=ttft[0], percentage=ttft[1]
                )
            continue
        payload = frame.get("payload") or {}
        kind = payload.get("kind")
        if kind == "push_event":
            await _handle_push_event(
                ctx, active, buf, event=payload.get("event") or {}, progress=progress
            )
        elif kind == "push_complete":
            if _handle_push_complete(buf, payload):
                return
            queue = await _open_subscription(ctx, buf)


async def stream_run(active: ActiveRun, ctx: StreamContext) -> None:
    """Drive one active run's stream subscription, progress notifications, and finalization."""
    buf = StreamBuffer(run_id=active.run_id, uri=active.uri)
    await ctx.rpc.request("window/workDoneProgress/create", {"token": buf.token})
    await send_progress(
        ctx.rpc, buf.token, kind="begin", title="TOAS", message=f"running {buf.run_id[:8]}..."
    )
    try:
        await _consume_stream(ctx, active, buf)
        if not active.detached and not buf.damaged_markers:
            final_block = format_final_block(buf)

            def _build_final_edit(text: str) -> dict[str, Any] | None:
                if active.detached:
                    return None
                if active.session_rewritten and buf.terminal[0] == "succeeded":
                    handled, rewritten_edit = make_active_rewritten_edit(buf.uri, buf.run_id, text)
                    if handled:
                        return rewritten_edit
                return make_finalize_run_edit(text, buf.run_id, final_block)

            status = await apply_versioned_edit(ctx, buf.uri, _build_final_edit)
            if status != "applied":
                active.detached = True
    finally:
        await send_progress(ctx.rpc, buf.token, kind="end", message=buf.terminal[0])
        await ctx.on_complete(active)
