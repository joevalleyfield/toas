"""Offline Layer-3 block-and-resume runner built on step_bounded and durable history."""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal, Protocol, TextIO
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

_CONTEXT_TURNS, _CONTEXT_CHAR_LIMIT = 3, 500
_DEFAULT_MAX_TURNS, _DEFAULT_NOTIFY_TIMEOUT_S, _NOTIFY_DETAIL_LIMIT = 8, 10.0, 200
OfflineStatus = Literal["quiescent", "blocked", "turn_limit", "error", "generation_error", "interrupted"]


@dataclass(frozen=True)
class NotificationOutcome:
    """Result of dispatching a block notification through a pluggable hook."""
    ok: bool
    channel: str
    detail: str = ""
    returncode: int | None = None


class NotificationSink(Protocol):
    """Protocol for pluggable out-of-band block notification sinks."""
    def __call__(self, packet: BlockPacket, payload_json: str) -> NotificationOutcome: ...


@dataclass(frozen=True)
class CommandNotificationSink:
    """Runs an external shell command with serialized block JSON on stdin."""
    command: str
    timeout_s: float = _DEFAULT_NOTIFY_TIMEOUT_S

    def __post_init__(self) -> None:
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ValueError("notify_timeout_s must be a positive number")

    def __call__(self, packet: BlockPacket, payload_json: str) -> NotificationOutcome:
        del packet
        try:
            proc = subprocess.run(
                self.command, shell=True, input=payload_json, text=True, encoding="utf-8",
                errors="replace", capture_output=True, timeout=self.timeout_s, check=False,
            )
        except subprocess.TimeoutExpired:
            return NotificationOutcome(False, "notify_cmd", f"timed out after {self.timeout_s:g}s")
        if proc.returncode == 0:
            return NotificationOutcome(True, "notify_cmd", proc.stdout.strip()[:_NOTIFY_DETAIL_LIMIT], 0)
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:_NOTIFY_DETAIL_LIMIT]
        return NotificationOutcome(False, "notify_cmd", detail, proc.returncode)


@dataclass(frozen=True)
class OfflineRunOptions:
    """Execution, expiry, and notification options for an offline runner invocation."""
    max_turns: int = _DEFAULT_MAX_TURNS
    sink_path: Path | None = None
    emit_stdout: bool = True
    run_id: str | None = None
    generate: Callable[[list[dict]], dict] | None = None
    is_cancelled: Callable[[], bool] | None = None
    notify_sink: NotificationSink | None = None
    notify_cmd: str | None = None
    expire_after_s: float | None = None
    clock: Callable[[], float] | None = None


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
    expires_at: float | None = None

    def to_payload(self) -> dict[str, Any]:
        data = asdict(self)
        data["context"] = list(self.context)
        if self.expires_at is None:
            data.pop("expires_at", None)
        return data

    def notification_payload(self, *, now: float | None = None) -> dict[str, Any]:
        payload = self.to_payload()
        expired = is_block_expired(self, now=now)
        payload["state"] = "expired" if expired else "pending"
        reply_spec = "<allow|deny>" if self.response_shape == "allow_deny" else '"<reply>"'
        payload["resume_hint"] = f"toas offline resume {self.block_id} --reply {reply_spec}{' --force' if expired else ''}"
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
    notification: NotificationOutcome | None = None


def is_block_expired(packet: BlockPacket, *, now: float | None = None) -> bool:
    """Return True when the block carries an expires_at timestamp at or before now."""
    return packet.expires_at is not None and (time.time() if now is None else now) >= packet.expires_at


def classify_layer3_block(outcome: StepOutcome) -> tuple[str, str, dict[str, Any], str] | None:
    """Return (block_kind, response_shape, decision, summary) for Layer-3 blocks only."""
    error = outcome.error
    if isinstance(error, StepError) and error.recoverable:
        return None
    error_kind = error.kind if isinstance(error, StepError) else None
    if outcome.stop_reason == "blocked" or outcome.grant_denial is not None or outcome.command_decision_id is not None or error_kind == "grant_denial":
        decision: dict[str, Any] = {}
        if outcome.grant_denial is not None:
            decision["grant_denial"] = dict(outcome.grant_denial)
            summary = f"Permission gate blocked `{' '.join(outcome.grant_denial.get('argv', ()))}` ({outcome.grant_denial.get('source', 'policy')})"
        else:
            summary = str(outcome.error or "Permission gate blocked operation").splitlines()[0]
        if outcome.command_decision_id is not None:
            decision["command_decision_id"] = outcome.command_decision_id
        if error is not None:
            decision["error"] = str(error)
        return "permission", ("allow_deny" if outcome.command_decision_id else "free_text"), decision, summary
    if error_kind == "authorization":
        message = str(error)
        return "authorization", "free_text", {"error": message, "error_kind": "authorization"}, message.splitlines()[0]
    return None


def write_block_record(events_path: str | Path, packet: BlockPacket) -> dict[str, Any]:
    """Append a durable Layer-3 block control record and mark the run blocked."""
    record = {"kind": "block", "payload": packet.to_payload()}
    append_nodes(str(events_path), [record])
    write_run_record(str(events_path), run_id=packet.run_id, status="blocked", workdir=str(Path.cwd()), detail=f"{packet.block_id}: {packet.summary}")
    return record


def write_block_notification_record(events_path: str | Path, *, packet: BlockPacket, outcome: NotificationOutcome) -> dict[str, Any]:
    """Append a durable block_notification control record for an external hook attempt."""
    payload = {"run_id": packet.run_id, "block_id": packet.block_id, "ok": outcome.ok, "channel": outcome.channel, "detail": outcome.detail, "returncode": outcome.returncode}
    record = {"kind": "block_notification", "related_to": packet.block_id, "payload": payload}
    append_nodes(str(events_path), [record])
    return record


def write_block_resolution_record(
    events_path: str | Path, *, run_id: str, block_id: str, answer: str,
    head_id: str | None = None, forced: bool = False,
) -> dict[str, Any]:
    """Append a durable block_resolution control record linked to block_id."""
    payload: dict[str, Any] = {"run_id": run_id, "block_id": block_id, "answer": answer}
    if head_id is not None:
        payload["head_id"] = head_id
    if forced:
        payload["forced"] = True
    record = {"kind": "block_resolution", "related_to": block_id, "payload": payload}
    append_nodes(str(events_path), [record])
    return record


def _packet_from_record(record: dict[str, Any]) -> BlockPacket | None:
    payload = record.get("payload")
    if record.get("kind") != "block" or not isinstance(payload, dict):
        return None
    if not all(isinstance(payload.get(k), str) and payload[k] for k in ("block_id", "run_id", "block_kind", "response_shape", "summary", "session_path")):
        return None
    context = tuple({"role": str(item["role"]), "content": str(item["content"])} for item in (payload.get("context") or []) if isinstance(item, dict) and "role" in item and "content" in item)
    raw_exp = payload.get("expires_at")
    expires_at = float(raw_exp) if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool) else None
    return BlockPacket(
        block_id=payload["block_id"], run_id=payload["run_id"], head_id=payload.get("head_id"),
        block_kind=payload["block_kind"], response_shape=payload["response_shape"],
        summary=payload["summary"], decision=dict(payload.get("decision") or {}),
        context=context, session_path=payload["session_path"], expires_at=expires_at,
    )


def _resolved_block_ids(events: list[dict[str, Any]]) -> set[str]:
    resolved: set[str] = set()
    for record in events:
        if record.get("kind") != "block_resolution":
            continue
        if isinstance(record.get("related_to"), str) and record["related_to"]:
            resolved.add(record["related_to"])
        payload = record.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("block_id"), str):
            resolved.add(payload["block_id"])
    return resolved


def list_pending_blocks(events: list[dict[str, Any]]) -> list[BlockPacket]:
    """Return unresolved Layer-3 block packets in durable append order."""
    resolved = _resolved_block_ids(events)
    return [packet for record in events if (packet := _packet_from_record(record)) is not None and packet.block_id not in resolved]


def find_block_record(events: list[dict[str, Any]], block_id: str | None = None) -> tuple[BlockPacket, bool]:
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


def _render_notification(packet: BlockPacket, *, now: float | None = None) -> str:
    return json.dumps(packet.notification_payload(now=now), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def emit_block_notification(
    packet: BlockPacket, *, sink_path: Path | None = None, emit_stdout: bool = True,
    stream: TextIO | None = None, now: float | None = None,
) -> str | None:
    """Emit a compact, actionable JSON block notification to stdout and/or a local file."""
    rendered = _render_notification(packet, now=now)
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


def dispatch_block_notification(packet: BlockPacket, *, notify_sink: NotificationSink, now: float | None = None) -> NotificationOutcome:
    """Invoke a pluggable notification sink safely without propagating exceptions."""
    try:
        return notify_sink(packet, _render_notification(packet, now=now))
    except Exception as exc:  # noqa: BLE001
        return NotificationOutcome(False, "notify_sink", str(exc)[:_NOTIFY_DETAIL_LIMIT])


def _transcript_tail(transcript_text: str) -> tuple[dict[str, str], ...]:
    tail: list[dict[str, str]] = []
    for turn in parse_transcript(transcript_text)[-_CONTEXT_TURNS:]:
        content = str(turn.get("content", "")).strip()
        if len(content) > _CONTEXT_CHAR_LIMIT:
            content = content[:_CONTEXT_CHAR_LIMIT] + "..."
        tail.append({"role": str(turn.get("role", "unknown")), "content": content})
    return tuple(tail)


def _append_transcript(path: Path, before: str, addition: str) -> None:
    if read_text_preserve_newlines(path) != before:
        raise ValueError("transcript changed before adoption; inspect it before continuing")
    newline = detect_newline_style(before)
    separator = "" if not before or before.endswith(newline * 2) else (newline if before.endswith(newline) else newline * 2)
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write(separator + apply_newline_style(addition, newline))


def _map_non_block_status(outcome: StepOutcome) -> OfflineStatus:
    mapping: dict[str | None, OfflineStatus] = {
        "quiescent": "quiescent", "turn_limit": "turn_limit",
        "generation_error": "generation_error", "interrupted": "interrupted",
    }
    if outcome.stop_reason in mapping:
        return mapping[outcome.stop_reason]
    return "quiescent" if outcome.completed and outcome.quiescent else "error"


def _ensure_session_unblocked(events_file: Path, session: Path, *, now: float) -> None:
    if not events_file.exists():
        return
    for pending in list_pending_blocks(read_logical_history(str(events_file))):
        if Path(pending.session_path).resolve() == session:
            if is_block_expired(pending, now=now):
                raise ValueError(f"session has expired block {pending.block_id}; resume with --force before starting a new run")
            raise ValueError(f"session is blocked on {pending.block_id}; resume it before starting a new run")


def _run_notify_hook(events_file: Path, packet: BlockPacket, opts: OfflineRunOptions, *, now: float) -> NotificationOutcome | None:
    hook = opts.notify_sink or (CommandNotificationSink(opts.notify_cmd) if opts.notify_cmd else None)
    if hook is None:
        return None
    notification = dispatch_block_notification(packet, notify_sink=hook, now=now)
    write_block_notification_record(events_file, packet=packet, outcome=notification)
    if not notification.ok:
        sys.stderr.write(f"warning: block notification ({notification.channel}) failed: {notification.detail}\n")
    return notification


def _record_and_emit_block(
    *, run_id: str, session: Path, events_file: Path, outcome: StepOutcome,
    opts: OfflineRunOptions, classification: tuple[str, str, dict[str, Any], str],
) -> OfflineRunOutcome:
    lineage = message_lineage(read_logical_history(str(events_file)) if events_file.exists() else [])
    now = (opts.clock or time.time)()
    expires_at = round(now + opts.expire_after_s, 6) if opts.expire_after_s is not None else None
    packet = BlockPacket(
        block_id=outcome.command_decision_id or f"blk_{uuid4().hex[:12]}",
        run_id=run_id, head_id=str(lineage[-1]["id"]) if lineage else None,
        block_kind=classification[0], response_shape=classification[1],
        decision=classification[2], summary=classification[3],
        context=_transcript_tail(read_text_preserve_newlines(session)),
        session_path=str(session), expires_at=expires_at,
    )
    write_block_record(events_file, packet)
    sink = emit_block_notification(packet, sink_path=opts.sink_path, emit_stdout=opts.emit_stdout, now=now)
    notification = _run_notify_hook(events_file, packet, opts, now=now)
    return OfflineRunOutcome(run_id, "blocked", outcome.turns_executed, outcome, packet, sink, notification)


def run_offline(*, session_path: Path, events_path: Path, options: OfflineRunOptions | None = None) -> OfflineRunOutcome:
    """Drive step_bounded in offline mode, persisting Layer-3 blocks to history and local sink."""
    opts = options or OfflineRunOptions()
    if opts.max_turns < 1:
        raise ValueError("max_turns must be a positive integer")
    if opts.expire_after_s is not None and (not math.isfinite(opts.expire_after_s) or opts.expire_after_s <= 0):
        raise ValueError("expire_after_s must be a positive number")
    session, events_file = session_path.resolve(), events_path.resolve()
    run_id = opts.run_id or f"offline_{uuid4().hex[:12]}"
    with journal_write_lock(session):
        _ensure_session_unblocked(events_file, session, now=(opts.clock or time.time)())
        before = read_text_preserve_newlines(session)
        outcome = step_bounded(
            max_turns=opts.max_turns, offline=True, pause_on_grant_denial=True,
            session_path=str(session), session_text=before, generate=opts.generate,
            is_cancelled=opts.is_cancelled, stream_stdout_enabled=False, on_projection_delta=lambda _delta: None,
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
            str(events_file), run_id=run_id, status="succeeded" if status == "quiescent" else status,
            workdir=str(Path.cwd()), detail=str(outcome.error) if outcome.error is not None else status,
        )
        return OfflineRunOutcome(run_id, status, outcome.turns_executed, outcome)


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
    *, session: Path, events_file: Path, events: list[dict[str, Any]],
    packet: BlockPacket, reply: str, forced: bool = False,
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
            answer=reply.strip(), head_id=packet.head_id, forced=forced,
        )
        write_run_record(str(events_file), run_id=packet.run_id, status="running", workdir=str(Path.cwd()), detail=f"resumed {packet.block_id}")


def resume_offline(
    *, events_path: Path, reply: str, block_id: str | None = None,
    session_path: Path | None = None, options: OfflineRunOptions | None = None, force: bool = False,
) -> OfflineRunOutcome:
    """Reconstruct a blocked run from durable history, deliver the reply, and continue stepping."""
    events_file = events_path.resolve()
    events = read_logical_history(str(events_file))
    packet, is_resolved = find_block_record(events, block_id)
    if is_resolved:
        raise ValueError(f"offline block {packet.block_id} is already resolved")
    base = options or OfflineRunOptions()
    expired = is_block_expired(packet, now=(base.clock or time.time)())
    if expired and not force:
        raise ValueError(f"offline block {packet.block_id} has expired; pass --force to resume anyway")
    session = (session_path or Path(packet.session_path)).resolve()
    _deliver_resolution(session=session, events_file=events_file, events=events, packet=packet, reply=reply, forced=expired and force)
    return run_offline(session_path=session, events_path=events_file, options=replace(base, run_id=packet.run_id))


def _add_run_args(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument("--max-turns", type=int, default=_DEFAULT_MAX_TURNS)
    subparser.add_argument("--session", type=Path, help="working transcript path")
    subparser.add_argument("--sink", type=Path, help="local JSON file or directory for block notifications")
    subparser.add_argument("--notify-cmd", help="external command receiving block JSON on stdin")
    subparser.add_argument("--notify-timeout", type=float, default=_DEFAULT_NOTIFY_TIMEOUT_S)
    subparser.add_argument("--expire-after", type=float, help="block expiry window in seconds")
    subparser.add_argument("--quiet", action="store_true", help="suppress stdout notifications")


def _build_offline_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="toas offline")
    sub = parser.add_subparsers(dest="action", required=True)
    _add_run_args(sub.add_parser("run", help="run bounded offline steps until quiescent or Layer-3 block"))
    res_p = sub.add_parser("resume", help="deliver a reply for a blocked run and continue stepping")
    res_p.add_argument("block_id", nargs="?", help="block ID to resume (defaults to latest pending)")
    res_p.add_argument("--reply", required=True, help="operator decision (allow/deny or free text)")
    res_p.add_argument("--force", action="store_true", help="resume even if the block has expired")
    _add_run_args(res_p)
    sub.add_parser("status", help="show pending and expired offline blocks from durable history")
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
            now = time.time()
            print(json.dumps([p.notification_payload(now=now) for p in pending], ensure_ascii=False, indent=2, sort_keys=True))
            return
        sink = CommandNotificationSink(args.notify_cmd, timeout_s=args.notify_timeout) if args.notify_cmd else None
        opts = OfflineRunOptions(
            max_turns=args.max_turns, sink_path=args.sink, emit_stdout=not args.quiet,
            notify_sink=sink, expire_after_s=args.expire_after,
        )
        if args.action == "run":
            session = args.session or resolve_session_path(read_log(str(events)))
            _finish_cli_outcome(run_offline(session_path=session, events_path=events, options=opts), quiet=args.quiet)
            return
        outcome = resume_offline(
            events_path=events, reply=args.reply, block_id=args.block_id,
            session_path=args.session, options=opts, force=args.force,
        )
        _finish_cli_outcome(outcome, quiet=args.quiet)
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
