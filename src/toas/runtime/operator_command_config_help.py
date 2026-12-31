from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .. import config_parsing
from ..config import OperatorConfig
from .operator_command_context import OperatorCommandContext
from .operator_command_registry import (
    build_command_result_node,
    get_default_operator_command_registry,
)
from .operator_config_endpoint_ops import config_endpoint_result
from .operator_config_overviews import (
    YAML_POSITION_COMPAT_NOTE,
)
from .operator_config_overviews import (
    config_models_overview as _config_models_overview,  # explicit re-export for test callers
)
from .operator_config_show import (
    config_entrypoint_result,
    config_show_result,
)
from .operator_config_target_ops import (
    config_endpoint_bootstrap_result,
    config_target_result,
)
from .operator_config_target_ops import (
    target_id_for_model as _target_id_for_model,  # explicit re-export for model_setup
)
from .scoped_config import CONFIG_FILE_SCOPES, CONFIG_SCOPES, write_scoped_config_value

_PROJECT_CONFIG_DEFAULT_PATH = ".toas/config.toml"

_CONFIG_USAGE = (
    "usage: /config [show|list] [FILTER] [--flat] [--sources] | /config paths | /config values <key> | "
    "/config set <key> <value> [--scope <global|user|workspace|session>] | "
    "/config unset <key> [--scope <global|user|workspace|session>] "
    "| /config endpoint [list|add|set|remove|capture] ... | /config target [list|add|set|remove] ... | /config restore | /config load [path] | /config save [path] | /config secret ..."
)

__all__ = [
    "_CONFIG_USAGE",
    "_config_models_overview",
    "_config_secret_result",
    "_handle_config_command",
    "_handle_help_command",
    "_resolve_config_path",
    "_target_id_for_model",
    "_validate_known_config_key",
    "handle_config_help_commands",
]


def _result_node(
    content: str, *, step_mod: Any = None, context: OperatorCommandContext, **fields: Any
) -> dict:
    return build_command_result_node(
        content, context=context, source="command.config", fenced=True, **fields
    )


def _validate_known_config_key(dotted_key: str, *, step_mod) -> None:
    keys = step_mod.valid_config_keys()
    if dotted_key not in keys and config_parsing.endpoint_config_field(dotted_key) is None:
        raise ValueError(
            f"unknown config key: {dotted_key}\nvalid keys: {', '.join(keys)}\ntry: /config show"
        )


def _config_values_result(args: list[str], *, step_mod, context: OperatorCommandContext) -> str:
    if len(args) != 2:
        raise ValueError("usage: /config values <key>")
    dotted_key = args[1]
    _validate_known_config_key(dotted_key, step_mod=step_mod)
    current_flat = step_mod.flatten_config(context.config)
    current_value = current_flat.get(dotted_key)
    choices = step_mod.config_value_choices(dotted_key)
    if not choices:
        message = (
            f"{dotted_key}: no categorical value set\n"
            f"current value: {current_value}\n"
            "hint: use /config show for current values and /config set <key> <value> to update"
        )
        if dotted_key == "extraction.yaml_position":
            message = f"{message}\n\n{YAML_POSITION_COMPAT_NOTE}"
        return message
    lines = [
        f"{dotted_key}: allowed values",
        *(f"  - {choice}" for choice in choices),
        f"current value: {current_value}",
        "examples:",
        *(f"  /config set {dotted_key} {choice}" for choice in choices),
    ]
    if dotted_key == "extraction.yaml_position":
        lines.extend(["", YAML_POSITION_COMPAT_NOTE])
    return "\n".join(lines)


def _config_paths_result(
    args: list[str] | None = None, *, step_mod: Any, context: OperatorCommandContext
) -> str:
    paths = step_mod.discover_config_paths(workdir=Path(context.command_cwd))
    lines = ["discovered config paths (low->high precedence):"]
    for path in paths:
        marker = "present" if path.exists() else "missing"
        lines.append(f"- {path} [{marker}]")
    return "\n".join(lines)


def _config_secret_result(
    args: list[str], *, step_mod=None, context: OperatorCommandContext | None = None
) -> list[dict]:
    if step_mod is None:
        from .. import step as step_mod
    if context is None:
        context = OperatorCommandContext(
            execute=None,
            events=[],
            working=[],
            frontier_role="user",
            transcript="",
            command_cwd=".",
            previous_command_cwd=None,
            workspace_mode="strict",
            workspace_roots=[str(Path(".").resolve())],
            config=OperatorConfig(),
            config_sources=None,
        )
    if len(args) >= 3 and args[1] == "set" and args[2] == "llm_api_key":
        if len(args) != 4:
            raise ValueError("usage: /config secret set llm_api_key <value>")
        return [
            _result_node(
                "secret llm_api_key set for current runtime (non-durable)",
                step_mod=step_mod,
                context=context,
                secret_update={"action": "set", "key": "llm_api_key", "value": args[3]},
            )
        ]
    if len(args) == 3 and args[1] == "unset" and args[2] == "llm_api_key":
        return [
            _result_node(
                "secret llm_api_key unset for current runtime",
                step_mod=step_mod,
                context=context,
                secret_update={"action": "unset", "key": "llm_api_key"},
            )
        ]
    if len(args) == 2 and args[1] == "show":
        return [
            _result_node(
                "secret keys: llm_api_key (redacted presence only)",
                step_mod=step_mod,
                context=context,
            )
        ]
    raise ValueError(
        "usage: /config secret set llm_api_key <value> | /config secret unset llm_api_key | /config secret show"
    )


def _parse_config_scope_args(
    args: list[str], *, expected_positional: int, usage: str
) -> tuple[list[str], str]:
    tokens = list(args[1:])
    scope = "session"
    if "--scope" in tokens:
        scope_idx = tokens.index("--scope")
        if scope_idx + 2 != len(tokens):
            raise ValueError(usage)
        scope = tokens[scope_idx + 1]
        tokens = tokens[:scope_idx]
    if len(tokens) != expected_positional or any(token.startswith("--") for token in tokens):
        raise ValueError(usage)
    if scope not in CONFIG_SCOPES:
        raise ValueError(
            f"invalid scope: {scope} (expected one of: {', '.join(sorted(CONFIG_SCOPES))})"
        )
    return tokens, scope


def _format_session_set_lines(
    dotted_key: str, before: dict[str, object], updated: dict[str, object]
) -> list[str]:
    changed = [
        (key, before.get(key), updated.get(key))
        for key in dict.fromkeys((*before, *updated))
        if key != "llm.endpoints" and before.get(key) != updated.get(key)
    ]
    if changed:
        lines = ["effective changes (session scope):"]
        lines.extend(f"  {changed_key}: {old} -> {new}" for changed_key, old, new in changed)
    else:
        lines = [
            f"no effective change for {dotted_key}: already {updated[dotted_key]}",
            "session override recorded; effective value was already the requested value.",
        ]
    revert = config_parsing.config_revert_hint(dotted_key, before.get(dotted_key))
    lines.extend(
        [
            "",
            "Persist in project defaults by editing .toas/config.toml (or toas.toml compatibility path).",
            revert,
        ]
    )
    if dotted_key == "extraction.yaml_position":
        lines.extend(["", YAML_POSITION_COMPAT_NOTE])
    return lines


def _config_set_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> tuple[str, dict]:
    tokens, scope = _parse_config_scope_args(
        args,
        expected_positional=2,
        usage="usage: /config set <key> <value> [--scope <global|user|workspace|session>]",
    )
    dotted_key, raw_value = tokens
    _validate_known_config_key(dotted_key, step_mod=step_mod)
    try:
        new_config = step_mod.apply_dotted_override(context.config, dotted_key, raw_value)
    except ValueError as exc:
        details = str(exc)
        if dotted_key == "generation.thinking_mode":
            details += "\nexample: /config set generation.thinking_mode enabled"
        if dotted_key == "generation.transport_mode":
            details += "\nexample: /config set generation.transport_mode single_user_blob"
        raise ValueError(details) from exc

    before = step_mod.flatten_config(context.config)
    updated = step_mod.flatten_config(new_config)
    updated[dotted_key] = config_parsing.config_set_value(dotted_key, raw_value, updated)
    if scope in CONFIG_FILE_SCOPES:
        path = write_scoped_config_value(
            scope,
            dotted_key,
            action="set",
            value=updated[dotted_key],
            workdir=Path(context.command_cwd).expanduser().resolve(),
        )
        return (
            f"config updated in {path} (scope={scope})\n"
            f"  {dotted_key} = {updated[dotted_key]!r}\n"
            "takes effect on the next step",
            {},
        )
    return "\n".join(_format_session_set_lines(dotted_key, before, updated)), {
        "policy_update": {
            "key": dotted_key,
            "scope": "session",
            "action": "set",
            "value": updated[dotted_key],
        }
    }


def _config_unset_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> tuple[str, dict]:
    tokens, scope = _parse_config_scope_args(
        args,
        expected_positional=1,
        usage="usage: /config unset <key> [--scope <global|user|workspace|session>]",
    )
    dotted_key = tokens[0]
    _validate_known_config_key(dotted_key, step_mod=step_mod)
    if scope in CONFIG_FILE_SCOPES:
        path = write_scoped_config_value(
            scope,
            dotted_key,
            action="unset",
            workdir=Path(context.command_cwd).expanduser().resolve(),
        )
        return (
            f"config unset in {path} (scope={scope}): {dotted_key}\ntakes effect on the next step",
            {},
        )
    lines = [
        f"Unset override for {dotted_key}.",
        "Underlying value now comes from project config or environment/defaults.",
    ]
    return "\n".join(lines), {
        "policy_update": {"key": dotted_key, "scope": "session", "action": "unset"}
    }


def _config_restore_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> tuple[str, dict]:
    if len(args) != 1:
        raise ValueError("usage: /config restore")
    return (
        "Cleared session config overrides; effective config now follows project file + env/defaults.",
        {"policy_update": {"key": "*", "scope": "session", "action": "restore"}},
    )


def _resolve_config_path(path: str, *, context: OperatorCommandContext) -> Path:
    base = Path(context.command_cwd).expanduser().resolve()
    candidate = Path(path).expanduser()
    return candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()


def _config_load_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> tuple[str, dict]:
    if len(args) > 2:
        raise ValueError("usage: /config load [path]")
    path = args[1] if len(args) == 2 else _PROJECT_CONFIG_DEFAULT_PATH
    target = _resolve_config_path(path, context=context)
    if not target.exists():
        raise ValueError(f"config file not found: {path}")
    loaded = step_mod.load_file_config(target)
    if not loaded:
        raise ValueError(f"failed to load config from: {path}")
    canonical_delta = json.dumps(loaded, sort_keys=True, separators=(",", ":"), default=str)
    return (
        f"Loaded config into session override lane from {target}",
        {
            "config_update": loaded,
            "config_load_resolution": {
                "path": str(target),
                "input_digest": hashlib.sha256(target.read_bytes()).hexdigest(),
                "delta": json.loads(canonical_delta),
                "reconstitution_eligible": True,
            },
        },
    )


def _config_save_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> tuple[str, dict]:
    if len(args) > 2:
        raise ValueError("usage: /config save [path]")
    path = args[1] if len(args) == 2 else _PROJECT_CONFIG_DEFAULT_PATH
    return (
        f"Saved effective config to {path}",
        {"config_save": {"path": path, "flat": step_mod.flatten_config(context.config)}},
    )


def _handle_config_endpoint(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> Any:
    if len(args) > 1 and args[1] == "bootstrap":
        return config_endpoint_bootstrap_result(args, step_mod=step_mod, context=context)
    return config_endpoint_result(args, step_mod=step_mod, context=context)


_CONFIG_SUBCOMMANDS = {
    "show": config_show_result,
    "list": config_show_result,
    "secret": _config_secret_result,
    "set": _config_set_result,
    "values": _config_values_result,
    "paths": _config_paths_result,
    "endpoint": _handle_config_endpoint,
    "target": config_target_result,
    "unset": _config_unset_result,
    "restore": _config_restore_result,
    "load": _config_load_result,
    "save": _config_save_result,
}


def _handle_config_command(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> list[dict]:
    if not args:
        res: Any = config_entrypoint_result(step_mod=step_mod, context=context)
    elif args == ["--sources"]:
        res = config_show_result(args, step_mod=step_mod, context=context)
    else:
        subcommand = _CONFIG_SUBCOMMANDS.get(args[0])
        if subcommand is None:
            raise ValueError(_CONFIG_USAGE)
        res = subcommand(args, step_mod=step_mod, context=context)

    if isinstance(res, str):
        return [_result_node(res, context=context)]
    if (
        isinstance(res, tuple)
        and len(res) == 2
        and isinstance(res[0], str)
        and isinstance(res[1], dict)
    ):
        return [_result_node(res[0], context=context, **res[1])]
    return res


_HELP_STATIC_TOPICS = {
    "full": "render_session_help_full",
    "commands": "render_help_commands_inert",
    "tools": "render_help_tools",
    "cli": "render_help_cli",
    "approvals": "render_help_approvals",
}


def _handle_help_command(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> str | list[dict]:
    if not args:
        return step_mod.render_session_help()
    if len(args) == 1 and args[0] in _HELP_STATIC_TOPICS:
        return getattr(step_mod, _HELP_STATIC_TOPICS[args[0]])()
    if len(args) == 1 and args[0] in {"run", "stage"}:
        return getattr(step_mod, f"{args[0].upper()}_USAGE")
    if args[0] == "config":
        query = " ".join(args[1:])
        content = step_mod.render_help_config(query) if query else step_mod.render_help_config()
        return [_result_node(content, step_mod=step_mod, context=context)]
    query = " ".join(args)
    render_topic = getattr(step_mod, "render_help_topic", None)
    content = render_topic(query) if callable(render_topic) else None
    if content is not None:
        return content
    raise ValueError("usage: /help")


def handle_config_help_commands(
    command: str,
    args: list[str],
    *,
    step_mod,
    context: OperatorCommandContext,
) -> list[dict] | None:
    registry = get_default_operator_command_registry()
    if registry.has_command(command):
        return registry.dispatch(command, args, context=context, step_mod=step_mod)
    return None
