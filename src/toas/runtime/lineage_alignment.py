"""Align a submitted transcript with durable lineages and session boundaries."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ..graph import _message_id_sort_key, list_heads, message_id_for, message_lineage
from ..graph_message_edges import message_channel, message_event_map
from ..transcript import _lcp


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


@dataclass(frozen=True)
class _Head:
    candidate: str | None
    order: int
    depth: int
    start: int


@dataclass
class _Choices:
    """The two orders needed by reconciliation and CLI selection."""

    first: _Head
    longest: _Head

    def merge(self, other: _Choices) -> None:
        if other.first.order < self.first.order:
            self.first = other.first
        if (-other.longest.depth, other.longest.order) < (-self.longest.depth, self.longest.order):
            self.longest = other.longest


@dataclass
class _Edges:
    # Ordinary edges are addressed directly. Keep every strip-equivalent alternative,
    # including legacy IDs and channel ancestors, even when the hash also hits.
    exact: set[str] = field(default_factory=set)
    alternatives: dict[tuple[str, str], list[str]] = field(default_factory=dict)

    def add(self, parent: str | None, event: dict) -> None:
        role, content, mid = event["role"], event["content"], event["id"]
        stripped = content.strip()
        if content == stripped and mid == message_id_for(parent=parent, role=role, content=content):
            self.exact.add(mid)
        else:
            self.alternatives.setdefault((role, stripped), []).append(mid)

    def match(self, parent: str | None, turn: dict) -> list[str]:
        role, content = turn["role"], turn["content"].strip()
        mid = message_id_for(parent=parent, role=role, content=content)
        alternatives = self.alternatives.get((role, content), [])
        return [mid, *alternatives] if mid in self.exact else alternatives


@dataclass
class _Walk:
    start: int
    bound: bool
    choices: dict[str | None, _Choices] = field(default_factory=dict)
    edges: dict[str | None, _Edges] = field(default_factory=dict)

    def include(self, mid: str | None, choices: _Choices) -> None:
        if mid in self.choices:
            self.choices[mid].merge(choices)
        else:
            self.choices[mid] = _Choices(choices.first, choices.longest)


@dataclass
class _Match:
    score: tuple[int, bool] = (0, False)
    first: _Head | None = None
    longest: _Head | None = None
    ends: list[str] = field(default_factory=list)

    def consider(self, walk: _Walk, depth: int, mid: str | None) -> None:
        score = (depth, walk.bound and depth > 0)
        if score < self.score:
            return
        choices = walk.choices[mid]
        if score > self.score or self.first is None or self.longest is None:
            self.score, self.first, self.longest = score, choices.first, choices.longest
            self.ends.clear()
        else:
            merged = _Choices(self.first, self.longest)
            merged.merge(choices)
            self.first, self.longest = merged.first, merged.longest
        if mid is not None and depth:
            self.ends.append(mid)


_Boundary = tuple[str, int] | None


class PrefixIndex:
    """Compile one hot snapshot and candidate scope, then walk only matching edges."""

    def __init__(
        self,
        by_id: dict[str, dict],
        evidence: PathEvidence,
        *,
        candidates: list[str | None] | None = None,
        include_latest: bool = False,
    ) -> None:
        self.by_id = by_id
        self.parents: dict[str, str | None] = {}
        self.depth: dict[str, int] = {}
        self.walks: dict[_Boundary, _Walk] = {}
        self.heads: dict[str, _Head] = {}
        order = self._ordered_nodes()
        active = self._boundaries(order, evidence)
        for position, (candidate, mid) in enumerate(self._scope(candidates, include_latest)):
            boundary = active[mid]
            start = self.depth[boundary[0]] - 1 + boundary[1] if boundary else 0
            if evidence.historical_parent is not None and not start:
                continue
            head = _Head(candidate, position, self.depth.get(mid or "", 0), start)
            if mid is not None:
                self.heads.setdefault(mid, head)
            walk = self.walks.setdefault(boundary, _Walk(start, boundary is not None))
            walk.include(mid, _Choices(head, head))
        self._propagate(order)

    def _ordered_nodes(self) -> list[str]:
        children: dict[str | None, list[str]] = defaultdict(list)
        for mid, event in self.by_id.items():
            parent = event.get("parent")
            self.parents[mid] = parent if parent in self.by_id else None
            children[self.parents[mid]].append(mid)
        order = children[None]
        for mid in order:
            self.depth[mid] = self.depth.get(self.parents[mid] or "", 0) + 1
            order.extend(children[mid])
        return order

    def _scope(
        self, candidates: list[str | None] | None, include_latest: bool
    ) -> Iterator[tuple[str | None, str | None]]:
        main = [mid for mid, event in self.by_id.items() if message_channel(event) is None]
        latest = main[-1] if main else None
        if candidates is not None:
            for candidate in candidates:
                yield candidate, latest if candidate is None else candidate
            return
        if include_latest:
            yield None, latest
        parents = {self.parents[mid] for mid in main}
        for mid in sorted((mid for mid in main if mid not in parents), key=_message_id_sort_key):
            yield mid, mid

    def _boundaries(self, order: list[str], evidence: PathEvidence) -> dict[str | None, _Boundary]:
        # bind_boundary gives precedence to the newest record on each lineage.
        ranks = {
            mid: (rank, (mid, offset))
            for rank, (mid, offset) in reversed(list(enumerate(evidence.boundaries)))
        }
        active: dict[str | None, tuple[int, _Boundary]] = {None: (len(evidence.boundaries), None)}
        for mid in order:
            prior = active[self.parents[mid]]
            active[mid] = min(prior, ranks.get(mid, prior))
        return {mid: boundary for mid, (_, boundary) in active.items()}

    def _propagate(self, order: list[str]) -> None:
        # A node can serve several session starts. Visit only the groups that
        # actually reach it, collapsing all descendant heads in each group.
        pending: dict[str | None, list[_Boundary]] = defaultdict(list)
        for boundary, walk in self.walks.items():
            for mid in walk.choices:
                pending[mid].append(boundary)
        for mid in reversed(order):
            parent = self.parents[mid]
            for boundary in pending[mid]:
                group = self.walks[boundary]
                if self.depth[mid] > group.start:
                    if parent not in group.choices:
                        pending[parent].append(boundary)
                    group.include(parent, group.choices[mid])
                    group.edges.setdefault(parent, _Edges()).add(parent, self.by_id[mid])

    def match(self, turns: list[dict]) -> _Match:
        result = _Match()
        for boundary, walk in self.walks.items():
            initial = None
            if boundary:
                initial = boundary[0] if boundary[1] else self.parents[boundary[0]]
            frontier = [initial]
            result.consider(walk, 0, initial)
            for depth, turn in enumerate(turns, 1):
                frontier = [
                    child
                    for parent in frontier
                    if (edges := walk.edges.get(parent))
                    for child in edges.match(parent, turn)
                ]
                if not frontier:
                    break
                for mid in frontier:
                    result.consider(walk, depth, mid)
        return result

    def lineage(self, mid: str | None, *, limit: int | None = None) -> list[dict]:
        chain: list[dict] = []
        while mid is not None and (limit is None or len(chain) < limit):
            chain.append(self.by_id[mid])
            mid = self.parents[mid]
        chain.reverse()
        return chain

    def visible(self, turns: list[dict]) -> list[dict]:
        return self.alignment(turns)[0]

    def alignment(self, turns: list[dict]) -> tuple[list[dict], int]:
        """Return the agreed prefix and length of the best match before resolving ties."""
        result = self.match(turns)
        length = result.score[0]
        if not length:
            return [], 0
        paths = [self.lineage(mid, limit=length) for mid in result.ends]
        prefix = []
        for column in zip(*paths, strict=True):
            if any(item["id"] != column[0]["id"] for item in column):
                break
            prefix.append(column[0])
        return prefix, length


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
    index = PrefixIndex(message_event_map(events), evidence)
    match = index.match(turns)
    length = match.score[0]
    if not length:
        if evidence.historical_parent is not None:
            boundary = message_lineage(events, head_id=evidence.historical_parent)
            return boundary, boundary, len(boundary), False
        return lineage, ([] if successor_view else lineage), bind_index, successor_view

    incumbent = index.heads.get(lineage[-1]["id"]) if lineage else None
    if (
        incumbent
        and (_lcp(turns, lineage[bind_index:]), boundary_offset is not None) == match.score
    ):
        return lineage, lineage[: bind_index + length], bind_index, False
    assert match.first is not None
    winner = match.first
    prefix = index.lineage(winner.candidate)[: winner.start + length]
    return prefix, prefix, winner.start, False


def _resolved_head(
    events: list[dict],
    turns: list[dict],
    candidates: list[str | None],
    *,
    resolver: Callable[..., list[dict]],
    evidence: PathEvidence,
) -> str | None:
    """Opaque resolvers and abbreviated IDs may supply lineages outside the graph."""
    best = next(iter(candidates), None)
    score = (0, False, -1)
    for candidate in candidates:
        lineage = resolver(events, head_id=candidate)
        start, offset = bind_boundary(lineage, evidence.boundaries)
        if evidence.historical_parent is not None and not start:
            continue
        length = _lcp(turns, lineage[start:])
        rank = (length, bool(length and offset is not None), len(lineage))
        if rank > score:
            best, score = candidate, rank
    return best


def select_best_prefix_head_id(
    *,
    events: list[dict],
    turns: list[dict],
    candidates: list[str | None] | None = None,
    message_lineage_fn: Callable[..., list[dict]] = message_lineage,
    session_path: str | Path | None = None,
    workdir: str | Path | None = None,
) -> str | None:
    """Select the longest aligned head. The default scope starts with the latest turn."""
    evidence = path_evidence(events, session_path=session_path, workdir=workdir)
    by_id = message_event_map(events)
    if message_lineage_fn is not message_lineage or (
        candidates and any(mid is not None and mid not in by_id for mid in candidates)
    ):
        if candidates is None:
            candidates = [None, *(head["id"] for head in list_heads(events))]
        return _resolved_head(
            events, turns, candidates, resolver=message_lineage_fn, evidence=evidence
        )
    index = PrefixIndex(by_id, evidence, candidates=candidates, include_latest=True)
    winner = index.match(turns).longest
    return winner.candidate if winner else next(iter(candidates or []), None)


def aligned_prefix(
    events: list[dict],
    turns: list[dict],
    *,
    session_path: Path,
    workdir: Path,
) -> list[dict]:
    """Return only the visible prefix whose IDs agree across the best matching heads."""
    index = PrefixIndex(
        message_event_map(events), path_evidence(events, session_path=session_path, workdir=workdir)
    )
    return index.visible(turns)
