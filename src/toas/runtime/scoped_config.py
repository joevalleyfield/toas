"""File-backed edits to a single scoped config.toml layer."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import tomllib

from ..config import discover_config_paths
from ..config_overrides import delete_config_override, endpoint_snapshot_map
from ..config_parsing import config_key_parts
from .policy_edges import _toml_literal, _toml_table_key

CONFIG_FILE_SCOPES = frozenset({"global", "user", "workspace"})
CONFIG_SCOPES = frozenset({"global", "user", "workspace", "session"})


def _serialize_toml_table(
    mapping: dict[str, Any], *, prefix: tuple[str, ...] = (), emit_header: bool = True
) -> list[str]:
    lines: list[str] = []
    scalar_items: list[tuple[str, Any]] = []
    table_items: list[tuple[str, dict[str, Any]]] = []
    array_table_items: list[tuple[str, list[dict[str, Any]]]] = []

    for key, value in mapping.items():
        if isinstance(value, dict):
            table_items.append((key, value))
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            array_table_items.append((key, value))
        else:
            scalar_items.append((key, value))

    if emit_header and prefix and (scalar_items or not mapping):
        header = ".".join(_toml_table_key(part) for part in prefix)
        lines.append(f"[{header}]")
    for key, value in scalar_items:
        lines.append(f"{_toml_table_key(key)} = {_toml_literal(value)}")
    if scalar_items and (table_items or array_table_items):
        lines.append("")

    for idx, (key, subtable) in enumerate(table_items):
        sub_lines = _serialize_toml_table(subtable, prefix=(*prefix, key))
        if sub_lines:
            lines.extend(sub_lines)
            if idx + 1 < len(table_items) or array_table_items:
                lines.append("")

    for idx, (key, items) in enumerate(array_table_items):
        header = ".".join(_toml_table_key(part) for part in (*prefix, key))
        for item_idx, item in enumerate(items):
            lines.append(f"[[{header}]]")
            lines.extend(_serialize_toml_table(item, prefix=(*prefix, key), emit_header=False))
            if item_idx + 1 < len(items) or idx + 1 < len(array_table_items):
                lines.append("")

    return lines


def _serialize_toml_document(data: dict[str, Any]) -> str:
    lines = _serialize_toml_table(data)
    if not lines:
        return ""
    return "\n".join(lines).rstrip() + "\n"


def _set_nested_key(data: dict[str, Any], parts: list[str], value: Any) -> None:
    cursor: dict[str, Any] = data
    for part in parts[:-1]:
        existing = cursor.get(part)
        if existing is None:
            existing = {}
            cursor[part] = existing
        elif not isinstance(existing, dict):
            raise ValueError(f"cannot set nested key under non-table `{part}`")
        cursor = existing
    cursor[parts[-1]] = value


def resolve_scoped_config_path(scope: str, *, workdir: Path | None = None) -> Path:
    if scope not in CONFIG_FILE_SCOPES:
        raise ValueError(f"invalid file config scope: {scope}")
    system, user, legacy_user, workspace, legacy_workspace, *_ = discover_config_paths(
        workdir=(workdir or Path.cwd()).expanduser().resolve()
    )
    targets = {
        "global": system,
        "user": legacy_user if legacy_user.is_file() else user,
        "workspace": legacy_workspace if legacy_workspace.is_file() else workspace,
    }
    return targets[scope].resolve()


def _edit_scoped_toml(path: Path, mutate) -> Path:
    lock_path = path.with_name(f".{path.name}.toas-lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("x"):
            pass
    except OSError as exc:
        raise ValueError(f"cannot lock config {path}: {exc}") from exc

    temporary = None
    try:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        parsed = tomllib.loads(current) if current.strip() else {}
        parsed = mutate(parsed)
        rendered = _serialize_toml_document(parsed)
        if tomllib.loads(rendered) != parsed:
            raise ValueError("cannot preserve existing config values")
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as output:
            temporary = Path(output.name)
            output.write(rendered)
        if path.exists():
            temporary.chmod(path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot update config {path}: {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        lock_path.unlink()
    return path


def write_scoped_config_value(
    scope: str,
    dotted_key: str,
    *,
    action: str,
    value: Any = None,
    workdir: Path | None = None,
) -> Path:
    path = resolve_scoped_config_path(scope, workdir=workdir)

    def _mutate(parsed: dict[str, Any]) -> dict[str, Any]:
        parts = config_key_parts(dotted_key)
        if parts[:2] == ["llm", "endpoints"]:
            llm = parsed.get("llm", {})
            if isinstance(llm.get("endpoints"), list):
                llm["endpoints"] = endpoint_snapshot_map(llm["endpoints"])
        if action == "set" and value is not None:
            _set_nested_key(parsed, parts, list(value) if isinstance(value, tuple) else value)
            return parsed
        return delete_config_override(parsed, dotted_key)

    return _edit_scoped_toml(path, _mutate)


def _store_env_active(
    parsed: dict[str, Any], shell: dict[str, Any], env_cfg: dict[str, Any], active: list[str]
) -> dict[str, Any]:
    if active:
        parsed["shell"] = {**shell, "environment": {**env_cfg, "active": active}}
        return parsed
    remaining_env = {k: v for k, v in env_cfg.items() if k != "active"}
    if remaining_env:
        parsed["shell"] = {**shell, "environment": remaining_env}
        return parsed
    remaining_shell = {k: v for k, v in shell.items() if k != "environment"}
    if remaining_shell:
        parsed["shell"] = remaining_shell
    else:
        parsed.pop("shell", None)
    return parsed


def _validated_env_tables(
    parsed: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    shell = parsed.get("shell") or {}
    if not isinstance(shell, dict):
        raise ValueError("shell must be a table")
    env_cfg = shell.get("environment") or {}
    if not isinstance(env_cfg, dict):
        raise ValueError("shell.environment must be a table")
    active_raw = env_cfg.get("active", [])
    if not isinstance(active_raw, list) or not all(isinstance(x, str) for x in active_raw):
        raise ValueError("shell.environment.active must be a list of strings")
    return shell, env_cfg, [x.strip() for x in active_raw if x.strip()]


def write_scoped_env_profile_selection(
    scope: str,
    action: str,
    profile_name: str,
    *,
    workdir: Path | None = None,
) -> Path:
    """Activate or deactivate a named environment profile in user or workspace config."""
    if scope not in {"user", "workspace"}:
        raise ValueError(f"invalid file profile scope: {scope}")
    if action not in {"use", "unuse"}:
        raise ValueError(f"invalid profile selection action: {action}")
    path = resolve_scoped_config_path(scope, workdir=workdir)

    def _mutate(parsed: dict[str, Any]) -> dict[str, Any]:
        shell, env_cfg, active = _validated_env_tables(parsed)
        if action == "use":
            next_active = [x for x in active if x != profile_name] + [profile_name]
            return _store_env_active(parsed, shell, env_cfg, next_active)
        if profile_name not in active:
            raise ValueError(
                f"environment profile {profile_name!r} is not active in {scope} config ({path})"
            )
        return _store_env_active(parsed, shell, env_cfg, [x for x in active if x != profile_name])

    return _edit_scoped_toml(path, _mutate)
