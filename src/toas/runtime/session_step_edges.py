from __future__ import annotations

import hashlib
import re
from itertools import groupby
from pathlib import Path
from uuid import uuid4

from ..config import OperatorConfig
from ..graph import (
    write_command_context_record,
    write_command_request_record,
    write_command_result_record,
    write_compaction_projection_record,
    write_concept_graph_projection_record,
    write_config_load_resolution_record,
    write_config_override_record,
    write_coordination_state_record,
    write_execution_queue_record,
    write_lens_artifact_record,
    write_llm_call_record,
    write_message_events,
    write_policy_override_record,
    write_tool_request_record,
    write_tool_result_record,
    write_workspace_scope_record,
)
from .intent_arbitration_edges import select_user_intent_candidates
from .native_tool_results import rendered_result_digest
from .operator_command_parse import split_operator_command
from .policy_edges import extract_node_policy_updates
from .tool_plan_normalization import (
    extract_plan,
    extract_user_shell_plan,
    recorded_command_decision,
)


def sanitize_secret_command_content(content: str) -> str:
    return redact_secret_lines(content)


def is_transient_projection_node(node: dict) -> bool:
    metadata = node.get("metadata")
    if not isinstance(metadata, dict):
        return False
    return metadata.get("transient_projection") in {"frontier_flip", "mixed_turn_retry"}


def redact_secret_lines(text: str) -> str:
    return re.sub(
        r"(?m)^/config secret set llm_api_key .+$",
        "/config secret set llm_api_key [REDACTED]",
        text,
    )


def _selected_plan_payload(
    *, content: str, fallback_plan: list[dict] | None, operator_config: OperatorConfig
) -> list[dict] | dict | None:
    candidates = select_user_intent_candidates(
        content=content,
        plan=fallback_plan,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position=operator_config.extraction.yaml_position,
        include_plan_candidates=True,
        include_shell_candidates=False,
    )
    plans = [candidate["value"] for candidate in candidates if candidate.get("kind") == "plan"]
    if not plans:
        return None
    if len(plans) == 1:
        return plans[0]
    return {"plans": [{"requests": plan} for plan in plans]}


def _selected_plan_toolset(
    *, content: str, fallback_plan: list[dict] | None, operator_config: OperatorConfig
) -> str | None:
    candidates = select_user_intent_candidates(
        content=content,
        plan=fallback_plan,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position=operator_config.extraction.yaml_position,
        include_plan_candidates=True,
        include_shell_candidates=False,
    )
    toolsets = {
        candidate.get("toolset") for candidate in candidates if candidate.get("kind") == "plan"
    }
    return next(iter(toolsets)) if len(toolsets) == 1 else None


def extract_operator_command_tail(content: str) -> tuple[str, list[str]] | None:
    lines = content.rstrip().splitlines()
    if not lines:
        return None
    tail = lines[-1].rstrip()
    if not tail.startswith("/"):
        return None
    try:
        parts = split_operator_command(tail[1:])
    except ValueError:
        return None
    if not parts:
        return None
    return parts[0], parts[1:]


def split_append_nodes(
    append_set: list[dict],
    *,
    sanitize_secret_command_content=sanitize_secret_command_content,
    is_transient_projection_node=is_transient_projection_node,
) -> tuple[list[dict], list[dict], list[dict]]:
    message_nodes = [node for node in append_set if node["role"] != "result"]
    message_nodes = [
        {**node, "content": sanitize_secret_command_content(str(node.get("content", "")))}
        if node.get("role") == "user"
        else node
        for node in message_nodes
    ]
    persisted_message_nodes = [
        node for node in message_nodes if not is_transient_projection_node(node)
    ]
    result_nodes = [node for node in append_set if node["role"] == "result"]
    return message_nodes, persisted_message_nodes, result_nodes


def persist_messages_and_llm_calls(
    events_path: Path, persisted_message_nodes: list[dict]
) -> list[dict]:
    materialized = write_message_events(str(events_path), persisted_message_nodes)
    for orig_node, mat_node in zip(persisted_message_nodes, materialized, strict=False):
        llm_call_data = orig_node.get("_llm_call")
        if llm_call_data is not None:
            write_llm_call_record(str(events_path), message_id=mat_node["id"], **llm_call_data)
    return materialized


def _write_command_records(
    *,
    events_path: Path,
    command: str,
    args: list[str],
    source_message_id: str,
    head_id: str | None,
    result_nodes: list[dict],
    lineage: list[dict],
    policy_overlay: bool = False,
) -> None:
    if command == "config" and args[:3] == ["secret", "set", "llm_api_key"]:
        args = [*args[:3], "[REDACTED]"]
    request = write_command_request_record(
        str(events_path),
        command=command,
        args=args,
        related_to=source_message_id,
        target_head_id=head_id,
        policy_overlay=policy_overlay,
    )
    tool_requests_written: set[str] = set()
    for node in result_nodes:
        write_command_result_record(
            str(events_path),
            request_id=request["payload"]["id"],
            ok=not str(node["content"]).startswith("[ERROR]")
            and (node.get("payload") or {}).get("ok") is not False,
            content=node["content"],
            context_update=node.get("context_update"),
            workspace_update=node.get("workspace_update"),
            spill_telemetry=node.get("_spill_telemetry"),
        )
        execution = node.get("extract_execution") or node.get("replay_execution")
        if not isinstance(execution, dict):
            continue
        target_index = execution.get("target_message_index")
        request_plan = execution.get("request_plan")
        if not isinstance(target_index, int) or not isinstance(request_plan, list):
            continue
        if target_index < 1 or target_index > len(lineage):
            continue
        target_id = lineage[target_index - 1]["id"]
        if target_id not in tool_requests_written:
            write_tool_request_record(str(events_path), message_id=target_id, plan=request_plan)
            tool_requests_written.add(target_id)
        write_tool_result_record(
            str(events_path),
            message_id=target_id,
            payload=node.get("payload", {"content": node["content"]}),
            spill_telemetry=node.get("_spill_telemetry"),
        )


def _write_ordered_intent_records(
    *,
    events_path: Path,
    result_nodes: list[dict],
    source_message_id: str,
    head_id: str | None,
    lineage: list[dict],
) -> None:
    executed = (node for node in result_nodes if "_executed_intent" in node)
    for _, group in groupby(executed, key=lambda node: node["_executed_intent"]["order"]):
        results = list(group)
        intent = results[0]["_executed_intent"]
        kind = intent["kind"]
        if kind == "operator":
            command, args = intent["value"]
            _write_command_records(
                events_path=events_path,
                command=command,
                args=args,
                source_message_id=source_message_id,
                head_id=head_id,
                result_nodes=results,
                lineage=lineage,
                policy_overlay=intent.get("policy_overlay", False),
            )
            continue
        if kind == "plan":
            plan = intent["value"][: len(results)]
            toolset = intent.get("toolset")
        elif kind == "shell":
            plan = [{"tool_name": "shell_script", "args": intent["value"]}]
            toolset = None
        else:
            plan = {"unsupported_exec": intent["value"]}
            toolset = None
        write_tool_request_record(
            str(events_path),
            message_id=source_message_id,
            plan=plan,
            metadata={"toolset": toolset} if toolset is not None else None,
        )
        for result in results:
            write_tool_result_record(
                str(events_path),
                message_id=source_message_id,
                payload=result.get("payload", {"content": result["content"]}),
                spill_telemetry=result.get("_spill_telemetry"),
            )


def stitch_frontier_records(
    *,
    events_path: Path,
    materialized: list[dict],
    operator_config: OperatorConfig,
    result_nodes: list[dict],
    head_id: str | None,
    lineage: list[dict],
    frontier: dict | None = None,
    extract_operator_command_tail,
) -> list[dict]:
    synthetic_stdout_prefix: list[dict] = []
    if frontier is None:
        if not materialized:
            return synthetic_stdout_prefix
        frontier = materialized[-1]
    if any("_executed_intent" in node for node in result_nodes):
        _write_ordered_intent_records(
            events_path=events_path,
            result_nodes=result_nodes,
            source_message_id=frontier["id"],
            head_id=head_id,
            lineage=lineage,
        )
        return synthetic_stdout_prefix
    provenance = frontier.get("provenance")
    if result_nodes and isinstance(provenance, dict) and provenance.get("source") == "adopted":
        for candidate in reversed(materialized[:-1]):
            candidate_plan = extract_plan(
                candidate["content"],
                yaml_position=operator_config.extraction.yaml_position,
            ) or extract_user_shell_plan(candidate["content"])
            if (
                _selected_plan_payload(
                    content=candidate["content"],
                    fallback_plan=candidate_plan,
                    operator_config=operator_config,
                )
                is not None
            ):
                frontier = candidate
                break
    plan = extract_plan(
        frontier["content"],
        yaml_position=operator_config.extraction.yaml_position,
    ) or extract_user_shell_plan(frontier["content"])
    operator = extract_operator_command_tail(frontier["content"])
    if (
        result_nodes
        and (
            persisted_plan := _selected_plan_payload(
                content=frontier["content"],
                fallback_plan=plan,
                operator_config=operator_config,
            )
            or plan
        )
        is not None
    ):
        toolset = _selected_plan_toolset(
            content=frontier["content"],
            fallback_plan=plan,
            operator_config=operator_config,
        )
        metadata = {"toolset": toolset} if toolset is not None else {}
        execution_id = None
        if frontier.get("metadata", {}).get("native_tool_round_trip") or any(
            "grant_denial" in (node.get("payload") or {}) for node in result_nodes
        ):
            execution_id = uuid4().hex
            metadata["execution_id"] = execution_id
        write_tool_request_record(
            str(events_path),
            message_id=frontier["id"],
            plan=persisted_plan,
            metadata=metadata or None,
        )
        for operation_index, node in enumerate(result_nodes):
            occurrence = {}
            if execution_id is not None:
                occurrence = {
                    "execution_id": execution_id,
                    "operation_index": operation_index,
                    "transcript_digest": rendered_result_digest(node),
                }
            # Keep the block on the denial record so a process cannot leave a
            # persisted denial without its decision identity.
            payload = node.get("payload", {"content": node["content"]})
            if (
                operation := recorded_command_decision(persisted_plan, payload.get("grant_denial"))
            ) is not None:
                occurrence["command_decision"] = operation
                node["_command_decision_id"] = execution_id
            write_tool_result_record(
                str(events_path),
                message_id=frontier["id"],
                payload=payload,
                spill_telemetry=node.get("_spill_telemetry"),
                **({"metadata": occurrence} if occurrence else {}),
            )
        return synthetic_stdout_prefix
    if frontier["role"] not in {"user", "control"} or operator is None or not result_nodes:
        return synthetic_stdout_prefix
    command, args = operator
    _write_command_records(
        events_path=events_path,
        command=command,
        args=args,
        source_message_id=frontier["id"],
        head_id=head_id,
        result_nodes=result_nodes,
        lineage=lineage,
    )
    return synthetic_stdout_prefix


def apply_result_side_effects(
    *,
    events_path: Path,
    result_nodes: list[dict],
    operator_config: OperatorConfig,
    session_path: Path | None,
    session_newline: str,
    runtime_secrets: dict[str, str],
    source_message_id: str | None = None,
    serialize_operator_config_toml,
    write_text_with_newline_style,
    apply_newline_style,
) -> None:
    result_nodes = [
        node
        for node in result_nodes
        if "_executed_intent" not in node
        or not (
            str(node["content"]).startswith("[ERROR]")
            or (node.get("payload") or {}).get("ok") is False
        )
    ]
    _apply_queue_updates(events_path=events_path, result_nodes=result_nodes)
    _apply_lens_updates(events_path=events_path, result_nodes=result_nodes)
    _apply_coordination_state_updates(events_path=events_path, result_nodes=result_nodes)
    _apply_context_updates(
        events_path=events_path,
        result_nodes=result_nodes,
        source_message_id=source_message_id,
    )
    _apply_workspace_updates(
        events_path=events_path,
        result_nodes=result_nodes,
        source_message_id=source_message_id,
    )
    _apply_secret_updates(result_nodes=result_nodes, runtime_secrets=runtime_secrets)
    _apply_config_load_resolutions(
        events_path=events_path,
        result_nodes=result_nodes,
        source_message_id=source_message_id,
    )
    for node in result_nodes:
        _apply_config_updates(
            events_path=events_path, result_nodes=[node], source_message_id=source_message_id
        )
        _apply_policy_updates(
            events_path=events_path, result_nodes=[node], source_message_id=source_message_id
        )
    _apply_visible_prompt_updates(events_path=events_path, result_nodes=result_nodes)
    _apply_compaction_updates(events_path=events_path, result_nodes=result_nodes)
    _apply_concept_graph_updates(events_path=events_path, result_nodes=result_nodes)
    _apply_config_saves(
        result_nodes=result_nodes,
        operator_config=operator_config,
        serialize_operator_config_toml=serialize_operator_config_toml,
    )
    _apply_session_updates(
        result_nodes=result_nodes,
        session_path=session_path,
        session_newline=session_newline,
        write_text_with_newline_style=write_text_with_newline_style,
        apply_newline_style=apply_newline_style,
    )


def _apply_compaction_updates(*, events_path: Path, result_nodes: list[dict]) -> None:
    for node in result_nodes:
        update = node.get("compaction_update")
        if not isinstance(update, dict):
            continue
        content = update.get("content")
        prompt_ref = update.get("prompt_ref")
        source_message_ids = update.get("source_message_ids")
        if not isinstance(content, str):
            continue
        if not isinstance(prompt_ref, str) or not prompt_ref:
            continue
        if not isinstance(source_message_ids, list) or not all(
            isinstance(item, str) for item in source_message_ids
        ):
            continue
        materialized = write_message_events(
            str(events_path),
            [
                {
                    "role": "assistant",
                    "content": content,
                    "metadata": {"projection": "llm_compaction", "prompt_ref": prompt_ref},
                    "provenance": {"source": "llm_compaction"},
                }
            ],
        )
        if not materialized:
            continue
        projection_message_id = materialized[0]["id"]
        model_call = update.get("model_call")
        if isinstance(model_call, dict):
            write_llm_call_record(str(events_path), message_id=projection_message_id, **model_call)
        source_head_id = update.get("source_head_id")
        write_compaction_projection_record(
            str(events_path),
            projection_message_id=projection_message_id,
            source_message_ids=source_message_ids,
            source_head_id=source_head_id if isinstance(source_head_id, str) else None,
            prompt_ref=prompt_ref,
        )


def _apply_visible_prompt_updates(*, events_path: Path, result_nodes: list[dict]) -> None:
    for node in result_nodes:
        update = node.get("visible_prompt_update")
        if not isinstance(update, dict):
            continue
        content = update.get("content")
        prompt_ref = update.get("prompt_ref")
        if not isinstance(content, str) or not isinstance(prompt_ref, str) or not prompt_ref:
            continue
        write_message_events(
            str(events_path),
            [
                {
                    "role": "user",
                    "content": content,
                    "metadata": {"projection": "prompt_visibility", "prompt_ref": prompt_ref},
                    "provenance": {"source": "prompt_visibility"},
                }
            ],
        )


def _apply_concept_graph_updates(*, events_path: Path, result_nodes: list[dict]) -> None:
    for node in result_nodes:
        update = node.get("concept_graph_update")
        if not isinstance(update, dict):
            continue
        content = update.get("content")
        prompt_ref = update.get("prompt_ref")
        source_message_ids = update.get("source_message_ids")
        if not isinstance(content, str):
            continue
        if not isinstance(prompt_ref, str) or not prompt_ref:
            continue
        if not isinstance(source_message_ids, list) or not all(
            isinstance(item, str) for item in source_message_ids
        ):
            continue
        artifact_path, content_digest = _materialize_concept_graph_artifact(
            events_path=events_path, content=content
        )
        materialized = write_message_events(
            str(events_path),
            [
                {
                    "role": "assistant",
                    "content": content,
                    "metadata": {"projection": "llm_concept_graph", "prompt_ref": prompt_ref},
                    "provenance": {"source": "llm_concept_graph"},
                }
            ],
        )
        if not materialized:
            continue
        projection_message_id = materialized[0]["id"]
        model_call = update.get("model_call")
        if isinstance(model_call, dict):
            write_llm_call_record(str(events_path), message_id=projection_message_id, **model_call)
        source_head_id = update.get("source_head_id")
        write_concept_graph_projection_record(
            str(events_path),
            projection_message_id=projection_message_id,
            source_message_ids=source_message_ids,
            source_head_id=source_head_id if isinstance(source_head_id, str) else None,
            prompt_ref=prompt_ref,
            artifact_path=artifact_path,
            content_digest=content_digest,
        )


def _concept_graph_artifact_slug(content: str) -> str:
    first_line = next(
        (line.strip() for line in content.splitlines() if line.strip()), "concept graph"
    )
    first_line = re.sub(r"^[-*+]\s+", "", first_line)
    first_line = re.sub(r"\[\[|\]\]", "", first_line)
    slug = re.sub(r"[^a-z0-9]+", "-", first_line.lower()).strip("-")
    return (slug or "concept-graph")[:48].rstrip("-") or "concept-graph"


def _materialize_concept_graph_artifact(*, events_path: Path, content: str) -> tuple[str, str]:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    workspace_root = (
        events_path.parent.parent if events_path.parent.name == ".toas" else events_path.parent
    )
    artifact_dir = workspace_root / ".toas" / "concept-graphs"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    slug = _concept_graph_artifact_slug(normalized)
    counter = 1
    while True:
        candidate = artifact_dir / f"{slug}-{counter}-{digest}.md"
        if not candidate.exists():
            break
        counter += 1
    temporary = candidate.with_name(f".{candidate.name}.tmp")
    temporary.write_bytes(normalized.encode("utf-8"))
    temporary.replace(candidate)
    return candidate.relative_to(workspace_root).as_posix(), digest


def _apply_queue_updates(*, events_path: Path, result_nodes: list[dict]) -> None:
    for node in result_nodes:
        queue_update = node.get("queue_update")
        if not isinstance(queue_update, dict):
            continue
        queue_id = queue_update.get("id")
        status = queue_update.get("status")
        if not isinstance(queue_id, str) or not queue_id:
            continue
        if not isinstance(status, str) or not status:
            continue
        write_execution_queue_record(
            str(events_path),
            queue_id=queue_id,
            status=status,
            payload=queue_update,
        )


def _apply_lens_updates(*, events_path: Path, result_nodes: list[dict]) -> None:
    for node in result_nodes:
        lens_update = node.get("lens_update")
        if not isinstance(lens_update, dict):
            continue
        action = lens_update.get("action")
        if action not in {"set", "remove", "reset"}:
            continue
        write_lens_artifact_record(
            str(events_path),
            action=action,
            title=lens_update.get("title") if isinstance(lens_update.get("title"), str) else None,
            distillation=lens_update.get("distillation")
            if isinstance(lens_update.get("distillation"), str)
            else None,
            source_pointers=(
                [item for item in lens_update.get("source_pointers", []) if isinstance(item, str)]
                if isinstance(lens_update.get("source_pointers"), list)
                else None
            ),
            use_when=lens_update.get("use_when")
            if isinstance(lens_update.get("use_when"), str)
            else None,
        )


def _apply_coordination_state_updates(*, events_path: Path, result_nodes: list[dict]) -> None:
    for node in result_nodes:
        update = node.get("coordination_state_update")
        if isinstance(update, dict):
            write_coordination_state_record(str(events_path), payload=update)


def _apply_context_updates(
    *,
    events_path: Path,
    result_nodes: list[dict],
    source_message_id: str | None = None,
) -> None:
    for node in result_nodes:
        context_update = node.get("context_update")
        if not isinstance(context_update, dict):
            continue
        cwd = context_update.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            continue
        previous = context_update.get("previous_cwd")
        previous_cwd = previous if isinstance(previous, str) and previous else None
        write_command_context_record(
            str(events_path),
            cwd=cwd,
            previous_cwd=previous_cwd,
            source_message_id=source_message_id,
        )


def _apply_workspace_updates(
    *,
    events_path: Path,
    result_nodes: list[dict],
    source_message_id: str | None = None,
) -> None:
    for node in result_nodes:
        workspace_update = node.get("workspace_update")
        if not isinstance(workspace_update, dict):
            continue
        mode = workspace_update.get("mode")
        roots = workspace_update.get("roots")
        if mode not in {"strict", "unbounded"} or not isinstance(roots, list):
            continue
        normalized: list[str] = []
        for root in roots:
            if not isinstance(root, str) or not root:
                continue
            candidate = str(Path(root).expanduser().resolve())
            if candidate not in normalized:
                normalized.append(candidate)
        if not normalized:
            continue
        write_workspace_scope_record(
            str(events_path),
            mode=mode,
            roots=normalized,
            source_message_id=source_message_id,
        )


def _apply_secret_updates(*, result_nodes: list[dict], runtime_secrets: dict[str, str]) -> None:
    for node in result_nodes:
        secret_update = node.get("secret_update")
        if not isinstance(secret_update, dict):
            continue
        key = secret_update.get("key")
        action = secret_update.get("action")
        if key != "llm_api_key":
            continue
        if action == "set":
            value = secret_update.get("value")
            if isinstance(value, str):
                runtime_secrets["llm_api_key"] = value
        elif action == "unset":
            runtime_secrets.pop("llm_api_key", None)


def _apply_config_updates(
    *, events_path: Path, result_nodes: list[dict], source_message_id: str | None = None
) -> None:
    for node in result_nodes:
        config_update = node.get("config_update")
        if not isinstance(config_update, dict) or not config_update:
            continue
        write_config_override_record(
            str(events_path), config_update, source_message_id=source_message_id
        )


def _apply_config_load_resolutions(
    *, events_path: Path, result_nodes: list[dict], source_message_id: str | None = None
) -> None:
    """Persist immutable config-load evidence only when it has a source message."""
    if not source_message_id:
        return
    for node in result_nodes:
        resolution = node.get("config_load_resolution")
        if not isinstance(resolution, dict):
            continue
        path = resolution.get("path")
        input_digest = resolution.get("input_digest")
        delta = resolution.get("delta")
        if not isinstance(path, str) or not path:
            continue
        if not isinstance(input_digest, str) or not input_digest:
            continue
        if not isinstance(delta, dict) or not delta:
            continue
        if resolution.get("reconstitution_eligible") is not True:
            continue
        write_config_load_resolution_record(
            str(events_path),
            {
                "path": path,
                "input_digest": input_digest,
                "delta": delta,
                "reconstitution_eligible": True,
            },
            source_message_id=source_message_id,
        )


def _apply_policy_updates(
    *,
    events_path: Path,
    result_nodes: list[dict],
    source_message_id: str | None = None,
) -> None:
    for node in result_nodes:
        updates = extract_node_policy_updates(node)
        for update in updates:
            write_policy_override_record(
                str(events_path),
                key=update["key"],
                scope=update["scope"],
                action=update["action"],
                value=update.get("value"),
                source_message_id=source_message_id,
            )


def _apply_config_saves(
    *, result_nodes: list[dict], operator_config: OperatorConfig, serialize_operator_config_toml
) -> None:
    for node in result_nodes:
        config_save = node.get("config_save")
        if not isinstance(config_save, dict):
            continue
        path = config_save.get("path", "toas.toml")
        if not isinstance(path, str) or not path:
            continue
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = (Path.cwd().resolve() / target).resolve()
        rendered = serialize_operator_config_toml(operator_config)
        target.write_text(rendered, encoding="utf-8")


def _apply_session_updates(
    *,
    result_nodes: list[dict],
    session_path: Path | None,
    session_newline: str,
    write_text_with_newline_style,
    apply_newline_style,
) -> None:
    for node in result_nodes if session_path is not None else ():
        session_update = node.get("session_update")
        if isinstance(session_update, dict) and isinstance(
            transcript_update := session_update.get("transcript"), str
        ):
            write_text_with_newline_style(
                path=session_path,
                text=transcript_update,
                newline=session_newline,
                apply_newline_style_fn=apply_newline_style,
            )
