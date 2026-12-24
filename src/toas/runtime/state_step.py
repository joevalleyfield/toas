"""Typed state-step parsing and user-stepped transition semantics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import append_state_step_records, read_log
from ..graph import state_step_records as _state_step_records
from .state_step_artifacts import (
    ToolOutcomeError,
    _apply_captured_artifacts_from_records,
    _capture_fence_io_artifacts,
    _ensure_artifact_in_state,
    _extract_tool_result_content,
    _extract_tool_result_stderr,
    _write_scratch_artifact,
    inject_artifact_into_state,
)
from .state_step_execution import _normalize_calls as _normalize_tool_call_aliases  # noqa: F401
from .state_step_execution import run_state_step
from .state_step_format import (
    STATE_DIFF_MARKER,
    STATE_MARKER,
    STATE_TURN_PATTERN,
    StateTurnBodySpec,
    StateTurnMarkerSpec,
    StateTurnYamlError,
    is_state_turn_marker,
    parse_state_marker,
    parse_state_turn,
    partition_state_transcript,
    render_state_turn_parts,
)
from .state_step_history import (
    extract_state_history_points as _extract_state_history_points_impl,
)
from .state_step_history import (
    parse_approve_directive,
    parse_done_directive,
    parse_infer_from_directive,
    parse_sync_directive,
    pending_shell_commands,
    project_state_history_points,
    project_state_transcript,
    project_state_turns,
    user_state_edit_needed,
)
from .state_step_inference import (
    BatchHooks,
    InferenceHooks,
    StepBatches,
    StepContext,
    StepInputs,
    StepRunners,
)
from .state_step_lineage import (
    StateLineageReconciliation,
    _extract_explicit_state_anchor,
    _resolve_explicit_anchor_lineage,
    close_state_episode,
    ensure_initial_state_snapshot,
    find_lineage_state_snapshot,
    materialize_state_turns,
    reconcile_state_lineage,
)
from .state_step_observations import (
    _compound_observation,
    _control_result_observations,
    _identified_batch_observation,
    _latest_pending,
    _operator_observation,
    _reconcile_tool_outcomes,
    _result_sections,
    _sanitize_projected_tool_outcomes,
    _user_input_observations,
    _user_observation_inputs,
    _user_result_observations,
    _user_result_sections,
    observation_with_user_turns,
    state_batch_operation_id,
    state_batch_result_nodes,
    transcript_observation_with_tool_outcomes,
)
from .state_step_packets import (
    MultiStateSequenceRequest,
    StatePacketRequest,
    StatePreviewRequest,
    _is_stale_pending,
    _scope_records_to_lineage,
    build_multi_state_sequence_packet_from_request,
    build_state_step_packet_from_request,
    preview_state_request_from_spec,
    with_ephemeral_turns,
)
from .state_step_references import (
    ReferenceSource,
    StateReferences,
    _expand_report_references,
    _index_inert_blocks,
    _resolve_reference_target,
    condense_inert_blocks,
    expand_inert_blocks,
    extract_inert_blocks_by_id,
)
from .state_step_response import (
    StateProposalDecodeError,
    StateResponseError,
    _parse_state_response,
    _parse_state_response_details,
)
from .state_step_templates import (
    PROJECTION_ALIASES,
    STATE_INSTRUCTIONS,
    _merge_patch,
    _normalize_resolved_tools,
    default_protocol,
    expand_state_turn_protocol,
    find_state_turn_index_by_label,
    initial_state,
    list_state_templates,
    load_state_instructions,
    load_state_template,
    normalize_projection_spec,
    read_state_key_designations,
    read_state_projection_selection,
    render_state_template,
    resolve_state_turn_protocol,
    seed_state_turn,
    state_delta,
    write_state_key_designations,
    write_state_projection_selection,
)

__all__ = [
    "PROJECTION_ALIASES",
    "STATE_DIFF_MARKER",
    "STATE_INSTRUCTIONS",
    "STATE_MARKER",
    "STATE_TURN_PATTERN",
    "ReferenceSource",
    "StateHistoryPoint",
    "StateLineageReconciliation",
    "StateProposalDecodeError",
    "StateReferences",
    "StateResponseError",
    "StateTurnYamlError",
    "ToolOutcomeError",
    "_apply_captured_artifacts_from_records",
    "_capture_fence_io_artifacts",
    "_compound_observation",
    "_control_result_observations",
    "_ensure_artifact_in_state",
    "_expand_report_references",
    "_extract_explicit_state_anchor",
    "_extract_tool_result_content",
    "_extract_tool_result_stderr",
    "_identified_batch_observation",
    "_index_inert_blocks",
    "_is_stale_pending",
    "_latest_pending",
    "_log_tool_failure",
    "_merge_patch",
    "_normalize_resolved_tools",
    "_normalize_tool_call_aliases",
    "_operator_observation",
    "_parse_state_response",
    "_parse_state_response_details",
    "_reconcile_tool_outcomes",
    "_resolve_explicit_anchor_lineage",
    "_resolve_reference_target",
    "_result_sections",
    "_sanitize_projected_tool_outcomes",
    "_scope_records_to_lineage",
    "_user_input_observations",
    "_user_observation_inputs",
    "_user_result_observations",
    "_user_result_sections",
    "_write_scratch_artifact",
    "append_state_step_records",
    "build_multi_state_sequence_packet",
    "build_state_step_packet",
    "close_state_episode",
    "condense_inert_blocks",
    "default_protocol",
    "ensure_initial_state_snapshot",
    "execute_state_step",
    "expand_inert_blocks",
    "expand_state_turn_protocol",
    "extract_inert_blocks_by_id",
    "extract_state_history_points",
    "find_lineage_state_snapshot",
    "find_state_turn_index_by_label",
    "initial_state",
    "inject_artifact_into_state",
    "is_state_turn_marker",
    "list_state_templates",
    "load_state_instructions",
    "load_state_template",
    "materialize_state_turns",
    "normalize_projection_spec",
    "observation_with_user_turns",
    "parse_approve_directive",
    "parse_done_directive",
    "parse_infer_from_directive",
    "parse_state_marker",
    "parse_state_turn",
    "parse_sync_directive",
    "partition_state_transcript",
    "pending_shell_commands",
    "preview_state_request",
    "project_state_history_points",
    "project_state_transcript",
    "project_state_turns",
    "read_log",
    "read_state_key_designations",
    "read_state_projection_selection",
    "reconcile_state_lineage",
    "render_state_template",
    "render_state_turn",
    "resolve_state_turn_protocol",
    "run_state_step",
    "seed_state_turn",
    "state_batch_operation_id",
    "state_batch_result_nodes",
    "state_delta",
    "state_records",
    "step_state",
    "transcript_observation_with_tool_outcomes",
    "user_state_edit_needed",
    "write_state_key_designations",
    "write_state_projection_selection",
]


@dataclass
class StateHistoryPoint:
    handle: str
    state: dict[str, Any]
    is_key: bool = False
    state_number: int | None = None
    format: str = "yaml"
    instructions: str | None = None
    protocol: Any = None
    pending_tools: list[dict[str, Any]] | None = None
    observation: Any = None
    outcome: str | None = None
    report: str | None = None


def extract_state_history_points(
    turns: list[dict[str, Any]],
    *,
    events_path: str | Path | None = None,
) -> list[StateHistoryPoint]:
    """Extract ordered state snapshots and their metadata from transcript turns."""
    return _extract_state_history_points_impl(
        turns,
        events_path=events_path,
        point_cls=StateHistoryPoint,
    )


def render_state_turn(  # noqa: PLR0913
    state: dict[str, Any],
    *,
    observation: Any = None,
    format: str = "markdown",
    state_patch: dict[str, Any] | None = None,
    instructions: str | None = None,
    protocol: Any = None,
    user_tool_calls: list[dict[str, Any]] | None = None,
    pending_tools: list[dict[str, Any]] | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    state_number: int | None = None,
    handle: str | None = None,
    vector: tuple[str, str] | None = None,
    is_key: bool = False,
    outcome: str | None = None,
    report: str | None = None,
    continue_on_error: bool | None = None,
) -> str:
    return render_state_turn_parts(
        StateTurnBodySpec(
            state=state,
            state_patch=state_patch,
            observation=observation,
            instructions=instructions,
            protocol=protocol,
            user_tool_calls=user_tool_calls,
            pending_tools=pending_tools if pending_tools is not None else tool_calls,
            outcome=outcome,
            report=report,
            continue_on_error=continue_on_error,
        ),
        StateTurnMarkerSpec(state_number=state_number, handle=handle, vector=vector, is_key=is_key),
        fmt=format,
    )


def build_state_step_packet(
    *,
    events_path: str | Path,
    state: dict,
    observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    state_message_id: str | None = None,
) -> dict[str, Any]:
    """Build the shared state-only packet used by preview and inference."""
    return build_state_step_packet_from_request(
        StatePacketRequest(
            events_path=events_path,
            state=state,
            observation=observation,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
            state_message_id=state_message_id,
        )
    )


def build_multi_state_sequence_packet(
    *,
    events_path: str | Path,
    state: dict[str, Any],
    turns: list[dict[str, Any]],
    start_index: int,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
) -> dict[str, Any]:
    """Build model-facing sequence projection from start_index through the transcript frontier."""
    return build_multi_state_sequence_packet_from_request(
        MultiStateSequenceRequest(
            events_path=events_path,
            state=state,
            turns=turns,
            start_index=start_index,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
        )
    )


def preview_state_request(
    *,
    events_path: str | Path,
    state: dict,
    observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    infer_from: str | None = None,
    transcript_turns: list[dict[str, Any]] | None = None,
    pending_tool_calls: list[dict[str, Any]] | None = None,
    state_message_id: str | None = None,
) -> dict[str, Any]:
    """Return the request messages step would send, without generation or writes."""
    return preview_state_request_from_spec(
        StatePreviewRequest(
            events_path=events_path,
            state=state,
            observation=observation,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
            infer_from=infer_from,
            transcript_turns=transcript_turns,
            pending_tool_calls=pending_tool_calls,
            state_message_id=state_message_id,
        )
    )


def _log_tool_failure(
    *,
    path: str | Path,
    transition_id: str | None,
    index: int,
    tool_name: str,
    call: dict,
    status: str,
    error: str,
    traceback: str | None,
) -> None:
    try:
        from .async_activity_store_impl import error_log

        events_file = Path(path)
        workdir = (
            str(events_file.parent.parent)
            if events_file.parent.name == ".toas"
            else str(Path.cwd())
        )
        error_log(
            {
                "event": "tool_execution_failed",
                "transition_id": transition_id,
                "index": index,
                "tool_name": tool_name,
                "call": call,
                "status": status,
                "error": error,
                "traceback": traceback or "",
            },
            workdir=workdir,
        )
    except Exception:
        pass


def state_records(events_path: str | Path) -> list[dict]:
    return _state_step_records(str(events_path))


_BATCH_HOOKS = BatchHooks(
    expand_report_references=_expand_report_references,
    latest_pending=_latest_pending,
    is_stale_pending=_is_stale_pending,
    state_batch_operation_id=state_batch_operation_id,
    state_delta=state_delta,
    initial_state=initial_state,
    compound_observation=_compound_observation,
    operator_observation=_operator_observation,
    user_observation_inputs=_user_observation_inputs,
    log_tool_failure=_log_tool_failure,
)
_INFER_HOOKS = InferenceHooks(
    find_state_turn_index_by_label=find_state_turn_index_by_label,
    build_multi_state_sequence_packet=build_multi_state_sequence_packet,
    build_state_step_packet=build_state_step_packet,
    merge_patch=_merge_patch,
)


@with_ephemeral_turns
def step_state(  # noqa: PLR0913
    *,
    events_path: str | Path,
    state: dict[str, Any],
    observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    user_tool_calls: list[dict[str, Any]] | None = None,
    pending_tool_calls: list[dict[str, Any]] | None = None,
    user_turn_digest: str | None = None,
    generate: Callable[[dict], Any],
    execute_call: Callable[[dict], Any],
    execute_user_call: Callable[[dict], Any] | None = None,
    message_id: str | None = None,
    resolve_infer_message_id: Callable[[dict[str, Any]], str | None] | None = None,
    state_message_id: str | None = None,
    infer_from: str | None = None,
    transcript_turns: list[dict[str, Any]] | None = None,
    on_delta: Callable[[str], None] | None = None,
    on_reasoning_delta: Callable[[str], None] | None = None,
    on_prompt_progress: Callable[[object], None] | None = None,
    continue_on_error: bool = False,
    reopen_terminal: bool = False,
) -> dict[str, Any]:
    """Run one explicit phase: user consolidation, pending batch, or inference."""
    return run_state_step(
        StepContext(
            path=str(events_path),
            workspace_root=(
                Path(events_path).parent.parent
                if Path(events_path).parent.name == ".toas"
                else Path(events_path).parent
            ),
            inputs=StepInputs(
                events_path=events_path,
                state=state,
                observation=observation,
                instructions=instructions,
                protocol=protocol,
                session_text=session_text,
                user_turn_digest=user_turn_digest,
                state_message_id=state_message_id,
                infer_from=infer_from,
                transcript_turns=transcript_turns,
            ),
            batches=StepBatches(
                user_tool_calls=user_tool_calls,
                pending_tool_calls=pending_tool_calls,
                continue_on_error=continue_on_error,
                reopen_terminal=reopen_terminal,
                message_id=message_id,
            ),
            runners=StepRunners(
                generate=generate,
                execute_call=execute_call,
                execute_user_call=execute_user_call,
                resolve_infer_message_id=resolve_infer_message_id,
                on_delta=on_delta,
                on_reasoning_delta=on_reasoning_delta,
                on_prompt_progress=on_prompt_progress,
            ),
            batch_hooks=_BATCH_HOOKS,
            infer_hooks=_INFER_HOOKS,
        )
    )


execute_state_step = step_state
