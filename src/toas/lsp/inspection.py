"""Read-only turn inspection over the editor shadow and one logical journal snapshot."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import format_short_message_id, read_logical_history
from ..runtime.intention_outline import _scan_turn_header_lines
from ..runtime.lineage_alignment import aligned_prefix
from ..runtime.markdown_fence import sized_backtick_fence
from ..runtime.recorded_reasoning import calls_by_message, recorded_model, retained_reasoning
from ..runtime.request_ops import resolve_events_path
from ..runtime.turn_telemetry import parse_turn_stamp
from ..transcript import parse_transcript_document
from .code_actions import build_code_actions
from .documents import DocumentState, build_document_symbols, find_run_region
from .framing import uri_to_path
from .host_bridge import resolve_workdir_for_session
from .progress import display_model


@dataclass(frozen=True)
class PendingDecorations:
    run_id: str
    submitted: str
    markers: list[dict]


@dataclass(frozen=True)
class Turn:
    line: int
    end: int
    event: dict | None
    label: str
    call: dict | None


def _stamp_label(marker: str, *, status: str | None = None) -> str:
    stamp = parse_turn_stamp(marker)
    if status is not None:
        stamp["status"] = status
    fields = ("id", "status", "duration", "tokens")
    return " ".join(
        stamp[key] for key in fields if re.fullmatch(r"[\w. +\-]{1,32}", stamp.get(key, ""))
    )


def _pending_turns(
    turns: list[dict], headers: list[int], ends: list[int], pending: PendingDecorations
) -> list[Turn]:
    # Stream markers have no committed identity. Match only unique inputs in the
    # exact submitted prefix, and never expose predicted message IDs as facts.
    result = []
    for marker in pending.markers:
        content = marker.get("content")
        raw = marker.get("marker")
        if not isinstance(raw, str) or marker.get("role") != "user":
            continue
        matches = [
            i
            for i, turn in enumerate(turns)
            if turn["role"] == "user" and turn["content"] == content
        ]
        if len(matches) == 1 and (label := _stamp_label(raw)):
            index = matches[0]
            result.append(Turn(headers[index], ends[index], None, label, None))
    return result


def _label(event: dict, short: str, call: dict | None, status: str | None) -> str:
    model = display_model(recorded_model(call)) if call is not None else None
    metadata = event.get("metadata", {})
    marker = metadata.get("marker") or metadata.get("telemetry_comment")
    stamp = _stamp_label(marker, status=status) if isinstance(marker, str) else status
    return " ".join(part for part in (short, model, stamp) if part)


def _tool_statuses(events: list[dict]) -> dict[str, str]:
    """A single message may record multiple executions or a mixed batch."""
    outcomes: dict[str, set[bool | None]] = {}
    for item in events:
        if item.get("kind") == "tool_result":
            ok = item["payload"].get("ok")
            outcomes.setdefault(item["related_to"], set()).add(ok if isinstance(ok, bool) else None)
    labels: dict[frozenset[bool | None], str] = {
        frozenset({True}): "OK",
        frozenset({False}): "ERROR",
    }
    return {mid: labels.get(frozenset(flags), "") for mid, flags in outcomes.items()}


def _durable_turns(
    events: list[dict], prefix: list[dict], headers: list[int], ends: list[int]
) -> list[Turn]:
    ids = [item["id"] for item in events if isinstance(item.get("id"), str)]
    calls = calls_by_message(events)
    statuses = _tool_statuses(events)
    result = []
    for line, end, event in zip(headers, ends, prefix, strict=False):
        mid = event["id"]
        short = format_short_message_id(mid, ids)
        matching = calls.get(mid, [])
        call = matching[0] if event["role"] == "assistant" and len(matching) == 1 else None
        result.append(Turn(line, end, event, _label(event, short, call, statuses.get(mid)), call))
    return result


@dataclass(frozen=True)
class _TurnsCacheEntry:
    events_stat: tuple[int, int] | None
    pending_key: tuple[str, int] | None
    full_text: str
    stable_prefix: str | None
    turns: list[Turn]


_EVENTS_CACHE: dict[Path, tuple[tuple[int, int], list[dict]]] = {}
_TURNS_CACHE: dict[Path, _TurnsCacheEntry] = {}


def _stat_events(events_path: Path) -> tuple[int, int] | None:
    try:
        st = events_path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _cached_logical_history(events_path: Path, stat_key: tuple[int, int] | None) -> list[dict]:
    if stat_key is None:
        return []
    cached = _EVENTS_CACHE.get(events_path)
    if cached is not None and cached[0] == stat_key:
        return cached[1]
    events = read_logical_history(str(events_path))
    _EVENTS_CACHE[events_path] = (stat_key, events)
    return events


def _stable_prefix_for_tail_typing(text: str, headers: list[int], durable_count: int) -> str | None:
    if durable_count <= 0 or durable_count >= len(headers):
        return None
    lines = text.splitlines(keepends=True)
    return "".join(lines[: headers[-1]])


def _lookup_cached_turns(
    session_path: Path,
    text: str,
    stat_key: tuple[int, int] | None,
    pending: PendingDecorations | None,
) -> list[Turn] | None:
    cached = _TURNS_CACHE.get(session_path)
    if cached is None:
        return None
    pending_key = (pending.run_id, len(pending.markers)) if pending else None
    same_state = cached.events_stat == stat_key and cached.pending_key == pending_key
    if cached.full_text == text and (same_state or (pending is not None and not pending.markers)):
        return cached.turns
    prefix = cached.stable_prefix
    if same_state and pending_key is None and prefix is not None:
        if text.startswith(prefix) and "\n## TOAS:" not in text[len(prefix) :]:
            return cached.turns
    return None


def _inspection_turns(
    text: str, session_path: Path, workdir: Path, pending: PendingDecorations | None
) -> list[Turn]:
    """Pair physical headers with contiguous, unambiguous durable turns."""
    if pending and (region := find_run_region(text, pending.run_id)):
        text = "".join(text.splitlines(keepends=True)[: region[0]])
        if not text.startswith(pending.submitted):
            pending = None
    else:
        pending = None
    events_path = resolve_events_path(workdir)
    stat_key = _stat_events(events_path)
    pending_key = (pending.run_id, len(pending.markers)) if pending else None
    cached_turns = _lookup_cached_turns(session_path, text, stat_key, pending)
    if cached_turns is not None:
        return cached_turns
    try:
        turns = parse_transcript_document(text).main_turns
        events = _cached_logical_history(events_path, stat_key)
    except (ValueError, OSError):
        return []
    headers = [line - 1 for line in _scan_turn_header_lines(text)]
    ends = [*headers[1:], len(text.splitlines())]
    prefix = aligned_prefix(events, turns, session_path=session_path, workdir=workdir)
    result = _durable_turns(events, prefix, headers, ends)
    if pending:
        result.extend(
            _pending_turns(
                turns[len(prefix) :], headers[len(prefix) :], ends[len(prefix) :], pending
            )
        )
    _TURNS_CACHE[session_path] = _TurnsCacheEntry(
        events_stat=stat_key,
        pending_key=pending_key,
        full_text=text,
        stable_prefix=(
            _stable_prefix_for_tail_typing(text, headers, len(prefix)) if not pending else None
        ),
        turns=result,
    )
    return result


def _hover(turn: Turn) -> dict[str, Any]:
    event = turn.event
    assert event is not None
    prov = event.get("provenance", {})
    source = prov.get("source", "unknown")
    if source == "user_correction" and isinstance(prov.get("corrects"), str):
        source += f" (corrects {prov['corrects']})"
    body = f"{event['role']} · {turn.label}\nProvenance: {source}\nMessage: {event['id']}\nParent: {event.get('parent')}"
    if turn.call is not None:
        body += f"\n\nReasoning\n{retained_reasoning(turn.call).body}"
    fence = sized_backtick_fence(body)
    return {"contents": {"kind": "markdown", "value": f"{fence}text\n{body}\n{fence}"}}


def _hints(text: str, turns: list[Turn], span: dict) -> list[dict]:
    lines = text.splitlines()
    start = span["start"]["line"], span["start"]["character"]
    end = span["end"]["line"], span["end"]["character"]
    hints = []
    for turn in turns:
        column = len(lines[turn.line].encode("utf-16-le")) // 2
        if start <= (turn.line, column) < end:
            hints.append(
                {
                    "position": {"line": turn.line, "character": column},
                    "label": turn.label,
                    "paddingLeft": True,
                }
            )
    return hints


def document_request(
    method: str, doc: DocumentState | None, params: dict, pending: PendingDecorations | None
) -> Any:
    if doc is None:
        return None if method == "textDocument/hover" else []
    if method == "textDocument/documentSymbol":
        return build_document_symbols(doc.text)
    path = uri_to_path(doc.uri)
    workdir = resolve_workdir_for_session(path)
    if method == "textDocument/codeAction":
        return build_code_actions(
            uri=doc.uri,
            text=doc.text,
            version=doc.version,
            cursor_line_0=int((params.get("range") or {}).get("start", {}).get("line", 0)),
            events_path=resolve_events_path(workdir),
        )
    turns = _inspection_turns(doc.text, path, workdir, pending)
    if method == "textDocument/inlayHint":
        return _hints(doc.text, turns, params["range"])
    line = params["position"]["line"]
    return next(
        (_hover(turn) for turn in turns if turn.event is not None and turn.line <= line < turn.end),
        None,
    )
