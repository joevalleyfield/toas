"""Versioned editor adoption of an exact completed background step."""

from ..runtime.run_recovery import RunRecovery, find_recovery
from .documents import DocumentState, make_recovery_edit
from .framing import uri_to_path
from .host_bridge import resolve_workdir_for_session
from .stream_runner import StreamContext, apply_versioned_edit


def recovery_for_uri(uri: str) -> RunRecovery | None:
    path = uri_to_path(uri)
    return find_recovery(resolve_workdir_for_session(path), path)


def recovery_available(uri: str, text: str) -> bool:
    match = recovery_for_uri(uri)
    return bool(match and match.state(text) == "ready")


async def offer_recovery(ctx: StreamContext, uri: str, *, board: bool = False) -> bool:
    """Warn about a completed step before starting from a stale editor buffer."""
    path = uri_to_path(uri)
    match = recovery_for_uri(uri)
    if match is None:
        return False
    state = match.state(ctx.docs[uri].text)
    if state == "adopted":
        return False
    action = "Run TOAS: Recover completed step" if state == "ready" else "Buffer differs"
    await ctx.rpc.notify(
        "window/showMessage",
        {
            "type": 2,
            "message": f"TOAS {path.name} · {action}. Inspect with toas recover {match.run_id}",
        },
    )
    return state == "ready" or board


async def recover_document(ctx: StreamContext, doc: DocumentState) -> None:
    uri = doc.uri
    match = recovery_for_uri(uri)
    if match is None:
        await ctx.rpc.show_error("No completed step for this transcript")
        return
    state = match.state(doc.text)
    if state == "adopted":
        await ctx.rpc.notify(
            "window/showMessage", {"type": 3, "message": "TOAS: Step already present"}
        )
        return
    if state == "diverged":
        await ctx.rpc.show_error(f"Buffer differs. Inspect with toas recover {match.run_id}")
        return
    status = await apply_versioned_edit(
        ctx,
        uri,
        lambda text: (
            make_recovery_edit(text, match.transcript)
            if ctx.docs.get(uri) is doc and match.state(text) == "ready"
            else None
        ),
    )
    if status != "applied":
        await ctx.rpc.show_error(
            f"Recovery edit declined. Inspect with toas recover {match.run_id}"
        )
