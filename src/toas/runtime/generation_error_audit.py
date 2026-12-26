"""Generation call-diagnostic formatting, auditing, and cancellation unwinding helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .model_invocation_contracts import ModelInvocationPort, plan_provenance_fields
from .shell_time_limit import ShellRunCancelled, is_active_run_cancelled


@dataclass(frozen=True)
class GenerationAuditContext:
    """Shared generation audit target dependencies passed from GenerationRunner."""

    events_path: Path
    invocation_port: ModelInvocationPort
    settings_sources: dict[str, str]


def format_generation_error_context(ctx: GenerationAuditContext, plan: Any) -> str:
    """Format diagnostic endpoint/model/transport provenance for an llm_call audit."""
    s = plan.selected_settings
    bits = [
        f"endpoint={s.llm_base_url}",
        f"endpoint_source={plan.selected_endpoint_source}",
        f"model={ctx.invocation_port.model_name(s)}",
        f"model_source={plan.selected_model_source}",
        f"api_key_source={plan.selected_api_key_source}",
        *(["transport=" + s.llm_transport_mode] if s.llm_transport_mode != "chat_messages" else []),
        f"transport_source={ctx.settings_sources['transport']}",
    ]
    return ", ".join(bits)


def write_generation_error_audit(
    ctx: GenerationAuditContext,
    plan: Any,
    *,
    error: str,
    error_class: str,
    attempt: int,
) -> None:
    """Persist an llm_call diagnostic audit entry for a failed or cancelled attempt."""
    s = plan.selected_settings
    t_mode = s.llm_transport_mode if s.llm_transport_mode != "chat_messages" else None
    ctx.invocation_port.write_audit(
        str(ctx.events_path),
        request_messages=plan.messages,
        requested_model=ctx.invocation_port.model_name(s),
        error=error,
        error_class=error_class,
        attempt=attempt,
        max_attempts=plan.attempts,
        trace_mode=s.llm_trace,
        transport_mode=t_mode,
        **plan_provenance_fields(plan),
    )


def abort_generation_if_cancelled(
    ctx: GenerationAuditContext,
    plan: Any,
    *,
    attempt: int,
    record_failures: bool,
    cause: Exception | None = None,
) -> None:
    """Record a cancelled call diagnostic and unwind via ShellRunCancelled if run was cancelled."""
    if not is_active_run_cancelled():
        return
    if record_failures:
        detail = format_generation_error_context(ctx, plan)
        write_generation_error_audit(
            ctx,
            plan,
            error=f"run cancelled by user ({detail})",
            error_class="cancelled",
            attempt=attempt,
        )
    raise ShellRunCancelled("run cancelled by user") from cause
