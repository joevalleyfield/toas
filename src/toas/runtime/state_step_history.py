"""State-step line directives and Cartesian state history extraction and projection."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ..graph import state_step_records as _state_step_records
from ..graph_message_edges import closed_state_episode_ranges
from ..transcript import STATE_DONE_DIRECTIVE_RE, transcript_directive_matches
from .state_step_format import (
    StateTurnBodySpec,
    StateTurnMarkerSpec,
    parse_state_turn,
    render_state_turn_parts,
)
from .state_step_observations import _operator_observation
from .state_step_templates import (
    _merge_patch,
    initial_state,
    normalize_projection_spec,
    read_state_key_designations,
    read_state_projection_selection,
    state_delta,
)

_SYNC_DIRECTIVE_RE = re.compile(r"(?m)^/sync\s*$")
_APPROVE_DIRECTIVE_RE = re.compile(r"(?m)^/approve\s*$")
_INFER_FROM_DIRECTIVE_RE = re.compile(r"(?m)^/infer-from\s+([^\s]+)\s*$")


def _strip_directive_lines(
    content: str,
    pattern: re.Pattern[str],
) -> tuple[list[re.Match[str]], str]:
    matches = list(transcript_directive_matches(content, pattern))
    for offset, match in reversed(matches):
        end = offset + match.end()
        end += len(content[end:]) - len(content[end:].lstrip("\r\n"))
        content = content[:offset] + content[end:]
    return [match for _, match in matches], content.strip()


def _parse_line_directive(
    turns: list[dict[str, Any]],
    pattern: re.Pattern[str],
) -> tuple[bool, list[dict[str, Any]]]:
    """Strip authored slash directives from trailing user/control turns."""
    found = False
    modified_turns: list[dict[str, Any]] = []
    for turn in turns:
        content = turn.get("content")
        if turn.get("role") not in {"user", "control"} or not isinstance(content, str):
            modified_turns.append(turn)
            continue
        matches, new_content = _strip_directive_lines(content, pattern)
        if matches:
            found = True
            if new_content:
                modified_turns.append({**turn, "content": new_content})
        else:
            modified_turns.append(turn)
    return found, modified_turns


def parse_done_directive(turns: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]]]:
    """Inspect trailing user/control turns for /done, stripping directive from prose."""
    return _parse_line_directive(turns, STATE_DONE_DIRECTIVE_RE)


def parse_approve_directive(turns: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]]]:
    """Inspect trailing user/control turns for /approve, stripping directive from prose."""
    return _parse_line_directive(turns, _APPROVE_DIRECTIVE_RE)


def parse_sync_directive(turns: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]]]:
    """Inspect trailing user/control turns for /sync, stripping directive from prose."""
    return _parse_line_directive(turns, _SYNC_DIRECTIVE_RE)


def parse_infer_from_directive(
    turns: list[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Inspect trailing user turns for /infer-from <label>, stripping directive from user prose."""
    found_label: str | None = None
    modified_turns: list[dict[str, Any]] = []

    for turn in turns:
        if turn.get("role") not in {"user", "control"} or not isinstance(turn.get("content"), str):
            modified_turns.append(turn)
            continue
        matches, new_content = _strip_directive_lines(turn["content"], _INFER_FROM_DIRECTIVE_RE)
        if matches:
            found_label = matches[0].group(1)
            modified_turns.append({**turn, "content": new_content})
        else:
            modified_turns.append(turn)

    return found_label, modified_turns


def pending_shell_commands(pending_tools: list[dict[str, Any]] | None) -> tuple[str, ...]:
    """Extract unique shell command executables from pending_tools."""
    import shlex

    from ..shell_grants import parse_shell_grant

    commands: list[str] = []
    for call in pending_tools or []:
        if call.get("tool_name") not in {"exec", "shell"}:
            continue
        args = call.get("args") or {}
        argv = args.get("argv")
        cmd = args.get("command")
        token: str | None = None
        if isinstance(argv, list) and argv and isinstance(argv[0], str) and argv[0].strip():
            token = argv[0].strip()
        elif isinstance(cmd, str) and cmd.strip():
            parts = shlex.split(cmd.strip())
            if parts:
                token = parts[0]
        if token:
            try:
                parsed = parse_shell_grant(token)
                grant = parsed.raw if parsed.kind == "exact" else f"glob:{token}"
            except ValueError:
                grant = f"glob:{token}"
            if grant not in commands:
                commands.append(grant)
    return tuple(commands)


def _resolve_history_turn_spec(
    points: list[Any],
    points_by_handle: dict[str, Any],
    parsed: dict[str, Any],
    role: str | None,
) -> tuple[str, dict[str, Any], tuple[str, ...]]:
    handle = parsed.get("handle") or "1"
    if role == "state":
        return (
            handle,
            parsed["state"],
            ("protocol", "instructions", "pending_tools", "observation", "outcome", "report"),
        )
    src_handle = parsed.get("source_handle")
    target_handle = parsed.get("target_handle") or handle
    base_state = (
        points_by_handle[src_handle].state
        if src_handle and src_handle in points_by_handle
        else (points[-1].state if points else initial_state())
    )
    return (
        target_handle,
        _merge_patch(base_state, parsed["state_patch"]),
        ("protocol", "instructions", "outcome", "report"),
    )


def _apply_history_turn(
    points: list[Any],
    points_by_handle: dict[str, Any],
    turn: dict[str, Any],
    *,
    durable_keys: dict[str, bool],
    point_cls: Callable[..., Any],
) -> None:
    role = turn.get("role")
    parsed = parse_state_turn(turn)
    target_handle, next_state, update_attrs = _resolve_history_turn_spec(
        points,
        points_by_handle,
        parsed,
        role,
    )
    is_key = durable_keys.get(parsed.get("handle") or "1", parsed.get("is_key", False))
    if target_handle in points_by_handle:
        pt = points_by_handle[target_handle]
        pt.state = next_state
        pt.is_key = is_key or pt.is_key
        if role == "state":
            pt.format = parsed.get("format", "yaml")
        for attr in update_attrs:
            if (val := parsed.get(attr)) is not None:
                setattr(pt, attr, val)
        return

    pt = point_cls(
        handle=target_handle,
        state=next_state,
        is_key=is_key,
        state_number=parsed.get("state_number"),
        format=parsed.get("format", "yaml"),
        instructions=parsed.get("instructions"),
        protocol=parsed.get("protocol"),
        pending_tools=parsed.get("pending_tools"),
        observation=parsed.get("observation"),
        outcome=parsed.get("outcome"),
        report=parsed.get("report"),
    )
    points.append(pt)
    points_by_handle[target_handle] = pt


def extract_state_history_points(
    turns: list[dict[str, Any]],
    *,
    events_path: str | Path | None = None,
    point_cls: Callable[..., Any] = SimpleNamespace,
) -> list[Any]:
    """Extract ordered state snapshots and their metadata from transcript turns."""
    durable_keys = read_state_key_designations(events_path) if events_path else {}
    points: list[Any] = []
    points_by_handle: dict[str, Any] = {}

    for turn in turns:
        if turn.get("role") in {"state", "state-diff"}:
            _apply_history_turn(
                points,
                points_by_handle,
                turn,
                durable_keys=durable_keys,
                point_cls=point_cls,
            )

    if points:
        points[0].is_key = True
    return points


def _render_snapshot_node(pt: Any) -> dict[str, Any]:
    from ..transcript import parse_transcript

    rendered = render_state_turn_parts(
        StateTurnBodySpec(
            state=pt.state,
            instructions=pt.instructions,
            protocol=pt.protocol,
            pending_tools=pt.pending_tools,
            observation=pt.observation,
            outcome=pt.outcome,
            report=pt.report,
        ),
        StateTurnMarkerSpec(state_number=pt.state_number, handle=pt.handle, is_key=pt.is_key),
        fmt=pt.format,
    )
    parsed = parse_transcript(rendered)
    return dict(parsed[0]) if parsed else {"role": "state", "content": ""}


def _render_diff_node(src: Any, dst: Any) -> dict[str, Any]:
    from ..transcript import parse_transcript

    rendered = render_state_turn_parts(
        StateTurnBodySpec(state={}, state_patch=state_delta(src.state, dst.state)),
        StateTurnMarkerSpec(vector=(src.handle, dst.handle)),
        fmt=dst.format,
    )
    parsed = parse_transcript(rendered)
    return dict(parsed[0]) if parsed else {"role": "state-diff", "content": ""}


def _project_key_points(
    points: Sequence[Any],
    key_indices: list[int],
    norm_diffs: str,
) -> list[dict[str, Any]]:
    if norm_diffs == "none":
        return [_render_snapshot_node(points[idx]) for idx in key_indices]
    emitted = [_render_snapshot_node(points[0])]
    if norm_diffs == "step":
        for i in range(1, len(points)):
            emitted.append(_render_diff_node(points[i - 1], points[i]))
            if i in key_indices:
                emitted.append(_render_snapshot_node(points[i]))
        return emitted
    for j in range(len(key_indices) - 1):
        k_src, k_dst = key_indices[j], key_indices[j + 1]
        emitted.append(_render_diff_node(points[k_src], points[k_dst]))
        emitted.append(_render_snapshot_node(points[k_dst]))
    if len(points) - 1 > key_indices[-1]:
        emitted.append(_render_diff_node(points[key_indices[-1]], points[-1]))
    return emitted


def _project_non_key_points(
    points: Sequence[Any],
    norm_snapshots: str,
    norm_diffs: str,
) -> list[dict[str, Any]]:
    if norm_snapshots == "all":
        if norm_diffs == "none":
            return [_render_snapshot_node(pt) for pt in points]
        emitted = [_render_snapshot_node(points[0])]
        for i in range(1, len(points)):
            emitted.append(_render_diff_node(points[i - 1], points[i]))
            emitted.append(_render_snapshot_node(points[i]))
        return emitted
    emitted = [_render_snapshot_node(points[0])]
    if norm_diffs == "step":
        for i in range(1, len(points)):
            emitted.append(_render_diff_node(points[i - 1], points[i]))
    elif norm_diffs == "cumulative" and len(points) > 1:
        emitted.append(_render_diff_node(points[0], points[-1]))
    return emitted


def project_state_history_points(
    points: Sequence[Any],
    *,
    snapshots: str = "all",
    diffs: str = "none",
) -> list[dict[str, Any]]:
    """Render state history points into typed turns according to Cartesian parameters."""
    if not points:
        return []
    norm_snapshots, norm_diffs = normalize_projection_spec(snapshots, diffs)
    if norm_snapshots == "key":
        key_indices = [i for i, pt in enumerate(points) if i == 0 or pt.is_key]
        return _project_key_points(points, key_indices, norm_diffs)
    return _project_non_key_points(points, norm_snapshots, norm_diffs)


def _resolve_projection_window(
    turns: list[dict[str, Any]],
    *,
    snapshots: str | None,
    diffs: str | None,
    alias: str | None,
    events_path: str | Path | None,
) -> tuple[list[int], str, str] | None:
    state_indices = [i for i, t in enumerate(turns) if t.get("role") in {"state", "state-diff"}]
    if not state_indices:
        return None
    if snapshots is None and diffs is None and alias is None and events_path:
        if recorded := read_state_projection_selection(events_path):
            snapshots, diffs = recorded
    if snapshots is None and diffs is None and alias is None:
        last_closed = max((ep.stop for ep in closed_state_episode_ranges(turns)), default=-1)
        state_indices = [idx for idx in state_indices if idx > last_closed]
        if not state_indices:
            return None
    norm_snapshots, norm_diffs = normalize_projection_spec(snapshots, diffs, alias)
    return state_indices, norm_snapshots, norm_diffs


def project_state_turns(
    turns: list[dict[str, Any]],
    *,
    snapshots: str | None = None,
    diffs: str | None = None,
    alias: str | None = None,
    events_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Project transcript turns by transforming the state-turn horizon."""
    resolved = _resolve_projection_window(
        turns,
        snapshots=snapshots,
        diffs=diffs,
        alias=alias,
        events_path=events_path,
    )
    if resolved is None:
        return list(turns)
    state_indices, norm_snapshots, norm_diffs = resolved
    first_idx, last_idx = state_indices[0], state_indices[-1]
    points = extract_state_history_points(turns[first_idx : last_idx + 1], events_path=events_path)
    projected = project_state_history_points(points, snapshots=norm_snapshots, diffs=norm_diffs)
    return [*turns[:first_idx], *projected, *turns[last_idx + 1 :]]


def project_state_transcript(
    transcript: str,
    *,
    snapshots: str | None = None,
    diffs: str | None = None,
    alias: str | None = None,
    events_path: str | Path | None = None,
) -> str:
    """Project a transcript string across the selected Cartesian state geometry."""
    from ..transcript import parse_transcript, render_transcript

    turns = parse_transcript(transcript)
    projected = project_state_turns(
        turns,
        snapshots=snapshots,
        diffs=diffs,
        alias=alias,
        events_path=events_path,
    )
    return render_transcript(projected, spaced=True)


def user_state_edit_needed(
    *,
    events_path: str | Path,
    state: dict[str, Any],
    observation: Any,
    has_user_tool_calls: bool,
) -> bool:
    """Detect editable frontier changes that need consolidation before inference."""
    records = _state_step_records(str(events_path))
    snapshots = [record for record in records if record.get("kind") == "state_snapshot"]
    baseline = snapshots[-1].get("state", initial_state()) if snapshots else initial_state()
    if state_delta(baseline, state) or has_user_tool_calls:
        return True
    observations = [record for record in records if record.get("kind") == "state_observation"]
    prior = observations[-1].get("observation") if observations else None
    prior_operator = prior.get("operator_observation") if isinstance(prior, dict) else prior
    return _operator_observation(observation) != prior_operator
