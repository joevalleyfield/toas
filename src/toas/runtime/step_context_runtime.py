from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from ..config import (
    ConfigDiagnostic,
    OperatorConfig,
    _nested_override,
    apply_overrides,
    discover_config_paths,
    load_file_config_with_diagnostics,
)
from ..config_assets import load_default_config_nested
from ..config_overrides import merge_config_updates
from ..graph import (
    _VIRTUAL_ROOT_SENTINEL_ID,
    active_command_context,
    active_policy_state,
    active_workspace_scope,
    list_heads,
    message_lineage,
)
from ..transcript import _lcp, parse_transcript_document, transcript_directive_matches
from .step_generation_runtime import GenerationRunner, StepCliDeps

logger = logging.getLogger(__name__)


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
class _PrefixCandidate:
    head_id: str | None
    lineage: list[dict]
    start: int


@dataclass(frozen=True)
class _PathEvidence:
    boundaries: list[tuple[str, int]]
    historical_parent: str | None = None


def _workspace_relative_path(path: str | Path, *, workdir: Path) -> str | None:
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = workdir / candidate
    try:
        return candidate.resolve().relative_to(workdir.resolve()).as_posix()
    except ValueError:
        return None


def _session_boundaries(
    events: list[dict], requested_path: str | None
) -> tuple[list[tuple[str, int]], str | None]:
    boundaries = []
    historical_parent = None
    for event in reversed(events):
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        successor_path = payload.get("successor_path")
        if not isinstance(successor_path, str) or successor_path != requested_path:
            continue
        if event.get("kind") == "session_successor":
            candidate = payload.get("continuation_parent_id")
            offset = 1
        elif event.get("kind") == "session_rotation":
            boundary_ids = payload.get("boundary_message_ids")
            candidate = boundary_ids[0] if isinstance(boundary_ids, list) and boundary_ids else None
            offset = 0
        else:
            continue
        if isinstance(candidate, str):
            boundaries.append((candidate, offset))
            if historical_parent is None and payload.get("historical_handoff") is True:
                historical_parent = candidate
    return boundaries, historical_parent


def _path_evidence(
    events: list[dict],
    *,
    session_path: str | Path | None,
    workdir: str | Path | None,
) -> _PathEvidence:
    if session_path is None:
        return _PathEvidence([])
    root = Path(workdir).resolve() if workdir is not None else Path.cwd().resolve()
    requested_path = _workspace_relative_path(session_path, workdir=root)
    boundaries, historical_parent = _session_boundaries(events, requested_path)
    return _PathEvidence(boundaries, historical_parent)


def _bind_boundary(
    lineage: list[dict], boundaries: list[tuple[str, int]]
) -> tuple[int, int | None]:
    positions = {event["id"]: index for index, event in enumerate(lineage)}
    return next(
        (
            (positions[identity] + offset, offset)
            for identity, offset in boundaries
            if identity in positions
        ),
        (0, None),
    )


def _rank_prefix_candidates(
    *,
    events: list[dict],
    turns: list[dict],
    head_ids: list[str | None],
    message_lineage_fn: Callable[..., list[dict]],
    evidence: _PathEvidence,
) -> tuple[int, list[_PrefixCandidate], str | None]:
    best_head = head_ids[0]
    best_score = (0, False)
    best_len = -1
    best_candidates: list[_PrefixCandidate] = []
    for head_id in head_ids:
        lineage = message_lineage_fn(events, head_id=head_id)
        start, offset = _bind_boundary(lineage, evidence.boundaries)
        if evidence.historical_parent is not None and not start:
            continue
        length = _lcp(turns, lineage[start:])
        if length == 0:
            if best_score[0] == 0 and len(lineage) > best_len:
                best_head, best_len = head_id, len(lineage)
            continue
        score = (length, offset is not None)
        if score < best_score:
            continue
        if score > best_score:
            best_candidates.clear()
            best_score = score
        best_candidates.append(_PrefixCandidate(head_id, lineage, start))
    return best_score[0], best_candidates, best_head


def _better_reconciled_prefix(
    *,
    events: list[dict],
    turns: list[dict],
    lineage: list[dict],
    bind_index: int,
    boundary_offset: int | None,
    evidence: _PathEvidence,
) -> tuple[list[dict], list[dict], int, bool]:
    """Return comparison lineage, active lineage, bind index, and root-start flag."""
    successor_view = boundary_offset != 0 and any(offset == 1 for _, offset in evidence.boundaries)
    incumbent_head = lineage[-1]["id"] if lineage else None
    best_length, best_candidates, _ = _rank_prefix_candidates(
        events=events,
        turns=turns,
        head_ids=[head["id"] for head in list_heads(events)],
        message_lineage_fn=message_lineage,
        evidence=evidence,
    )
    if best_length == 0:
        if evidence.historical_parent is not None:
            boundary = message_lineage(events, head_id=evidence.historical_parent)
            return boundary, boundary, len(boundary), False
        return lineage, ([] if successor_view else lineage), bind_index, successor_view

    if any(candidate.head_id == incumbent_head for candidate in best_candidates):
        return lineage, lineage[: bind_index + best_length], bind_index, False
    winner = best_candidates[0]
    prefix = winner.lineage[: winner.start + best_length]
    return prefix, prefix, winner.start, False


def select_best_prefix_head_id(
    *,
    events: list[dict],
    turns: list[dict],
    candidates: list[str | None],
    message_lineage_fn: Callable[..., list[dict]],
    session_path: str | Path | None = None,
    workdir: str | Path | None = None,
) -> str | None:
    """Select the head with the longest aligned transcript prefix."""
    evidence = _path_evidence(events, session_path=session_path, workdir=workdir)
    best_length, best_candidates, best_head = _rank_prefix_candidates(
        events=events,
        turns=turns,
        head_ids=candidates,
        message_lineage_fn=message_lineage_fn,
        evidence=evidence,
    )
    if best_length == 0:
        return best_head
    return max(best_candidates, key=lambda c: len(c.lineage)).head_id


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
    matched = lineage[: bind_index + matched_length] if matched_length else []
    return MatchedPredecessor(
        matched, matched[context["workspace_start"] : bind_index + handoff_index + 1]
    )


def _workspace_at_boundary(
    events: list[dict], *, lineage: list[dict], evidence: _PathEvidence
) -> dict:
    """A successor reconstructs workspace policy from its editable turns."""
    bind_index, boundary = _bind_boundary(lineage, evidence.boundaries)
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
    evidence = _path_evidence(events, session_path=session_path, workdir=workdir)
    comparison_lineage = message_lineage(
        events, head_id=selected_head or evidence.historical_parent
    )
    lineage = comparison_lineage
    bind_index, boundary_offset = _bind_boundary(lineage, evidence.boundaries)
    starts_at_root = False
    if ordinary_turns and selected_head is None and lineage:
        comparison_lineage, lineage, bind_index, starts_at_root = _better_reconciled_prefix(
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
    file_config = apply_overrides(OperatorConfig(), load_default_config_nested())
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
    operator_config = apply_overrides(file_config, session_overrides)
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
    settings, settings_sources = deps.settings_for_runtime(
        operator_config, session_overrides=session_overrides
    )
    for key in (
        "capability_advertisement.lane",
        "capability_advertisement.native_tools",
        "capability_advertisement.native_echo",
    ):
        settings_sources[key] = config_sources.get(key, "default")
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
