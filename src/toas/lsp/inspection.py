"""Read-only turn inspection over the editor shadow and one logical journal snapshot."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import format_short_message_id
from ..graph_hot_log import HotLogReader
from ..graph_message_edges import message_event_map
from ..runtime.control_plane import normalize_surface_path
from ..runtime.intention_outline import _scan_turn_header_lines
from ..runtime.lineage_alignment import PrefixIndex, path_evidence
from ..runtime.markdown_fence import sized_backtick_fence
from ..runtime.recorded_reasoning import calls_by_message, recorded_model, retained_reasoning
from ..runtime.request_ops import resolve_events_path
from ..runtime.run_recovery import answer_projections, edited_answer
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
    run_ids: tuple[str, ...] = ()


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


@dataclass(frozen=True)
class _Inspection:
    events: list[dict]
    index: PrefixIndex
    short_ids: dict[str, str]
    calls: dict[str, list[dict]]
    statuses: dict[str, str]
    projections: dict[str, list[tuple[str, str]]]

    def turn(
        self, line: int, end: int, event: dict | None, *, run_ids: tuple[str, ...] = ()
    ) -> Turn:
        if event is None:
            return Turn(line, end, None, "", None, run_ids)
        mid = event["id"]
        matching = self.calls.get(mid, [])
        call = matching[0] if event["role"] == "assistant" and len(matching) == 1 else None
        label = _label(event, self.short_ids[mid], call, self.statuses.get(mid))
        if run_ids:
            label = f"candidate · earlier submission · {label}"
        return Turn(line, end, event, label, call, run_ids)

    def durable_turns(
        self, text: str, turns: list[dict], headers: list[int], ends: list[int]
    ) -> list[Turn]:
        visible = self.index.visible(turns)
        result = [
            self.turn(line, end, event)
            for line, end, event in zip(headers, ends, visible, strict=False)
        ]
        position = next(
            (i for i in range(len(visible), len(turns)) if turns[i]["role"] == "assistant"), None
        )
        # An aligned prompt followed by an unmatched answer is an answer edit.
        if (
            position is None
            or position == len(visible)
            or position >= len(headers)
            or not self.projections
        ):
            return result
        lines = text.splitlines()
        blocks = [
            "\n".join(lines[start:end]).rstrip("\n")
            for start, end in zip(headers, ends, strict=True)
        ]
        candidate = edited_answer(
            self.index, self.projections, turns[: position + 1], blocks, position=position
        )
        if candidate:
            result.append(
                self.turn(
                    headers[position], ends[position], candidate.event, run_ids=candidate.run_ids
                )
            )
        return result


def _short_ids(events: list[dict]) -> dict[str, str]:
    # Only adjacent sorted IDs can share the longest prefix with a given ID.
    ids = sorted({item["id"] for item in events if isinstance(item.get("id"), str)})
    return {
        mid: format_short_message_id(mid, ids[max(0, i - 1) : i + 2]) for i, mid in enumerate(ids)
    }


@dataclass(frozen=True)
class _TurnsCacheEntry:
    inspection: _Inspection
    full_text: str
    durable_turns: list[Turn]


_HOT_LOG = HotLogReader()
_TURNS_CACHE: dict[Path, _TurnsCacheEntry] = {}


def _layer_pending(
    text: str, durable: list[Turn], pending: PendingDecorations | None
) -> list[Turn]:
    if pending is None or not pending.markers:
        return durable
    turns = parse_transcript_document(text).main_turns
    headers = [line - 1 for line in _scan_turn_header_lines(text)]
    ends = [*headers[1:], len(text.splitlines())]
    n = len(durable) - sum(bool(turn.run_ids) for turn in durable)
    return [*durable, *_pending_turns(turns[n:], headers[n:], ends[n:], pending)]


def _inspection_turns(
    text: str, session_path: Path, workdir: Path, pending: PendingDecorations | None
) -> list[Turn]:
    """Inspect the aligned prefix and any separate recorded answer candidate."""
    if pending and (region := find_run_region(text, pending.run_id)):
        text = "".join(text.splitlines(keepends=True)[: region[0]])
        if not text.startswith(pending.submitted):
            pending = None
    else:
        pending = None
    events_path = resolve_events_path(workdir)
    try:
        events = _HOT_LOG.read(events_path)
        cached = _TURNS_CACHE.get(session_path)
        if cached is not None and cached.inspection.events is events and cached.full_text == text:
            return _layer_pending(text, cached.durable_turns, pending)
        turns = parse_transcript_document(text).main_turns
    except (ValueError, OSError):
        return []
    headers = [line - 1 for line in _scan_turn_header_lines(text)]
    ends = [*headers[1:], len(text.splitlines())]
    if cached is not None and cached.inspection.events is events:
        inspection = cached.inspection
    else:
        evidence = path_evidence(events, session_path=session_path, workdir=workdir)
        inspection = _Inspection(
            events,
            PrefixIndex(message_event_map(events), evidence),
            _short_ids(events),
            calls_by_message(events),
            _tool_statuses(events),
            answer_projections(events, normalize_surface_path(workdir, session_path)),
        )
    durable = inspection.durable_turns(text, turns, headers, ends)
    _TURNS_CACHE[session_path] = _TurnsCacheEntry(
        inspection=inspection,
        full_text=text,
        durable_turns=durable,
    )
    return _layer_pending(text, durable, pending)


def _hover(turn: Turn) -> dict[str, Any]:
    event = turn.event
    if event is None:
        body = "Ambiguous answer · text match only\n" + "\n".join(
            f"toas recover {run_id}" for run_id in turn.run_ids
        )
        return {"contents": {"kind": "plaintext", "value": body}}
    prov = event.get("provenance", {})
    source = prov.get("source", "unknown")
    if source == "user_correction" and isinstance(prov.get("corrects"), str):
        source += f" (corrects {prov['corrects']})"
    body = f"{event['role']} · {turn.label}\nProvenance: {source}\nMessage: {event['id']}\nParent: {event.get('parent')}"
    if turn.run_ids:
        body += (
            f"\nText match only. Inspect the earlier submission with toas recover {turn.run_ids[0]}"
        )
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
        if turn.label and start <= (turn.line, column) < end:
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
            active_run_id=pending.run_id if pending else None,
        )
    turns = _inspection_turns(doc.text, path, workdir, pending)
    if method == "textDocument/inlayHint":
        return _hints(doc.text, turns, params["range"])
    line = params["position"]["line"]
    return next(
        (
            _hover(turn)
            for turn in turns
            if (turn.event is not None or turn.run_ids) and turn.line <= line < turn.end
        ),
        None,
    )
