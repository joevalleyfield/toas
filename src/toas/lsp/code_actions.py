"""LSP `textDocument/codeAction` builder for document commands and in-place view changes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import read_log
from ..runtime.policy_edges import load_operator_config_for_workdir
from ..runtime.session_handoff import find_handoff, recorded_predecessor
from ..runtime.session_rotation import continuation_blocker
from ..runtime.staged_call_views import (
    flip_turn_at_index,
    flip_views_for_turn,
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
    end_idx = body_end - 1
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
                                "start": {"line": body_start - 1, "character": 0},
                                "end": {
                                    "line": end_idx,
                                    "character": len(doc.lines[end_idx].encode("utf-16-le")) // 2,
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
    body_range: tuple[int, int],
    turn_idx: int,
    events_path: Path | None,
) -> list[dict[str, Any]]:
    raw = str(turns[turn_idx]["content"])
    views = flip_views_for_turn(turns, turn_idx)
    if not views:
        return []
    events = (
        read_log(str(events_path)) if (events_path is not None and events_path.exists()) else []
    )

    workdir = resolve_workdir_for_session(uri_to_path(doc.uri))
    session = load_operator_config_for_workdir(workdir, events=events).session

    def _render_staged(view: str) -> tuple[str, str | None, str]:
        res = flip_turn_at_index(turns, turn_idx, target_view=view, events=events, session=session)
        return res.view, res.previous_view, res.content

    return _collect_flip_actions(
        doc, body_range=body_range, raw=raw, views=views, render_view=_render_staged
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
        document = parse_transcript_document(text)
    except ValueError:
        return [step_here, step]
    turns = document.main_turns
    turn_idx = document.main_turn_at(clamped_line_0)
    flip_actions = []
    if turn_idx is not None:
        try:
            flip_actions = _flip_actions_for_turn(
                _DocContext(uri=uri, version=version, lines=lines),
                turns=turns,
                body_range=document.editable_body_range(lines, turn_idx),
                turn_idx=turn_idx,
                events_path=events_path,
            )
        except ValueError:
            # Keep step actions available when this turn cannot be safely rewritten.
            flip_actions = []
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
