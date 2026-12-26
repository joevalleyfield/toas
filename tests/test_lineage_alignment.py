from pathlib import Path

import pytest

from toas.graph import message_id_for, message_lineage
from toas.graph_message_edges import message_event_map
from toas.runtime import lineage_alignment
from toas.runtime.lineage_alignment import (
    PathEvidence,
    PrefixIndex,
    aligned_prefix,
    better_reconciled_prefix,
    select_best_prefix_head_id,
)
from toas.runtime.state_step_lineage import reconcile_state_lineage


def _event(parent: str | None, content: str, *, channel: str | None = None) -> dict:
    return {
        "id": message_id_for(parent=parent, role="user", content=content, channel=channel),
        "parent": parent,
        "role": "user",
        "content": content,
        "metadata": {"channel": channel},
    }


def test_matching_edges_preserve_ambiguity_and_candidate_order(tmp_path: Path) -> None:
    root = _event("n0", "start")
    exact = _event(root["id"], "next")
    spaced = _event(root["id"], " next ")
    legacy = {**_event(root["id"], "\tnext"), "id": "n1"}
    tail = _event(legacy["id"], "tail")
    channel = _event(root["id"], "next", channel="help")
    events = [root, exact, spaced, legacy, tail, channel]
    turns = [root, exact]
    scope = {"session_path": tmp_path / "session.md", "workdir": tmp_path}
    assert aligned_prefix(events, turns, **scope) == [root]
    assert aligned_prefix(events, [*turns, tail], **scope) == [root, legacy, tail]
    assert select_best_prefix_head_id(events=events, turns=turns) is None
    assert (
        select_best_prefix_head_id(
            events=events, turns=turns, candidates=[spaced["id"], exact["id"], tail["id"]]
        )
        == tail["id"]
    )
    for first, second in [(spaced, exact), (exact, spaced)]:
        assert (
            select_best_prefix_head_id(
                events=events, turns=turns, candidates=[first["id"], second["id"]]
            )
            == first["id"]
        )
    assert (
        select_best_prefix_head_id(events=events, turns=[*turns, tail], candidates=[exact["id"]])
        == exact["id"]
    )
    assert select_best_prefix_head_id(events=events, turns=turns, candidates=[]) is None
    alias = tail["id"][:15]
    assert select_best_prefix_head_id(events=events, turns=turns, candidates=[alias]) == alias
    incumbent = message_lineage(events, head_id=spaced["id"])
    assert better_reconciled_prefix(
        events=events,
        turns=turns,
        lineage=incumbent,
        bind_index=0,
        boundary_offset=None,
        evidence=PathEvidence([]),
    ) == (incumbent, incumbent, 0, False)


def test_latest_internal_turn_is_an_independent_candidate_and_state_keeps_full_lineage() -> None:
    root = _event(None, "start")
    child = _event(root["id"], "end")
    events = [child, root]
    assert select_best_prefix_head_id(events=events, turns=[root], candidates=[None]) is None
    state = reconcile_state_lineage(events=events, transcript_turns=[root], state_index=0)
    assert state.best_head_id == child["id"]
    assert state.lineage == [root, child]
    assert state.lcp == 1


def test_many_siblings_use_only_matching_edges_after_index_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = [_event(None, "root")]
    for i in range(60):
        path.append(_event(path[-1]["id"], str(i)))
    siblings = [_event(path[-1]["id"], f"branch {i}") for i in range(1500)]
    index = PrefixIndex(message_event_map([*path, *siblings]), PathEvidence([]))
    hashed = []

    def counted_hash(*, parent: str | None, role: str, content: str) -> str:
        hashed.append((parent, content))
        return message_id_for(parent=parent, role=role, content=content)

    monkeypatch.setattr(lineage_alignment, "message_id_for", counted_hash)
    for edit, expected in [
        (siblings[10], [*path, siblings[10]]),
        (_event(path[-1]["id"], "miss"), path),
    ]:
        hashed.clear()
        assert index.visible([*path, edit]) == expected
        assert hashed == [
            (event["parent"] if event["parent"] != "n0" else None, event["content"])
            for event in [*path, edit]
        ]
    hashed.clear()
    assert index.visible([_event(None, "new root")]) == []
    assert hashed == [(None, "new root")]


def test_abbreviated_and_custom_candidates_use_resolved_lineages() -> None:
    root = _event(None, "start")
    calls = []

    def resolve(events: list[dict], head_id: str | None) -> list[dict]:
        calls.append(head_id)
        return [] if head_id is None else [root]

    assert (
        select_best_prefix_head_id(events=[root], turns=[root], message_lineage_fn=resolve)
        == root["id"]
    )
    assert calls == [None, root["id"]]
    assert (
        select_best_prefix_head_id(
            events=[root], turns=[root], candidates=["x", None], message_lineage_fn=resolve
        )
        == "x"
    )


def test_historical_successor_excludes_unbound_alias_even_on_zero_match(tmp_path: Path) -> None:
    root = _event(None, "start")
    other = _event(None, "unrelated")
    successor = {
        "kind": "session_successor",
        "payload": {
            "continuation_parent_id": root["id"],
            "successor_path": "next.md",
            "historical_handoff": True,
        },
    }
    for candidate in (root["id"], root["id"][:14]):
        assert (
            select_best_prefix_head_id(
                events=[root, other, successor],
                turns=[other],
                candidates=[other["id"], candidate],
                session_path=tmp_path / "next.md",
                workdir=tmp_path,
            )
            == candidate
        )
