from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path

from ..graph import append_nodes, maybe_seal_hot_journal, read_log, write_staged_recovery_record
from ..graph_journal_lock_edges import journal_write_lock
from .policy import SHELL_DECLARATION_PREFIX, session_shell_grant_edit
from .step_generation_runtime import StepCliDeps

_DURABLE_SIDE_EFFECT_KEYS = {
    "command_context",
    "context_update",
    "workspace_scope",
    "workspace_update",
    "secret_update",
    "config_load_resolution",
    "config_update",
    "policy_update",
    "policy_updates",
    "target_selection_update",
    "shell_scope_update",
    "visible_prompt_update",
    "compaction_update",
    "concept_graph_update",
    "config_save",
    "session_update",
    "queue_update",
    "lens_update",
    "claim_delta",
    "intent_update",
    "coordination_state_update",
    "extract_execution",
    "replay_execution",
}


def has_durable_mutation(
    result_nodes: list[dict],
    persisted_message_nodes: list[dict],
) -> bool:
    if any(node.get("role") != "control" for node in persisted_message_nodes):
        return True
    if len(persisted_message_nodes) > 1:
        return True
    for node in result_nodes:
        if not isinstance(node, dict):
            continue
        if node.get("origin_kind") in {"tool_call", "user_shell"}:
            return True
        for key in _DURABLE_SIDE_EFFECT_KEYS:
            val = node.get(key)
            if val is not None and val != {} and val != []:
                return True
    return False


@dataclass(frozen=True)
class StepPersistenceResult:
    projection_nodes: list[dict]
    needs_trailing_newline: bool


def _project_session_shell_acknowledgments(stdout_set: list[dict]) -> list[dict]:
    projected = []
    for node in stdout_set:
        payload = node.get("policy_update")
        if (
            payload is not None
            and session_shell_grant_edit({"kind": "policy_override", "payload": payload})
            and not node.get("_executed_intent", {}).get("policy_overlay")
        ):
            declaration = SHELL_DECLARATION_PREFIX + shlex.join([payload["action"], *payload.get("value", ())])
            projected.append({"role": "user", "content": declaration})
        else:
            projected.append(node)
    return projected


def _resolve_existing_frontier(normalized_transcript: str, materialized_lineage: list[dict]) -> dict:
    from ..transcript import _lcp, parse_transcript

    transcript_messages = [
        node for node in parse_transcript(normalized_transcript) if node.get("role") != "result"
    ]
    count = len(transcript_messages)
    for start in range(len(materialized_lineage) - count, -1, -1):
        if count and _lcp(transcript_messages, materialized_lineage[start:]) == count:
            return materialized_lineage[start + count - 1]
    idx = count - 1
    return materialized_lineage[idx] if 0 <= idx < len(materialized_lineage) else materialized_lineage[-1]


def persist_step_outputs_runtime(  # noqa: PLR0913
    *,
    deps: StepCliDeps,
    events_path: Path,
    session_path: Path,
    session_newline: str,
    normalized_transcript: str,
    materialized_head_id,
    materialized_lineage: list[dict],
    operator_config,
    append_set: list[dict],
    stdout_set: list[dict],
    stream_state: dict[str, object],
    injected_control_command: str | None = None,
    writeback_transcript: str | None = None,
    bind_parent: str | None = None,
) -> StepPersistenceResult:
    _, persisted_message_nodes, result_nodes = deps.split_append_nodes(append_set)
    if injected_control_command is not None and not has_durable_mutation(result_nodes, persisted_message_nodes):
        return StepPersistenceResult(
            projection_nodes=list(stdout_set),
            needs_trailing_newline=bool(
                stream_state["enabled"] and stream_state["emitted"] and not stream_state["ends_with_newline"]
            ),
        )

    with journal_write_lock(events_path):
        writeback_source = normalized_transcript if writeback_transcript is None else writeback_transcript
        redacted_transcript = deps.redact_secret_lines(writeback_source)
        if (injected_control_command is not None) or (redacted_transcript != writeback_source):
            from .session_file_edges import write_text_with_newline_style

            session_path.parent.mkdir(parents=True, exist_ok=True)
            write_text_with_newline_style(
                path=session_path,
                text=redacted_transcript,
                newline=session_newline,
                apply_newline_style_fn=deps.apply_newline_style,
            )

        if bind_parent is not None and persisted_message_nodes:
            # An empty selected lineage starts at the root, even with other journal heads.
            persisted_message_nodes[0] = {"parent": bind_parent, **persisted_message_nodes[0]}
        materialized = deps.persist_messages_and_llm_calls(events_path, persisted_message_nodes)
        frontier: dict | None = None
        ordered_execution = any("_executed_intent" in node for node in result_nodes)
        staged_recovery = any(node.get("recovery_transition") == "frontier" for node in persisted_message_nodes)
        if result_nodes and (ordered_execution or staged_recovery):
            # Recovery is a consequence of this execution, not its source.
            # The executable frontier may already be in the bound lineage.
            first_result = next(index for index, node in enumerate(append_set) if node.get("role") == "result")
            _, initial_messages, _ = deps.split_append_nodes(append_set[:first_result])
            if initial_messages:
                frontier = materialized[len(initial_messages) - 1]
        elif materialized:
            frontier = materialized[-1]
        if frontier is None and result_nodes and materialized_lineage:
            frontier = _resolve_existing_frontier(normalized_transcript, materialized_lineage)

        source_message_id = (
            (frontier["id"] if isinstance(frontier, dict) and isinstance(frontier.get("id"), str) else None)
            or (materialized_head_id if isinstance(materialized_head_id, str) else None)
        )
        synthetic_stdout_prefix = deps.stitch_frontier_records(
            events_path=events_path,
            materialized=materialized,
            operator_config=operator_config,
            result_nodes=result_nodes,
            head_id=materialized_head_id,
            lineage=materialized_lineage,
            frontier=frontier,
        )
        append_nodes(str(events_path), [
            {"kind": "claim_delta", "related_to": source_message_id, "payload": node["claim_delta"]}
            for node in result_nodes
            if "claim_delta" in node
        ])
        deps.apply_result_side_effects(
            events_path=events_path,
            result_nodes=result_nodes,
            operator_config=operator_config,
            session_path=session_path,
            session_newline=session_newline,
            source_message_id=source_message_id,
        )
        if isinstance(source_message_id, str):
            for node in append_set:
                if (node.get("metadata") or {}).get("transient_projection") == "mixed_turn_retry":
                    write_staged_recovery_record(
                        str(events_path),
                        related_to=source_message_id,
                        role=str(node.get("role", "user")),
                        content=str(node.get("content", "")),
                    )
        storage = getattr(operator_config, "storage", None)
        configured_limit_mb = getattr(storage, "hot_journal_limit_mb", 0)
        if isinstance(configured_limit_mb, int):
            carryover_head = source_message_id or (
                materialized[-1]["id"] if materialized and isinstance(materialized[-1].get("id"), str) else materialized_head_id
            )
            maybe_seal_hot_journal(
                str(events_path),
                configured_limit_mb=configured_limit_mb,
                events=read_log(str(events_path)),
                head_id=carryover_head,
            )
    return StepPersistenceResult(
        projection_nodes=[
            *synthetic_stdout_prefix,
            *(_project_session_shell_acknowledgments(stdout_set) if injected_control_command is None else stdout_set),
        ],
        needs_trailing_newline=bool(stream_state["enabled"] and stream_state["emitted"] and not stream_state["ends_with_newline"]),
    )
