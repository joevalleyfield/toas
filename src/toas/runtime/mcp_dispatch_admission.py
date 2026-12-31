"""Admission validation, confinement, and fail-closed block recording for MCP dispatch."""

from __future__ import annotations

import hashlib
import importlib
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import OperatorConfig
from ..graph import journal_write_lock, message_lineage, read_logical_history
from ..transcript import parse_transcript_document
from .async_activity_store_impl import _RUNS, _RUNS_LOCK
from .control_plane_journal import write_surface_run_record
from .frontier_intents import analyze_frontier_intents
from .offline_runner import (
    BlockPacket,
    _ensure_session_unblocked,
    _transcript_tail,
    write_block_record,
)
from .policy import shell_declaration_events
from .session_file_edges import SavedTranscript, read_text_preserve_newlines
from .state_step_history import parse_approve_directive
from .workspace_inspection import recorded_claims

DEFAULT_MCP_MAX_TURNS = 4
MAX_MCP_DISPATCH_TURNS = 8


def validate_max_turns(raw: Any) -> int:
    """Validate and bound MCP turn budget."""
    if raw is None:
        return DEFAULT_MCP_MAX_TURNS
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("max_turns must be an integer")
    if raw < 1 or raw > MAX_MCP_DISPATCH_TURNS:
        raise ValueError(f"max_turns must be between 1 and {MAX_MCP_DISPATCH_TURNS}")
    return raw


def validate_task_text(raw: Any) -> str:
    """Reject empty, turn-splitting, command, shorthand, or executable-plan task text."""
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise ValueError("task must be a non-empty string")
    if "<!-- toas-command-decision:" in raw:
        raise ValueError("task cannot contain command decision markers")
    doc = parse_transcript_document(f"## TOAS:USER\n\n{raw}\n")
    if (
        doc.active_channel is not None
        or len(doc.main_turns) != 1
        or doc.main_turns[0]["role"] != "user"
    ):
        raise ValueError("task cannot inject TOAS turn or channel headers")
    turn = doc.main_turns[0]
    if shell_declaration_events(turn) or parse_approve_directive([turn])[0]:
        raise ValueError("task cannot contain shell policy or approval directives")
    analysis = analyze_frontier_intents(
        step_mod=importlib.import_module("toas.step"),
        frontier=turn,
        working=doc.main_turns,
        config=OperatorConfig(),
    )
    if (
        analysis.has_callable_intent
        or analysis.intents.operator_commands
        or analysis.intents.shell_command is not None
        or analysis.intents.plan is not None
        or analysis.intents.staged_plan
    ):
        raise ValueError("task cannot contain shell shorthand, slash commands, or executable plans")
    return raw


def _validate_existing_session_file(root: Path, target: Path, rel_path: str) -> None:
    if not target.is_file() or target.stat().st_nlink != 1:
        raise ValueError("session_path must be a regular single-link file")
    text = target.read_bytes().decode("utf-8")
    doc = parse_transcript_document(text)
    if doc.active_channel is not None or any(
        turn.get("role") in {"state", "state-diff"} for turn in doc.main_turns
    ):
        raise ValueError("cannot dispatch onto an active channel or /state transcript")
    if doc.main_turns:
        claims = recorded_claims(root, SavedTranscript(rel_path, text))
        if not claims["complete"] or claims["ambiguous"]:
            raise ValueError(
                "session has unaligned, unstepped, or edited turns; refusing external dispatch"
            )


def resolve_session_target(
    root: Path, raw_session: Any, *, run_id: str, events_path: Path
) -> tuple[Path, str]:
    """Confine session target directly under `.toas/*.md` and check cleanliness."""
    state_dir = root / ".toas"
    if state_dir.is_symlink() or (state_dir.exists() and not state_dir.is_dir()):
        raise ValueError("unsafe workspace .toas directory")
    if raw_session is None:
        return state_dir / f"mcp-{run_id}.md", f".toas/mcp-{run_id}.md"
    if not isinstance(raw_session, str) or not raw_session.strip() or "\x00" in raw_session:
        raise ValueError("session_path must be a non-empty relative path under .toas/")
    if "\\" in raw_session or raw_session.startswith("/"):
        raise ValueError("session_path must be a direct .toas/<name>.md path")
    parts = Path(raw_session).parts
    if len(parts) != 2 or parts[0] != ".toas" or not parts[1].endswith(".md") or parts[1] == ".md":
        raise ValueError("session_path must be a direct .toas/<name>.md path")
    rel_path = f".toas/{parts[1]}"
    target = state_dir / parts[1]
    if target.is_symlink():
        raise ValueError("session_path cannot be a symlink")
    if target.exists():
        _validate_existing_session_file(root, target, rel_path)
    with _RUNS_LOCK:
        active = any(
            r.workdir == str(root)
            and r.meta.get("session_path") == rel_path
            and r.status in {"running", "cancelling"}
            for r in _RUNS.values()
        )
    if active:
        raise ValueError(f"surface already has active run ({rel_path})")
    _ensure_session_unblocked(events_path, target.resolve(), now=time.time())
    return target, rel_path


def append_user_task(session_file: Path, task: str) -> str:
    """Append a user prompt turn to the target transcript preserving newline style."""
    session_file.parent.mkdir(parents=True, exist_ok=True)
    with journal_write_lock(session_file):
        existing = read_text_preserve_newlines(session_file) if session_file.exists() else ""
        newline = "\r\n" if "\r\n" in existing else "\n"
        body = task.replace("\r\n", "\n").rstrip("\n")
        turn = f"## TOAS:USER\n\n{body}\n"
        if existing.strip():
            prefix = existing if existing.endswith("\n") else existing + "\n"
            if not prefix.endswith("\n\n"):
                prefix += "\n"
            updated = prefix + turn
        else:
            updated = turn
        session_file.write_bytes(updated.replace("\n", newline).encode("utf-8"))
        return updated


def record_policy_unavailable_block(
    *,
    events_path: Path,
    session_file: Path,
    root: Path,
    run_id: str,
    task: str,
    reason: str,
) -> dict[str, Any]:
    """Fail closed by persisting a Layer-3 authorization block when policy is unavailable."""
    resolved_root = root.resolve()
    rel_path = session_file.resolve().relative_to(resolved_root).as_posix()
    transcript = append_user_task(session_file, task)
    events = read_logical_history(str(events_path)) if events_path.exists() else []
    lineage = message_lineage(events)
    write_surface_run_record(
        events_path, run_id=run_id, status="started", session_path=session_file
    )
    packet = BlockPacket(
        block_id=f"blk_{uuid4().hex[:12]}",
        run_id=run_id,
        head_id=str(lineage[-1]["id"]) if lineage else None,
        block_kind="authorization",
        response_shape="free_text",
        summary=f"Policy gate unavailable: {reason}",
        decision={
            "error": reason,
            "error_kind": "policy_unavailable",
            "policy_gated": True,
            "pinned_workdir": str(resolved_root),
        },
        context=_transcript_tail(transcript),
        session_path=str(session_file.resolve()),
    )
    sha = hashlib.sha256(transcript.encode("utf-8")).hexdigest()
    write_block_record(events_path, packet, transcript_sha256=sha)
    return {
        "ok": False,
        "run_id": run_id,
        "status": "blocked",
        "session_path": rel_path,
        "block": packet.notification_payload(),
        "error": reason,
    }
