from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..assets.presentation_loader import render_template
from ..config import OperatorConfig
from .operator_command_context import OperatorCommandContext

YAML_POSITION_COMPAT_NOTE = (
    "note: extraction.yaml_position is compatibility-only for legacy plan extraction; "
    "execution follows transcript source order."
)


@dataclass(frozen=True)
class _ActiveModelView:
    active_id: str | None
    settings: Any
    generation: Any


def diagnostic_notice_lines(diagnostic_notice: str) -> list[str]:
    return [
        "warning: configuration file parse error:",
        f"  {diagnostic_notice}",
        "  file was ignored; using lower precedence or defaults.",
    ]


def prepend_diagnostic_notice(lines: list[str], config_sources: dict[str, str] | None) -> list[str]:
    diagnostic_notice = (config_sources or {}).get("__diagnostics__")
    if not diagnostic_notice:
        return lines
    return [*diagnostic_notice_lines(diagnostic_notice), "", *lines]


def append_config_notices(lines: list[str], config_sources: dict[str, str] | None) -> list[str]:
    sources = config_sources or {}
    out = list(lines)
    if migration_notice := sources.get("__migration__"):
        out.extend(
            [
                "",
                "migration notice:",
                f"  {migration_notice}",
                "  loaded values were normalized into llm.endpoints.",
                "  /config save writes canonical endpoint configuration.",
            ]
        )
    if diagnostic_notice := sources.get("__diagnostics__"):
        out.extend(["", *diagnostic_notice_lines(diagnostic_notice)])
    return out


def _resolve_active_model_view(context: OperatorCommandContext) -> _ActiveModelView:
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
    if active_target is None:
        return _ActiveModelView(
            active_id=active_id,
            settings=settings,
            generation=context.config.generation,
        )
    invocation = resolve_target_invocation(
        route_config,
        active_target,
        settings,
        secret_resolver=lambda **_kwargs: "",
    )
    return _ActiveModelView(
        active_id=active_id,
        settings=invocation.settings if invocation is not None else settings,
        generation=resolve_target_generation(route_config, active_target),
    )


def _display_value(value: object, *, unset: str = "(unset)") -> str:
    if value is None or value == "" or value == () or value == []:
        return unset
    return str(value)


def render_target_list(context: OperatorCommandContext, *, step_mod: Any = None) -> str:
    """Render the list of configured model targets."""
    targets = context.config.llm.targets
    if not targets:
        return "no configured model targets"
    from .model_targets import resolve_target_generation

    lines = ["configured model targets:"]
    for target in targets:
        endpoint = target.endpoint or "(default)"
        model = target.model or "(inferred)"
        effort = resolve_target_generation(context.config, target).effort or "(unset)"
        lines.append(f"- {target.id}: endpoint={endpoint}, model={model}, effort={effort}")
    return "\n".join(lines)


def config_overview(*, step_mod: Any, context: OperatorCommandContext) -> str:
    """Render the operator-facing effective configuration summary."""
    view = _resolve_active_model_view(context)
    known_models = {
        model_id
        for endpoint in context.config.llm.endpoints
        for model_id in endpoint.models
        if model_id
    }
    gen = view.generation
    rendered = render_template(
        "config",
        "overview",
        active_target=view.active_id or "(none)",
        active_endpoint=view.settings.llm_base_url or "(unset)",
        active_model=view.settings.llm_model or "(unresolved)",
        transport=view.settings.llm_transport_mode or "(default)",
        endpoints_count=len(context.config.llm.endpoints),
        targets_count=len(context.config.llm.targets),
        models_count=len(known_models),
        backend_mode=context.config.backend.mode,
        thinking_mode=gen.thinking_mode,
        thinking_budget=gen.thinking_budget_tokens or "(unset)",
        effort=gen.effort or "(unset)",
        max_tokens=gen.max_tokens or "(auto/unset)",
        max_retries=gen.max_retries,
        retry_delay_s=gen.retry_delay_s,
        avoid_terms=len(gen.avoid_terms),
        shell_staging=context.config.extraction.shell_staging,
        projection_shape=context.config.extraction.projection_shape,
        streaming_mode=context.config.runtime.streaming_mode,
        thinking_stream_mode=context.config.runtime.thinking_stream_mode,
        prompt_progress_mode=context.config.runtime.prompt_progress_mode,
        async_runs=context.config.runtime.async_runs,
        assistant_timeout_s=context.config.shell.assistant_timeout_s,
        newline_style=context.config.tool_writes.newline_style,
    )
    return "\n".join(append_config_notices([rendered], context.config_sources))


def _format_endpoints_block(endpoints: Sequence[Any]) -> str:
    if not endpoints:
        return "  (none)"
    lines: list[str] = []
    for endpoint in endpoints:
        models = ", ".join(endpoint.models) or "(none)"
        refreshed = endpoint.models_last_refreshed_at or "(never)"
        lines.extend(
            [
                f"  {endpoint.id}:",
                f"    base URL: {_display_value(endpoint.base_url)}",
                f"    default model: {_display_value(endpoint.default_model)}",
                f"    known models: {models}",
                f"    last refresh: {refreshed}",
                f"    credentials: {endpoint.api_key_source} (ref {endpoint.api_key_ref})",
            ]
        )
    return "\n".join(lines)


def _format_targets_block(targets: Sequence[Any]) -> str:
    if not targets:
        return "  (none)"
    return "\n".join(
        f"  {t.id}: endpoint={t.endpoint or '(default)'}, model={t.model or '(inferred)'}"
        for t in targets
    )


def config_models_overview(*, step_mod: Any, context: OperatorCommandContext) -> str:
    """Render model configuration as an operator-readable topology."""
    view = _resolve_active_model_view(context)
    llm = context.config.llm
    gen = view.generation
    return render_template(
        "config",
        "models_overview",
        active_target=view.active_id or "(none; using global fallback)",
        active_endpoint=_display_value(view.settings.llm_base_url),
        active_model=_display_value(view.settings.llm_model, unset="(unresolved)"),
        active_transport=_display_value(view.settings.llm_transport_mode, unset="(default)"),
        fallback_base_url=_display_value(llm.base_url),
        fallback_model=_display_value(llm.model),
        fallback_provider=_display_value(llm.provider),
        fallback_credentials=f"{llm.api_key_source} (ref {llm.api_key_ref})",
        fallback_thinking=gen.thinking_mode,
        active_effort=gen.effort or "(unset)",
        fallback_max_tokens=_display_value(gen.max_tokens, unset="(auto)"),
        endpoints_block=_format_endpoints_block(llm.endpoints),
        targets_block=_format_targets_block(llm.targets),
    )


def config_execution_overview(*, step_mod: Any, context: OperatorCommandContext) -> str:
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


def _target_overview_params(config: OperatorConfig, target: Any) -> dict[str, Any]:
    from ..backend_policy import apply_effort_mapping
    from ..config import EndpointRateLimitPolicy
    from .model_targets import resolve_target_generation, resolve_target_invocation
    from .policy_edges import settings_for_runtime

    base_settings = settings_for_runtime(config, runtime_secrets={})[0]
    resolved_inv = resolve_target_invocation(
        config, target, base_settings, secret_resolver=lambda **_kw: ""
    )
    generation = resolve_target_generation(config, target)
    endpoint = (
        next((e for e in config.llm.endpoints if e.id == target.endpoint.strip()), None)
        if target.endpoint
        else None
    )
    rate_limit = endpoint.rate_limit if endpoint is not None else EndpointRateLimitPolicy()
    effort_outcome = (
        apply_effort_mapping(
            resolved_inv.generation, config, target.endpoint.strip(), resolved_inv.settings
        ).effort_outcome
        or "suppressed (unset)"
        if resolved_inv
        else "(unresolved)"
    )
    return {
        "target_id": target.id,
        "endpoint_desc": (
            f"{target.endpoint} ({endpoint.base_url})"
            if endpoint and endpoint.base_url
            else target.endpoint or "(default)"
        ),
        "model_desc": target.model
        or (resolved_inv.settings.llm_model if resolved_inv else "(unresolved)"),
        "thinking_mode": generation.thinking_mode,
        "thinking_budget": generation.thinking_budget_tokens or "(unset)",
        "effort": generation.effort or "(unset)",
        "effort_wire_outcome": effort_outcome,
        "max_tokens": generation.max_tokens or "(auto/unset)",
        "transport_mode": generation.transport_mode,
        "max_retries": generation.max_retries,
        "retry_delay_s": generation.retry_delay_s,
        "avoid_terms_str": ", ".join(generation.avoid_terms)
        if generation.avoid_terms
        else "(none)",
        "min_interval_s": rate_limit.min_interval_s,
        "rpm_str": (
            str(rate_limit.requests_per_minute)
            if rate_limit.requests_per_minute is not None
            else "(none)"
        ),
    }


def config_target_overview(
    target_id: str, *, step_mod: Any, context: OperatorCommandContext
) -> str:
    """Render details for a specific configured model target."""
    from .model_targets import resolve_model_target

    target = resolve_model_target(context.config, target_id)
    if target is None:
        choices = ", ".join(item.id for item in context.config.llm.targets) or "(none)"
        raise ValueError(f"unknown model target: {target_id}\navailable targets: {choices}")
    lines = [
        render_template(
            "config", "target_overview", **_target_overview_params(context.config, target)
        )
    ]
    if target.tags:
        lines.extend(["", f"tags: {', '.join(target.tags)}"])
    if target.notes:
        lines.extend(["", f"notes: {target.notes}"])
    return "\n".join(lines)
