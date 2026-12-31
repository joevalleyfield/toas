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
from ..transcript import is_result_header, transcript_directive_matches
from .environment_layers import discover_environment_sources
from .environment_policy import (
    EnvironmentPolicy,
    EnvironmentProfile,
    SessionOverrides,
    active_environment_policy,
    compose_path,
    current_environment_policy,
    get_env_value,
    is_windows_env,
)
from .lineage_alignment import _workspace_relative_path
from .operator_command_parse import split_operator_command
from .platform_paths import msys_drive_to_windows

ENV_USAGE = (
    "usage: /env [show | list | profiles | use <name> [--scope <session|workspace|user>] | "
    "unuse <name> [--scope <session|workspace|user>] | set <KEY> <VALUE> | unset <KEY> | "
    "path prepend|append <directory>]"
)
_ENV_LINE = re.compile(r"/env[ \t]+.*")
_PATH_ACTIONS = {"prepend", "append"}
_PROFILE_SCOPES = frozenset({"session", "workspace", "user"})


@dataclass(frozen=True)
class ActiveEnvironment:
    sources: dict[str, tuple[str, str]]
    accepted: Counter[str]


_ACTIVE: ContextVar[ActiveEnvironment | None] = ContextVar("session_environment", default=None)


class MissingEnvironment(RuntimeError):
    """A carried declaration has lost its authorizing session, source message, or profile."""


@dataclass(frozen=True)
class EnvironmentEdit:
    action: str
    key: str
    value: str | None = None
    source: str | None = None
    turn: int = 0


@dataclass(frozen=True)
class ActiveProfileEntry:
    name: str
    scope: str
    source: str
    profile: EnvironmentProfile
    missing: bool = False


def _parse_profile_edit(action: str, rest: list[str]) -> EnvironmentEdit:
    if len(rest) == 1:
        name, scope = rest[0], "session"
    elif len(rest) == 3 and rest[1] == "--scope":
        name, scope = rest[0], rest[2]
    else:
        raise ValueError(ENV_USAGE)
    name = name.strip()
    if not name or name.startswith("--") or "\n" in name or "\r" in name:
        raise ValueError(ENV_USAGE)
    if scope not in _PROFILE_SCOPES:
        raise ValueError(f"invalid scope: {scope} (expected session|workspace|user)")
    return EnvironmentEdit(action, name, value=scope)


def parse_edit(args: list[str]) -> EnvironmentEdit:
    match args:
        case ["path", action, directory] if action in _PATH_ACTIONS:
            if sys.platform == "win32":
                directory = msys_drive_to_windows(directory)
            if not directory or os.pathsep in directory or "\0" in directory:
                raise ValueError("expected one nonempty PATH directory")
            return EnvironmentEdit(action, "PATH", directory)
        case [action, *rest] if action in {"use", "unuse"}:
            return _parse_profile_edit(action, rest)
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
    first_line = next((line for line in content.splitlines() if line.strip()), "")
    if is_result_header(first_line):
        return
    for offset, match in transcript_directive_matches(content, _ENV_LINE):
        try:
            edit = parse_edit(split_operator_command(match[0][1:])[1:])
        except ValueError:
            continue
        if edit.action in {"use", "unuse"} and edit.value != "session":
            continue
        yield offset, edit


def _fold_declarations(
    working: list[dict], accepted: Counter[str] | None = None
) -> tuple[dict[str, list[EnvironmentEdit]], list[EnvironmentEdit]]:
    active = _ACTIVE.get()
    if accepted is None and active is not None:
        accepted = active.accepted
    var_edits: dict[str, list[EnvironmentEdit]] = {}
    profile_edits: list[EnvironmentEdit] = []
    for turn, node in enumerate(working, 1):
        if node.get("role") != "user":
            continue
        declarations = _declarations(node["content"])
        if accepted is not None and node.get("metadata", {}).get("execution_requires_evidence"):
            declarations = islice(declarations, accepted[node.get("id", "")])
        for _, edit in declarations:
            edit = replace(edit, turn=turn)
            if edit.action in {"use", "unuse"}:
                profile_edits.append(edit)
            elif edit.action in _PATH_ACTIONS:
                var_edits.setdefault("PATH", []).append(edit)
            else:
                var_edits[edit.key] = [
                    replace(edit, source=node.get("id")) if edit.action == "set" else edit
                ]
    return var_edits, profile_edits


def _effective_edits(
    working: list[dict], accepted: Counter[str] | None = None
) -> dict[str, list[EnvironmentEdit]]:
    return _fold_declarations(working, accepted)[0]


def _source_bindings(events: list[dict], session: str) -> dict[str, str]:
    for event in reversed(events):
        if (
            event.get("kind") == "session_successor"
            and event["payload"]["successor_path"] == session
        ):
            return event["payload"].get("env_sources", {})
    return {}


def _is_accepted_session_env_args(args: object) -> bool:
    if not isinstance(args, list) or not args:
        return False
    if args[0] in {"set", "unset", "path", "inherit"}:
        return True
    if args[0] in {"use", "unuse"}:
        return len(args) == 2 or (len(args) == 4 and args[2:] == ["--scope", "session"])
    return False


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
        and _is_accepted_session_env_args(request.get("args"))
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


def _missing_profile_error(
    name: str, profiles: dict[str, EnvironmentProfile], *, action: str
) -> MissingEnvironment:
    available = ", ".join(sorted(profiles)) or "(none)"
    return MissingEnvironment(
        f"unknown environment profile {name!r} (available: {available}; "
        f"define it under [[shell.environment.profiles]] or remove /env {action} {name} before stepping)"
    )


def _resolve_env_sources(config_sources: dict[str, str] | None) -> dict[str, str]:
    if config_sources and any(k.startswith("env.") for k in config_sources):
        return config_sources
    return discover_environment_sources(workdir=Path.cwd())


def _fold_profile_entries(
    policy: EnvironmentPolicy,
    profile_edits: list[EnvironmentEdit],
    *,
    sources: dict[str, str],
    allow_missing: bool,
) -> tuple[list[ActiveProfileEntry], list[EnvironmentEdit]]:
    profiles = {p.name: p for p in policy.profiles}
    entries: list[ActiveProfileEntry] = []
    for name in policy.active:
        profile = profiles.get(name)
        if profile is None and not allow_missing:
            raise _missing_profile_error(name, profiles, action="use")
        scope = sources.get(f"env.active.{name}", "config")
        src = sources.get(f"env.active_path.{name}", scope)
        entries.append(
            ActiveProfileEntry(
                name=name,
                scope=scope,
                source=src,
                profile=profile or EnvironmentProfile(name=name),
                missing=profile is None,
            )
        )
    deactivated: dict[str, EnvironmentEdit] = {}
    for edit in profile_edits:
        name = edit.key
        profile = profiles.get(name)
        if edit.action == "use":
            if profile is None and not allow_missing:
                raise _missing_profile_error(name, profiles, action="use")
            entries = [entry for entry in entries if entry.name != name]
            entries.append(
                ActiveProfileEntry(
                    name=name,
                    scope="session",
                    source=f"transcript turn {edit.turn}",
                    profile=profile or EnvironmentProfile(name=name),
                    missing=profile is None,
                )
            )
            deactivated.pop(name, None)
        else:
            if not allow_missing and profile is None and not any(e.name == name for e in entries):
                raise _missing_profile_error(name, profiles, action="unuse")
            entries = [entry for entry in entries if entry.name != name]
            deactivated[name] = edit
    return entries, list(deactivated.values())


@dataclass(frozen=True)
class ScopedEnvironmentPolicy(EnvironmentPolicy):
    """Runtime-only scope metadata for the same profile selection used at launch."""

    selection_scopes: tuple[str, ...] = ()
    definition_scopes: tuple[str, ...] = ()


def _scoped_policy(
    policy: EnvironmentPolicy, entries: list[ActiveProfileEntry], sources: dict[str, str]
) -> ScopedEnvironmentPolicy:
    return ScopedEnvironmentPolicy(
        mode=policy.mode,
        profiles=policy.profiles,
        bindings=policy.bindings,
        active=tuple(entry.name for entry in entries),
        selection_scopes=tuple(entry.scope for entry in entries),
        definition_scopes=tuple(
            sources.get(f"env.profile.{p.name}", "config") for p in policy.profiles
        ),
    )


@contextmanager
def active_config_environment(
    policy: EnvironmentPolicy, sources: dict[str, str] | None = None, *, inherit: bool = False
) -> Iterator[None]:
    """Keep an enclosing channel policy when present, otherwise use config selections."""
    if inherit and (enclosing := current_environment_policy()) is not None:
        policy = enclosing
    else:
        sources = sources or {}
        entries, _ = _fold_profile_entries(policy, [], sources=sources, allow_missing=True)
        policy = _scoped_policy(policy, entries, sources)
    with active_environment_policy(policy):
        yield


def resolve_effective_environment_policy(
    working: list[dict],
    policy: EnvironmentPolicy,
    *,
    config_sources: dict[str, str] | None = None,
    accepted: Counter[str] | None = None,
) -> tuple[EnvironmentPolicy, tuple[ActiveProfileEntry, ...]]:
    """Resolve active profiles across config layers and session /env use/unuse directives."""
    _, profile_edits = _fold_declarations(working, accepted)
    sources = _resolve_env_sources(config_sources)
    entries, _ = _fold_profile_entries(policy, profile_edits, sources=sources, allow_missing=False)
    return _scoped_policy(policy, entries, sources), tuple(entries)


def resolve_effective_env_modifiers(working: list[dict]) -> dict[str, str | None]:
    env = SessionOverrides()
    windows = is_windows_env()
    for key, edits in _effective_edits(working).items():
        env.actions[key] = tuple(edit.action for edit in edits)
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
                in_env = (
                    any(name.casefold() == key.casefold() for name in env)
                    if windows
                    else key in env
                )
                base_path = (
                    get_env_value(env, key, windows=windows)
                    if in_env
                    else get_env_value(os.environ, key, windows=windows)
                )
                env[key] = compose_path(base_path or "", profile)
            else:
                env[key] = edit.value
    return env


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


def _handoff_profile_commands(
    profile_edits: list[EnvironmentEdit], policy: EnvironmentPolicy | None
) -> list[str]:
    active_policy = policy or EnvironmentPolicy()
    entries, _ = _fold_profile_entries(active_policy, profile_edits, sources={}, allow_missing=True)
    effective_names = {entry.name for entry in entries}
    session_names = {entry.name for entry in entries if entry.scope == "session"}
    return [
        *(
            shlex.join(["/env", "unuse", n])
            for n in active_policy.active
            if n not in effective_names
        ),
        *(shlex.join(["/env", "use", e.name]) for e in entries if e.name in session_names),
    ]


def _handoff_var_commands(
    edits: dict[str, list[EnvironmentEdit]],
    *,
    tracked: list[dict],
    bindings: dict[str, str],
    historical: bool,
) -> tuple[list[str], dict[str, str]]:
    commands: list[str] = []
    sources: dict[str, str] = {}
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
    return commands, sources


def handoff_environment(
    nodes: list[dict],
    *,
    matched: list[dict],
    events: list[dict],
    predecessor: str,
    historical: bool,
    policy: EnvironmentPolicy | None = None,
) -> HandoffEnvironment:
    """Rebuild the overlay from the selected transcript prefix, never from ambient PATH."""
    tracked = [
        {**node, "id": recorded["id"], "metadata": recorded.get("metadata", {})}
        for node, recorded in zip(nodes, matched, strict=False)
    ]
    tracked.extend(nodes[len(matched) :])
    requests = _accepted_requests(events)
    edits, profile_edits = _fold_declarations(
        tracked, Counter(event["related_to"] for event in requests)
    )
    profile_cmds = _handoff_profile_commands(profile_edits, policy)
    bindings = _source_bindings(events, predecessor) if not historical else {}
    var_cmds, sources = _handoff_var_commands(
        edits, tracked=tracked, bindings=bindings, historical=historical
    )
    return HandoffEnvironment([*profile_cmds, *var_cmds], sources)
