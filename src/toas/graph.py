from __future__ import annotations

import subprocess
from pathlib import Path

from .graph_control_state_edges import (
    POLICY_SCOPES as POLICY_SCOPES,
)
from .graph_control_state_edges import (
    active_command_context as active_command_context,
)
from .graph_control_state_edges import (
    active_config_overrides as active_config_overrides,
)
from .graph_control_state_edges import (
    active_policy_state as active_policy_state,
)
from .graph_control_state_edges import (
    active_shell_scope_grants as active_shell_scope_grants,
)
from .graph_control_state_edges import (
    active_surface_id as active_surface_id,
)
from .graph_control_state_edges import (
    active_target_selection as active_target_selection,
)
from .graph_control_state_edges import (
    active_workspace_scope as active_workspace_scope,
)
from .graph_control_state_edges import (
    branch_policy_provenance as branch_policy_provenance,
)
from .graph_control_state_edges import (
    branch_policy_records as branch_policy_records,
)
from .graph_control_state_edges import (
    surface_bindings as surface_bindings,
)
from .graph_control_state_edges import (
    write_session_successor_record as write_session_successor_record,
)
from .graph_index_edges import (
    INDEX_RECORD_SIZE as INDEX_RECORD_SIZE,
)
from .graph_index_edges import (
    LogicalIndexRecord as LogicalIndexRecord,
)
from .graph_index_edges import (
    find_index_by_id as find_index_by_id,
)
from .graph_index_edges import (
    find_logical_index_by_id as find_logical_index_by_id,
)
from .graph_index_edges import (
    find_logical_indexes_by_id as find_logical_indexes_by_id,
)
from .graph_index_edges import (
    read_index as read_index,
)
from .graph_index_edges import (
    read_logical_index as read_logical_index,
)
from .graph_index_edges import (
    rebuild_index as rebuild_index,
)
from .graph_index_edges import (
    rebuild_logical_index as rebuild_logical_index,
)
from .graph_index_edges import (
    seek_index_by_position as seek_index_by_position,
)
from .graph_index_edges import (
    seek_logical_index_by_position as seek_logical_index_by_position,
)
from .graph_integrity_edges import (
    HistoryIntegrityIssue as HistoryIntegrityIssue,
)
from .graph_integrity_edges import (
    HistoryIntegrityReport as HistoryIntegrityReport,
)
from .graph_integrity_edges import (
    JournalIntegrityError as JournalIntegrityError,
)
from .graph_integrity_edges import (
    ensure_message_graph_integrity as ensure_message_graph_integrity,
)
from .graph_integrity_edges import (
    fsck_logical_history as fsck_logical_history,
)
from .graph_io_edges import (
    _read_jsonl_records as _read_jsonl_records,
)
from .graph_io_edges import (
    _segment_source_id as _segment_source_id,
)
from .graph_io_edges import (
    append_nodes as append_nodes,
)
from .graph_io_edges import (
    read_log as read_log,
)
from .graph_io_edges import (
    read_logical_history as read_logical_history,
)
from .graph_io_edges import (
    selected_history_sources as selected_history_sources,
)
from .graph_io_edges import (
    utc_epoch_seconds as utc_epoch_seconds,
)
from .graph_journal_lock_edges import journal_write_lock as journal_write_lock
from .graph_message_edges import (
    _VIRTUAL_ROOT_SENTINEL_ID as _VIRTUAL_ROOT_SENTINEL_ID,
)
from .graph_message_edges import (
    _default_parent as _default_parent,
)
from .graph_message_edges import (
    _lineage as _lineage,
)
from .graph_message_edges import (
    _lineage_position_map as _lineage_position_map,
)
from .graph_message_edges import (
    _message_id_sort_key as _message_id_sort_key,
)
from .graph_message_edges import (
    bind_parent_id as bind_parent_id,
)
from .graph_message_edges import (
    format_short_message_id as format_short_message_id,
)
from .graph_message_edges import (
    has_reasoning_blocks as has_reasoning_blocks,
)
from .graph_message_edges import (
    lineage_messages as lineage_messages,
)
from .graph_message_edges import (
    list_heads as list_heads,
)
from .graph_message_edges import (
    message_id_for as message_id_for,
)
from .graph_message_edges import (
    message_lineage as message_lineage,
)
from .graph_message_edges import (
    message_view as message_view,
)
from .graph_message_edges import (
    project_llm_input as project_llm_input,
)
from .graph_message_edges import (
    project_llm_input_from_messages as project_llm_input_from_messages,
)
from .graph_message_edges import (
    resolve_message_id_matches as resolve_message_id_matches,
)
from .graph_message_edges import (
    strip_reasoning_blocks as strip_reasoning_blocks,
)
from .graph_message_writers import (
    write_message_events as write_message_events,
)
from .graph_message_writers import (
    write_projected_channel_turns as write_projected_channel_turns,
)
from .graph_projection_writers import (
    active_compaction_projection as active_compaction_projection,
)
from .graph_projection_writers import (
    coordination_state_records as coordination_state_records,
)
from .graph_projection_writers import (
    latest_coordination_states as latest_coordination_states,
)
from .graph_projection_writers import (
    write_compaction_projection_record as write_compaction_projection_record,
)
from .graph_projection_writers import (
    write_concept_graph_projection_record as write_concept_graph_projection_record,
)
from .graph_projection_writers import (
    write_coordination_state_record as write_coordination_state_record,
)
from .graph_projection_writers import (
    write_llm_call_record as write_llm_call_record,
)
from .graph_record_writers import (
    append_state_step_records as append_state_step_records,
)
from .graph_record_writers import (
    ensure_anchor_record as ensure_anchor_record,
)
from .graph_record_writers import (
    state_step_records as state_step_records,
)
from .graph_record_writers import (
    write_anchor_record as write_anchor_record,
)
from .graph_record_writers import (
    write_backend_lifecycle_record as write_backend_lifecycle_record,
)
from .graph_record_writers import (
    write_command_context_record as write_command_context_record,
)
from .graph_record_writers import (
    write_command_request_record as write_command_request_record,
)
from .graph_record_writers import (
    write_command_result_record as write_command_result_record,
)
from .graph_record_writers import (
    write_config_load_resolution_record as write_config_load_resolution_record,
)
from .graph_record_writers import (
    write_config_override_record as write_config_override_record,
)
from .graph_record_writers import (
    write_lens_artifact_record as write_lens_artifact_record,
)
from .graph_record_writers import (
    write_policy_override_record as write_policy_override_record,
)
from .graph_record_writers import (
    write_run_record as write_run_record,
)
from .graph_record_writers import (
    write_staged_recovery_record as write_staged_recovery_record,
)
from .graph_record_writers import (
    write_surface_bind_record as write_surface_bind_record,
)
from .graph_record_writers import (
    write_surface_guardrail_record as write_surface_guardrail_record,
)
from .graph_record_writers import (
    write_surface_rebind_record as write_surface_rebind_record,
)
from .graph_record_writers import (
    write_surface_select_record as write_surface_select_record,
)
from .graph_record_writers import (
    write_tool_request_record as write_tool_request_record,
)
from .graph_record_writers import (
    write_tool_result_record as write_tool_result_record,
)
from .graph_record_writers import (
    write_workspace_scope_record as write_workspace_scope_record,
)
from .graph_rotation_edges import (
    HotLogRotationPressure as HotLogRotationPressure,
)
from .graph_rotation_edges import (
    evaluate_hot_log_rotation_pressure as evaluate_hot_log_rotation_pressure,
)
from .graph_rotation_edges import (
    maybe_seal_hot_journal as maybe_seal_hot_journal,
)
from .graph_rotation_edges import (
    recover_staged_rollover_carryover as recover_staged_rollover_carryover,
)
from .graph_stitch_edges import (
    RootPrefixStitchProof as RootPrefixStitchProof,
)
from .graph_stitch_edges import (
    SelectedScopeLcpStitch as SelectedScopeLcpStitch,
)
from .graph_stitch_edges import (
    cold_enrichment_records_for_hot_message as cold_enrichment_records_for_hot_message,
)
from .graph_stitch_edges import (
    prove_root_prefix_stitch as prove_root_prefix_stitch,
)
from .graph_stitch_edges import (
    selected_scope_lcp_stitch as selected_scope_lcp_stitch,
)
from .graph_transcript_edges import (
    alignment_anchor_index as alignment_anchor_index,
)
from .graph_transcript_edges import (
    project_transcript as project_transcript,
)
from .graph_transcript_edges import (
    summarize_event as summarize_event,
)
from .runtime.tool_plan_normalization import (
    _YAML_BLOCK_RE as _YAML_BLOCK_RE,
)
from .runtime.tool_plan_normalization import (
    _as_tool_plan as _as_tool_plan,
)
from .runtime.tool_plan_normalization import (
    _normalize_shell_call_from_command as _normalize_shell_call_from_command,
)
from .runtime.tool_plan_normalization import (
    _normalize_tool_call as _normalize_tool_call,
)
from .runtime.tool_plan_normalization import (
    extract_plan as extract_plan,
)
from .runtime.tool_plan_normalization import (
    extract_plan_with_status as extract_plan_with_status,
)
from .runtime.tool_plan_normalization import (
    extract_user_shell_plan as extract_user_shell_plan,
)
from .runtime.tool_plan_normalization import (
    normalize_tool_plan as normalize_tool_plan,
)

_AUTO_GIT_SHA = object()


def _toas_git_sha(cwd: Path | None = None) -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=cwd or Path.cwd(),
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    sha = result.stdout.strip()
    return sha or None


def toas_provenance_payload(
    *, timestamp: int | None = None, git_sha: str | None | object = _AUTO_GIT_SHA
) -> dict:
    payload: dict = {
        "timestamp": utc_epoch_seconds() if timestamp is None else timestamp,
        "writer": "toas",
        "event_schema": 1,
    }
    resolved_git_sha = _toas_git_sha() if git_sha is _AUTO_GIT_SHA else git_sha
    if isinstance(resolved_git_sha, str) and resolved_git_sha:
        payload["git_sha"] = resolved_git_sha
    return payload


def write_toas_provenance_record(
    path: str, *, timestamp: int | None = None, git_sha: str | None = None
) -> dict:
    record = {
        "kind": "toas_provenance",
        "payload": toas_provenance_payload(timestamp=timestamp, git_sha=git_sha),
    }
    append_nodes(path, [record])
    return record
