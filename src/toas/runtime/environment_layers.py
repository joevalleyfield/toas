"""Config-layer composition and source discovery for shell.environment."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .environment_policy import (
    EnvironmentPolicy,
    EnvironmentProfile,
    RuntimeEnvironmentBinding,
    binding_selector_key,
)


def parse_env_profiles(raw: object, *, profile_cls: Any = EnvironmentProfile) -> list[Any]:
    profiles: list[Any] = []
    if not isinstance(raw, (list, tuple)):
        return profiles
    for item in raw:
        if isinstance(item, profile_cls):
            profiles.append(item)
        elif isinstance(item, dict) and (name := str(item.get("name", "")).strip()):
            rv = item.get("variables", {})
            variables = (
                tuple((str(k), str(v)) for k, v in rv.items())
                if isinstance(rv, dict)
                else tuple(
                    (str(p[0]), str(p[1]))
                    for p in rv
                    if isinstance(p, (list, tuple)) and len(p) == 2
                )
            )
            prepend = item.get("path_prepend", ())
            append = item.get("path_append", ())
            profiles.append(
                profile_cls(
                    name=name,
                    variables=variables,
                    path_prepend=tuple(str(p) for p in prepend if str(p))
                    if isinstance(prepend, (list, tuple))
                    else (),
                    path_append=tuple(str(p) for p in append if str(p))
                    if isinstance(append, (list, tuple))
                    else (),
                )
            )
    return profiles


def parse_env_bindings(raw: object, *, binding_cls: Any = RuntimeEnvironmentBinding) -> list[Any]:
    bindings: list[Any] = []
    if not isinstance(raw, (list, tuple)):
        return bindings
    for item in raw:
        if isinstance(item, binding_cls):
            bindings.append(item)
        elif (
            isinstance(item, dict)
            and (sel := str(item.get("selector", "")).strip())
            and (prof := str(item.get("profile", "")).strip())
        ):
            bindings.append(
                binding_cls(
                    selector=sel,
                    profile=prof,
                    mode=str(item.get("mode", "merge")).strip().lower() or "merge",
                )
            )
    return bindings


def parse_active_profile_names(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    seen: list[str] = []
    for item in raw:
        name = str(item).strip()
        if name and name not in seen:
            seen.append(name)
    return tuple(seen)


def merge_environment_policy_data(
    base_env: Mapping[str, Any], override_env: object, *, classes: Mapping[str, Any]
) -> Any:
    """Compose EnvironmentPolicy fields across config layers without clobbering distinct entries."""
    prof_cls = classes.get("EnvironmentProfile", EnvironmentProfile)
    bind_cls = classes.get("RuntimeEnvironmentBinding", RuntimeEnvironmentBinding)
    policy_cls = classes.get("EnvironmentPolicy", EnvironmentPolicy)
    over = override_env if isinstance(override_env, Mapping) else {}
    by_name = {
        p.name: p for p in parse_env_profiles(base_env.get("profiles", ()), profile_cls=prof_cls)
    }
    for prof in parse_env_profiles(over.get("profiles", ()), profile_cls=prof_cls):
        by_name[prof.name] = prof
    by_sel = {
        binding_selector_key(b.selector): b
        for b in parse_env_bindings(base_env.get("bindings", ()), binding_cls=bind_cls)
    }
    for binding in parse_env_bindings(over.get("bindings", ()), binding_cls=bind_cls):
        by_sel[binding_selector_key(binding.selector)] = binding
    base_active = parse_active_profile_names(base_env.get("active", ()))
    over_active = parse_active_profile_names(over.get("active", ()))
    merged_active = tuple(
        [name for name in base_active if name not in over_active] + list(over_active)
    )
    return policy_cls(
        mode=str(over.get("mode", base_env.get("mode", "inherit"))),
        profiles=tuple(by_name.values()),
        bindings=tuple(by_sel.values()),
        active=merged_active,
    )


def merge_shell_environment_dicts(
    base_env: Mapping[str, Any], over_env: Mapping[str, Any]
) -> dict[str, Any]:
    """Compose raw shell.environment config dicts across layers."""
    merged = merge_environment_policy_data(base_env, over_env, classes={})
    return {
        "mode": merged.mode,
        "profiles": [
            {
                "name": p.name,
                "variables": dict(p.variables),
                "path_prepend": list(p.path_prepend),
                "path_append": list(p.path_append),
            }
            for p in merged.profiles
        ],
        "bindings": [
            {"selector": b.selector, "profile": b.profile, "mode": b.mode} for b in merged.bindings
        ],
        "active": list(merged.active),
    }


def record_environment_sources(
    sources: dict[str, str], *, env_nested: object, scope: str, path: str
) -> None:
    """Record winning scope and source path for profiles, bindings, and active selections."""
    if not isinstance(env_nested, Mapping):
        return
    for prof in parse_env_profiles(env_nested.get("profiles", ())):
        sources[f"env.profile.{prof.name}"] = scope
        sources[f"env.profile_path.{prof.name}"] = path
    for name in parse_active_profile_names(env_nested.get("active", ())):
        sources[f"env.active.{name}"] = scope
        sources[f"env.active_path.{name}"] = path
    for binding in parse_env_bindings(env_nested.get("bindings", ())):
        sources[f"env.binding.{binding.selector}"] = scope


def discover_environment_sources(
    *,
    workdir: Path,
    home: Path | None = None,
    session_overrides: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Discover per-layer scope/path metadata for shell.environment entries."""
    from ..config import discover_config_layers, load_file_config_with_diagnostics

    sources: dict[str, str] = {}
    for scope, candidate in discover_config_layers(workdir=workdir, home=home):
        loaded, _ = load_file_config_with_diagnostics(candidate)
        env_nested = (
            loaded.get("shell", {}).get("environment") if isinstance(loaded, dict) else None
        )
        record_environment_sources(sources, env_nested=env_nested, scope=scope, path=str(candidate))
    if isinstance(session_overrides, Mapping):
        shell = session_overrides.get("shell")
        record_environment_sources(
            sources,
            env_nested=shell.get("environment") if isinstance(shell, Mapping) else None,
            scope="session",
            path="session_override",
        )
    return sources
