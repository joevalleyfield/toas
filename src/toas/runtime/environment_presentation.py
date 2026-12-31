"""Environment inspection over the same profile order and session actions used at launch."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .environment_policy import EnvironmentPolicy, EnvironmentProfile, is_windows_env
from .session_environment import (
    _PATH_ACTIONS,
    ActiveProfileEntry,
    EnvironmentEdit,
    ScopedEnvironmentPolicy,
    _fold_declarations,
    _fold_profile_entries,
    _resolve_env_sources,
    _scoped_policy,
)


def _label(name: str, *, operator_view: bool) -> str:
    if operator_view or re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
        return name
    return "[hidden]"


def _describe_profile_actions(profile: EnvironmentProfile, *, operator_view: bool) -> str:
    parts: list[str] = []
    if profile.variables:
        keys = ", ".join(_label(key, operator_view=operator_view) for key, _ in profile.variables)
        parts.append(f"keys: {keys}")
    for action, paths in (("prepend", profile.path_prepend), ("append", profile.path_append)):
        if paths:
            count = f"{len(paths)} " + ("entry" if len(paths) == 1 else "entries")
            detail = ", ".join(paths) if operator_view else count
            parts.append(f"PATH {action} {detail}")
    return "; ".join(parts) if parts else "empty"


def _source_label(scope: str, source: str) -> str:
    return f"scope: {scope}, source: {source}" if source and source != scope else f"scope: {scope}"


def _key(name: str) -> str:
    return name.upper() if is_windows_env() else name


@dataclass(frozen=True)
class _OperatorDetails:
    entries: list[ActiveProfileEntry]
    deactivated: list[EnvironmentEdit]
    edits: dict[str, list[EnvironmentEdit]]


@dataclass(frozen=True)
class EnvironmentView:
    policy: ScopedEnvironmentPolicy
    actions: dict[str, tuple[str, ...]]
    operator: _OperatorDetails | None = None

    @property
    def operator_view(self) -> bool:
        return self.operator is not None

    def _label(self, name: str) -> str:
        return _label(name, operator_view=self.operator_view)

    def _active_profiles(self) -> list[EnvironmentProfile]:
        if self.operator:
            return [entry.profile for entry in self.operator.entries]
        return self.policy.selected_profiles()

    def _binding_lines(self) -> list[str]:
        if not self.policy.bindings:
            return []
        lines = [
            "Executable bindings:",
            "  Candidates only. Match the outer executable (the launcher for scripts).",
            "  Family then exact bindings apply last. Replace clears earlier settings.",
        ]
        for binding in self.policy.bindings:
            selector = binding.selector
            if not self.operator_view:
                selector = (
                    "exact (path hidden)"
                    if selector.startswith("exact:")
                    else ("family:" + self._label(selector.removeprefix("family:")))
                )
            lines.append(f"  {selector} -> {self._label(binding.profile)} ({binding.mode})")
        return lines

    def list_profiles(self) -> str:
        if not self.policy.profiles:
            return "\n".join(["No environment profiles configured.", *self._binding_lines()])
        selected = dict(zip(self.policy.active, self.policy.selection_scopes, strict=True))
        lines = ["Environment profiles (values hidden):"]
        for profile, scope in zip(self.policy.profiles, self.policy.definition_scopes, strict=True):
            status = f"active: {selected[profile.name]}" if profile.name in selected else "inactive"
            actions = _describe_profile_actions(profile, operator_view=self.operator_view)
            lines.append(
                f"  {self._label(profile.name)} [{status}] (defined in: {scope}; {actions})"
            )
        return "\n".join([*lines, *self._binding_lines()])

    def _profile_lines(self) -> list[str]:
        if not self.policy.active:
            return []
        lines = ["Active profiles:"]
        for index, profile in enumerate(self._active_profiles()):
            scope = self.policy.selection_scopes[index]
            detail = _describe_profile_actions(profile, operator_view=self.operator_view)
            if self.operator:
                entry = self.operator.entries[index]
                source = _source_label(scope, entry.source)
                if entry.missing:
                    detail = "[missing from config]"
            else:
                source = f"scope: {scope}"
            lines.append(f"  {self._label(profile.name)} ({source}; {detail})")
        return lines

    def _declaration_lines(self) -> list[str]:
        lines = []
        if self.operator and self.operator.deactivated:
            lines.append("Deactivated in session:")
            lines.extend(
                f"  {edit.key} unuse (transcript turn {edit.turn})"
                for edit in self.operator.deactivated
            )
        if self.actions:
            lines.append("Session declarations:")
            if not self.policy.applies_session_overrides:
                lines.append("  All variable and PATH edits ignored in replace mode.")
            for key, actions in self.actions.items():
                if self.operator:
                    lines.extend(_edit_line(edit) for edit in self.operator.edits[key])
                else:
                    lines.append(f"  {self._label(key)} {', '.join(actions)}")
        return lines

    def _winning_scope_lines(self) -> list[str]:
        winners: dict[str, str] = {}
        path_sources: list[str] = []
        for profile, scope in zip(
            self._active_profiles(), self.policy.selection_scopes, strict=True
        ):
            src = f"profile {self._label(profile.name)} ({scope})"
            keys = {_key(key) for key, _ in profile.variables}
            winners.update(dict.fromkeys(keys - {"PATH"}, src))
            if "PATH" in keys:
                path_sources.clear()
            if "PATH" in keys or profile.path_prepend or profile.path_append:
                path_sources.append(src)
        if self.policy.applies_session_overrides:
            for key, actions in self.actions.items():
                for index, action in enumerate(actions):
                    src = "session"
                    if self.operator:
                        edit = self.operator.edits[key][index]
                        src = f"session ({_edit_source(edit)})"
                    if action in _PATH_ACTIONS:
                        path_sources.append(f"{src} {action}")
                    elif _key(key) == "PATH":
                        path_sources = [f"{action} ({src})"]
                    else:
                        winners[_key(key)] = f"{action} via {src}"
        lines = [f"  {self._label(key)}: {origin}" for key, origin in sorted(winners.items())]
        if path_sources:
            lines.append(f"  PATH: {' -> '.join(path_sources)}")
        return lines

    def show(self) -> str:
        lines = ["Session environment (values hidden)"]
        if not self.policy.applies_session_overrides:
            lines.append("Replace mode: host and call-local settings discarded.")
        lines.extend(self._profile_lines())
        lines.extend(self._declaration_lines())
        if winners := self._winning_scope_lines():
            lines.extend(["Winning scopes:", *winners])
        lines.extend(self._binding_lines())
        if len(lines) == 1:
            lines.append("No session changes.")
        return "\n".join(lines)


def _edit_source(edit: EnvironmentEdit) -> str:
    return f"handoff {edit.source}" if edit.action == "inherit" else f"transcript turn {edit.turn}"


def _edit_line(edit: EnvironmentEdit) -> str:
    detail = f" {edit.value}" if edit.action in _PATH_ACTIONS else ""
    return f"  {edit.key} {edit.action}{detail} ({_edit_source(edit)})"


def operator_environment_view(
    working: list[dict],
    *,
    policy: EnvironmentPolicy,
    config_sources: dict[str, str] | None,
) -> EnvironmentView:
    edits, profile_edits = _fold_declarations(working)
    sources = _resolve_env_sources(config_sources)
    entries, deactivated = _fold_profile_entries(
        policy, profile_edits, sources=sources, allow_missing=True
    )
    scoped = _scoped_policy(policy, entries, sources)
    actions = {key: tuple(edit.action for edit in values) for key, values in edits.items()}
    return EnvironmentView(scoped, actions, _OperatorDetails(entries, deactivated, edits))
