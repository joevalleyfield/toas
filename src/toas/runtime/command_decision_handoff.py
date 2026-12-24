"""Adopt an offline pause and its reply into the working transcript."""

from __future__ import annotations

import os
import re
from math import isfinite
from pathlib import Path
from time import monotonic, sleep
from typing import TYPE_CHECKING, Any, Literal

from ..decision_messages import DecisionMessage, DecisionTransport
from ..graph import journal_write_lock
from ..operator_api import StepOutcome, publish_command_decision, step_bounded
from ..transcript import parse_transcript, render_transcript
from .executable_grants import ExecutableGrantPolicy, ExecutionRequest
from .operator_command_registry import OperatorCommandDescriptor
from .rendering_edges import apply_newline_style, detect_newline_style
from .session_file_edges import read_text_preserve_newlines
from .step_options import StepRunOptions, StepTargetOptions, StreamCallbacks, StreamOptions

if TYPE_CHECKING:
    from .operator_command_context import OperatorCommandContext

_DECISION_USAGE = "usage: /decision allow <id>"


def _pause_marker(decision_id: str) -> str:
    return f"<!-- toas-command-decision: {decision_id} -->"


def _append(path: Path, before: str, addition: str) -> None:
    if read_text_preserve_newlines(path) != before:
        raise ValueError("transcript changed before adoption; inspect it before continuing")
    newline = detect_newline_style(before)
    separator = (
        ""
        if not before or before.endswith(newline * 2)
        else (newline if before.endswith(newline) else newline * 2)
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
            raise ValueError(
                "transcript is awaiting a command decision; publish or adopt its reply"
            )
        outcome = step_bounded(
            options=StepRunOptions(
                target=StepTargetOptions(session_path=str(session), session_text=before),
                callbacks=StreamCallbacks(on_projection_delta=lambda _delta: None),
                stream=StreamOptions(stream_stdout_enabled=False),
                offline=True,
                max_turns=max_turns,
                pause_on_grant_denial=True,
            ),
        )
        if outcome.rendered_text:
            addition = outcome.rendered_text
            if outcome.command_decision_id is not None:
                addition = (
                    addition.rstrip() + "\n\n" + _pause_marker(outcome.command_decision_id) + "\n"
                )
            _append(session, before, addition)
        return outcome


def _pause_marker_from_turn(turn: dict) -> str:
    marker = turn["content"].rsplit("\n", 1)[-1]
    if turn["role"] == "user" and re.fullmatch(r"<!-- toas-command-decision: [\w-]+ -->", marker):
        return marker
    return ""


def _at_pause(turns: list[dict], decision_id: str) -> bool:
    return bool(turns) and _pause_marker_from_turn(turns[-1]) == _pause_marker(decision_id)


def publish_transcript_decision(
    *,
    session: Path,
    events: Path,
    decision_id: str,
    transport: DecisionTransport,
) -> DecisionMessage:
    """Publish only after the working transcript contains the current pause."""
    if not _at_pause(parse_transcript(read_text_preserve_newlines(session)), decision_id):
        raise ValueError(f"transcript is not awaiting command decision {decision_id}")
    return publish_command_decision(
        events_path=events, decision_id=decision_id, transport=transport
    )


def _decision_reply_bodies(decision_id: str) -> dict[str, str]:
    return {
        "deny": f"Operator decision for request {decision_id}: deny. Stop the current plan.",
        "allow": f"Operator decision for request {decision_id}: allow.\n/decision allow {decision_id}",
    }


def adopt_decision_reply(
    *,
    session: Path,
    decision_id: str,
    transport: DecisionTransport,
) -> Literal["pending", "adopted", "already adopted"]:
    """Append the selected allow or deny reply as ordinary user text without launching an operation."""
    session = session.resolve()
    bodies = _decision_reply_bodies(decision_id)
    accepted_bodies = set(bodies.values())
    with journal_write_lock(session):
        before = read_text_preserve_newlines(session)
        turns = parse_transcript(before)
        if any(turn["role"] == "user" and turn["content"] in accepted_bodies for turn in turns):
            return "already adopted"
        if not _at_pause(turns, decision_id):
            raise ValueError(f"transcript is not awaiting command decision {decision_id}")
        choice = transport.poll(decision_id)
        if choice is None:
            return "pending"
        body = bodies.get(choice)
        if body is None:
            raise ValueError(
                f"cannot adopt {choice!r} for {decision_id}; take over in the transcript"
            )
        _append(
            session, before, render_transcript([{"role": "user", "content": body}], spaced=True)
        )
    return "adopted"


def _find_recorded_command_decision(events: list[dict], decision_id: str) -> tuple[dict, dict]:
    for record in events:
        if record.get("kind") != "tool_result":
            continue
        metadata = record.get("metadata", {})
        operation = metadata.get("command_decision")
        if metadata.get("execution_id") == decision_id and isinstance(operation, dict):
            return operation, record.get("payload", {})
    raise ValueError(f"no recorded command decision: {decision_id}")


def _decision_already_applied(events: list[dict], decision_id: str) -> bool:
    return any(
        record.get("kind") == "command_request"
        and record.get("payload", {}).get("command") == "decision"
        and record.get("payload", {}).get("args") == ["allow", decision_id]
        for record in events
    )


def _one_shot_grant_policy(*, decision_id: str, payload: dict) -> ExecutableGrantPolicy:
    recorded_cwd = payload.get("grant_denial_cwd")
    if not isinstance(recorded_cwd, str) or not recorded_cwd:
        raise ValueError(f"command decision {decision_id} is missing recorded working directory")
    recorded_executable = payload.get("grant_denial_executable")
    if not isinstance(recorded_executable, str) or not recorded_executable:
        raise ValueError(f"command decision {decision_id} is missing recorded executable")
    expected_cwd = os.path.normcase(str(Path(recorded_cwd).resolve()))
    expected_executable = os.path.normcase(str(Path(recorded_executable).resolve()))
    expected_argv = tuple(payload["grant_denial"]["argv"])

    def _authorize(request: ExecutionRequest) -> bool:
        if os.path.normcase(str(request.cwd.resolve())) != expected_cwd:
            raise RuntimeError(
                f"command decision {decision_id} working directory changed since denial"
            )
        if (
            request.resolved_executable is None
            or os.path.normcase(str(Path(request.resolved_executable).resolve()))
            != expected_executable
        ):
            raise RuntimeError(f"command decision {decision_id} executable changed since denial")
        return request.tool_name == "exec" and request.argv == expected_argv

    return ExecutableGrantPolicy(default=False, payload_hook=_authorize)


def handle_decision_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> list[dict]:
    """Execute one previously blocked assistant shell operation after explicit approval."""
    if len(args) != 2 or args[0] != "allow" or not args[1].strip():
        raise ValueError(_DECISION_USAGE)
    decision_id = args[1].strip()
    operation, payload = _find_recorded_command_decision(context.events, decision_id)
    if _decision_already_applied(context.events, decision_id):
        raise ValueError(f"command decision {decision_id} was already applied")
    one_shot_policy = _one_shot_grant_policy(decision_id=decision_id, payload=payload)
    return step_mod._execute_plan(
        [operation],
        origin_role="assistant",
        command_cwd=context.command_cwd,
        workspace_mode=context.workspace_mode,
        workspace_roots=context.workspace_roots,
        env_modifiers=step_mod.resolve_effective_env_modifiers(context.working),
        shell_allowed_commands=step_mod.resolve_effective_shell_allowed(
            context.working,
            context.config,
            context.events,
        ),
        executable_grant_policy=one_shot_policy,
        assistant_timeout_s=context.config.shell.assistant_timeout_s,
        assistant_timeout_source=(context.config_sources or {}).get(
            "shell.assistant_timeout_s", "default"
        ),
    )


def get_decision_command_descriptors() -> tuple[OperatorCommandDescriptor, ...]:
    """Return descriptors for explicit command-decision execution."""
    return (
        OperatorCommandDescriptor(
            "decision",
            "apply an approved command decision once",
            _DECISION_USAGE,
            "execution",
            handle_decision_command,
        ),
    )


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
        outcome = adopt_decision_reply(
            session=session, decision_id=decision_id, transport=transport
        )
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
