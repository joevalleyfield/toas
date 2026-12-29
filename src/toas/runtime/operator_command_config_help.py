from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import config_parsing
from ..assets.help_catalog import (
    load_config_help_catalog,
    render_config_navigation,
    resolve_config_help_keys,
    resolve_config_help_topic,
)
from ..assets.presentation_loader import render_template
from ..config import OperatorConfig
from .operator_command_context import OperatorCommandContext
from .operator_command_registry import (
    build_command_result_node,
    get_default_operator_command_registry,
)
from .operator_config_endpoint_ops import config_endpoint_result
from .scoped_config import CONFIG_FILE_SCOPES, CONFIG_SCOPES, write_scoped_config_value

_PROJECT_CONFIG_DEFAULT_PATH = ".toas/config.toml"
_YAML_POSITION_COMPAT_NOTE = (
    "note: extraction.yaml_position is compatibility-only for legacy plan extraction; "
    "execution follows transcript source order."
)

_CONFIG_USAGE = (
    "usage: /config [show|list] [FILTER] [--flat] [--sources] | /config paths | /config values <key> | "
    "/config set <key> <value> [--scope <global|user|workspace|session>] | "
    "/config unset <key> [--scope <global|user|workspace|session>] "
    "| /config endpoint [list|add|set|remove|capture] ... | /config target [list|add|set|remove] ... | /config restore | /config load [path] | /config save [path] | /config secret ..."
)

_TARGET_USAGE = "usage: /config target [list|add|set|remove|show] ...\n  set NAME FIELD VALUE\n  NAME set FIELD VALUE"
_ENDPOINT_BOOTSTRAP_USAGE = (
    "usage: /config endpoint bootstrap NAME BASE_URL "
    "[--refresh] [--targets | --target MODEL [--select]]"
)
_TARGET_FIELDS = {
    "endpoint",
    "model",
    "generation.thinking_mode",
    "generation.thinking_budget_tokens",
    "generation.max_tokens",
    "generation.max_retries",
    "generation.retry_delay_s",
    "generation.transport_mode",
    "generation.effort",
    "generation.avoid_terms",
    "generation.id_slot",
    "generation.cache_prompt",
    "tags",
    "notes",
}


def _result_node(
    content: str, *, step_mod: Any = None, context: OperatorCommandContext, **fields: Any
) -> dict:
    return build_command_result_node(
        content, context=context, source="command.config", fenced=True, **fields
    )


def _config_show_filter(args: list[str]) -> tuple[str | None, bool, bool]:
    show_sources = False
    show_flat = False
    filters: list[str] = []
    for arg in args:
        if arg == "--sources":
            show_sources = True
        elif arg == "--flat":
            show_flat = True
        else:
            filters.append(arg)
    if len(filters) > 1:
        raise ValueError("usage: /config show [filter] [--flat] [--sources]")
    return (filters[0] if filters else None), show_sources, show_flat


def _config_entrypoint_result(*, step_mod: Any = None, context: OperatorCommandContext) -> str:
    lines = [
        "config: inspect or change configuration",
        "",
        "usage:",
        "  /config show [FILTER] [--flat] [--sources]  inspect effective values",
        "  /config show --flat                inspect all keys as flat key/value data",
        "  /config show --sources             inspect all keys with winning sources",
        "  /config show models --flat         inspect model keys as flat key/value data",
        "  /config show <topic-or-key>       inspect a focused key/topic view",
        "  /config values KEY                 inspect allowed choices",
        "  /config set KEY VALUE [--scope SCOPE]  session by default",
        "  /config unset KEY [--scope SCOPE]      scopes: session, workspace, user, global",
        "  /config paths                      list the discovered config files",
        "  /config endpoint ...               define or inspect endpoints",
        "  /config target ...                 define or inspect model targets",
        "",
        "more:",
        "  /help config                       concepts and discovery",
        "  /config --help                    complete config syntax",
        "  /config show                       curated effective overview",
        "  /config show --flat                exhaustive flat key/value listing",
        "  /config show --sources            exhaustive key/provenance escape hatch",
    ]
    diagnostic_notice = (context.config_sources or {}).get("__diagnostics__")
    if diagnostic_notice:
        lines = [
            "warning: configuration file parse error:",
            f"  {diagnostic_notice}",
            "  file was ignored; using lower precedence or defaults.",
            "",
        ] + lines
    return "\n".join(lines)


def _config_key_matches(keys: list[str], filter_text: str | None) -> list[str]:
    if filter_text is None:
        return list(keys)
    topic_keys = resolve_config_help_keys(filter_text, keys)
    if topic_keys is not None:
        return topic_keys
    query = filter_text.strip().casefold()
    if not query:
        raise ValueError("usage: /config show [filter] [--sources]")

    exact = [key for key in keys if key.casefold() == query]
    if exact:
        return exact

    prefix = [key for key in keys if key.casefold().startswith(query + ".")]
    if prefix:
        return sorted(prefix)

    query_tokens = {token for token in re.split(r"[._-]+", query) if token}
    token_matches = []
    for key in keys:
        key_tokens = {token for token in re.split(r"[._-]+", key.casefold()) if token}
        if query_tokens <= key_tokens:
            token_matches.append(key)
    return sorted(token_matches)


def _effective_config_values(
    flat: dict[str, object],
    *,
    step_mod,
    events: list[dict] | None = None,
    config: OperatorConfig | None = None,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> dict[str, object]:
    values = dict(flat)
    runtime_settings = None
    for key in ("llm.base_url", "llm.model"):
        if values.get(key) != "":
            continue
        if runtime_settings is None:
            runtime_settings = step_mod.Settings.from_env()
        fallback = {
            "llm.base_url": runtime_settings.llm_base_url,
            "llm.model": runtime_settings.llm_model,
        }
        values[key] = fallback[key]
    if events is not None and config is not None:
        from ..graph import active_policy_state

        policy = active_policy_state(events, head_id=head_id, lineage_ids=lineage_ids)
        if "llm.target" in policy.get("effective", {}) and not values.get("llm.target"):
            values["llm.target"] = policy["effective"]["llm.target"]
    return values


def _display_value(value: object, *, unset: str = "(unset)") -> str:
    if value is None or value == "" or value == () or value == []:
        return unset
    return str(value)


def _render_target_list_lines(targets: Sequence[Any], config: OperatorConfig) -> list[str]:
    """Render the list of configured model targets."""
    if not targets:
        return ["no configured model targets"]
    from .model_targets import resolve_target_generation

    lines = ["configured model targets:"]
    for target in targets:
        endpoint = target.endpoint or "(default)"
        model = target.model or "(inferred)"
        effort = resolve_target_generation(config, target).effort or "(unset)"
        lines.append(f"- {target.id}: endpoint={endpoint}, model={model}, effort={effort}")
    return lines


def _config_overview(*, step_mod: Any, context: OperatorCommandContext) -> str:
    """Render the operator-facing effective configuration summary."""
    from .model_targets import (
        resolve_branch_model_selection,
        resolve_model_target,
        resolve_target_generation,
        resolve_target_invocation,
    )
    from .policy_edges import settings_for_runtime

    settings, _sources = settings_for_runtime(context.config, runtime_secrets={})
    route_config, active_id = resolve_branch_model_selection(
        working=context.working, events=context.events, config=context.config
    )
    active_target = resolve_model_target(route_config, active_id) if active_id else None
    invocation = (
        resolve_target_invocation(
            route_config,
            active_target,
            settings,
            secret_resolver=lambda **_kwargs: "",
        )
        if active_target is not None
        else None
    )
    effective_settings = invocation.settings if invocation is not None else settings
    generation = (
        resolve_target_generation(route_config, active_target)
        if active_target is not None
        else context.config.generation
    )
    known_models = {
        model_id
        for endpoint in context.config.llm.endpoints
        for model_id in endpoint.models
        if model_id
    }
    avoid_terms = len(generation.avoid_terms)

    rendered = render_template(
        "config",
        "overview",
        active_target=active_id or "(none)",
        active_endpoint=effective_settings.llm_base_url or "(unset)",
        active_model=effective_settings.llm_model or "(unresolved)",
        transport=effective_settings.llm_transport_mode or "(default)",
        endpoints_count=len(context.config.llm.endpoints),
        targets_count=len(context.config.llm.targets),
        models_count=len(known_models),
        backend_mode=context.config.backend.mode,
        thinking_mode=generation.thinking_mode,
        thinking_budget=generation.thinking_budget_tokens or "(unset)",
        effort=generation.effort or "(unset)",
        max_tokens=generation.max_tokens or "(auto/unset)",
        max_retries=generation.max_retries,
        retry_delay_s=generation.retry_delay_s,
        avoid_terms=avoid_terms,
        shell_staging=context.config.extraction.shell_staging,
        projection_shape=context.config.extraction.projection_shape,
        streaming_mode=context.config.runtime.streaming_mode,
        thinking_stream_mode=context.config.runtime.thinking_stream_mode,
        prompt_progress_mode=context.config.runtime.prompt_progress_mode,
        async_runs=context.config.runtime.async_runs,
        assistant_timeout_s=context.config.shell.assistant_timeout_s,
        newline_style=context.config.tool_writes.newline_style,
    )

    lines = [rendered]
    migration_notice = (context.config_sources or {}).get("__migration__")
    if migration_notice:
        lines.extend(
            [
                "",
                "migration notice:",
                f"  {migration_notice}",
                "  loaded values were normalized into llm.endpoints.",
                "  /config save writes canonical endpoint configuration.",
            ]
        )
    diagnostic_notice = (context.config_sources or {}).get("__diagnostics__")
    if diagnostic_notice:
        lines.extend(
            [
                "",
                "warning: configuration file parse error:",
                f"  {diagnostic_notice}",
                "  file was ignored; using lower precedence or defaults.",
            ]
        )
    return "\n".join(lines)


def _config_models_overview(*, step_mod: Any, context: OperatorCommandContext) -> str:
    """Render model configuration as an operator-readable topology."""
    from .model_targets import resolve_branch_model_selection
    from .policy_edges import settings_for_runtime

    settings, _sources = settings_for_runtime(context.config, runtime_secrets={})
    route_config, active_id = resolve_branch_model_selection(
        working=context.working, events=context.events, config=context.config
    )
    if active_id:
        from .model_targets import (
            resolve_model_target,
            resolve_target_generation,
            resolve_target_invocation,
        )

        active_target = resolve_model_target(route_config, active_id)
        if active_target is not None:
            invocation = resolve_target_invocation(
                route_config,
                active_target,
                settings,
                secret_resolver=lambda **_kwargs: "",
            )
            if invocation is not None:
                settings = invocation.settings
            generation = resolve_target_generation(route_config, active_target)
        else:
            generation = context.config.generation
    else:
        generation = context.config.generation

    endpoints_lines: list[str] = []
    if context.config.llm.endpoints:
        for endpoint in context.config.llm.endpoints:
            models = ", ".join(endpoint.models) or "(none)"
            refreshed = endpoint.models_last_refreshed_at or "(never)"
            endpoints_lines.extend(
                [
                    f"  {endpoint.id}:",
                    f"    base URL: {_display_value(endpoint.base_url)}",
                    f"    default model: {_display_value(endpoint.default_model)}",
                    f"    known models: {models}",
                    f"    last refresh: {refreshed}",
                    f"    credentials: {endpoint.api_key_source} (ref {endpoint.api_key_ref})",
                ]
            )
    else:
        endpoints_lines.append("  (none)")
    endpoints_block = "\n".join(endpoints_lines)

    targets_lines: list[str] = []
    if context.config.llm.targets:
        for target in context.config.llm.targets:
            endpoint_id = target.endpoint or "(default)"
            model_id = target.model or "(inferred)"
            targets_lines.append(f"  {target.id}: endpoint={endpoint_id}, model={model_id}")
    else:
        targets_lines.append("  (none)")
    targets_block = "\n".join(targets_lines)

    return render_template(
        "config",
        "models_overview",
        active_target=active_id or "(none; using global fallback)",
        active_endpoint=_display_value(settings.llm_base_url),
        active_model=_display_value(settings.llm_model, unset="(unresolved)"),
        active_transport=_display_value(settings.llm_transport_mode, unset="(default)"),
        fallback_base_url=_display_value(context.config.llm.base_url),
        fallback_model=_display_value(context.config.llm.model),
        fallback_provider=_display_value(context.config.llm.provider),
        fallback_credentials=f"{context.config.llm.api_key_source} (ref {context.config.llm.api_key_ref})",
        fallback_thinking=generation.thinking_mode,
        active_effort=generation.effort or "(unset)",
        fallback_max_tokens=_display_value(generation.max_tokens, unset="(auto)"),
        endpoints_block=endpoints_block,
        targets_block=targets_block,
    )


def _config_execution_overview(*, step_mod: Any, context: OperatorCommandContext) -> str:
    """Render execution configuration as an operator-readable composed view."""
    shell = context.config.shell
    if hasattr(step_mod, "resolve_effective_shell_allowed") and context.events is not None:
        allowed = step_mod.resolve_effective_shell_allowed(
            context.working, context.config, context.events
        )
    else:
        allowed = shell.allowed_commands
    allowed_summary = (
        f"{len(allowed)} commands ({', '.join(allowed[:5])}...)"
        if len(allowed) > 8
        else (", ".join(allowed) or "(none)")
    )
    tool_writes = context.config.tool_writes

    return render_template(
        "config",
        "execution_overview",
        assistant_timeout_s=shell.assistant_timeout_s,
        user_sections=shell.user_sections,
        assistant_sections=shell.assistant_sections,
        show_silent=str(shell.show_silent).lower(),
        allowed_summary=allowed_summary,
        newline_style=tool_writes.newline_style,
    )


def _config_target_overview(
    target_id: str, *, step_mod: Any, context: OperatorCommandContext
) -> str:
    """Render details for a specific configured model target."""
    from ..backend_policy import apply_effort_mapping
    from ..config import EndpointRateLimitPolicy
    from .model_targets import (
        resolve_model_target,
        resolve_target_generation,
        resolve_target_invocation,
    )
    from .policy_edges import settings_for_runtime

    target = resolve_model_target(context.config, target_id)
    if target is None:
        choices = ", ".join(item.id for item in context.config.llm.targets) or "(none)"
        raise ValueError(f"unknown model target: {target_id}\navailable targets: {choices}")

    base_settings, _ = settings_for_runtime(context.config, runtime_secrets={})
    resolved_inv = resolve_target_invocation(
        context.config, target, base_settings, secret_resolver=lambda **_kw: ""
    )
    generation = resolve_target_generation(context.config, target)
    endpoint = (
        next((e for e in context.config.llm.endpoints if e.id == target.endpoint.strip()), None)
        if target.endpoint
        else None
    )

    endpoint_desc = (
        f"{target.endpoint} ({endpoint.base_url})"
        if endpoint and endpoint.base_url
        else target.endpoint or "(default)"
    )
    model_desc = target.model or (
        resolved_inv.settings.llm_model if resolved_inv else "(unresolved)"
    )

    rate_limit = endpoint.rate_limit if endpoint is not None else EndpointRateLimitPolicy()
    avoid_terms_str = ", ".join(generation.avoid_terms) if generation.avoid_terms else "(none)"

    rendered = render_template(
        "config",
        "target_overview",
        target_id=target.id,
        endpoint_desc=endpoint_desc,
        model_desc=model_desc,
        thinking_mode=generation.thinking_mode,
        thinking_budget=generation.thinking_budget_tokens or "(unset)",
        effort=generation.effort or "(unset)",
        effort_wire_outcome=(
            apply_effort_mapping(
                resolved_inv.generation,
                context.config,
                target.endpoint.strip(),
                resolved_inv.settings,
            ).effort_outcome
            or "suppressed (unset)"
        )
        if resolved_inv
        else "(unresolved)",
        max_tokens=generation.max_tokens or "(auto/unset)",
        transport_mode=generation.transport_mode,
        max_retries=generation.max_retries,
        retry_delay_s=generation.retry_delay_s,
        avoid_terms_str=avoid_terms_str,
        min_interval_s=rate_limit.min_interval_s,
        rpm_str=str(rate_limit.requests_per_minute)
        if rate_limit.requests_per_minute is not None
        else "(none)",
    )

    lines = [rendered]
    if target.tags:
        lines.extend(["", f"tags: {', '.join(target.tags)}"])
    if target.notes:
        lines.extend(["", f"notes: {target.notes}"])
    return "\n".join(lines)


def _config_show_result(args: list[str], *, step_mod, context: OperatorCommandContext) -> str:
    if args and args[0] in {"show", "list"}:
        if len(args) >= 3 and args[1] == "target":
            target_id = args[2].strip()
            return _config_target_overview(target_id, step_mod=step_mod, context=context)
        if len(args) == 2 and args[1] == "target":
            return _render_target_list(context, step_mod=step_mod)
    filter_text, show_sources, show_flat = _config_show_filter(
        args[1:] if args and args[0] in {"show", "list"} else args
    )

    head_id = (
        next((m.get("id") for m in reversed(context.working) if m.get("id")), None)
        if context.working
        else None
    )
    lineage_ids = {str(m["id"]) for m in context.working if m.get("id")} or None
    flat = _effective_config_values(
        step_mod.flatten_config(context.config),
        step_mod=step_mod,
        events=context.events,
        config=context.config,
        head_id=head_id,
        lineage_ids=lineage_ids,
    )
    flat["shell.allowed_commands"] = step_mod.resolve_effective_shell_allowed(
        context.working,
        context.config,
        context.events,
    )
    keys = _config_key_matches(list(flat), filter_text)
    model_topic = (
        resolve_config_help_topic(load_config_help_catalog(), filter_text) if filter_text else None
    )
    if filter_text is not None and not keys:
        return render_config_navigation(
            filter_text, model_topic, show_flat=show_flat, show_sources=show_sources
        )
    if (
        filter_text
        and model_topic is not None
        and model_topic.topic_id == "models"
        and not show_sources
        and not show_flat
    ):
        return _config_models_overview(step_mod=step_mod, context=context)
    if (
        filter_text
        and (
            filter_text == "shell"
            or (model_topic is not None and model_topic.topic_id == "execution")
        )
        and not show_sources
        and not show_flat
    ):
        return _config_execution_overview(step_mod=step_mod, context=context)
    if filter_text is None and not show_sources and not show_flat:
        return _config_overview(step_mod=step_mod, context=context)
    if show_sources:
        sources = context.config_sources or {}
        lines = [f"{k} = {flat[k]}    [source={sources.get(k, 'default')}]" for k in keys]
    else:
        lines = [f"{k} = {flat[k]}" for k in keys]

    diagnostic_notice = (context.config_sources or {}).get("__diagnostics__")
    if diagnostic_notice:
        header_lines = [
            "warning: configuration file parse error:",
            f"  {diagnostic_notice}",
            "  file was ignored; using lower precedence or defaults.",
            "",
        ]
        lines = header_lines + lines

    if filter_text is not None:
        lines.extend(
            [
                "",
                "next:",
                f"  /config show {filter_text} --sources",
                f"  /help config {filter_text}",
            ]
        )
        return "\n".join(lines)

    lines.extend(
        [
            "",
            "precedence stack (highest to lowest):",
            "  1. transient (branch-local policy)",
            "  2. session (working transcript session.md)",
            "  3. override (TOAS_CONFIG_OVERRIDE)",
            "  4. workspace (.toas/config.toml)",
            "  5. user (~/.config/toas/config.toml)",
            "  6. global (system config; relocatable with TOAS_SYSTEM_CONFIG)",
            "  7. asset:defaults.toml (packaged baseline defaults)",
            "  8. built-in defaults",
            "",
            "timing semantics:",
            "  - session overrides (via /config set) are written to durable events when the current step completes.",
            "  - changes take effect on the next step.",
            "",
            "runtime-adjustable by TOAS:",
            "  generation.*",
            "  extraction.*",
            "  llm.base_url",
            "  llm.model",
            "  runtime.*",
            "  shell.*",
            "  spill.*",
            "  tool_writes.*",
            "  backend.mode",
            "",
            "backend startup-only constraints:",
            "  backend_startup.*",
            "  (TOAS records these settings but backend restart/apply is separate)",
            "",
            "Quick edits:",
            "  /config set generation.thinking_mode disabled",
            "  /config set generation.thinking_mode enabled",
            "  /config set generation.thinking_budget_tokens 1024",
            "  /config set generation.max_tokens 4096",
            "  /config set generation.max_retries 2",
            "  /config set generation.retry_delay_s 0.25",
            "  /config set generation.transport_mode single_user_blob",
            "  /config set extraction.shell_staging auto",
            "  /config set llm.base_url http://localhost:8080/v1",
            "  /config set llm.model qwen3.5-35b-a3b",
            "  /config set runtime.context_budget_mode strict",
            "  /config set runtime.streaming_mode enabled",
            "  /config set runtime.async_runs enabled",
            "  /config set runtime.cancellation_mode enabled",
            "  /config set runtime.thinking_stream_mode enabled",
            "  /config set runtime.prompt_progress_mode enabled",
            "  /config set shell.assistant_timeout_s 120",
            "  /config set shell.allowed_commands echo,pwd,rg",
            "  /config set spill.safety_brake_lines 1000",
            "  /config set spill.safety_brake_bytes 100000",
            "  /config set tool_writes.newline_style auto",
            "  /config set tool_writes.newline_style lf",
            "  /config set tool_writes.newline_style crlf",
            "  /config set backend.mode managed-local",
            "  /config set backend_startup.thinking_budget_tokens 0",
            "  /config unset llm.model",
            "  /config restore",
            "  /config load ./.toas/config.toml",
            "  /config save ./.toas/config.toml",
            "  /config secret set llm_api_key <value>",
            "",
            "tool write newline policy:",
            "  - tool_writes.newline_style = auto preserves an existing file's detected newline style and defaults new files to LF",
            "  - tool_writes.newline_style = lf forces LF writes",
            "  - tool_writes.newline_style = crlf forces CRLF writes",
            "",
            "spill profiles & safety brake:",
            "  - [spill.profiles.bounded] in toas.toml / .toas/config.toml sets thresholds for bounded commands (default 500 lines / 50000 bytes)",
            "  - spill.safety_brake_lines and spill.safety_brake_bytes clamp per-call max_lines / max_bytes declarations",
            "",
            _YAML_POSITION_COMPAT_NOTE,
        ]
    )
    migration_notice = (context.config_sources or {}).get("__migration__")
    if migration_notice:
        lines.extend(
            [
                "",
                "migration notice:",
                f"  {migration_notice}",
                "  loaded values were normalized into llm.endpoints.",
                "  /config save writes canonical endpoint configuration.",
            ]
        )
    diagnostic_notice = (context.config_sources or {}).get("__diagnostics__")
    if diagnostic_notice:
        lines.extend(
            [
                "",
                "warning: configuration file parse error:",
                f"  {diagnostic_notice}",
                "  file was ignored; using lower precedence or defaults.",
            ]
        )
    return "\n".join(lines)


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
            message = f"{message}\n\n{_YAML_POSITION_COMPAT_NOTE}"
        return message
    lines = [
        f"{dotted_key}: allowed values",
        *(f"  - {choice}" for choice in choices),
        f"current value: {current_value}",
        "examples:",
        *(f"  /config set {dotted_key} {choice}" for choice in choices),
    ]
    if dotted_key == "extraction.yaml_position":
        lines.extend(["", _YAML_POSITION_COMPAT_NOTE])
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
            already_executed_indices=None,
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


def _validate_known_config_key(dotted_key: str, *, step_mod) -> None:
    keys = step_mod.valid_config_keys()
    if dotted_key not in keys and config_parsing.endpoint_config_field(dotted_key) is None:
        raise ValueError(
            f"unknown config key: {dotted_key}\nvalid keys: {', '.join(keys)}\ntry: /config show"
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
        lines.extend(["", _YAML_POSITION_COMPAT_NOTE])
    return "\n".join(lines), {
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


def _target_config_update(target_id: str, values: dict) -> dict:
    return {"llm": {"targets": {target_id: values}}}


def _target_id_for_model(endpoint_id: str, model_id: str) -> str:
    parts = []
    for value in (endpoint_id, model_id.rsplit("/", 1)[-1]):
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-._")
        if slug:
            parts.append(slug)
    return "-".join(parts)


def _known_endpoint(context: OperatorCommandContext, endpoint_id: str):
    return next(
        (endpoint for endpoint in context.config.llm.endpoints if endpoint.id == endpoint_id), None
    )


def _endpoint_config_dict(endpoint) -> dict:
    return {
        "id": endpoint.id,
        "base_url": endpoint.base_url,
        "default_model": endpoint.default_model,
        "models": list(endpoint.models),
        "api_key_source": endpoint.api_key_source,
        "api_key_ref": endpoint.api_key_ref,
        "provider": endpoint.provider,
        "tags": list(endpoint.tags),
        "notes": endpoint.notes,
        "models_last_refreshed_at": endpoint.models_last_refreshed_at,
        "model_observations": [
            {"id": item.id, "last_seen": item.last_seen} for item in endpoint.model_observations
        ],
    }


def _config_endpoint_bootstrap_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> str | tuple[str, dict]:
    if len(args) < 4 or args[1] != "bootstrap":
        raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
    endpoint_id = args[2].strip()
    base_url = args[3].strip()
    if not endpoint_id or not base_url:
        raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
    if _known_endpoint(context, endpoint_id) is not None:
        raise ValueError(
            f"endpoint already exists: {endpoint_id}\nhint: use /config endpoint set {endpoint_id}.<field> VALUE"
        )

    refresh = False
    all_targets = False
    target_model = None
    select = False
    i = 4
    while i < len(args):
        token = args[i]
        if token == "--refresh":
            if refresh:
                raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
            refresh = True
            i += 1
            continue
        if token == "--targets":
            if all_targets or target_model is not None:
                raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
            all_targets = True
            i += 1
            continue
        if token == "--target":
            if (
                target_model is not None
                or all_targets
                or i + 1 >= len(args)
                or not args[i + 1].strip()
            ):
                raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
            target_model = args[i + 1].strip()
            i += 2
            continue
        if token == "--select":
            if select:
                raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
            select = True
            i += 1
            continue
        raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)

    if select and target_model is None:
        raise ValueError("/config endpoint bootstrap --select requires --target MODEL")
    if all_targets and not refresh:
        raise ValueError("/config endpoint bootstrap target promotion requires --refresh")

    from ..config import EndpointCatalogEntry

    endpoint = EndpointCatalogEntry(id=endpoint_id, base_url=base_url)
    phase_lines = [f"endpoint definition: {endpoint_id} = {base_url}"]
    if refresh:
        from ..llm_harness import fetch_models
        from ..secrets import resolve_secret
        from .model_observations import merge_endpoint_model_ids, observe_endpoint_models
        from .policy_edges import settings_for_runtime

        base_settings, _sources = settings_for_runtime(context.config)
        settings = step_mod.Settings(
            llm_base_url=base_url,
            llm_api_key=resolve_secret(
                source=endpoint.api_key_source,
                ref=endpoint.api_key_ref,
                default=base_settings.llm_api_key,
            ),
            llm_model=base_settings.llm_model,
            llm_trace=base_settings.llm_trace,
            llm_transport_mode=base_settings.llm_transport_mode,
            llm_stream_mode=base_settings.llm_stream_mode,
            llm_provider=base_settings.llm_provider,
            llm_ca_file=base_settings.llm_ca_file,
        )
        observation = observe_endpoint_models(settings, fetcher=fetch_models)
        if observation["status"] != "ok":
            return (
                f"endpoint bootstrap failed during model refresh: {observation['status']}\n"
                f"error: {observation['error']}\n"
                "no endpoint or target changes were written"
            )
        refreshed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        endpoint = replace(
            merge_endpoint_model_ids(
                endpoint, observation.get("models", ()), observed_at=refreshed_at
            ),
            models_last_refreshed_at=refreshed_at,
        )
        phase_lines.append(f"model refresh: {len(endpoint.models)} known")

    additions: dict[str, dict[str, str]] = {}
    if all_targets:
        for model_id in endpoint.models:
            target_id = _target_id_for_model(endpoint_id, model_id)
            if target_id and not any(
                target.id == target_id for target in context.config.llm.targets
            ):
                additions[target_id] = {"endpoint": endpoint_id, "model": model_id}
        phase_lines.append(f"target promotion: {len(additions)} created")
    elif target_model is not None:
        if refresh and target_model not in endpoint.models:
            return (
                f"endpoint bootstrap could not find requested model: {target_model}\n"
                f"known models: {', '.join(endpoint.models) or '(none)'}\n"
                "no endpoint or target changes were written"
            )
        target_id = _target_id_for_model(endpoint_id, target_model)
        if any(target.id == target_id for target in context.config.llm.targets):
            raise ValueError(f"model target already exists: {target_id}")
        additions[target_id] = {"endpoint": endpoint_id, "model": target_model}
        phase_lines.append(f"target promotion: created {target_id}")

    config_endpoints = {endpoint.id: _endpoint_config_dict(endpoint)}
    llm_update: dict[str, object] = {"endpoints": config_endpoints}
    if additions:
        llm_update["targets"] = additions
    if select and target_model is not None:
        target_id = _target_id_for_model(endpoint_id, target_model)
        llm_update["target"] = target_id
        phase_lines.append(f"active selection: {target_id}")
    else:
        phase_lines.append("active selection: unchanged")
    return "endpoint bootstrap complete\n" + "\n".join(phase_lines), {
        "config_update": {"llm": llm_update}
    }


def _config_target_bulk_add_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> str | tuple[str, dict]:
    if (
        len(args) not in {4, 5}
        or args[2] != "--all-known"
        or (len(args) == 5 and args[4] != "--preview")
    ):
        raise ValueError("usage: /config target add --all-known ENDPOINT [--preview]")
    endpoint_id = args[3].strip()
    endpoint = _known_endpoint(context, endpoint_id)
    if endpoint is None:
        raise ValueError(
            f"unknown endpoint: {endpoint_id}\nhint: use /config endpoint add NAME BASE_URL"
        )
    known_models = tuple(dict.fromkeys(model.strip() for model in endpoint.models if model.strip()))
    if not known_models:
        return f"no known models for endpoint {endpoint_id}\nhint: use /models refresh {endpoint_id} first"
    existing = {target.id for target in context.config.llm.targets}
    additions: dict[str, dict[str, str]] = {}
    skipped: list[str] = []
    for model_id in known_models:
        target_id = _target_id_for_model(endpoint_id, model_id)
        if not target_id or target_id in existing or target_id in additions:
            skipped.append(target_id or model_id)
            continue
        additions[target_id] = {"endpoint": endpoint_id, "model": model_id}
    preview = len(args) == 5
    lines = [f"{'planned' if preview else 'created'} model targets for endpoint {endpoint_id}:"]
    lines.extend(
        f"- {target_id}: model={values['model']}" for target_id, values in additions.items()
    )
    if skipped:
        lines.extend(
            ["", "skipped existing targets:", *(f"- {target_id}" for target_id in skipped)]
        )
    if not additions:
        lines.append("(no new targets)")
    fields = {} if preview or not additions else {"config_update": {"llm": {"targets": additions}}}
    return "\n".join(lines), fields


def _render_target_list(context: OperatorCommandContext, *, step_mod: Any = None) -> str:
    lines = _render_target_list_lines(context.config.llm.targets, context.config)
    return "\n".join(lines)


def _parse_target_field(field: str, raw_value: str) -> tuple[str, object]:
    if field not in _TARGET_FIELDS:
        raise ValueError(f"target field must be one of {', '.join(sorted(_TARGET_FIELDS))}")
    if field in {
        "generation.thinking_budget_tokens",
        "generation.max_tokens",
        "generation.max_retries",
    }:
        try:
            value = int(raw_value)
        except ValueError as exc:
            raise ValueError(f"{field}: expected int") from exc
        if value < 0:
            raise ValueError(f"{field}: expected >= 0")
        return field, value
    if field == "generation.retry_delay_s":
        try:
            parsed_value = float(raw_value)
        except ValueError as exc:
            raise ValueError(f"{field}: expected float") from exc
        if parsed_value < 0:
            raise ValueError(f"{field}: expected >= 0")
        return field, parsed_value
    if field in {"tags", "generation.avoid_terms"}:
        return field, [part.strip() for part in raw_value.split(",") if part.strip()]
    if field == "generation.id_slot":
        return field, config_parsing.parse_optional_int_nonnegative(raw_value, dotted_key=field)
    if field == "generation.cache_prompt":
        return field, config_parsing.parse_optional_bool(raw_value, dotted_key=field)
    if field in {"generation.thinking_mode", "generation.transport_mode", "generation.effort"}:
        return field, config_parsing.parse_choice_value(raw_value, dotted_key=field)
    return field, raw_value


def _apply_target_set(
    target_id: str,
    field_arg: str,
    val_arg: str,
    *,
    context: OperatorCommandContext,
) -> tuple[str, dict]:
    if not any(target.id == target_id for target in context.config.llm.targets):
        raise ValueError(f"unknown model target: {target_id}")
    field, value = _parse_target_field(field_arg, val_arg)
    target_values = (
        {field: value}
        if "." not in field
        else {field.split(".", 1)[0]: {field.split(".", 1)[1]: value}}
    )
    return f"updated model target {target_id}.{field}", {
        "config_update": _target_config_update(target_id, target_values)
    }


def _config_target_result(
    args: list[str], *, step_mod: Any = None, context: OperatorCommandContext
) -> str | tuple[str, dict]:
    if len(args) < 2:
        raise ValueError(_TARGET_USAGE)
    if len(args) >= 3 and args[2] == "set":
        if len(args) != 5 or not args[1].strip():
            raise ValueError("usage: /config target <NAME> set FIELD VALUE")
        return _apply_target_set(args[1].strip(), args[3], args[4], context=context)
    if (len(args) >= 3 and args[2] == "show") or (
        len(args) == 2
        and any(target.id == args[1].strip() for target in context.config.llm.targets)
    ):
        return _config_target_overview(args[1].strip(), step_mod=step_mod, context=context)
    action = args[1]
    if action == "show":
        if len(args) != 3 or not args[2].strip():
            raise ValueError("usage: /config target show NAME")
        return _config_target_overview(args[2].strip(), step_mod=step_mod, context=context)
    if action == "list":
        if len(args) != 2:
            raise ValueError(_TARGET_USAGE)
        return _render_target_list(context, step_mod=step_mod)
    if action == "add":
        if args[2:3] == ["--all-known"]:
            return _config_target_bulk_add_result(args, step_mod=step_mod, context=context)
        if len(args) == 4:
            endpoint_id, model_id = args[2].strip(), args[3].strip()
            if not endpoint_id or not model_id:
                raise ValueError("usage: /config target add ENDPOINT MODEL")
            if _known_endpoint(context, endpoint_id) is None:
                raise ValueError(
                    f"unknown endpoint: {endpoint_id}\nhint: use /config endpoint add NAME BASE_URL"
                )
            target_id = _target_id_for_model(endpoint_id, model_id)
            if not target_id:
                raise ValueError("usage: /config target add ENDPOINT MODEL")
            if any(target.id == target_id for target in context.config.llm.targets):
                raise ValueError(f"model target already exists: {target_id}")
            values = {"endpoint": endpoint_id, "model": model_id}
        elif len(args) == 5 and args[2].strip() and args[3].strip() and args[4].strip():
            target_id = args[2].strip()
            if any(target.id == target_id for target in context.config.llm.targets):
                raise ValueError(f"model target already exists: {target_id}")
            if _known_endpoint(context, args[3].strip()) is None:
                raise ValueError(
                    f"unknown endpoint: {args[3].strip()}\nhint: use /config endpoint list"
                )
            values = {"endpoint": args[3].strip(), "model": args[4].strip()}
        else:
            raise ValueError("usage: /config target add NAME ENDPOINT MODEL")
        return f"added model target {target_id}", {
            "config_update": _target_config_update(target_id, values)
        }
    if action == "set":
        if len(args) != 5 or not args[2].strip():
            raise ValueError("usage: /config target set NAME FIELD VALUE")
        return _apply_target_set(args[2].strip(), args[3], args[4], context=context)
    if action == "remove":
        if len(args) != 3 or not args[2].strip():
            raise ValueError("usage: /config target remove NAME")
        target_id = args[2].strip()
        if not any(target.id == target_id for target in context.config.llm.targets):
            raise ValueError(f"unknown model target: {target_id}")
        return f"removed model target {target_id}", {
            "config_update": _target_config_update(target_id, {"__op__": "unset"})
        }
    raise ValueError(_TARGET_USAGE)


def _handle_config_endpoint(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> Any:
    if len(args) > 1 and args[1] == "bootstrap":
        return _config_endpoint_bootstrap_result(args, step_mod=step_mod, context=context)
    return config_endpoint_result(args, step_mod=step_mod, context=context)


_CONFIG_SUBCOMMANDS = {
    "show": _config_show_result,
    "list": _config_show_result,
    "secret": _config_secret_result,
    "set": _config_set_result,
    "values": _config_values_result,
    "paths": _config_paths_result,
    "endpoint": _handle_config_endpoint,
    "target": _config_target_result,
    "unset": _config_unset_result,
    "restore": _config_restore_result,
    "load": _config_load_result,
    "save": _config_save_result,
}


def _handle_config_command(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> list[dict]:
    if not args:
        res = _config_entrypoint_result(step_mod=step_mod, context=context)
    elif args == ["--sources"]:
        res = _config_show_result(args, step_mod=step_mod, context=context)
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
