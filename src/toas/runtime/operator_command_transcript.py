"""Operator commands for transcript transformation and inspection: graph, outline, compact, concept-graph, abridge."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..operator_api import graph_text as operator_graph_text
from ..transcript import (
    _THINKING_END_MARKER,
    _THINKING_START_MARKER,
    is_code_fence_close,
    is_result_header,
    is_transcript_boundary,
    match_code_fence_open,
)
from .operator_command_registry import (
    OperatorCommandDescriptor,
    build_command_result_node,
)

if TYPE_CHECKING:
    from .operator_command_context import OperatorCommandContext

_COMPACTION_PROMPT_REF = "compaction/handoff_v2"
_CONCEPT_GRAPH_PROMPT_REF = "concept-graph/projection_v1"
_COLLAPSED_RESULT_RE = re.compile(r"^\[RESULT: \d+ chars, collapsed\]$")


def handle_graph_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> str:
    """Execute /graph operator command."""
    projection = "temporal"
    i = 0
    while i < len(args):
        token = args[i]
        if token == "--projection":
            if i + 1 >= len(args):
                raise ValueError("usage: /graph [--projection temporal|consequence]")
            projection = args[i + 1]
            i += 2
            continue
        raise ValueError("usage: /graph [--projection temporal|consequence]")
    if projection not in {"temporal", "consequence"}:
        raise ValueError("usage: /graph [--projection temporal|consequence]")
    events_path = Path(context.command_cwd) / ".toas" / "events.jsonl"
    return operator_graph_text(events_path=events_path, projection=projection).text


def handle_outline_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> str:
    """Execute /outline operator command."""
    if args:
        raise ValueError("usage: /outline")
    return step_mod._render_outline(context.working)


def _parse_abridge_args(args: list[str]) -> tuple[bool, int]:
    dry_run = False
    threshold = 500
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--dry-run":
            dry_run = True
            i += 1
            continue
        if arg == "--threshold":
            if i + 1 >= len(args):
                raise ValueError("usage: /abridge [--dry-run] [--threshold <n>]")
            try:
                threshold = int(args[i + 1])
            except ValueError as exc:
                raise ValueError("usage: /abridge [--dry-run] [--threshold <n>]") from exc
            i += 2
            continue
        raise ValueError("usage: /abridge [--dry-run] [--threshold <n>]")
    if threshold < 0:
        raise ValueError("threshold must be >= 0")
    return dry_run, threshold


_parse_compact_args = _parse_abridge_args


def _scan_result_block_end(lines: list[str], start_idx: int) -> int:
    active_fence: tuple[str, str] | None = None
    for j in range(start_idx + 1, len(lines)):
        line = lines[j].rstrip("\r\n")
        if active_fence is not None:
            if is_code_fence_close(line, active_fence):
                active_fence = None
            continue
        if is_transcript_boundary(line):
            return j
        active_fence = match_code_fence_open(line)
    return len(lines)


def _collapse_result_block(
    lines: list[str], start_idx: int, end_idx: int, *, block_index: int, threshold: int
) -> tuple[list[str], dict | None]:
    body_start = (
        start_idx + 2
        if (start_idx + 1 < end_idx and not lines[start_idx + 1].strip())
        else start_idx + 1
    )
    stripped = "".join(lines[body_start:end_idx]).strip()
    size = len(stripped)
    if size <= threshold or _COLLAPSED_RESULT_RE.fullmatch(stripped):
        return lines[start_idx:end_idx], None
    raw = lines[start_idx]
    eol = raw[len(raw.rstrip("\r\n")) :] or "\n"
    trailing = eol if (end_idx < len(lines) or lines[end_idx - 1].endswith(("\n", "\r"))) else ""
    return [f"### RESULT{eol}{eol}[RESULT: {size} chars, collapsed]{trailing}"], {
        "index": block_index,
        "chars": size,
    }


def compact_result_blocks(transcript: str, *, threshold: int) -> tuple[str, list[dict]]:
    """Collapse bulky RESULT blocks while respecting transcript, channel, and fence boundaries."""
    lines = transcript.splitlines(keepends=True)
    out: list[str] = []
    edits: list[dict] = []
    idx = 0
    block_index = 0
    active_fence: tuple[str, str] | None = None
    in_thinking = False
    while idx < len(lines):
        raw = lines[idx]
        line = raw.rstrip("\r\n")
        if active_fence is not None or in_thinking or line == _THINKING_START_MARKER:
            if active_fence is not None and is_code_fence_close(line, active_fence):
                active_fence = None
            elif line == _THINKING_START_MARKER and active_fence is None:
                in_thinking = True
            elif line == _THINKING_END_MARKER:
                in_thinking = False
            out.append(raw)
            idx += 1
            continue
        if not is_result_header(line):
            active_fence = match_code_fence_open(line)
            out.append(raw)
            idx += 1
            continue
        end_idx = _scan_result_block_end(lines, idx)
        block_index += 1
        chunk, edit = _collapse_result_block(
            lines, idx, end_idx, block_index=block_index, threshold=threshold
        )
        out.extend(chunk)
        if edit is not None:
            edits.append(edit)
        idx = end_idx
    return "".join(out), edits


def handle_abridge_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> Any:
    """Execute /abridge operator command."""
    del step_mod
    dry_run, threshold = _parse_abridge_args(args)
    compacted, edits = compact_result_blocks(context.transcript, threshold=threshold)
    prefix = "abridge dry-run" if dry_run else "abridge"
    if not edits:
        return f"{prefix}: no RESULT blocks above threshold={threshold}"
    if dry_run:
        lines = [f"{prefix}: {len(edits)} RESULT block(s) above threshold={threshold}"]
        lines.extend(f"{edit['index']}. {edit['chars']} chars" for edit in edits)
        return "\n".join(lines)
    return (
        f"abridge: collapsed {len(edits)} RESULT block(s) above threshold={threshold}",
        {"session_update": {"transcript": compacted}},
    )


def _parse_compact_options(args: list[str]) -> bool:
    if not args:
        return False
    if args == ["--verbose"]:
        return True
    raise ValueError(
        "usage: /compact (mechanical options moved to /abridge); optional flag: --verbose"
    )


def _run_transcript_generation(
    *,
    prompt_ref: str,
    cmd_name: str,
    err_noun: str,
    context: OperatorCommandContext,
    step_mod: Any,
) -> tuple[str, str, dict] | str:
    if not callable(context.generate):
        raise RuntimeError("LLM generation is unavailable")

    source_working = list(context.working[:-1])
    prompt = step_mod.load_prompt_ref(prompt_ref)
    request_working = [*source_working, {"role": "user", "content": prompt}]
    try:
        generated = context.generate(request_working)
        if not isinstance(generated, dict):
            raise ValueError(f"invalid {err_noun} response: expected one assistant message")
        content = generated.get("content")
        if not isinstance(content, str):
            raise ValueError(f"invalid {err_noun} response: content must be string")
    except (SystemExit, Exception) as exc:
        return f"[ERROR] {cmd_name}: {exc}"

    source_ids = [node["id"] for node in source_working if isinstance(node.get("id"), str)]
    source_head_id = source_ids[-1] if source_ids else None
    update = {
        "content": content,
        "source_message_ids": source_ids,
        "source_head_id": source_head_id,
        "prompt_ref": prompt_ref,
        "model_call": generated.get("_llm_call"),
    }
    return prompt, content, update


def handle_compact_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> Any:
    """Execute /compact operator command."""
    verbose = _parse_compact_options(args)
    outcome = _run_transcript_generation(
        prompt_ref=_COMPACTION_PROMPT_REF,
        cmd_name="compact",
        err_noun="compaction",
        context=context,
        step_mod=step_mod,
    )
    if isinstance(outcome, str):
        return outcome
    prompt, handoff, update = outcome
    meta: dict[str, Any] = {
        "transcript_render": "assistant_message",
        "compaction_update": update,
        "workspace_update": {
            "mode": context.workspace_mode,
            "roots": list(context.workspace_roots),
        },
    }
    if not verbose:
        return handoff, meta
    return [
        build_command_result_node(
            prompt,
            context=context,
            source="command.operator",
            transcript_render="user_message",
            visible_prompt_update={"content": prompt, "prompt_ref": _COMPACTION_PROMPT_REF},
        ),
        build_command_result_node(
            handoff,
            context=context,
            source="command.operator",
            **meta,
        ),
    ]


def handle_concept_graph_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> Any:
    """Execute /concept-graph operator command."""
    if args:
        raise ValueError("usage: /concept-graph")
    outcome = _run_transcript_generation(
        prompt_ref=_CONCEPT_GRAPH_PROMPT_REF,
        cmd_name="concept-graph",
        err_noun="concept-graph",
        context=context,
        step_mod=step_mod,
    )
    if isinstance(outcome, str):
        return outcome
    _prompt, content, update = outcome
    return content, {
        "transcript_render": "assistant_message",
        "concept_graph_update": update,
    }


def handle_state_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> tuple[str, dict]:
    """Execute /state operator command to seed a ## TOAS:STATE [[alpha]] turn."""
    import yaml

    from .state_step import load_state_template, render_state_turn
    from .yaml_healing import format_yaml_error, load_state_seed_yaml

    template_name = "swe_v1"
    blank = False
    goal_parts: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--template":
            if i + 1 >= len(args):
                raise ValueError("usage: /state [--template <name>] [--blank] [goal...]")
            template_name = args[i + 1]
            i += 2
            continue
        if args[i] == "--blank":
            blank = True
            i += 1
            continue
        goal_parts.append(args[i])
        i += 1

    tmpl = load_state_template(template_name)
    state = dict(tmpl.get("state") or {})
    goal_hint = " ".join(goal_parts).strip()
    if not goal_hint and context.working:
        frontier_text = str(context.working[-1].get("content", ""))
        prose_lines = [
            line for line in frontier_text.splitlines() if not line.strip().startswith("/state")
        ]
        goal_hint = "\n".join(prose_lines).strip()
    if goal_hint:
        state["goal"] = goal_hint

    source_working = list(context.working[:-1])
    if not blank and (source_working or goal_hint) and callable(context.generate):
        seed_prompt = (
            "Draft the initial structured YAML `state` object for a state-step episode "
            "based on the conversation so far"
            + (f" and the operator's goal: {goal_hint!r}" if goal_hint else "")
            + ".\nReturn YAML only (a mapping with keys such as goal, context, next_steps, blockers).\n"
            f"Template baseline:\n{yaml.safe_dump(state, sort_keys=False)}"
        )
        generated = context.generate([*source_working, {"role": "user", "content": seed_prompt}])
        raw = str((generated or {}).get("content") or "").strip()
        if raw.startswith("```"):
            lines = raw.splitlines()
            if len(lines) >= 2 and lines[-1].strip() == "```":
                raw = "\n".join(lines[1:-1]).strip()
        try:
            parsed_seed = load_state_seed_yaml(raw)
        except yaml.YAMLError as exc:
            from ..tools_cluster.rendering import render_fenced_output

            diagnostic = format_yaml_error(exc, raw, label="/state seed YAML")
            fenced_raw = render_fenced_output(
                content=raw,
                kind="rejected_response",
                source="model.state",
            )
            return (
                f"{diagnostic}\n\nRejected `/state` seed YAML\n\n{fenced_raw}",
                {"transcript_inert": True, "projection_replaces_answer": True},
            )
        if isinstance(parsed_seed, dict):
            nested_state = parsed_seed.get("state")
            seed_state = nested_state if isinstance(nested_state, dict) else parsed_seed
            state.update(seed_state)

    rendered = render_state_turn(
        state,
        handle="alpha",
        instructions=tmpl.get("instructions"),
    )
    return rendered, {"transcript_render": "raw_turn", "transcript_inert": False}


def get_transcript_command_descriptors() -> tuple[OperatorCommandDescriptor, ...]:
    """Return descriptors for transcript graph, outline, compaction, and abridgement."""
    return (
        OperatorCommandDescriptor(
            "graph",
            "render transcript graph projection",
            "usage: /graph [--projection temporal|consequence]",
            "transcript",
            handle_graph_command,
        ),
        OperatorCommandDescriptor(
            "outline",
            "render high-level transcript outline",
            "usage: /outline",
            "transcript",
            handle_outline_command,
        ),
        OperatorCommandDescriptor(
            "compact",
            "compact transcript via semantic handoff",
            "usage: /compact [--verbose]",
            "transcript",
            handle_compact_command,
            preview_generation=True,
        ),
        OperatorCommandDescriptor(
            "concept-graph",
            "extract concept graph summary",
            "usage: /concept-graph",
            "transcript",
            handle_concept_graph_command,
            preview_generation=True,
        ),
        OperatorCommandDescriptor(
            "abridge",
            "collapse bulky result blocks in transcript",
            "usage: /abridge [--dry-run] [--threshold <n>]",
            "transcript",
            handle_abridge_command,
        ),
        OperatorCommandDescriptor(
            "state",
            "enter a structured state episode",
            "usage: /state [--template <name>] [--blank] [goal...]",
            "transcript",
            handle_state_command,
            preview_generation=True,
        ),
    )
