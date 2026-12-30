"""Fold authored session environment declarations and carry them across handoffs."""

from __future__ import annotations

import os
import re
import shlex
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path

from ..shell_intent import has_turn_header_inert_directive
from ..transcript import transcript_directive_matches
from .environment_policy import EnvironmentProfile, SessionOverrides, compose_path
from .lineage_alignment import _workspace_relative_path
from .operator_command_parse import split_operator_command
from .platform_paths import msys_drive_to_windows

ENV_USAGE = "usage: /env [show | set <KEY> <VALUE> | unset <KEY> | path prepend|append <directory>]"
_ENV_LINE = re.compile(r"/env[ \t]+.*")
_PATH_ACTIONS = {"prepend", "append"}


@dataclass(frozen=True)
class ActiveEnvironment:
    sources: dict[str, tuple[str, str]]
    accepted: Counter[str]


_ACTIVE: ContextVar[ActiveEnvironment | None] = ContextVar("session_environment", default=None)


class MissingEnvironment(RuntimeError):
    """A carried declaration has lost its authorizing session or source message."""


@dataclass(frozen=True)
class EnvironmentEdit:
    action: str
    key: str
    value: str | None = None
    source: str | None = None
    turn: int = 0


def parse_edit(args: list[str]) -> EnvironmentEdit:
    match args:
        case ["path", action, directory] if action in _PATH_ACTIONS:
            if sys.platform == "win32":
                directory = msys_drive_to_windows(directory)
            if not directory or os.pathsep in directory or "\0" in directory:
                raise ValueError("expected one nonempty PATH directory")
            return EnvironmentEdit(action, "PATH", directory)
        case ["set", key, value]:
            edit = EnvironmentEdit("set", key, value)
        case ["unset", key]:
            edit = EnvironmentEdit("unset", key)
        case ["inherit", key, source]:
            edit = EnvironmentEdit("inherit", key, source=source)
        case _:
            raise ValueError(ENV_USAGE)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError("invalid env key")
    if sys.platform == "win32":
        return EnvironmentEdit(edit.action, key.upper(), edit.value, edit.source)
    return edit


def _declarations(content: str) -> Iterator[tuple[int, EnvironmentEdit]]:
    if "/env" not in content or has_turn_header_inert_directive(content):
        return
    for offset, match in transcript_directive_matches(content, _ENV_LINE):
        try:
            edit = parse_edit(split_operator_command(match[0][1:])[1:])
        except ValueError:
            continue
        yield offset, edit


def _effective_edits(
    working: list[dict], accepted: Counter[str] | None = None
) -> dict[str, list[EnvironmentEdit]]:
    active = _ACTIVE.get()
    if accepted is None and active is not None:
        accepted = active.accepted
    edits: dict[str, list[EnvironmentEdit]] = {}
    for turn, node in enumerate(working, 1):
        if node.get("role") != "user":
            continue
        declarations = _declarations(node["content"])
        if accepted is not None and node.get("metadata", {}).get("execution_requires_evidence"):
            declarations = islice(declarations, accepted[node.get("id", "")])
        for _, edit in declarations:
            edit = replace(edit, turn=turn)
            if edit.action in _PATH_ACTIONS:
                edits.setdefault("PATH", []).append(edit)
            else:
                edits[edit.key] = [
                    replace(edit, source=node.get("id")) if edit.action == "set" else edit
                ]
    return edits


def _source_bindings(events: list[dict], session: str) -> dict[str, str]:
    for event in reversed(events):
        if (
            event.get("kind") == "session_successor"
            and event["payload"]["successor_path"] == session
        ):
            return event["payload"].get("env_sources", {})
    return {}


def _accepted_requests(events: list[dict]) -> list[dict]:
    """Use only the executed prefix of a mixed turn that stopped before later declarations."""
    completed = {
        event.get("related_to")
        for event in events
        if event.get("kind") == "command_result" and event.get("payload", {}).get("ok")
    }
    return [
        event
        for event in events
        if event.get("kind") == "command_request"
        and event.get("related_to")
        and (request := event.get("payload", {})).get("command") == "env"
        and request.get("args", [])[:1] in (["set"], ["unset"], ["path"], ["inherit"])
        and request.get("id") in completed
    ]


@contextmanager
def active_session_environment(
    events: list[dict], session_path: Path | None, submitted: list[dict]
):
    """Resolve only the source declarations approved for this successor path."""
    path = _workspace_relative_path(session_path, workdir=Path.cwd()) if session_path else None
    bindings = _source_bindings(events, path) if path else {}
    values = {}
    accepted = Counter(event["related_to"] for event in _accepted_requests(events))
    if bindings:
        for node in events:
            if node.get("role") != "user" or node.get("id") not in bindings.values():
                continue
            for key, edits in _effective_edits([node], accepted).items():
                if edits[0].action == "set" and bindings.get(key) == node["id"]:
                    values[key] = (node["id"], edits[0].value or "")
    # An overlay can be adopted as a prior turn without being stepped as its
    # own frontier. Preserve that exact binding for historical continuation.
    if values:
        for node in submitted:
            if node.get("role") != "user":
                continue
            inherited = {
                edit.key: edit.source
                for _, edit in _declarations(node["content"])
                if edit.action == "inherit" and values.get(edit.key, (None,))[0] == edit.source
            }
            if inherited:
                node.setdefault("metadata", {})["env_sources"] = inherited
    token = _ACTIVE.set(ActiveEnvironment(values, accepted))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def resolve_effective_env_modifiers(working: list[dict]) -> dict[str, str | None]:
    env = SessionOverrides()
    for key, edits in _effective_edits(working).items():
        for edit in edits:
            if edit.action == "inherit":
                active = _ACTIVE.get()
                source = active.sources.get(key) if active else None
                if source is None or source[0] != edit.source:
                    raise MissingEnvironment(
                        f"cannot inherit {key} here. Replace the declaration with "
                        f"/env set {key} <value> or remove it before stepping"
                    )
                env[key] = source[1]
            elif edit.action in _PATH_ACTIONS:
                directory = edit.value or ""
                profile = EnvironmentProfile(
                    name="session",
                    path_prepend=(directory,) if edit.action == "prepend" else (),
                    path_append=(directory,) if edit.action == "append" else (),
                )
                if edits[0].action in _PATH_ACTIONS:
                    env.path_edits.append(profile)
                env[key] = compose_path(env.get(key, os.environ.get(key)) or "", profile)
            else:
                env[key] = edit.value
    return env


def show_environment(working: list[dict]) -> str:
    lines = ["Session environment (values hidden)"]
    for key, edits in _effective_edits(working).items():
        for edit in edits:
            source = (
                f"handoff {edit.source}"
                if edit.action == "inherit"
                else f"transcript turn {edit.turn}"
            )
            lines.append(f"{key} {edit.action} ({source})")
    if len(lines) == 1:
        lines.append("No session changes.")
    return "\n".join(lines)


def without_environment_declarations(content: str) -> str:
    offsets = {offset for offset, _ in _declarations(content)}
    if not offsets:
        return content
    lines = []
    position = 0
    for line in content.splitlines(keepends=True):
        if position not in offsets:
            lines.append(line)
        position += len(line)
    return "".join(lines).strip()


@dataclass(frozen=True)
class HandoffEnvironment:
    commands: list[str]
    sources: dict[str, str]


def handoff_environment(
    nodes: list[dict],
    *,
    matched: list[dict],
    events: list[dict],
    predecessor: str,
    historical: bool,
) -> HandoffEnvironment:
    """Rebuild the overlay from the selected transcript prefix, never from ambient PATH."""
    tracked = [
        {**node, "id": recorded["id"], "metadata": recorded.get("metadata", {})}
        for node, recorded in zip(nodes, matched, strict=False)
    ]
    tracked.extend(nodes[len(matched) :])
    requests = _accepted_requests(events)
    edits = _effective_edits(tracked, Counter(event["related_to"] for event in requests))
    bindings = _source_bindings(events, predecessor) if not historical else {}
    commands = []
    sources = {}
    for key, changes in edits.items():
        for edit in changes:
            if edit.action in _PATH_ACTIONS:
                commands.append(shlex.join(["/env", "path", edit.action, edit.value or ""]))
            elif edit.action == "unset":
                commands.append(f"/env unset {key}")
            else:
                if historical:
                    bindings = tracked[edit.turn - 1].get("metadata", {}).get("env_sources", {})
                if edit.source and (edit.action == "set" or bindings.get(key) == edit.source):
                    sources[key] = edit.source
                commands.append(f"/env inherit {key} {sources.get(key, 'unrecorded')}")
    return HandoffEnvironment(commands, sources)
