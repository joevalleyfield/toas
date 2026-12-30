from __future__ import annotations

import json
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from ..config import (
    ConfigDiagnostic,
    OperatorConfig,
    _nested_override,
    apply_overrides,
    default_operator_config,
    discover_config_paths,
    load_file_config_with_diagnostics,
)
from ..config_overrides import merge_config_updates
from ..graph import (
    _VIRTUAL_ROOT_SENTINEL_ID,
    active_command_context,
    active_policy_state,
    active_workspace_scope,
    message_lineage,
)
from ..transcript import _lcp, parse_transcript_document, transcript_directive_matches
from .environment_layers import discover_environment_sources
from .lineage_alignment import (
    PathEvidence,
    better_reconciled_prefix,
    bind_boundary,
    path_evidence,
)
from .lineage_alignment import (
    select_best_prefix_head_id as select_best_prefix_head_id,
)
from .shell_time_limit import current_active_run
from .step_generation_runtime import GenerationRunner, StepCliDeps

logger = logging.getLogger(__name__)


def pin_active_run_health_timing(config: OperatorConfig) -> None:
    """Capture the first aligned step's policy for all subsequent turns of this async run."""
    run = current_active_run()
    if run is not None:
        with run.lock:
            if "health_timing" not in run.meta:
                run.meta["health_timing"] = config.health_timing.resolve()


def append_frontier_debug(record: dict) -> None:
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug("%s", json.dumps(record, ensure_ascii=True))


def merge_nested_dicts(base: dict, updates: dict) -> dict:
    merged = dict(base)
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_nested_dicts(merged[key], value)
        else:
            merged[key] = value
    return merged


def flatten_nested_config(nested: dict, prefix: str = "") -> dict[str, object]:
    flat: dict[str, object] = {}
    for key, value in nested.items():
        dotted = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(flatten_nested_config(value, dotted))
        else:
            flat[dotted] = value
    return flat


def prepare_session_transcript(
    *,
    deps: StepCliDeps,
    events: list[dict],
    stdin_mode: bool,
    control: str | None,
    session_path: str | None,
    session_text: str | None = None,
) -> tuple[Path, str, str, str]:
    resolved_session_path = (
        Path(session_path)
        if isinstance(session_path, str) and session_path.strip()
        else deps.resolve_session_path(events)
    )
    if session_text is not None:
        transcript = session_text
    else:
        transcript = deps.read_text_preserve_newlines(resolved_session_path)
    injected_transcript = ""
    if stdin_mode:
        injected_transcript = sys.stdin.read()
    if control is not None:
        control_turn = f"## TOAS:CONTROL\n\n{control}\n"
        injected_transcript = (
            f"{injected_transcript}\n{control_turn}" if injected_transcript else control_turn
        )
    if injected_transcript:
        if transcript and not transcript.endswith("\n"):
            transcript = f"{transcript}\n"
        transcript = f"{transcript}{injected_transcript}"
    session_newline = deps.detect_newline_style(transcript)
    normalized_transcript = deps.apply_newline_style(transcript, "\n")
    return resolved_session_path, transcript, normalized_transcript, session_newline


_STEP_DIRECTIVE_RE = re.compile(r"\s*/step(?: +\s*(?P<count>[0-9]+))?\s*")


def extract_frontier_step_directive(transcript: str) -> tuple[int | None, str]:
    """Remove authored /step directives from the main frontier and return its budget."""
    document = parse_transcript_document(transcript)
    if document.active_channel is not None:
        return None, transcript
    role = document.main_turns[-1]["role"] if document.main_turns else None
    source_lines = document.frontier_source_lines[1:] if role else document.frontier_source_lines
    lines = transcript.splitlines(keepends=True)
    body = []
    line_by_offset = {}
    offset = 0
    for source_line in source_lines:
        line_by_offset[offset] = source_line
        line = lines[source_line]
        body.append(line)
        offset += len(line)

    whole_turn = role in {"user", "control"}
    tail = None
    if not whole_turn:
        tail = next((i for i in reversed(source_lines) if lines[i].strip()), None)
    count = None
    removed = set()
    for offset, match in transcript_directive_matches("".join(body), _STEP_DIRECTIVE_RE):
        source_line = line_by_offset[offset]
        budget = int(match["count"]) if match["count"] else 1
        if budget > 0 and (whole_turn or source_line == tail):
            count = budget
            removed.add(source_line)
    if count is None:
        return None, transcript

    if role == "control" and all(i in removed or not lines[i].strip() for i in source_lines):
        removed.update(document.frontier_source_lines)
    elif role and not whole_turn:
        # Preserve the existing assistant-tail layout after removing its directive.
        preceding_lines = source_lines[: source_lines.index(max(removed))]
        for i in reversed(preceding_lines):
            if lines[i].strip():
                break
            removed.add(i)
    return count, "".join(line for i, line in enumerate(lines) if i not in removed)


@dataclass(frozen=True)
class MatchedPredecessor:
    lineage: list[dict]
    handoff_scope: list[dict]


def match_predecessor_for_handoff(
    events: list[dict],
    *,
    workdir: Path,
    predecessor: Path,
    text: str,
    nodes: list[dict],
    handoff_index: int,
) -> MatchedPredecessor:
    context = build_runtime_context(
        events=events,
        normalized_transcript=text,
        session_path=predecessor,
        workdir=workdir,
        ordinary_turns=nodes,
    )
    bind_index = context["bind_index"]
    lineage = context["lineage"]
    matched_length = _lcp(nodes, lineage[bind_index:])
    # A retained comparison lineage can extend past the submitted turns.
    # Policy and opening choices are local to this transcript. In a historical
    # successor, the parent lineage remains durable but precedes the new seed.
    matched = lineage[bind_index : bind_index + matched_length]
    return MatchedPredecessor(matched, matched[: handoff_index + 1])


def _workspace_at_boundary(
    events: list[dict], *, lineage: list[dict], evidence: PathEvidence
) -> dict:
    """A successor reconstructs workspace policy from its editable turns."""
    bind_index, boundary = bind_boundary(lineage, evidence.boundaries)
    start = bind_index if boundary == 1 else 0
    lineage_ids = {event["id"] for event in lineage[start:]}
    scoped_events = (
        [event for event in events if event.get("related_to") in lineage_ids] if start else events
    )
    mode, roots = active_workspace_scope(scoped_events, lineage_ids=lineage_ids)
    return {"workspace_mode": mode, "workspace_roots": roots, "workspace_start": start}


def workspace_scope_for_transcript(
    events: list[dict], *, text: str, session_path: Path | None, turns: list[dict]
) -> tuple[str, list[str]]:
    from .operator_command_workspace import reduce_workspace_scope

    runtime = build_runtime_context(
        events=events, normalized_transcript=text, session_path=session_path, ordinary_turns=turns
    )
    durable = runtime["lineage"][runtime["bind_index"] :]
    matched = _lcp(turns, durable)
    rewrite = matched < len(runtime["log"]) - runtime["bind_index"]
    mode, roots, _ = reduce_workspace_scope(
        working=[*durable[:matched], *turns[matched:]],
        events=events,
        baseline_mode="strict" if rewrite else runtime["workspace_mode"],
        baseline_roots=[str(Path.cwd().resolve())] if rewrite else runtime["workspace_roots"],
    )
    return mode, roots


def build_runtime_context(
    *,
    events: list[dict],
    normalized_transcript: str,
    session_path: str | Path | None = None,
    workdir: str | Path | None = None,
    selected_head: str | None = None,
    ordinary_turns: list[dict] | None = None,
):
    evidence = path_evidence(events, session_path=session_path, workdir=workdir)
    comparison_lineage = message_lineage(
        events, head_id=selected_head or evidence.historical_parent
    )
    lineage = comparison_lineage
    bind_index, boundary_offset = bind_boundary(lineage, evidence.boundaries)
    starts_at_root = False
    if ordinary_turns and selected_head is None and lineage:
        comparison_lineage, lineage, bind_index, starts_at_root = better_reconciled_prefix(
            events=events,
            turns=ordinary_turns,
            lineage=lineage,
            bind_index=bind_index,
            boundary_offset=boundary_offset,
            evidence=evidence,
        )
    log = [
        {
            "role": event["role"],
            "content": event["content"],
            "id": event.get("id"),
            **{key: event[key] for key in ("metadata", "provenance") if key in event},
        }
        for event in comparison_lineage
    ]
    # A successor starts with a freshly submitted transcript after its saved boundary.
    bind_parent = _VIRTUAL_ROOT_SENTINEL_ID if starts_at_root else None
    if evidence.historical_parent is not None and len(lineage) == bind_index:
        bind_parent = evidence.historical_parent
    lineage_ids: set[str] = {str(event["id"]) for event in lineage if event.get("id")}
    head_id = lineage[-1].get("id") if lineage else None
    command_cwd, previous_command_cwd = active_command_context(
        events, head_id=head_id, lineage_ids=lineage_ids
    )
    append_frontier_debug(
        {
            "phase": "runtime_context",
            "head_id": head_id,
            "lineage_len": len(lineage),
            "bind_index": bind_index,
            "bind_parent": bind_parent,
            "storage_tip_parent": None,
            "anchor_index": None,
            "transcript_len": len(normalized_transcript),
        }
    )
    return {
        "head_id": head_id,
        "session_path": Path(session_path) if session_path is not None else None,
        "log": log,
        "lineage": lineage,
        "command_cwd": command_cwd,
        "previous_command_cwd": previous_command_cwd,
        **_workspace_at_boundary(events, lineage=lineage, evidence=evidence),
        "bind_index": bind_index,
        "bind_parent": bind_parent,
        "storage_tip_parent": None,
        "anchor_index": None,
    }


def resolve_runtime_generation_context(
    *,
    deps: StepCliDeps,
    events_path: Path,
    events: list[dict],
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
):
    file_nested: dict[str, object] = {}
    file_key_sources: dict[str, str] = {}
    config_diagnostics: list[ConfigDiagnostic] = []
    file_config = default_operator_config()
    grant_sources: dict[str, str] = {}
    for candidate in discover_config_paths(workdir=Path.cwd()):
        loaded, diags = load_file_config_with_diagnostics(candidate)
        config_diagnostics.extend(diags)
        if loaded:
            previous_grants = set(file_config.shell.allowed_commands)
            file_config = apply_overrides(file_config, loaded)
            current_grants = set(file_config.shell.allowed_commands)
            grant_sources = {
                grant: source for grant, source in grant_sources.items() if grant in current_grants
            }
            shell = loaded.get("shell", {})
            declared = loaded.get("shell_grants", {}).get("add", ())
            introduced = current_grants - previous_grants
            if "allowed_commands" in shell or "allowed" in shell:
                introduced = current_grants
            for grant in (introduced | set(declared)) & current_grants:
                grant_sources[grant] = str(candidate)
            file_nested = merge_config_updates(file_nested, loaded)
            if loaded.get("shell_grants"):
                file_key_sources["shell.allowed_commands"] = str(candidate)
            for dotted in flatten_nested_config(loaded):
                file_key_sources[dotted] = str(candidate)
    policy_state = active_policy_state(events, head_id=head_id, lineage_ids=lineage_ids)
    session_overrides = policy_state["config_overrides"]
    operator_config = (
        apply_overrides(file_config, session_overrides) if session_overrides else file_config
    )
    config_sources = deps.build_config_sources(
        file_nested=file_nested,
        session_overrides=session_overrides,
        operator_config=operator_config,
        file_key_sources=file_key_sources,
        policy_sources=policy_state.get("sources"),
        config_diagnostics=tuple(config_diagnostics),
        legacy_config_paths=tuple(
            sorted(
                {
                    source
                    for dotted, source in file_key_sources.items()
                    if dotted == "llm.backends" or dotted.startswith("llm.backends.")
                }
            )
        ),
    )
    config_sources.update(
        {f"shell.grant.{grant}": source for grant, source in grant_sources.items()}
    )
    config_sources.update(
        discover_environment_sources(workdir=Path.cwd(), session_overrides=session_overrides)
    )
    settings, settings_sources = deps.settings_for_runtime(
        operator_config, session_overrides=session_overrides
    )
    settings_sources.update(config_sources)
    policy = deps.generation_policy_from_config(operator_config)
    stream_state = cast(
        dict[str, object], {"enabled": False, "emitted": False, "ends_with_newline": True}
    )
    generation_runner = GenerationRunner(
        deps=deps,
        operator_config=operator_config,
        base_settings=settings,
        settings_sources=settings_sources,
        policy=policy,
        events_path=events_path,
        stream_state=stream_state,
        file_config=file_config,
    )
    return operator_config, config_sources, generation_runner, stream_state


def apply_emitted_config_updates(config: OperatorConfig, node: dict) -> OperatorConfig:
    """Apply session config/policy updates emitted by a policy-overlay command to live config."""
    updated = config
    config_update = node.get("config_update")
    if isinstance(config_update, dict) and config_update and "__op__" not in config_update:
        updated = apply_overrides(updated, config_update)
    policy_update = node.get("policy_update")
    if (
        isinstance(policy_update, dict)
        and policy_update.get("action") == "set"
        and isinstance(policy_update.get("key"), str)
    ):
        updated = apply_overrides(
            updated, _nested_override(policy_update["key"], policy_update.get("value"))
        )
    return updated


_merge_nested_dicts = merge_nested_dicts
_flatten_nested_config = flatten_nested_config
_prepare_session_transcript = prepare_session_transcript
_build_runtime_context = build_runtime_context
_resolve_runtime_generation_context = resolve_runtime_generation_context
