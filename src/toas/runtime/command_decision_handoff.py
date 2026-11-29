"""Adopt an offline pause and its reply into the working transcript."""

import re
from math import isfinite
from pathlib import Path
from time import monotonic, sleep
from typing import Literal

from ..decision_messages import DecisionMessage, DecisionTransport
from ..graph import journal_write_lock
from ..operator_api import StepOutcome, publish_command_decision, step_bounded
from ..transcript import parse_transcript, render_transcript
from .rendering_edges import apply_newline_style, detect_newline_style
from .session_file_edges import read_text_preserve_newlines


def _pause_marker(decision_id: str) -> str:
    return f"<!-- toas-command-decision: {decision_id} -->"


def _append(path: Path, before: str, addition: str) -> None:
    if read_text_preserve_newlines(path) != before:
        raise ValueError("transcript changed before adoption; inspect it before continuing")
    newline = detect_newline_style(before)
    separator = "" if not before or before.endswith(newline * 2) else (
        newline if before.endswith(newline) else newline * 2
    )
    with path.open("a", encoding="utf-8", newline="") as transcript:
        transcript.write(separator + apply_newline_style(addition, newline))


def start_command_decision(*, session: Path, max_turns: int) -> StepOutcome:
    """Run bounded steps and adopt their visible results before returning a pause."""
    session = session.resolve()
    with journal_write_lock(session):
        before = read_text_preserve_newlines(session)
        turns = parse_transcript(before)
        if turns and _pause_marker_from_turn(turns[-1]):
            raise ValueError("transcript is awaiting a command decision; publish or adopt its reply")
        outcome = step_bounded(
            max_turns=max_turns,
            offline=True,
            pause_on_grant_denial=True,
            session_path=str(session),
            session_text=before,
            stream_stdout_enabled=False,
            on_projection_delta=lambda _delta: None,
        )
        if outcome.rendered_text:
            addition = outcome.rendered_text
            if outcome.command_decision_id is not None:
                addition = addition.rstrip() + "\n\n" + _pause_marker(outcome.command_decision_id) + "\n"
            _append(session, before, addition)
        return outcome


def _pause_marker_from_turn(turn: dict) -> str:
    marker = turn["content"].rsplit("\n", 1)[-1]
    if turn["role"] == "user" and re.fullmatch(r"<!-- toas-command-decision: [\w-]+ -->", marker):
        return marker
    return ""


def _at_pause(turns: list[dict], decision_id: str) -> bool:
    return (
        bool(turns)
        and _pause_marker_from_turn(turns[-1]) == _pause_marker(decision_id)
    )


def publish_transcript_decision(
    *, session: Path, events: Path, decision_id: str, transport: DecisionTransport,
) -> DecisionMessage:
    """Publish only after the working transcript contains the current pause."""
    if not _at_pause(parse_transcript(read_text_preserve_newlines(session)), decision_id):
        raise ValueError(f"transcript is not awaiting command decision {decision_id}")
    return publish_command_decision(events_path=events, decision_id=decision_id, transport=transport)


def adopt_decision_reply(
    *, session: Path, decision_id: str, transport: DecisionTransport,
) -> Literal["pending", "adopted", "already adopted"]:
    """Append the selected deny as ordinary user text without launching an operation."""
    session = session.resolve()
    body = f"Operator decision for request {decision_id}: deny. Stop the current plan."
    with journal_write_lock(session):
        before = read_text_preserve_newlines(session)
        turns = parse_transcript(before)
        if any(turn["role"] == "user" and turn["content"] == body for turn in turns):
            return "already adopted"
        if not _at_pause(turns, decision_id):
            raise ValueError(f"transcript is not awaiting command decision {decision_id}")
        choice = transport.poll(decision_id)
        if choice is None:
            return "pending"
        if choice != "deny":
            raise ValueError(f"cannot adopt {choice!r} for {decision_id}; take over in the transcript")
        _append(session, before, render_transcript([{"role": "user", "content": body}], spaced=True))
    return "adopted"


def wait_for_decision_reply(
    *,
    session: Path,
    decision_id: str,
    transport: DecisionTransport,
    poll_interval: float,
    timeout: float | None,
) -> Literal["adopted", "already adopted", "timed out"]:
    """Wait for a reply on an existing pause and adopt it for operator takeover."""
    if not isfinite(poll_interval) or poll_interval <= 0:
        raise ValueError("poll interval must be a finite positive number")
    if timeout is not None and (not isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be a finite positive number")
    deadline = monotonic() + timeout if timeout is not None else None
    while True:
        outcome = adopt_decision_reply(session=session, decision_id=decision_id, transport=transport)
        if outcome != "pending":
            return outcome
        if deadline is None:
            sleep(poll_interval)
        else:
            remaining = deadline - monotonic()
            if remaining > 0:
                sleep(min(poll_interval, remaining))
            if monotonic() >= deadline:
                return "timed out"
