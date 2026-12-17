"""Offline Layer-3 block-and-resume runner built on step_bounded and durable history."""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, TextIO
from uuid import uuid4

from ..graph import (
    append_nodes,
    journal_write_lock,
    message_lineage,
    project_transcript,
    read_log,
    read_logical_history,
    write_run_record,
)
from ..operator_api import StepError, StepOutcome, step_bounded
from ..transcript import parse_transcript, render_transcript
from .rendering_edges import apply_newline_style, detect_newline_style
from .request_ops import resolve_events_path, resolve_session_path
from .session_file_edges import read_text_preserve_newlines

_CONTEXT_TURNS = 3
_CONTEXT_CHAR_LIMIT = 500
_DEFAULT_MAX_TURNS = 8

OfflineStatus = Literal[
    "quiescent", "blocked", "turn_limit", "error", "generation_error", "interrupted",
]


@dataclass(frozen=True)
class OfflineRunOptions:
    """Execution and notification options for an offline runner invocation."""

    max_turns: int = _DEFAULT_MAX_TURNS
    sink_path: Path | None = None
    emit_stdout: bool = True
    run_id: str | None = None
    generate: Callable[[list[dict]], dict] | None = None
    is_cancelled: Callable[[], bool] | None = None


@dataclass(frozen=True)
class BlockPacket:
    """Durable and projected Layer-3 human-authority block payload."""

    block_id: str
    run_id: str
    head_id: str | None
    block_kind: str
    response_shape: str
    summary: str
    decision: dict[str, Any]
    context: tuple[dict[str, str], ...]
    session_path: str

    def to_payload(self) -> dict[str, Any]:
        data = asdict(self)
        data["context"] = list(self.context)
        return data

    def notification_payload(self) -> dict[str, Any]:
        payload = self.to_payload()
        reply_spec = "<allow|deny>" if self.response_shape == "allow_deny" else '"<reply>"'
        payload["resume_hint"] = f"toas offline resume {self.block_id} --reply {reply_spec}"
        return payload


@dataclass(frozen=True)
class OfflineRunOutcome:
    """Structured result of one offline run or resume invocation."""

    run_id: str
    status: OfflineStatus
    turns_executed: int
    step_outcome: StepOutcome
    block: BlockPacket | None = None
    sink_path: str | None = None


def classify_layer3_block(
    outcome: StepOutcome,
) -> tuple[str, str, dict[str, Any], str] | None:
    """Return (block_kind, response_shape, decision, summary) for Layer-3 blocks only."""
    error = outcome.error
    if isinstance(error, StepError) and error.recoverable:
        return None
    error_kind = error.kind if isinstance(error, StepError) else None
    is_grant_block = (
        outcome.stop_reason == "blocked"
        or outcome.grant_denial is not None
        or outcome.command_decision_id is not None
        or error_kind == "grant_denial"
    )
    if is_grant_block:
        decision: dict[str, Any] = {}
        if outcome.grant_denial is not None:
            decision["grant_denial"] = dict(outcome.grant_denial)
        if outcome.command_decision_id is not None:
            decision["command_decision_id"] = outcome.command_decision_id
        if error is not None:
            decision["error"] = str(error)
        response_shape = "allow_deny" if outcome.command_decision_id else "free_text"
        summary = _grant_block_summary(outcome)
        return "permission", response_shape, decision, summary
    if error_kind == "authorization":
        message = str(error)
        return "authorization", "free_text", {"error": message, "error_kind": "authorization"}, message.splitlines()[0]
    return None


def _grant_block_summary(outcome: StepOutcome) -> str:
    if outcome.grant_denial is not None:
        argv = " ".join(outcome.grant_denial.get("argv", ()))
        source = outcome.grant_denial.get("source", "policy")
        return f"Permission gate blocked `{argv}` ({source})"
    return str(outcome.error or "Permission gate blocked operation").splitlines()[0]


def write_block_record(events_path: str | Path, packet: BlockPacket) -> dict[str, Any]:
    """Append a durable Layer-3 block control record and mark the run blocked."""
    record = {"kind": "block", "payload": packet.to_payload()}
    append_nodes(str(events_path), [record])
    write_run_record(
        str(events_path),
        run_id=packet.run_id,
        status="blocked",
        workdir=str(Path.cwd()),
        detail=f"{packet.block_id}: {packet.summary}",
    )
    return record


def write_block_resolution_record(
    events_path: str | Path,
    *,
    run_id: str,
    block_id: str,
    answer: str,
    head_id: str | None = None,
) -> dict[str, Any]:
    """Append a durable block_resolution control record linked to block_id."""
    payload: dict[str, Any] = {"run_id": run_id, "block_id": block_id, "answer": answer}
    if head_id is not None:
        payload["head_id"] = head_id
    record = {"kind": "block_resolution", "related_to": block_id, "payload": payload}
    append_nodes(str(events_path), [record])
    return record


def _packet_from_record(record: dict[str, Any]) -> BlockPacket | None:
    payload = record.get("payload")
    if record.get("kind") != "block" or not isinstance(payload, dict):
        return None
    required = ("block_id", "run_id", "block_kind", "response_shape", "summary", "session_path")
    if not all(isinstance(payload.get(k), str) and payload[k] for k in required):
        return None
    raw_context = payload.get("context") or []
    context = tuple(
        {"role": str(item["role"]), "content": str(item["content"])}
        for item in raw_context
        if isinstance(item, dict) and "role" in item and "content" in item
    )
    return BlockPacket(
        block_id=payload["block_id"],
        run_id=payload["run_id"],
        head_id=payload.get("head_id"),
        block_kind=payload["block_kind"],
        response_shape=payload["response_shape"],
        summary=payload["summary"],
        decision=dict(payload.get("decision") or {}),
        context=context,
        session_path=payload["session_path"],
    )


def _resolved_block_ids(events: list[dict[str, Any]]) -> set[str]:
    resolved: set[str] = set()
    for record in events:
        if record.get("kind") != "block_resolution":
            continue
        related = record.get("related_to")
        if isinstance(related, str) and related:
            resolved.add(related)
        payload = record.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("block_id"), str):
            resolved.add(payload["block_id"])
    return resolved


def list_pending_blocks(events: list[dict[str, Any]]) -> list[BlockPacket]:
    """Return unresolved Layer-3 block packets in durable append order."""
    resolved = _resolved_block_ids(events)
    pending: list[BlockPacket] = []
    for record in events:
        packet = _packet_from_record(record)
        if packet is not None and packet.block_id not in resolved:
            pending.append(packet)
    return pending


def find_block_record(
    events: list[dict[str, Any]],
    block_id: str | None = None,
) -> tuple[BlockPacket, bool]:
    """Locate a block packet by ID (or latest pending block) and whether it is resolved."""
    resolved = _resolved_block_ids(events)
    if block_id is None:
        pending = list_pending_blocks(events)
        if not pending:
            raise ValueError("no pending offline block to resume")
        return pending[-1], False
    for record in reversed(events):
        packet = _packet_from_record(record)
        if packet is not None and packet.block_id == block_id:
            return packet, block_id in resolved
    raise ValueError(f"unknown offline block: {block_id}")


def emit_block_notification(
    packet: BlockPacket,
    *,
    sink_path: Path | None = None,
    emit_stdout: bool = True,
    stream: TextIO | None = None,
) -> str | None:
    """Emit a compact, actionable JSON block notification to stdout and/or a local file."""
    rendered = json.dumps(packet.notification_payload(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    written_path: str | None = None
    if sink_path is not None:
        target = (sink_path / f"{packet.block_id}.block.json") if sink_path.is_dir() else sink_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered, encoding="utf-8", newline="\n")
        written_path = str(target.resolve())
    if emit_stdout:
        target_stream = stream if stream is not None else sys.stdout
        target_stream.write(rendered)
        target_stream.flush()
    return written_path


def _transcript_tail(transcript_text: str) -> tuple[dict[str, str], ...]:
    turns = parse_transcript(transcript_text)
    tail: list[dict[str, str]] = []
    for turn in turns[-_CONTEXT_TURNS:]:
        content = str(turn.get("content", "")).strip()
        if len(content) > _CONTEXT_CHAR_LIMIT:
            content = content[:_CONTEXT_CHAR_LIMIT] + "..."
        tail.append({"role": str(turn.get("role", "unknown")), "content": content})
    return tuple(tail)


def _append_transcript(path: Path, before: str, addition: str) -> None:
    if read_text_preserve_newlines(path) != before:
        raise ValueError("transcript changed before adoption; inspect it before continuing")
    newline = detect_newline_style(before)
    separator = "" if not before or before.endswith(newline * 2) else (
        newline if before.endswith(newline) else newline * 2
    )
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write(separator + apply_newline_style(addition, newline))


def _map_non_block_status(outcome: StepOutcome) -> OfflineStatus:
    mapping: dict[str | None, OfflineStatus] = {
        "quiescent": "quiescent",
        "turn_limit": "turn_limit",
        "generation_error": "generation_error",
        "interrupted": "interrupted",
    }
    if outcome.stop_reason in mapping:
        return mapping[outcome.stop_reason]
    return "quiescent" if outcome.completed and outcome.quiescent else "error"


def _ensure_session_unblocked(events_file: Path, session: Path) -> None:
    if not events_file.exists():
        return
    for pending in list_pending_blocks(read_logical_history(str(events_file))):
        if Path(pending.session_path).resolve() == session:
            raise ValueError(f"session is blocked on {pending.block_id}; resume it before starting a new run")


def _record_and_emit_block(
    *,
    run_id: str,
    session: Path,
    events_file: Path,
    outcome: StepOutcome,
    opts: OfflineRunOptions,
    classification: tuple[str, str, dict[str, Any], str],
) -> OfflineRunOutcome:
    block_kind, response_shape, decision, summary = classification
    updated_events = read_logical_history(str(events_file)) if events_file.exists() else []
    lineage = message_lineage(updated_events)
    packet = BlockPacket(
        block_id=outcome.command_decision_id or f"blk_{uuid4().hex[:12]}",
        run_id=run_id,
        head_id=str(lineage[-1]["id"]) if lineage else None,
        block_kind=block_kind,
        response_shape=response_shape,
        summary=summary,
        decision=decision,
        context=_transcript_tail(read_text_preserve_newlines(session)),
        session_path=str(session),
    )
    write_block_record(events_file, packet)
    sink = emit_block_notification(packet, sink_path=opts.sink_path, emit_stdout=opts.emit_stdout)
    return OfflineRunOutcome(
        run_id=run_id, status="blocked", turns_executed=outcome.turns_executed,
        step_outcome=outcome, block=packet, sink_path=sink,
    )


def run_offline(
    *,
    session_path: Path,
    events_path: Path,
    options: OfflineRunOptions | None = None,
) -> OfflineRunOutcome:
    """Drive step_bounded in offline mode, persisting Layer-3 blocks to history and local sink."""
    opts = options or OfflineRunOptions()
    if opts.max_turns < 1:
        raise ValueError("max_turns must be a positive integer")
    session, events_file = session_path.resolve(), events_path.resolve()
    run_id = opts.run_id or f"offline_{uuid4().hex[:12]}"

    with journal_write_lock(session):
        _ensure_session_unblocked(events_file, session)
        before = read_text_preserve_newlines(session)
        outcome = step_bounded(
            max_turns=opts.max_turns,
            offline=True,
            pause_on_grant_denial=True,
            session_path=str(session),
            session_text=before,
            generate=opts.generate,
            is_cancelled=opts.is_cancelled,
            stream_stdout_enabled=False,
            on_projection_delta=lambda _delta: None,
        )
        if outcome.rendered_text:
            _append_transcript(session, before, outcome.rendered_text)

        classification = classify_layer3_block(outcome)
        if classification is not None:
            return _record_and_emit_block(
                run_id=run_id, session=session, events_file=events_file,
                outcome=outcome, opts=opts, classification=classification,
            )

        status = _map_non_block_status(outcome)
        write_run_record(
            str(events_file),
            run_id=run_id,
            status="succeeded" if status == "quiescent" else status,
            workdir=str(Path.cwd()),
            detail=str(outcome.error) if outcome.error is not None else status,
        )
        return OfflineRunOutcome(
            run_id=run_id, status=status, turns_executed=outcome.turns_executed, step_outcome=outcome,
        )


def _format_reply_body(packet: BlockPacket, reply: str) -> str:
    cleaned = reply.strip()
    if not cleaned:
        raise ValueError("resume reply must not be empty")
    if packet.response_shape == "allow_deny":
        if cleaned not in {"allow", "deny"}:
            raise ValueError(f"block {packet.block_id} requires 'allow' or 'deny', got {cleaned!r}")
        decision_id = packet.decision.get("command_decision_id")
        if cleaned == "allow":
            return f"Operator decision for request {decision_id}: allow.\n/decision allow {decision_id}"
        return f"Operator decision for request {decision_id}: deny. Stop the current plan."
    return cleaned


def _deliver_resolution(
    *,
    session: Path,
    events_file: Path,
    events: list[dict[str, Any]],
    packet: BlockPacket,
    reply: str,
) -> None:
    reply_body = _format_reply_body(packet, reply)
    with journal_write_lock(session):
        if not session.exists():
            session.parent.mkdir(parents=True, exist_ok=True)
            session.write_text(project_transcript(events, head_id=packet.head_id), encoding="utf-8", newline="\n")
        before = read_text_preserve_newlines(session)
        _append_transcript(session, before, render_transcript([{"role": "user", "content": reply_body}], spaced=True))
        write_block_resolution_record(
            events_file, run_id=packet.run_id, block_id=packet.block_id,
            answer=reply.strip(), head_id=packet.head_id,
        )
        write_run_record(
            str(events_file), run_id=packet.run_id, status="running",
            workdir=str(Path.cwd()), detail=f"resumed {packet.block_id}",
        )


def resume_offline(
    *,
    events_path: Path,
    reply: str,
    block_id: str | None = None,
    session_path: Path | None = None,
    options: OfflineRunOptions | None = None,
) -> OfflineRunOutcome:
    """Reconstruct a blocked run from durable history, deliver the reply, and continue stepping."""
    events_file = events_path.resolve()
    events = read_logical_history(str(events_file))
    packet, is_resolved = find_block_record(events, block_id)
    if is_resolved:
        raise ValueError(f"offline block {packet.block_id} is already resolved")
    session = (session_path or Path(packet.session_path)).resolve()
    _deliver_resolution(session=session, events_file=events_file, events=events, packet=packet, reply=reply)
    base = options or OfflineRunOptions()
    resumed_opts = OfflineRunOptions(
        max_turns=base.max_turns, sink_path=base.sink_path, emit_stdout=base.emit_stdout,
        run_id=packet.run_id, generate=base.generate, is_cancelled=base.is_cancelled,
    )
    return run_offline(session_path=session, events_path=events_file, options=resumed_opts)


def _build_offline_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="toas offline")
    sub = parser.add_subparsers(dest="action", required=True)

    run_p = sub.add_parser("run", help="run bounded offline steps until quiescent or Layer-3 block")
    run_p.add_argument("--max-turns", type=int, default=_DEFAULT_MAX_TURNS)
    run_p.add_argument("--session", type=Path, help="working transcript path")
    run_p.add_argument("--sink", type=Path, help="local JSON file or directory for block notifications")
    run_p.add_argument("--quiet", action="store_true", help="suppress stdout notifications")

    res_p = sub.add_parser("resume", help="deliver a reply for a blocked run and continue stepping")
    res_p.add_argument("block_id", nargs="?", help="block ID to resume (defaults to latest pending)")
    res_p.add_argument("--reply", required=True, help="operator decision (allow/deny or free text)")
    res_p.add_argument("--max-turns", type=int, default=_DEFAULT_MAX_TURNS)
    res_p.add_argument("--session", type=Path, help="override working transcript path")
    res_p.add_argument("--sink", type=Path, help="local JSON file or directory for subsequent blocks")
    res_p.add_argument("--quiet", action="store_true", help="suppress stdout notifications")

    sub.add_parser("status", help="show pending offline blocks from durable history")
    return parser


def _finish_cli_outcome(outcome: OfflineRunOutcome, *, quiet: bool) -> None:
    if outcome.status == "blocked":
        raise SystemExit(2)
    if outcome.status in {"error", "generation_error", "interrupted"}:
        raise SystemExit(str(outcome.step_outcome.error or outcome.status))
    if not quiet:
        print(f"{outcome.run_id}: {outcome.status} ({outcome.turns_executed} turn(s))")


def run_cli_offline(argv: list[str]) -> None:
    """Thin CLI entrypoint for `toas offline [run|resume|status]`."""
    args = _build_offline_parser().parse_args(argv)
    events = resolve_events_path()
    try:
        if args.action == "status":
            pending = list_pending_blocks(read_logical_history(str(events))) if events.exists() else []
            if not pending:
                print("no pending blocks")
                return
            print(json.dumps([p.notification_payload() for p in pending], ensure_ascii=False, indent=2, sort_keys=True))
            return
        if args.action == "run":
            session = args.session or resolve_session_path(read_log(str(events)))
            opts = OfflineRunOptions(max_turns=args.max_turns, sink_path=args.sink, emit_stdout=not args.quiet)
            _finish_cli_outcome(run_offline(session_path=session, events_path=events, options=opts), quiet=args.quiet)
            return
        opts = OfflineRunOptions(max_turns=args.max_turns, sink_path=args.sink, emit_stdout=not args.quiet)
        outcome = resume_offline(
            events_path=events,
            reply=args.reply,
            block_id=args.block_id,
            session_path=args.session,
            options=opts,
        )
        _finish_cli_outcome(outcome, quiet=args.quiet)
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
