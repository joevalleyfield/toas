"""Transcript alignment, LCP stabilization, and branch-boundary reconciliation."""

from __future__ import annotations

import json
import logging

from ..transcript import _lcp, _normalize_anchor_index, _normalize_bind_index
from .branch_declarations import requires_execution_evidence
from .reconciliation_handoff import ReconciliationDiagnostics, ReconciliationHandoff

_STEP_RUNTIME_LOGGER = logging.getLogger("toas.runtime.step_runtime")
_VIRTUAL_ROOT_SENTINEL_ID = "n0"


def append_frontier_debug(record: dict) -> None:
    """Emit a structured debug record to the step_runtime logger when DEBUG is enabled."""
    if _STEP_RUNTIME_LOGGER.isEnabledFor(logging.DEBUG):
        _STEP_RUNTIME_LOGGER.debug("%s", json.dumps(record, ensure_ascii=True))


def stabilize_lcp_for_assistant_tail_replay(
    *, nodes: list[dict], bound_log: list[dict], lcp_index: int
) -> int:
    """Prevent n-1 fallback when only terminal assistant replay text drifts.

    This protects transcript-first progression for the observed sequence:
    step without append -> append replayed consequence -> repeated append.
    """
    if (
        lcp_index < 0
        or len(nodes) != len(bound_log)
        or not nodes
        or not bound_log
        or lcp_index != len(nodes) - 1
    ):
        return lcp_index
    tail_node, tail_bound = nodes[-1], bound_log[-1]
    if tail_node.get("role") != "assistant" or tail_bound.get("role") != "assistant":
        return lcp_index
    contents = (str(tail_node.get("content", "")), str(tail_bound.get("content", "")))
    if not any(marker in text for text in contents for marker in ("## RESULT", "### RESULT")):
        return lcp_index
    # If all prior messages remain identical and only the final body differs,
    # keep full frontier alignment to avoid reusing n-1.
    for left, right in zip(nodes[:-1], bound_log[:-1], strict=False):
        if left.get("role") != right.get("role") or left.get("content") != right.get("content"):
            return lcp_index
    return len(nodes)


def map_lcp_index_to_lineage_boundary_index(
    *,
    lcp_index: int,
    bound_log: list[dict] | None = None,
    bound_lineage: list[dict] | None = None,
) -> int | None:
    """Map transcript/message-space LCP index to bound-lineage boundary index."""
    del bound_log, bound_lineage
    if lcp_index <= 0:
        return None
    # Keep translation explicit in one seam; current policy is trivial i-1.
    return lcp_index - 1


def _collect_user_corrections(
    new_from_transcript: list[dict], bound_log: list[dict], lcp_index: int
) -> tuple[dict[int, str], set[int]]:
    corrections: dict[int, str] = {}
    uncertain: set[int] = set()
    for j, node in enumerate(new_from_transcript):
        old = bound_log[lcp_index + j] if lcp_index + j < len(bound_log) else None
        if old is None or node.get("role") != "user":
            continue
        old_prov = old.get("provenance")
        if isinstance(old_prov, dict) and old_prov.get("source") == "llm_generated" and "id" in old:
            corrections[j] = old["id"]
        elif old_prov is None and old.get("role") != "user":
            uncertain.add(j)
    return corrections, uncertain


def _resolve_divergence_parent(
    *,
    lcp_index: int,
    bound_log: list[dict],
    bound_lineage: list[dict],
) -> str | None:
    if lcp_index == 0 and bound_lineage:
        root_id = bound_lineage[0].get("id")
        return _VIRTUAL_ROOT_SENTINEL_ID if isinstance(root_id, str) and root_id else None
    if lcp_index <= 0:
        return None
    boundary_idx = map_lcp_index_to_lineage_boundary_index(
        lcp_index=lcp_index,
        bound_log=bound_log,
        bound_lineage=bound_lineage,
    )
    if boundary_idx is None or boundary_idx < 0 or boundary_idx >= len(bound_lineage):
        return None
    boundary_id = bound_lineage[boundary_idx].get("id")
    return boundary_id if isinstance(boundary_id, str) and boundary_id else None


def _provenance_for_reconciled_node(
    j: int,
    node: dict,
    *,
    corrections: dict[int, str],
    uncertain: set[int],
    replayed_assistant_ids: dict[int, str],
    replayed_control_ids: dict[int, str],
) -> dict | None:
    if j in corrections:
        return {"source": "user_correction", "corrects": corrections[j]}
    if node.get("role") == "user" and "provenance" not in node and j not in uncertain:
        return {"source": "user_authored"}
    if j in replayed_assistant_ids:
        return {"source": "assistant_restep", "restep_of": replayed_assistant_ids[j]}
    if j in replayed_control_ids:
        return {"source": "control_restep", "restep_of": replayed_control_ids[j]}
    return None


def _annotate_replayed_nodes(
    new_from_transcript: list[dict],
    *,
    bound_tail: list[dict],
    corrections: dict[int, str],
    uncertain: set[int],
) -> list[dict]:
    replayed_assistant_ids = {
        index: old["id"]
        for index, node in enumerate(new_from_transcript)
        for old in bound_tail
        if node.get("role") == "assistant"
        and node.get("content") == old.get("content")
        and old.get("role") == "assistant"
        and isinstance(old.get("id"), str)
    }
    replayed_control_ids = {
        index: old["id"]
        for index, node in enumerate(new_from_transcript)
        for old in [bound_tail[index] if index < len(bound_tail) else None]
        if node.get("role") == "control"
        and isinstance(old, dict)
        and old.get("role") == "control"
        and node.get("content") == old.get("content")
        and isinstance(old.get("id"), str)
    }
    annotated: list[dict] = []
    for j, node in enumerate(new_from_transcript):
        prov = _provenance_for_reconciled_node(
            j,
            node,
            corrections=corrections,
            uncertain=uncertain,
            replayed_assistant_ids=replayed_assistant_ids,
            replayed_control_ids=replayed_control_ids,
        )
        annotated.append({**node, "provenance": prov} if prov is not None else node)
    return annotated


def _align_and_annotate_tail(
    *,
    step_mod,
    nodes: list[dict],
    bound_log: list[dict],
    bound_lineage: list[dict],
) -> tuple[int, int, list[dict], str | None, dict[int, str], set[int]]:
    norm_anchor = _normalize_anchor_index(None, nodes, bound_log)
    lcp_index = stabilize_lcp_for_assistant_tail_replay(
        nodes=nodes,
        bound_log=bound_log,
        lcp_index=norm_anchor + _lcp(nodes[norm_anchor:], bound_log[norm_anchor:]),
    )
    tail_nodes = nodes[lcp_index:]
    corrections, uncertain = _collect_user_corrections(tail_nodes, bound_log, lcp_index)
    divergence_parent = _resolve_divergence_parent(
        lcp_index=lcp_index,
        bound_log=bound_log,
        bound_lineage=bound_lineage,
    )
    parented = step_mod._annotate_branch_parent(
        tail_nodes,
        continuation_parent=divergence_parent,
        storage_tip_parent=None,
    )
    annotated = _annotate_replayed_nodes(
        parented,
        bound_tail=bound_log[lcp_index:],
        corrections=corrections,
        uncertain=uncertain,
    )
    return norm_anchor, lcp_index, annotated, divergence_parent, corrections, uncertain


def build_new_transcript_nodes(
    *,
    step_mod,
    transcript: str,
    log: list[dict],
    lineage: list[dict] | None = None,
    bind_index=0,
    anchor_index=None,
):
    """Reconcile parsed transcript turns against durable log and annotate branch parents."""
    del anchor_index
    nodes = step_mod.parse_transcript(transcript)
    # Step reconstruction is transcript/LCP authoritative.
    norm_bind_index = _normalize_bind_index(bind_index, log)
    bound_log = log[norm_bind_index:]
    norm_anchor, lcp_index, annotated, divergence_parent, corrections, uncertain = (
        _align_and_annotate_tail(
            step_mod=step_mod,
            nodes=nodes,
            bound_log=bound_log,
            bound_lineage=(lineage or [])[norm_bind_index:] if lineage else [],
        )
    )
    append_frontier_debug(
        {
            "phase": "build_new_transcript_nodes",
            "bind_index": norm_bind_index,
            "anchor_index": norm_anchor,
            "lcp_index": lcp_index,
            "parsed_nodes_len": len(nodes),
            "bound_log_len": len(bound_log),
            "new_from_transcript_len": len(annotated),
            "divergence_parent": divergence_parent,
            "bind_parent": None,
            "storage_tip_parent": None,
        }
    )
    return (
        norm_bind_index,
        lcp_index,
        annotated,
        divergence_parent,
        ReconciliationDiagnostics(
            corrections=corrections,
            uncertain=uncertain,
            parsed_nodes_len=len(nodes),
            bound_log_len=len(bound_log),
            new_from_transcript_len=len(annotated),
        ),
    )


def working_with_transcript_tail_frontier(
    *,
    transcript_nodes: list[dict],
    reconstructed_working: list[dict],
    newly_materialized_nodes: list[dict] | None = None,
) -> list[dict]:
    """Use transcript tail as the only frontier candidate."""
    transcript_tail = transcript_nodes[-1] if transcript_nodes else None
    if transcript_tail is None:
        return reconstructed_working
    if not reconstructed_working:
        return [transcript_tail]
    if newly_materialized_nodes and reconstructed_working[-1] is newly_materialized_nodes[-1]:
        materialized_tail = newly_materialized_nodes[-1]
        if transcript_tail.get("role") == materialized_tail.get("role") and transcript_tail.get(
            "content"
        ) == materialized_tail.get("content"):
            return reconstructed_working
    if requires_execution_evidence(reconstructed_working[-1]) and _lcp(
        [transcript_tail], reconstructed_working[-1:]
    ):
        return reconstructed_working
    return reconstructed_working[:-1] + [transcript_tail]


def _preview_content(node: dict | None) -> str | None:
    if not isinstance(node, dict) or not node.get("content"):
        return None
    return str(node.get("content", ""))[:160]


def _log_run_step_frontier_context(handoff: ReconciliationHandoff, *, log: list[dict]) -> None:
    lineage_tail = log[-1] if log else None
    lcp_lineage_tail = (
        log[handoff.lcp_index - 1]
        if handoff.lcp_index > 0 and handoff.lcp_index - 1 < len(log)
        else None
    )
    frontier = handoff.frontier
    append_frontier_debug(
        {
            "phase": "run_step_frontier",
            "log_len": len(log),
            "working_len": len(handoff.working_for_frontier),
            "bind_index": handoff.bind_index,
            "lcp_index": handoff.lcp_index,
            "divergence_parent": handoff.divergence_parent,
            "frontier_role": frontier.get("role") if isinstance(frontier, dict) else None,
            "frontier_id": frontier.get("id") if isinstance(frontier, dict) else None,
            "frontier_preview": _preview_content(frontier),
            "lineage_tail_id": lineage_tail.get("id") if isinstance(lineage_tail, dict) else None,
            "lineage_tail_role": (
                lineage_tail.get("role") if isinstance(lineage_tail, dict) else None
            ),
            "lineage_tail_preview": _preview_content(lineage_tail),
            "lcp_lineage_tail_id": (
                lcp_lineage_tail.get("id") if isinstance(lcp_lineage_tail, dict) else None
            ),
            "lcp_lineage_tail_role": (
                lcp_lineage_tail.get("role") if isinstance(lcp_lineage_tail, dict) else None
            ),
            "lcp_lineage_tail_preview": _preview_content(lcp_lineage_tail),
        }
    )


def build_run_step_frontier_context(
    *, step_mod, transcript: str, log: list[dict], bind_index: int = 0
) -> ReconciliationHandoff:
    """Reconcile transcript against log and construct the frontier handoff."""
    norm_bind_index, lcp_index, new_from_transcript, divergence_parent, diagnostics = (
        build_new_transcript_nodes(
            step_mod=step_mod,
            transcript=transcript,
            log=log,
            lineage=log,
            bind_index=bind_index,
            anchor_index=None,
        )
    )
    reconstructed_working = log[norm_bind_index : norm_bind_index + lcp_index] + new_from_transcript
    transcript_nodes = step_mod.parse_transcript(transcript)
    working_for_frontier = working_with_transcript_tail_frontier(
        transcript_nodes=transcript_nodes,
        reconstructed_working=reconstructed_working,
        newly_materialized_nodes=new_from_transcript,
    )
    frontier = working_for_frontier[-1] if working_for_frontier else None
    handoff = ReconciliationHandoff(
        working_for_frontier=working_for_frontier,
        submitted_turns=transcript_nodes,
        new_from_transcript=new_from_transcript,
        frontier=frontier if isinstance(frontier, dict) else None,
        divergence_parent=divergence_parent,
        bind_index=norm_bind_index,
        lcp_index=lcp_index,
        diagnostics=diagnostics,
    )
    _log_run_step_frontier_context(handoff, log=log)
    return handoff
