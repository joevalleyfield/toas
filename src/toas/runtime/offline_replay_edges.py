"""Reconstruct a paused offline transcript with unadopted tool observations."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import message_lineage, project_transcript
from ..tools_cluster.rendering import shape_result_content
from ..transcript import render_transcript
from .command_decision_evidence import decision_reply_bodies
from .result_nodes import projection_lane_for_result_origin
from .session_file_edges import read_text_preserve_newlines

_STEP_BOUNDARY_KINDS = frozenset({"run", "block", "block_resolution", "llm_call"})
_VALID_ORIGIN_ROLES = frozenset({"user", "assistant", "control"})


def _block_prefix_index(events: list[dict[str, Any]], block_id: str) -> int:
    return next(
        idx
        for idx in range(len(events) - 1, -1, -1)
        if events[idx].get("kind") == "block"
        and isinstance(events[idx].get("payload"), dict)
        and events[idx]["payload"].get("block_id") == block_id
    )


def _candidate_source_ids(lineage: list[dict[str, Any]]) -> set[str]:
    candidates: set[str] = set()
    for msg in reversed(lineage):
        candidates.add(msg["id"])
        if (msg.get("provenance") or {}).get("source") != "adopted":
            break
    return candidates


def _matches_block_failure(last_result: dict[str, Any], packet: Any) -> bool:
    payload = last_result.get("payload") or {}
    if packet.block_kind == "authorization":
        return payload.get("failure_kind") == "authorization"
    return "grant_denial" in payload


def _results_by_execution_id(
    prefix: list[dict[str, Any]],
    execution_id: str,
    allowed_ids: set[str],
) -> list[dict[str, Any]]:
    matched = [
        record
        for record in prefix
        if record.get("kind") == "tool_result"
        and (record.get("metadata") or {}).get("execution_id") == execution_id
        and record.get("related_to") in allowed_ids
    ]
    matched.sort(key=lambda r: (r.get("metadata") or {}).get("operation_index", 0))
    return matched


def _contiguous_step_results(
    prefix: list[dict[str, Any]], latest_idx: int, source_id: str
) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for idx in range(latest_idx, -1, -1):
        record = prefix[idx]
        if ("role" in record and "content" in record) or record.get("kind") in _STEP_BOUNDARY_KINDS:
            break
        if record.get("kind") == "tool_result" and record.get("related_to") == source_id:
            collected.append(record)
    collected.reverse()
    return collected


def _find_paused_tool_results(
    prefix: list[dict[str, Any]],
    lineage: list[dict[str, Any]],
    packet: Any,
) -> tuple[str, list[dict[str, Any]]] | None:
    decision_id = packet.decision.get("command_decision_id")
    if isinstance(decision_id, str) and decision_id:
        matched = _results_by_execution_id(prefix, decision_id, {msg["id"] for msg in lineage})
    else:
        candidate_ids = _candidate_source_ids(lineage)
        latest_idx = next(
            (
                idx
                for idx in range(len(prefix) - 1, -1, -1)
                if prefix[idx].get("kind") == "tool_result"
                and prefix[idx].get("related_to") in candidate_ids
            ),
            None,
        )
        if latest_idx is None:
            return None
        latest = prefix[latest_idx]
        source_id = latest["related_to"]
        execution_id = (latest.get("metadata") or {}).get("execution_id")
        if isinstance(execution_id, str) and execution_id:
            matched = _results_by_execution_id(prefix, execution_id, {source_id})
        else:
            matched = _contiguous_step_results(prefix, latest_idx, source_id)
    if not matched or not _matches_block_failure(matched[-1], packet):
        return None
    return matched[0]["related_to"], matched


def _render_paused_result_turn(record: dict[str, Any], *, origin_role: str) -> dict[str, str]:
    payload = record.get("payload")
    body = (
        shape_result_content(payload)
        if isinstance(payload, dict) and isinstance(payload.get("tool_name"), str)
        else str((payload or {}).get("content", ""))
    )
    lane = projection_lane_for_result_origin(origin_role=origin_role, origin_kind="tool_call")
    return {"role": lane, "content": f"### RESULT\n\n{body}" if body else "### RESULT"}


def _turn_from_event(event: dict[str, Any]) -> dict[str, Any]:
    raw_meta = event.get("metadata")
    metadata = raw_meta if isinstance(raw_meta, dict) else {}
    return {
        "role": event["role"],
        "content": event["content"],
        **{key: metadata[key] for key in ("marker", "telemetry_comment") if key in metadata},
    }


def reconstruct_paused_transcript(events: list[dict[str, Any]], packet: Any) -> str:
    """Reconstruct a paused working transcript, preserving unadopted tool observations."""
    prefix = events[: _block_prefix_index(events, packet.block_id)]
    lineage = message_lineage(prefix, head_id=packet.head_id)
    if not lineage:
        return project_transcript(events, head_id=packet.head_id)
    paused = _find_paused_tool_results(prefix, lineage, packet)
    if paused is None:
        return project_transcript(events, head_id=packet.head_id)
    source_id, results = paused
    source_pos = next(idx for idx, msg in enumerate(lineage) if msg["id"] == source_id)
    raw_role = str(lineage[source_pos].get("role", "user"))
    origin_role = raw_role if raw_role in _VALID_ORIGIN_ROLES else "user"
    result_turns = [
        _render_paused_result_turn(record, origin_role=origin_role) for record in results
    ]
    trailing_turns = [_turn_from_event(event) for event in lineage[source_pos + 1 :]]
    prefix_text = project_transcript(events, head_id=source_id)
    suffix_text = render_transcript([*result_turns, *trailing_turns], spaced=True)
    return f"{prefix_text}\n{suffix_text}"


def sha256_text(text: str) -> str:
    """Return the UTF-8 SHA-256 hex digest of transcript text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_transcript_edited(session: Path, transcript_sha256: str | None) -> bool:
    """Return True when an existing session file differs from its recorded digest."""
    return (
        transcript_sha256 is not None
        and session.exists()
        and sha256_text(read_text_preserve_newlines(session)) != transcript_sha256
    )


def load_or_replay_session(
    session: Path,
    events: list[dict[str, Any]],
    packet: Any,
    *,
    transcript_sha256: str | None,
    force: bool,
) -> tuple[str, bool]:
    """Load paused transcript text or reconstruct it from durable history if missing."""
    if session.exists():
        before = read_text_preserve_newlines(session)
        edited = transcript_sha256 is not None and sha256_text(before) != transcript_sha256
        if edited and not force:
            raise ValueError(
                f"paused transcript {session} was edited since block {packet.block_id}; "
                "pass --force to resume anyway"
            )
        return before, edited
    session.parent.mkdir(parents=True, exist_ok=True)
    session.write_text(
        reconstruct_paused_transcript(events, packet), encoding="utf-8", newline="\n"
    )
    return read_text_preserve_newlines(session), False


def validate_run_offline_opts(opts: Any) -> None:
    """Validate bounded turn count and block expiry parameters before running."""
    if opts.max_turns < 1:
        raise ValueError("max_turns must be a positive integer")
    if opts.expire_after_s is not None and (
        not math.isfinite(opts.expire_after_s) or opts.expire_after_s <= 0
    ):
        raise ValueError("expire_after_s must be a positive number")


def finish_cli_outcome(outcome: Any, *, quiet: bool) -> None:
    """Map an offline run outcome to CLI stdout or SystemExit status."""
    if outcome.status == "blocked":
        raise SystemExit(2)
    if outcome.status in {"error", "generation_error", "interrupted"}:
        raise SystemExit(str(outcome.step_outcome.error or outcome.status))
    if not quiet:
        print(f"{outcome.run_id}: {outcome.status} ({outcome.turns_executed} turn(s))")


@dataclass(frozen=True)
class ResumeConfinement:
    """Policy-gated confinement and one-shot approval carried across offline resume."""

    policy_gated: bool
    pinned_workdir: Path | None
    approved_decision_id: str | None


def attach_block_confinement(
    decision: dict[str, Any], *, policy_gated: bool, pinned_workdir: str | None
) -> None:
    """Record policy-gated confinement metadata on a Layer-3 block decision payload."""
    if policy_gated:
        decision["policy_gated"] = True
    if pinned_workdir:
        decision["pinned_workdir"] = pinned_workdir


def resume_confinement(packet: Any, reply: str) -> ResumeConfinement:
    """Recover policy-gated confinement and optional single-decision approval for resume."""
    decision = packet.decision if isinstance(packet.decision, dict) else {}
    policy_gated = decision.get("policy_gated") is True
    raw_pinned = decision.get("pinned_workdir")
    pinned_workdir = Path(raw_pinned) if isinstance(raw_pinned, str) and raw_pinned else None
    raw_decision_id = decision.get("command_decision_id")
    approved_decision_id = (
        raw_decision_id
        if policy_gated
        and packet.response_shape == "allow_deny"
        and reply.strip() == "allow"
        and isinstance(raw_decision_id, str)
        and raw_decision_id
        else None
    )
    return ResumeConfinement(policy_gated, pinned_workdir, approved_decision_id)


def format_resume_reply(packet: Any, reply: str) -> str:
    """Validate and format an operator resume reply for a Layer-3 block packet."""
    cleaned = reply.strip()
    if not cleaned:
        raise ValueError("resume reply must not be empty")
    if packet.response_shape == "allow_deny":
        if cleaned not in {"allow", "deny"}:
            raise ValueError(f"block {packet.block_id} requires 'allow' or 'deny', got {cleaned!r}")
        return decision_reply_bodies(packet.decision["command_decision_id"])[cleaned]
    return cleaned
