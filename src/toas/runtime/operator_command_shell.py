"""Operator commands for shell grants, environment modifiers, and execution policy."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..assets.presentation_loader import render_template
from ..graph_control_state_edges import POLICY_SCOPES
from .environment_presentation import list_environment_profiles, show_environment
from .operator_command_registry import OperatorCommandDescriptor
from .scoped_config import write_scoped_env_profile_selection
from .scoped_shell_config import write_scoped_shell_grants
from .session_environment import ENV_USAGE, parse_edit

if TYPE_CHECKING:
    from .operator_command_context import OperatorCommandContext


def render_shell_policy_view(
    effective: tuple[str, ...],
    baseline: tuple[str, ...],
    sources: dict[str, set[str]],
    transcript_added: tuple[str, ...],
    transcript_removed: tuple[str, ...],
) -> str:
    """Render the full shell policy and grant resolution view."""
    effective_str = (
        "\n".join(
            f"- {grant} (source: {', '.join(sorted(sources.get(grant, {'unknown'})))})"
            for grant in effective
        )
        if effective
        else "(none)"
    )
    return render_template(
        "shell",
        "shell_policy_view",
        effective=effective_str,
        baseline=", ".join(baseline) if baseline else "(none)",
        added=", ".join(transcript_added) if transcript_added else "(none)",
        removed=", ".join(transcript_removed) if transcript_removed else "(none)",
    )


SHELL_USAGE = "/shell [list|add <grant> [--scope <global|user|workspace|session|transient>]|remove <grant> [--scope <...>]|unset <grant> [--scope <...>]|reset [--scope <...>]|config ...]"
SHELL_CONFIG_USAGE = "/shell config [list|add <grant>|remove <grant>|reset]"


def handle_env_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> str:
    """Inspect or declare the transcript's subprocess environment."""
    if not args:
        return render_template("shell", "env_help")
    policy = context.config.shell.environment
    if args == ["show"]:
        return show_environment(
            context.working, policy=policy, config_sources=context.config_sources
        )
    if args in (["list"], ["profiles"]):
        return list_environment_profiles(
            context.working, policy=policy, config_sources=context.config_sources
        )
    if context.frontier_role != "user":
        raise ValueError("use a USER turn for /env declarations")
    edit = parse_edit(args)
    if edit.action in {"use", "unuse"}:
        defined = {p.name for p in policy.profiles}
        if edit.key not in defined:
            available = ", ".join(sorted(defined)) or "(none)"
            raise ValueError(
                f"unknown environment profile {edit.key!r} (available: {available}; "
                "define it under [[shell.environment.profiles]])"
            )
        if edit.value in {"workspace", "user"}:
            path = write_scoped_env_profile_selection(
                edit.value,
                edit.action,
                edit.key,
                workdir=Path(context.command_cwd).expanduser().resolve(),
            )
            verb = "activated" if edit.action == "use" else "deactivated"
            return (
                f"environment profile {edit.key} {verb} in {path} (scope={edit.value})\n"
                "takes effect on the next step"
            )
        return f"env {edit.action}: {edit.key} (session)"
    return f"env {edit.action}: {edit.key}"


def _parse_shell_grant_or_raise(raw_grant: str, *, step_mod: Any) -> str:
    try:
        return step_mod.parse_shell_grant(raw_grant).raw
    except ValueError as exc:
        raise ValueError(str(exc)) from exc


def _shell_config_baseline(*, step_mod: Any, context: OperatorCommandContext) -> tuple[str, ...]:
    return tuple(sorted(step_mod.normalize_shell_grants(context.config.shell.allowed_commands)))


def _shell_config_mutation_result(
    sub: str,
    args: list[str],
    *,
    step_mod: Any,
    context: OperatorCommandContext,
    baseline: tuple[str, ...],
) -> tuple[str, dict]:
    if len(args) != 3:
        raise ValueError(f"usage: {SHELL_CONFIG_USAGE}")
    grant = _parse_shell_grant_or_raise(args[2], step_mod=step_mod)
    updated_set = set(baseline)
    if sub == "add":
        updated_set.add(grant)
    else:
        updated_set.discard(grant)
    updated = tuple(sorted(updated_set))
    return (
        render_template(
            "shell",
            "shell_config_updated",
            sub=sub,
            grant=grant,
            baseline=", ".join(updated) if updated else "(none)",
        ),
        {"config_update": {"shell": {"allowed_commands": updated}}},
    )


def _shell_config_reset_result(
    sub: str,
    args: list[str],
    *,
    step_mod: Any,
    context: OperatorCommandContext,
    baseline: tuple[str, ...],
) -> tuple[str, dict]:
    if len(args) != 2:
        raise ValueError(f"usage: {SHELL_CONFIG_USAGE}")
    defaults = tuple(sorted(step_mod.normalize_shell_grants(step_mod.SHELL_ALLOWED)))
    return (
        render_template(
            "shell", "shell_config_reset", baseline=", ".join(defaults) if defaults else "(none)"
        ),
        {"config_update": {"shell": {"allowed_commands": defaults}}},
    )


_SHELL_CONFIG_HANDLERS = {
    "add": _shell_config_mutation_result,
    "remove": _shell_config_mutation_result,
    "reset": _shell_config_reset_result,
}


def _handle_shell_config(args: list[str], *, step_mod: Any, context: OperatorCommandContext) -> Any:
    baseline = _shell_config_baseline(step_mod=step_mod, context=context)
    if len(args) < 2 or args[1] == "list":
        return render_template(
            "shell", "shell_config_grants", baseline=", ".join(baseline) if baseline else "(none)"
        )
    handler = _SHELL_CONFIG_HANDLERS.get(args[1])
    if handler is None:
        raise ValueError(f"usage: {SHELL_CONFIG_USAGE}")
    return handler(args[1], args, step_mod=step_mod, context=context, baseline=baseline)


def _parse_grants_and_scope(args: list[str]) -> tuple[list[str], str]:
    tokens = list(args[1:])
    scope = "session"
    if "--scope" in tokens:
        scope_idx = tokens.index("--scope")
        if scope_idx + 2 != len(tokens):
            raise ValueError(
                "usage: /shell [add|remove|unset] <grant> [--scope <global|user|workspace|session|transient>]"
            )
        scope = tokens[scope_idx + 1]
        tokens = tokens[:scope_idx]
    if not tokens or any(t.startswith("--") for t in tokens):
        raise ValueError(
            "usage: /shell [add|remove|unset] <grant> [--scope <global|user|workspace|session|transient>]"
        )
    if scope not in POLICY_SCOPES:
        raise ValueError("invalid scope")
    return tokens, scope


def _parse_scope(args: list[str]) -> str:
    _grants, scope = _parse_grants_and_scope(args)
    return scope


def _shell_runtime_mutation_result(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> tuple[str, dict]:
    action = args[0]
    raw_grants, scope = _parse_grants_and_scope(args)
    grants = [_parse_shell_grant_or_raise(g, step_mod=step_mod) for g in raw_grants]
    normalized_action = {"allow": "add", "deny": "remove"}.get(action, action)
    if scope in {"global", "user", "workspace"}:
        path = write_scoped_shell_grants(scope, normalized_action, tuple(grants))
        return f"shell grants updated in {path} (scope={scope})\ntakes effect on the next step", {}
    policy_update = {
        "key": "shell.allowed",
        "scope": scope,
        "action": normalized_action,
        "value": tuple(grants),
    }
    subject = "shell grant" if len(grants) == 1 else "shell grants"
    return (
        f"{subject} updated: {normalized_action} {' '.join(grants)} (scope={scope})\ntakes effect on the next step",
        {"policy_update": policy_update},
    )


def _shell_runtime_reset_result(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> tuple[str, dict]:
    scope = "session"
    if len(args) == 3 and args[1] == "--scope":
        scope = args[2]
    elif len(args) != 1:
        raise ValueError("usage: /shell reset [--scope <global|user|workspace|session|transient>]")
    if scope not in POLICY_SCOPES:
        raise ValueError("invalid scope")
    if scope in {"global", "user", "workspace"}:
        path = write_scoped_shell_grants(scope, "reset")
        return f"shell grants reset in {path} (scope={scope})\ntakes effect on the next step", {}
    update = {"key": "shell.allowed", "scope": scope, "action": "reset"}
    return f"shell grants reset (scope={scope})\ntakes effect on the next step", {
        "policy_update": update
    }


def _handle_shell_list(args: list[str], *, step_mod: Any, context: OperatorCommandContext) -> Any:
    effective, baseline, sources, transcript_added, transcript_removed = (
        step_mod._resolve_shell_grants_with_sources(
            context.working,
            context.config,
            context.events,
        )
    )
    for grant, origins in sources.items():
        path = (context.config_sources or {}).get(f"shell.grant.{grant}")
        if path and "defaults" in origins:
            sources[grant] = (origins - {"defaults"}) | {path}
    policy_renderer = getattr(step_mod, "render_shell_policy_view", render_shell_policy_view)
    return policy_renderer(effective, baseline, sources, transcript_added, transcript_removed)


_SHELL_DISPATCH = {
    "config": _handle_shell_config,
    "list": _handle_shell_list,
    "reset": _shell_runtime_reset_result,
    **dict.fromkeys(("allow", "deny", "add", "remove", "unset"), _shell_runtime_mutation_result),
}


def handle_shell_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> Any:
    """Execute /shell operator command."""
    sub = args[0] if args else "list"
    handler = _SHELL_DISPATCH.get(sub)
    if handler is None:
        raise ValueError(f"usage: {SHELL_USAGE}")
    return handler(args, step_mod=step_mod, context=context)


def get_shell_command_descriptors() -> tuple[OperatorCommandDescriptor, ...]:
    """Return descriptors for shell execution and environment commands."""
    return (
        OperatorCommandDescriptor(
            "shell",
            "inspect or modify shell grants and execution policy",
            f"usage: {SHELL_USAGE}",
            "execution",
            handle_shell_command,
        ),
        OperatorCommandDescriptor(
            "env",
            "inspect or modify the session subprocess environment",
            ENV_USAGE,
            "execution",
            handle_env_command,
        ),
    )
