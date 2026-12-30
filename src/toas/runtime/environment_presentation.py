"""Redacted operator inspection views for environment profiles and session overrides."""

from __future__ import annotations

from .environment_policy import EnvironmentPolicy, EnvironmentProfile
from .session_environment import (
    _PATH_ACTIONS,
    ActiveProfileEntry,
    EnvironmentEdit,
    _fold_declarations,
    _fold_profile_entries,
    _resolve_env_sources,
)


def _describe_profile_actions(profile: EnvironmentProfile) -> str:
    parts: list[str] = []
    if profile.variables:
        keys = ", ".join(key for key, _ in profile.variables)
        parts.append(f"keys: {keys}")
    if profile.path_prepend:
        parts.append(f"PATH prepend {', '.join(profile.path_prepend)}")
    if profile.path_append:
        parts.append(f"PATH append {', '.join(profile.path_append)}")
    return "; ".join(parts) if parts else "empty"


def _source_label(scope: str, source: str) -> str:
    return f"scope: {scope}, source: {source}" if source and source != scope else f"scope: {scope}"


def _winning_scope_lines(
    entries: list[ActiveProfileEntry], var_edits: dict[str, list[EnvironmentEdit]]
) -> list[str]:
    winners: dict[str, str] = {}
    path_sources: list[str] = []
    for entry in entries:
        src = f"profile {entry.name} ({entry.scope})"
        for key, _ in entry.profile.variables:
            winners[key] = src
        if entry.profile.path_prepend or entry.profile.path_append:
            path_sources.append(src)
    for key, edits in var_edits.items():
        for edit in edits:
            origin = (
                f"handoff {edit.source}"
                if edit.action == "inherit"
                else f"transcript turn {edit.turn}"
            )
            src = f"session ({origin})"
            if edit.action in _PATH_ACTIONS:
                path_sources.append(f"session {edit.action} (turn {edit.turn})")
            else:
                if key == "PATH":
                    path_sources = [f"{edit.action} ({src})"]
                winners[key] = f"{edit.action} via {src}"
    lines = [f"  {key}: {origin}" for key, origin in winners.items() if key != "PATH"]
    if path_sources:
        lines.append(f"  PATH: {' -> '.join(path_sources)}")
    elif "PATH" in winners:
        lines.append(f"  PATH: {winners['PATH']}")
    return lines


def _append_binding_lines(lines: list[str], policy: EnvironmentPolicy) -> None:
    if policy.bindings:
        lines.append("Executable bindings:")
        for binding in policy.bindings:
            lines.append(f"  {binding.selector} -> {binding.profile} ({binding.mode})")


def _append_profile_and_declaration_lines(
    lines: list[str],
    entries: list[ActiveProfileEntry],
    deactivated: list[EnvironmentEdit],
    var_edits: dict[str, list[EnvironmentEdit]],
) -> None:
    if entries:
        lines.append("Active profiles:")
        for entry in entries:
            status = (
                "[missing from config]"
                if entry.missing
                else _describe_profile_actions(entry.profile)
            )
            lines.append(f"  {entry.name} ({_source_label(entry.scope, entry.source)}; {status})")
    if deactivated:
        lines.append("Deactivated in session:")
        lines.extend(f"  {edit.key} unuse (transcript turn {edit.turn})" for edit in deactivated)
    if var_edits:
        lines.append("Session declarations:")
        for key, edits in var_edits.items():
            for edit in edits:
                src = (
                    f"handoff {edit.source}"
                    if edit.action == "inherit"
                    else f"transcript turn {edit.turn}"
                )
                detail = f" {edit.value}" if edit.action in _PATH_ACTIONS else ""
                lines.append(f"  {key} {edit.action}{detail} ({src})")


def show_environment(
    working: list[dict],
    *,
    policy: EnvironmentPolicy | None = None,
    config_sources: dict[str, str] | None = None,
) -> str:
    """Render redacted effective profiles, winning scopes, and session declarations."""
    active_policy = policy or EnvironmentPolicy()
    var_edits, profile_edits = _fold_declarations(working)
    entries, deactivated = _fold_profile_entries(
        active_policy,
        profile_edits,
        sources=_resolve_env_sources(config_sources),
        allow_missing=True,
    )
    lines = ["Session environment (values hidden)"]
    _append_profile_and_declaration_lines(lines, entries, deactivated, var_edits)
    if winners := _winning_scope_lines(entries, var_edits):
        lines.append("Winning scopes:")
        lines.extend(winners)
    _append_binding_lines(lines, active_policy)
    if len(lines) == 1:
        lines.append("No session changes.")
    return "\n".join(lines)


def list_environment_profiles(
    working: list[dict],
    *,
    policy: EnvironmentPolicy | None = None,
    config_sources: dict[str, str] | None = None,
) -> str:
    """List configured environment profiles and active status without exposing variable values."""
    active_policy = policy or EnvironmentPolicy()
    if not active_policy.profiles:
        return "No environment profiles configured."
    _, profile_edits = _fold_declarations(working)
    sources = _resolve_env_sources(config_sources)
    entries, _ = _fold_profile_entries(
        active_policy, profile_edits, sources=sources, allow_missing=True
    )
    active_by_name = {entry.name: entry for entry in entries}
    lines = ["Environment profiles (values hidden):"]
    for prof in active_policy.profiles:
        active_entry = active_by_name.get(prof.name)
        status = f"active: {active_entry.scope}" if active_entry is not None else "inactive"
        def_scope = sources.get(f"env.profile.{prof.name}", "config")
        lines.append(
            f"  {prof.name} [{status}] (defined in: {def_scope}; {_describe_profile_actions(prof)})"
        )
    _append_binding_lines(lines, active_policy)
    return "\n".join(lines)
