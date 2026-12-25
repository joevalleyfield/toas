"""Align a submitted transcript with durable lineages and session boundaries."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..graph import list_heads, message_lineage
from ..transcript import _lcp


@dataclass(frozen=True)
class _PrefixCandidate:
    head_id: str | None
    lineage: list[dict]
    start: int


@dataclass(frozen=True)
class PathEvidence:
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


def path_evidence(
    events: list[dict],
    *,
    session_path: str | Path | None,
    workdir: str | Path | None,
) -> PathEvidence:
    if session_path is None:
        return PathEvidence([])
    root = Path(workdir).resolve() if workdir is not None else Path.cwd().resolve()
    requested_path = _workspace_relative_path(session_path, workdir=root)
    boundaries, historical_parent = _session_boundaries(events, requested_path)
    return PathEvidence(boundaries, historical_parent)


def bind_boundary(lineage: list[dict], boundaries: list[tuple[str, int]]) -> tuple[int, int | None]:
    positions = {event["id"]: index for index, event in enumerate(lineage)}
    return next(
        (
            (positions[identity] + offset, offset)
            for identity, offset in boundaries
            if identity in positions
        ),
        (0, None),
    )


def _fast_lineage_lookup(
    events: list[dict],
    message_lineage_fn: Callable[..., list[dict]],
) -> Callable[[str | None], list[dict]]:
    """Build an O(depth) lineage resolver when using the default `message_lineage`."""
    by_id: dict[str, dict] = (
        {
            event["id"]: event
            for event in events
            if isinstance(event, dict)
            and "role" in event
            and "content" in event
            and isinstance(event.get("id"), str)
        }
        if message_lineage_fn is message_lineage
        else {}
    )

    def _resolve(head_id: str | None) -> list[dict]:
        if not isinstance(head_id, str) or head_id not in by_id:
            return message_lineage_fn(events, head_id=head_id)
        chain: list[dict] = []
        seen: set[str] = set()
        cur: str | None = head_id
        while cur is not None and cur in by_id and cur not in seen:
            seen.add(cur)
            ev = by_id[cur]
            chain.append(ev)
            parent = ev.get("parent")
            cur = parent if isinstance(parent, str) else None
        chain.reverse()
        return chain

    return _resolve


def _rank_prefix_candidates(
    *,
    events: list[dict],
    turns: list[dict],
    head_ids: list[str | None],
    message_lineage_fn: Callable[..., list[dict]],
    evidence: PathEvidence,
) -> tuple[int, list[_PrefixCandidate], str | None]:
    resolve_lineage = _fast_lineage_lookup(events, message_lineage_fn)
    best_head = next(iter(head_ids), None)
    best_score = (0, False)
    best_len = -1
    best_candidates: list[_PrefixCandidate] = []
    for head_id in head_ids:
        lineage = resolve_lineage(head_id)
        start, offset = bind_boundary(lineage, evidence.boundaries)
        if evidence.historical_parent is not None and not start:
            continue
        length = _lcp(turns, lineage[start:])
        if length == 0:
            if best_score[0] == 0 and len(lineage) > best_len:
                best_head, best_len = head_id, len(lineage)
            continue
        if (length, offset is not None) < best_score:
            continue
        if (length, offset is not None) > best_score:
            best_candidates.clear()
            best_score = (length, offset is not None)
        best_candidates.append(_PrefixCandidate(head_id, lineage, start))
    return best_score[0], best_candidates, best_head


def better_reconciled_prefix(
    *,
    events: list[dict],
    turns: list[dict],
    lineage: list[dict],
    bind_index: int,
    boundary_offset: int | None,
    evidence: PathEvidence,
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
    evidence = path_evidence(events, session_path=session_path, workdir=workdir)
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


def aligned_prefix(
    events: list[dict], turns: list[dict], *, session_path: Path, workdir: Path
) -> list[dict]:
    """Return only the visible prefix whose IDs agree across the best matching heads."""
    length, candidates, _ = _rank_prefix_candidates(
        events=events,
        turns=turns,
        head_ids=[head["id"] for head in list_heads(events)],
        message_lineage_fn=message_lineage,
        evidence=path_evidence(events, session_path=session_path, workdir=workdir),
    )
    prefix: list[dict] = []
    for index in range(length):
        matches = [candidate.lineage[candidate.start + index] for candidate in candidates]
        if any(item["id"] != matches[0]["id"] for item in matches):
            break
        prefix.append(matches[0])
    return prefix
