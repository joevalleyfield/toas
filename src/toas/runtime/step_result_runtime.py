from __future__ import annotations

import inspect
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..operator_api import StepError

from .. import graph
from ..graph_journal_lock_edges import journal_write_lock
from .executable_grants import ExecutableGrantDenial
from .policy import SHELL_DECLARATION_PREFIX, session_shell_grant_edit
from .settled_claims import append_claim_deltas
from .step_generation_runtime import StepCliDeps
from .step_options import (
    StepPersistRequest,
    StepRunOptions,
    StepRuntimeOptions,
    feeds_back_tool_errors,
)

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
    "lens_update",
    "claim_delta",
    "intent_update",
    "coordination_state_update",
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
            declaration = SHELL_DECLARATION_PREFIX + shlex.join(
                [payload["action"], *payload.get("value", ())]
            )
            projected.append({"role": "user", "content": declaration})
        else:
            projected.append(node)
    return projected


def _resolve_existing_frontier(
    normalized_transcript: str, materialized_lineage: list[dict]
) -> dict:
    from ..transcript import _lcp, parse_transcript

    transcript_messages = [
        node for node in parse_transcript(normalized_transcript) if node.get("role") != "result"
    ]
    count = len(transcript_messages)
    for start in range(len(materialized_lineage) - count, -1, -1):
        if count and _lcp(transcript_messages, materialized_lineage[start:]) == count:
            return materialized_lineage[start + count - 1]
    idx = count - 1
    return (
        materialized_lineage[idx]
        if 0 <= idx < len(materialized_lineage)
        else materialized_lineage[-1]
    )


def persist_step_outputs_runtime(  # noqa: PLR0913
    *,
    deps: StepCliDeps,
    events_path: Path,
    session_path: Path | None,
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
    if injected_control_command is not None and not has_durable_mutation(
        result_nodes, persisted_message_nodes
    ):
        return StepPersistenceResult(
            projection_nodes=list(stdout_set),
            needs_trailing_newline=bool(
                stream_state["enabled"]
                and stream_state["emitted"]
                and not stream_state["ends_with_newline"]
            ),
        )

    with journal_write_lock(events_path):
        writeback_source = (
            normalized_transcript if writeback_transcript is None else writeback_transcript
        )
        redacted_transcript = deps.redact_secret_lines(writeback_source)
        if session_path is not None and (
            (injected_control_command is not None) or (redacted_transcript != writeback_source)
        ):
            from .session_file_edges import write_text_with_newline_style

            session_path.parent.mkdir(parents=True, exist_ok=True)
            write_text_with_newline_style(
                path=session_path,
                text=redacted_transcript,
                newline=session_newline,
                apply_newline_style_fn=deps.apply_newline_style,
            )

        if bind_parent is not None and persisted_message_nodes:
            # Explicit branch parents on the first node take precedence.
            persisted_message_nodes[0] = {"parent": bind_parent, **persisted_message_nodes[0]}
        materialized = deps.persist_messages_and_llm_calls(events_path, persisted_message_nodes)
        frontier: dict | None = None
        ordered_execution = any("_executed_intent" in node for node in result_nodes)
        staged_recovery = any(
            node.get("recovery_transition") == "frontier" for node in persisted_message_nodes
        )
        if result_nodes and (ordered_execution or staged_recovery):
            # Recovery is a consequence of this execution, not its source.
            # The executable frontier may already be in the bound lineage.
            first_result = next(
                index for index, node in enumerate(append_set) if node.get("role") == "result"
            )
            _, initial_messages, _ = deps.split_append_nodes(append_set[:first_result])
            if initial_messages:
                frontier = materialized[len(initial_messages) - 1]
        elif materialized:
            frontier = materialized[-1]
        if frontier is None and result_nodes and materialized_lineage:
            frontier = _resolve_existing_frontier(normalized_transcript, materialized_lineage)

        source_message_id = (
            frontier["id"]
            if isinstance(frontier, dict) and isinstance(frontier.get("id"), str)
            else None
        ) or (materialized_head_id if isinstance(materialized_head_id, str) else None)
        synthetic_stdout_prefix = deps.stitch_frontier_records(
            events_path=events_path,
            materialized=materialized,
            operator_config=operator_config,
            result_nodes=result_nodes,
            head_id=materialized_head_id,
            lineage=materialized_lineage,
            frontier=frontier,
        )
        append_claim_deltas(
            events_path=events_path, source_message_id=source_message_id, result_nodes=result_nodes
        )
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
                    graph.write_staged_recovery_record(
                        str(events_path),
                        related_to=source_message_id,
                        role=str(node.get("role", "user")),
                        content=str(node.get("content", "")),
                    )
        storage = getattr(operator_config, "storage", None)
        configured_limit_mb = getattr(storage, "hot_journal_limit_mb", 0)
        if isinstance(configured_limit_mb, int):
            carryover_head = source_message_id or (
                materialized[-1]["id"]
                if materialized and isinstance(materialized[-1].get("id"), str)
                else materialized_head_id
            )
            graph.maybe_seal_hot_journal(
                str(events_path),
                configured_limit_mb=configured_limit_mb,
                events=graph.read_log(str(events_path)),
                head_id=carryover_head,
            )
    return StepPersistenceResult(
        projection_nodes=[
            *synthetic_stdout_prefix,
            *(
                _project_session_shell_acknowledgments(stdout_set)
                if injected_control_command is None
                else stdout_set
            ),
        ],
        needs_trailing_newline=bool(
            stream_state["enabled"]
            and stream_state["emitted"]
            and not stream_state["ends_with_newline"]
        ),
    )


def build_step_kwargs(
    *,
    deps: StepCliDeps,
    runtime_ctx: dict[str, Any],
    operator_config: Any,
    config_sources: Any,
    generation_fn: Any,
    options: StepRunOptions | None = None,
) -> dict[str, Any]:
    """Assemble keyword arguments accepted by ``deps.step_fn`` from runtime context and options."""
    params = inspect.signature(deps.step_fn).parameters
    opts = options or StepRunOptions()
    if "options" in params:
        return {
            "options": StepRuntimeOptions.from_runtime_context(
                runtime_ctx,
                operator_config=operator_config,
                config_sources=config_sources,
                generation_fn=generation_fn,
                options=opts,
                events_path=runtime_ctx.get("events_path") or deps.resolve_events_path(),
            )
        }
    candidates: dict[str, Any] = {
        "command_cwd": runtime_ctx.get("command_cwd"),
        "previous_command_cwd": runtime_ctx.get("previous_command_cwd"),
        "workspace_mode": runtime_ctx.get("workspace_mode"),
        "workspace_roots": runtime_ctx.get("workspace_roots"),
        "config": operator_config,
        "file_config": runtime_ctx.get("file_config"),
        "config_sources": config_sources,
        "events": runtime_ctx.get("events"),
        "bind_index": runtime_ctx.get("bind_index"),
        "session_path": runtime_ctx.get("session_path"),
    }
    step_kwargs: dict[str, Any] = {"generate": generation_fn}
    for name, value in candidates.items():
        if name in params:
            step_kwargs[name] = value
    if "events_path" in params:
        step_kwargs["events_path"] = runtime_ctx.get("events_path") or deps.resolve_events_path()
    if opts.preview.active and "preview" in params:
        step_kwargs["preview"] = True
    if opts.stream.stream_stdout_enabled is not None and "stream_stdout_enabled" in params:
        step_kwargs["stream_stdout_enabled"] = opts.stream.stream_stdout_enabled
    if opts.callbacks.on_marker_decorations is not None and "on_marker_decorations" in params:
        step_kwargs["on_marker_decorations"] = opts.callbacks.on_marker_decorations
    return step_kwargs


def persist_step_outputs(req: StepPersistRequest) -> str:
    """Persist step outputs to durable history and emit rendered projection output."""
    persistence = persist_step_outputs_runtime(
        events_path=req.files.events_path,
        deps=req.deps,
        session_path=req.files.session_path if req.files.allow_session_write else None,
        session_newline=req.files.session_newline,
        normalized_transcript=req.files.normalized_transcript,
        materialized_head_id=req.materialized_head_id,
        materialized_lineage=req.materialized_lineage,
        operator_config=req.operator_config,
        append_set=req.outputs.append_set,
        stdout_set=req.outputs.stdout_set,
        stream_state=req.outputs.stream_state,
        injected_control_command=req.injected_control_command,
        writeback_transcript=req.writeback_transcript,
        # A concurrent commit during generation must not change the selected parent.
        bind_parent=req.bind_parent or req.materialized_head_id or graph._VIRTUAL_ROOT_SENTINEL_ID,
    )
    callbacks = req.outputs.callbacks
    if callbacks.on_projection_nodes is not None:
        callbacks.on_projection_nodes(persistence.projection_nodes)
    if persistence.needs_trailing_newline:
        if callbacks.on_projection_delta is not None:
            callbacks.on_projection_delta("\n")
        else:
            print()
    rendered = req.deps.render_output_with_newline_style(
        rendered=req.deps.render_blocks(persistence.projection_nodes),
        newline="\n",
        apply_newline_style_fn=req.deps.apply_newline_style,
    )
    if callbacks.on_projection_delta is not None:
        if rendered:
            callbacks.on_projection_delta(rendered)
    else:
        req.deps.print_blocks_with_newline(persistence.projection_nodes, "\n")
        sys.stdout.flush()
    return rendered


def _result_failure_info(node: dict) -> tuple[bool, str | None, bool, bool]:
    payload, content = node.get("payload"), node.get("content", "")
    if isinstance(payload, dict):
        if payload.get("ok") is False:
            msg = (
                content
                if isinstance(content, str) and content
                else str(payload.get("error") or "tool error")
            )
            return True, msg, payload.get("failure_kind") == "authorization", True
        return False, None, False, True
    if isinstance(content, str) and content.startswith("[ERROR]"):
        return True, content, False, False
    return False, None, False, False


def can_feed_back_command_error(results: list[dict], stdout_set: list[dict]) -> bool:
    """Return True when all failed results are assistant-recoverable without interactive staging."""
    if not (results and stdout_set and stdout_set[-1] is results[-1]):
        return False
    failed = [result for result in results if _result_failure_info(result)[0]]
    return bool(failed) and all(
        result.get("origin_role") == "assistant"
        and result.get("_completed_command_failure") is True
        for result in failed
    )


def classify_step_error(
    append_set: list[dict], stdout_set: list[dict]
) -> tuple[StepError | None, ExecutableGrantDenial | None, str | None]:
    """Classify step failures with Layer-3 grant/authorization precedence over Layer-2 feedback."""
    from ..operator_api import StepError

    for node in append_set:
        if isinstance(payload := node.get("payload"), dict) and "grant_denial" in payload:
            return (
                StepError(payload["error"], kind="grant_denial"),
                payload["grant_denial"],
                node.get("_command_decision_id"),
            )
    appended_results = [node for node in append_set if node.get("role") == "result"]
    first_failure: tuple[str, bool] | None = None
    for node in (n for n in (*stdout_set, *appended_results) if n.get("role") == "result"):
        failed, message, is_auth, has_payload = _result_failure_info(node)
        if not failed or message is None:
            continue
        if is_auth:
            return StepError(message, kind="authorization"), None, None
        if first_failure is None:
            first_failure = (message, has_payload)
    if first_failure is None:
        return None, None, None
    message, has_payload = first_failure
    recoverable = can_feed_back_command_error(appended_results, stdout_set)
    fallback_kind = "tool_error" if has_payload else "step_error"
    return (
        StepError(
            message, kind="command_error" if recoverable else fallback_kind, recoverable=recoverable
        ),
        None,
        None,
    )


def _failure_indices(results: list[dict]) -> tuple[list[int], int | None]:
    failed = [
        index
        for index, result in enumerate(results)
        if isinstance((payload := result.get("payload")), dict) and payload.get("ok") is False
    ]
    auth_index = next(
        (i for i in failed if results[i]["payload"].get("failure_kind") == "authorization"), None
    )
    return failed, auth_index


def is_completed_shell_result(result: dict) -> bool:
    payload = result.get("payload")
    if not isinstance(payload, dict) or type(payload.get("exit_code")) is not int:
        return False
    tool_name = payload.get("tool_name")
    return isinstance(tool_name, str) and (
        tool_name in {"exec", "shell"} or tool_name.endswith("_script")
    )


def output_blocked(result: dict) -> bool:
    return (result.get("payload") or {}).get("failure_kind") == "output_watch"


def _is_recoverable_assistant_failure(result: dict) -> bool:
    if is_completed_shell_result(result) or output_blocked(result):
        return True
    return (
        feeds_back_tool_errors()
        and result.get("origin_role") == "assistant"
        and (result.get("payload") or {}).get("failure_kind") != "authorization"
    )


def classify_plan_frontier_failures(results: list[dict]) -> tuple[int | None, bool]:
    """Return (primary_failed_index, authorization_denied) with Layer-3 priority."""
    failed, auth_index = _failure_indices(results)
    if auth_index is not None:
        return auth_index, True
    return (failed[0] if failed else None), False


def plan_retry_indices(plan: list[dict], results: list[dict]) -> list[int]:
    """Select editable failures by attempted position, with the blocking operation first."""
    failed, auth_index = _failure_indices(results)
    if auth_index is None and all(_is_recoverable_assistant_failure(results[i]) for i in failed):
        for i in failed:
            res = results[i]
            if not is_completed_shell_result(res) or res["payload"]["exit_code"] != 0:
                res["_completed_command_failure"] = True
        return []
    # A completed process or withheld output must never be staged again.
    editable = [
        i
        for i in failed
        if not is_completed_shell_result(results[i]) and not output_blocked(results[i])
    ]
    blocking = next((i for i in editable if not plan[i].get("continue_on_error")), None)
    first = auth_index if auth_index is not None else blocking
    if first is None:
        return editable
    return [first, *(i for i in editable if i != first)]


def should_stop_following_candidates(
    *,
    has_following_scope: bool,
    results: list[dict],
    authored_plan: list[dict],
    authorization_denied: bool,
    recovery_staged: bool,
) -> bool:
    """Return True when a turn must stop before executing subsequent candidate blocks."""
    if authorization_denied or (has_following_scope and recovery_staged):
        return True
    if not has_following_scope:
        return False
    failed, _ = _failure_indices(results)
    return any(
        not authored_plan[idx].get("continue_on_error")
        and (
            feeds_back_tool_errors()
            or output_blocked(results[idx])
            or (
                is_completed_shell_result(results[idx])
                and results[idx]["payload"]["exit_code"] != 0
            )
        )
        for idx in failed
    )
