import json
import os
import re
from collections.abc import Iterator
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..config import (
    OperatorConfig,
    apply_overrides,
    config_from_discovered_paths,
    valid_config_keys,
)
from ..config_assets import (
    DEFAULT_CONFIG_ASSET_SOURCE,
    apply_provider_profile_sources,
    default_asset_keys,
    flatten_endpoint_fields,
)
from ..graph import POLICY_SCOPES, active_config_overrides, read_log
from ..llm import Settings
from .policy import PolicyResolver

# Single source of truth for runtime secrets set within a process session.
RUNTIME_SECRETS: dict[str, str] = {}
_ENV_SOURCE_VARS: dict[str, str] = {
    "llm.base_url": "TOAS_LLM_BASE_URL",
    "llm.model": "TOAS_LLM_MODEL",
    "llm.wire.user_agent": "TOAS_LLM_USER_AGENT",
    "generation.id_slot": "TOAS_LLM_ID_SLOT",
    "generation.cache_prompt": "TOAS_LLM_CACHE_PROMPT",
}


def load_operator_config_for_workdir(
    workdir: str | Path,
    *,
    events: list[dict] | None = None,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> OperatorConfig:
    wd = Path(workdir).resolve()
    file_config = config_from_discovered_paths(workdir=wd)
    if events is None:
        events_path = wd / ".toas" / "events.jsonl"
        events = read_log(str(events_path)) if events_path.exists() else []
    session_overrides = active_config_overrides(events, head_id=head_id, lineage_ids=lineage_ids)
    return apply_overrides(file_config, session_overrides)


def stream_flags_for_workdir(workdir: str | Path) -> tuple[bool, bool]:
    try:
        operator_config = load_operator_config_for_workdir(workdir)
    except Exception:
        operator_config = OperatorConfig()

    return PolicyResolver().resolve_stream_flags(operator_config)


def has_nested_key(nested: dict, dotted_key: str) -> bool:
    return PolicyResolver.has_nested_key(nested, dotted_key)


def settings_for_runtime(
    operator_config: OperatorConfig,
    *,
    session_overrides: dict | None = None,
    runtime_secrets: dict[str, str] | None = None,
) -> tuple[Settings, dict[str, str]]:
    secrets = runtime_secrets if runtime_secrets is not None else RUNTIME_SECRETS
    resolved = PolicyResolver().resolve_settings(
        operator_config,
        session_overrides=session_overrides,
        runtime_secrets=secrets,
    )
    return resolved.settings, resolved.sources


def _toml_literal(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_literal(v) for v in value) + "]"
    if isinstance(value, dict):
        entries = [f"{key} = {_toml_literal(val)}" for key, val in value.items() if val is not None]
        return "{ " + ", ".join(entries) + " }"
    return _toml_literal(str(value))


def _toml_table_key(value: str) -> str:
    return value if re.fullmatch(r"[A-Za-z0-9_-]+", value) else json.dumps(value)


def _target_toml_lines(targets: object) -> list[str]:
    if not isinstance(targets, (list, tuple)):
        return []
    lines: list[str] = []
    for target in targets:
        if not isinstance(target, dict):
            continue
        target_id = str(target.get("id", "")).strip()
        if not target_id:
            continue
        table = f"llm.targets.{_toml_table_key(target_id)}"
        lines.append(f"[{table}]")
        for key in ("endpoint", "model", "tags", "notes"):
            value = target.get(key)
            if value not in (None, "", (), []):
                lines.append(f"{key} = {_toml_literal(value)}")
        generation = target.get("generation")
        if isinstance(generation, dict):
            values = {key: value for key, value in generation.items() if value is not None}
            if values:
                lines.append("")
                lines.append(f"[{table}.generation]")
                for key, value in values.items():
                    lines.append(f"{key} = {_toml_literal(value)}")
        lines.append("")
    return lines


def _endpoint_toml_lines(config: OperatorConfig) -> list[str]:
    lines = ["[llm.endpoints]", "__replace__ = true", ""]
    for endpoint in config.llm.endpoints:
        data = asdict(endpoint)
        data.pop("id")
        if profile := config.llm.wire.endpoint_profiles.get(endpoint.id):
            data["profile"] = profile
        lines.append(f"[llm.endpoints.{_toml_table_key(endpoint.id)}]")
        lines.extend(f"{key} = {_toml_literal(value)}" for key, value in data.items())
        lines.append("")
    return lines


def _wire_toml_lines(wire: dict) -> list[str]:
    lines = [
        "[llm.wire]",
        f"reasoning_roundtrip_destinations = {_toml_literal(wire['reasoning_roundtrip_destinations'])}",
        "",
    ]
    for group, routes in wire["native_lanes"].items():
        for route_id, profile in routes.items():
            lines.extend(
                [
                    f"[llm.wire.native_lanes.{group}.{_toml_table_key(route_id)}]",
                    *(f"{key} = {_toml_literal(value)}" for key, value in profile.items()),
                    "",
                ]
            )
    return lines


def serialize_operator_config_toml(config: OperatorConfig) -> str:
    nested = asdict(config)
    lines: list[str] = []
    for section in (
        "extraction",
        "generation",
        "llm",
        "runtime",
        "health_timing",
        "storage",
        "capability_advertisement",
        "backend",
        "backend_startup",
    ):
        values = nested[section]
        lines.append(f"[{section}]")
        for key, value in values.items():
            if (
                section == "llm" and key in {"endpoints", "targets", "effort_mappings", "wire"}
            ) or (
                section in {"capability_advertisement", "generation", "health_timing"}
                and value is None
            ):
                continue
            lines.append(f"{key} = {_toml_literal(value)}")
        lines.append("")
        if section == "llm":
            lines.extend(_endpoint_toml_lines(config))
            lines.extend(_target_toml_lines(values.get("targets")))
            lines.extend(_wire_toml_lines(values["wire"]))
            for endpoint, models in config.llm.effort_mappings.items():
                for model, mapping in models.items():
                    key_path = ".".join(_toml_table_key(key) for key in (endpoint, model))
                    lines.extend(
                        [
                            f"[llm.effort_mappings.{key_path}]",
                            f"path = {_toml_literal(mapping.path)}",
                            f"values = {_toml_literal(mapping.values)}",
                            "",
                        ]
                    )
    return "\n".join(lines).rstrip() + "\n"


@lru_cache(maxsize=1)
def _base_default_sources() -> dict[str, str]:
    default_keys = default_asset_keys()
    return {
        key: DEFAULT_CONFIG_ASSET_SOURCE if key in default_keys else "default"
        for key in valid_config_keys()
    }


def _nested_dotted_keys(nested: dict[str, Any], prefix: str = "") -> Iterator[str]:
    for key, value in nested.items():
        dotted = f"{prefix}.{key}" if prefix else key
        yield dotted
        if isinstance(value, dict):
            yield from _nested_dotted_keys(value, dotted)


def _format_policy_source_entry(entry: Any) -> str:
    scope = entry.get("scope", "session") if isinstance(entry, dict) else str(entry)
    source_id = entry.get("source_id") if isinstance(entry, dict) else None
    return f"{scope} ({source_id})" if source_id else scope


def _apply_nested_source(sources: dict[str, str], nested: dict, label: str) -> None:
    for dotted in _nested_dotted_keys(nested):
        if dotted in sources:
            sources[dotted] = label
        if dotted == "shell.allowed_commands":
            sources["shell.allowed"] = label


def _apply_file_key_sources(sources: dict[str, str], file_key_sources: dict[str, str]) -> None:
    for key, src in file_key_sources.items():
        if key in sources and src:
            sources[key] = src
    if not file_key_sources.get("shell.allowed") and "shell.allowed_commands" in file_key_sources:
        sources["shell.allowed"] = file_key_sources["shell.allowed_commands"]


def _apply_policy_sources(sources: dict[str, str], policy_sources: dict[str, Any]) -> None:
    for key, entry in policy_sources.items():
        if key in sources:
            sources[key] = _format_policy_source_entry(entry)
    if "shell.allowed" not in policy_sources and "shell.allowed_commands" in policy_sources:
        sources["shell.allowed"] = _format_policy_source_entry(
            policy_sources["shell.allowed_commands"]
        )


def build_config_sources(
    *,
    file_nested: dict,
    session_overrides: dict,
    operator_config: OperatorConfig,
    file_key_sources: dict[str, str] | None = None,
    legacy_config_paths: tuple[str, ...] | None = None,
    policy_sources: dict[str, dict[str, Any]] | None = None,
    config_diagnostics: tuple[Any, ...] | None = None,
) -> dict[str, str]:
    sources = dict(_base_default_sources())
    if operator_config.llm.endpoints:
        default_keys = default_asset_keys()
        for key in flatten_endpoint_fields(operator_config):
            sources.setdefault(
                key, DEFAULT_CONFIG_ASSET_SOURCE if key in default_keys else "default"
            )
    for key, env_var in _ENV_SOURCE_VARS.items():
        if os.environ.get(env_var, "").strip():
            sources[key] = "env"
    if file_nested:
        _apply_nested_source(sources, file_nested, "config_file")
    if file_key_sources:
        _apply_file_key_sources(sources, file_key_sources)
    if session_overrides:
        _apply_nested_source(sources, session_overrides, "session_override")
    if policy_sources:
        _apply_policy_sources(sources, policy_sources)
    apply_provider_profile_sources(
        sources,
        operator_config=operator_config,
        file_nested=file_nested,
        session_overrides=session_overrides,
        file_key_sources=file_key_sources,
        policy_sources=policy_sources,
    )
    if legacy_config_paths:
        sources["__migration__"] = "legacy llm.backends: " + ", ".join(legacy_config_paths)
    if config_diagnostics:
        sources["__diagnostics__"] = "; ".join(d.summary() for d in config_diagnostics)
    return sources


def extract_node_policy_updates(node: dict) -> list[dict]:
    updates: list[dict] = []
    if "policy_updates" in node and isinstance(node["policy_updates"], (list, tuple)):
        updates.extend(item for item in node["policy_updates"] if isinstance(item, dict))
    if "policy_update" in node and isinstance(node["policy_update"], dict):
        updates.append(node["policy_update"])

    legacy_target = node.get("target_selection_update")
    if isinstance(legacy_target, dict):
        action = legacy_target.get("action")
        target_id = legacy_target.get("target_id")
        if action in {"set", "unset"}:
            if action == "unset":
                updates.append({"key": "llm.target", "scope": "session", "action": "unset"})
            elif isinstance(target_id, str) and target_id.strip():
                updates.append(
                    {
                        "key": "llm.target",
                        "scope": "session",
                        "action": "set",
                        "value": target_id.strip(),
                    }
                )

    legacy_shell = node.get("shell_scope_update")
    if isinstance(legacy_shell, dict):
        scope = legacy_shell.get("scope", "session")
        action = legacy_shell.get("action")
        grant = legacy_shell.get("grant")
        grants = legacy_shell.get("grants")
        if isinstance(scope, str) and isinstance(action, str):
            if action == "reset":
                updates.append({"key": "shell.allowed", "scope": scope, "action": "reset"})
            elif action in {"add", "remove", "unset"}:
                values = (
                    list(grants)
                    if isinstance(grants, (list, tuple))
                    else ([grant] if isinstance(grant, str) and grant else [])
                )
                if values:
                    updates.append(
                        {"key": "shell.allowed", "scope": scope, "action": action, "value": values}
                    )

    valid: list[dict] = []
    for update in updates:
        key = update.get("key")
        scope = update.get("scope")
        action = update.get("action")
        value = update.get("value")
        if not isinstance(key, str) or not isinstance(scope, str) or not isinstance(action, str):
            continue
        if scope not in POLICY_SCOPES:
            continue
        item: dict[str, Any] = {"key": key, "scope": scope, "action": action}
        if value is not None:
            item["value"] = value
        valid.append(item)
    return valid
