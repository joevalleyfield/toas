from __future__ import annotations

import re
from typing import Any

from ..assets.help_catalog import (
    load_config_help_catalog,
    render_config_navigation,
    resolve_config_help_keys,
    resolve_config_help_topic,
)
from ..config import OperatorConfig
from .operator_command_context import OperatorCommandContext
from .operator_config_overviews import (
    YAML_POSITION_COMPAT_NOTE,
    append_config_notices,
    config_execution_overview,
    config_models_overview,
    config_overview,
    config_target_overview,
    prepend_diagnostic_notice,
    render_target_list,
)

_CONFIG_FLAT_SHOW_FOOTER: tuple[str, ...] = (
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
    YAML_POSITION_COMPAT_NOTE,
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


def config_entrypoint_result(*, step_mod: Any = None, context: OperatorCommandContext) -> str:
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
    return "\n".join(prepend_diagnostic_notice(lines, context.config_sources))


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
    step_mod: Any,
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


def _build_effective_flat_config(
    *, step_mod: Any, context: OperatorCommandContext
) -> dict[str, object]:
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
    return flat


def _render_topic_overview(
    filter_text: str | None,
    model_topic: Any,
    *,
    step_mod: Any,
    context: OperatorCommandContext,
) -> str | None:
    if filter_text is None:
        return config_overview(step_mod=step_mod, context=context)
    topic_id = model_topic.topic_id if model_topic is not None else None
    if topic_id == "models":
        return config_models_overview(step_mod=step_mod, context=context)
    if filter_text == "shell" or topic_id == "execution":
        return config_execution_overview(step_mod=step_mod, context=context)
    return None


def config_show_result(args: list[str], *, step_mod: Any, context: OperatorCommandContext) -> str:
    if args and args[0] in {"show", "list"} and args[1:2] == ["target"]:
        if len(args) >= 3:
            return config_target_overview(args[2].strip(), step_mod=step_mod, context=context)
        return render_target_list(context, step_mod=step_mod)
    filter_text, show_sources, show_flat = _config_show_filter(
        args[1:] if args and args[0] in {"show", "list"} else args
    )
    flat = _build_effective_flat_config(step_mod=step_mod, context=context)
    keys = _config_key_matches(list(flat), filter_text)
    model_topic = (
        resolve_config_help_topic(load_config_help_catalog(), filter_text) if filter_text else None
    )
    if filter_text is not None and not keys:
        return render_config_navigation(
            filter_text, model_topic, show_flat=show_flat, show_sources=show_sources
        )
    if not show_sources and not show_flat:
        overview = _render_topic_overview(
            filter_text, model_topic, step_mod=step_mod, context=context
        )
        if overview is not None:
            return overview
    sources = context.config_sources or {}
    lines = [
        f"{k} = {flat[k]}    [source={sources.get(k, 'default')}]"
        if show_sources
        else f"{k} = {flat[k]}"
        for k in keys
    ]
    lines = prepend_diagnostic_notice(lines, context.config_sources)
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
    lines.extend(_CONFIG_FLAT_SHOW_FOOTER)
    return "\n".join(append_config_notices(lines, context.config_sources))
