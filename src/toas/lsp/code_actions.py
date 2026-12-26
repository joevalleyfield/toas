"""LSP `textDocument/codeAction` builder for document commands and in-place view changes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import read_log
from ..runtime.disallow_frontier_views import (
    DISALLOW_VIEWS,
    flip_disallow_turn_content,
    resolve_disallow_context,
)
from ..runtime.intention_outline import _scan_turn_header_lines
from ..runtime.session_handoff import find_handoff, recorded_predecessor
from ..runtime.session_rotation import continuation_blocker
from ..runtime.staged_call_views import (
    STAGED_CALL_VIEWS,
    _turn_body_line_range,
    flip_staged_turn_content,
)
from ..transcript import parse_transcript_document
from .framing import uri_to_path
from .host_bridge import resolve_workdir_for_session
from .recovery import recovery_available


@dataclass(frozen=True)
class _DocContext:
    uri: str
    version: int
    lines: list[str]


def _turn_index_at_line(
    header_lines: list[int], total_lines: int, cursor_line_1: int
) -> int | None:
    for idx, start in enumerate(header_lines):
        end = header_lines[idx + 1] - 1 if idx + 1 < len(header_lines) else total_lines
        if start <= cursor_line_1 <= end:
            return idx
    return None


def _is_at_tail(lines: list[str], cursor_line_0: int) -> bool:
    last_nonempty = len(lines) - 1
    while last_nonempty > 0 and not lines[last_nonempty].strip():
        last_nonempty -= 1
    return cursor_line_0 >= last_nonempty


def _make_flip_action(
    doc: _DocContext,
    *,
    title: str,
    body_range: tuple[int, int],
    new_content: str,
) -> dict[str, Any]:
    body_start, body_end = body_range
    end_idx = min(len(doc.lines) - 1, body_end - 1)
    return {
        "title": title,
        "kind": "refactor.rewrite",
        "edit": {
            "documentChanges": [
                {
                    "textDocument": {"uri": doc.uri, "version": doc.version},
                    "edits": [
                        {
                            "range": {
                                "start": {"line": max(0, body_start - 1), "character": 0},
                                "end": {
                                    "line": max(0, end_idx),
                                    "character": len(doc.lines[end_idx]) if doc.lines else 0,
                                },
                            },
                            "newText": new_content.rstrip("\n"),
                        }
                    ],
                }
            ]
        },
    }


def _collect_flip_actions(
    doc: _DocContext,
    *,
    body_range: tuple[int, int],
    raw: str,
    views: tuple[str, ...],
    render_view: Any,
) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for view in ("next", *views):
        try:
            chosen, prev, content = render_view(view)
        except ValueError:
            continue
        if chosen == prev or chosen in seen or content.strip() == raw.strip():
            continue
        seen.add(chosen)
        label = (
            f"TOAS: Flip view -> {chosen} (next)"
            if view == "next"
            else f"TOAS: Flip view -> {chosen}"
        )
        actions.append(
            _make_flip_action(doc, title=label, body_range=body_range, new_content=content)
        )
    return actions


def _flip_actions_for_turn(
    doc: _DocContext,
    *,
    turns: list[dict[str, Any]],
    header_lines: list[int],
    turn_idx: int,
    events_path: Path | None,
) -> list[dict[str, Any]]:
    body_range = _turn_body_line_range(doc.lines, header_lines, turn_idx)
    raw = str(turns[turn_idx]["content"])
    disallow_ctx = resolve_disallow_context(turns, turn_idx)
    if disallow_ctx is not None:
        return _collect_flip_actions(
            doc,
            body_range=body_range,
            raw=raw,
            views=DISALLOW_VIEWS,
            render_view=lambda v: flip_disallow_turn_content(
                raw, target_view=v, context=disallow_ctx
            ),
        )
    if turns[turn_idx].get("role") != "assistant":
        return []
    events = (
        read_log(str(events_path)) if (events_path is not None and events_path.exists()) else []
    )

    def _render_staged(view: str) -> tuple[str, str | None, str]:
        res = flip_staged_turn_content(
            raw, target_view=view, working=turns, events=events, target_index=turn_idx
        )
        return res.view, res.previous_view, res.content

    return _collect_flip_actions(
        doc, body_range=body_range, raw=raw, views=STAGED_CALL_VIEWS, render_view=_render_staged
    )


def _command_action(title: str, command: str, args: list[Any]) -> dict[str, Any]:
    return {
        "title": title,
        "kind": "refactor",
        "command": {"title": title, "command": command, "arguments": args},
    }


def _rollover_action_if_compacted(
    uri: str, events_path: Path | None, turns: list[dict]
) -> list[dict[str, Any]]:
    if events_path is None or not events_path.exists():
        return []
    events = read_log(str(events_path))
    if continuation_blocker(events) is not None:
        return []
    predecessor = uri_to_path(uri)
    try:
        recorded_predecessor(
            events,
            turns,
            predecessor=predecessor,
            workdir=resolve_workdir_for_session(predecessor),
            index=find_handoff(turns)["assistant_index"],
        )
    except RuntimeError:
        return []
    return [_command_action("TOAS: Rollover to new session", "toas.continue", [uri])]


def build_code_actions(
    *,
    uri: str,
    text: str,
    version: int,
    cursor_line_0: int,
    events_path: Path | None = None,
    active_run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Build context-aware LSP CodeActions for `cursor_line_0`."""
    if active_run_id:
        return [_command_action("TOAS: Cancel run", "toas.cancel", [uri, active_run_id])]
    if recovery_available(uri, text):
        return [_command_action("TOAS: Recover completed step", "toas.recover", [uri])]
    lines = text.splitlines()
    if not lines:
        return []
    clamped_line_0 = max(0, min(len(lines) - 1, cursor_line_0))
    step_here = _command_action(
        f"TOAS: Step here (after line {clamped_line_0 + 1})", "toas.stepHere", [uri, clamped_line_0]
    )
    step = _command_action("TOAS: Step", "toas.step", [uri])
    try:
        turns = parse_transcript_document(text).main_turns
    except ValueError:
        return [step_here, step]
    header_lines = _scan_turn_header_lines(text)
    turn_idx = _turn_index_at_line(header_lines, len(lines), clamped_line_0 + 1)
    flip_actions = (
        _flip_actions_for_turn(
            _DocContext(uri=uri, version=version, lines=lines),
            turns=turns,
            header_lines=header_lines,
            turn_idx=turn_idx,
            events_path=events_path,
        )
        if (turn_idx is not None and turn_idx < len(turns))
        else []
    )
    if _is_at_tail(lines, clamped_line_0):
        ordered = [
            *_rollover_action_if_compacted(uri, events_path, turns),
            *flip_actions,
            step,
        ]
    else:
        ordered = [step_here, *flip_actions, step]
    ordered[0]["isPreferred"] = True
    return ordered
