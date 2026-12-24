import re

import pytest

from toas.graph import (
    cold_enrichment_records_for_hot_message,
    evaluate_hot_log_rotation_pressure,
    find_logical_index_by_id,
    find_logical_indexes_by_id,
    fsck_logical_history,
    project_transcript,
    prove_root_prefix_stitch,
    read_log,
    selected_scope_lcp_stitch,
    write_message_events,
)
from toas.operator_api import (
    graph_text,
    heads_lines,
    history_lines,
    llm_input_messages,
    transcript_text,
)
from toas.step import step


def _write_ambiguous_same_local_ids(events_path):
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold root","metadata":{}}\n',
        encoding="utf-8",
    )
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )


def _write_independent_hot_root(events_path):
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n0","parent":null,"role":"user","content":"cold root","metadata":{}}\n'
            '{"id":"n1","parent":"n0","role":"assistant","content":"cold child","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        '{"id":"n2","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )


def _write_rotated_cold_history(events_path):
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"Plan the bridge","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"Bridge plan noted","metadata":{}}\n'
        ),
        encoding="utf-8",
    )


def _transcript_with_rotated_prefix_and_new_turn():
    return """\
## TOAS:USER
Plan the bridge

## TOAS:ASSISTANT
Bridge plan noted

## TOAS:USER
Continue from that plan
"""


def test_ambiguous_same_local_ids_index_candidates_and_refuse_stitched_surfaces(
    tmp_path,
):
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_ambiguous_same_local_ids(events_path)

    report = fsck_logical_history(str(events_path))
    candidates = find_logical_indexes_by_id(str(events_path), "n1")
    hot_transcript = project_transcript(read_log(str(events_path)))

    assert report.ok is True
    assert report.warning_issues == []
    assert [(candidate.source_path, candidate.message_id) for candidate in candidates] == [
        (str(events_path.parent / "segments" / "000001-events.jsonl"), "n1"),
        (str(events_path), "n1"),
    ]
    assert find_logical_index_by_id(str(events_path), "n1") is None
    assert "hot root" in hot_transcript
    assert "cold root" not in hot_transcript

    heads = heads_lines(events_path=events_path)
    assert heads.lines == [
        "heads: selected history graph leaf set (1 head(s))",
        "scope: compact branch-tip view across hot history; use `--sources` to select broader history",
        "  n1 user: hot root  [d=1 t=0 ?:1]",
    ]
    history = history_lines(events_path=events_path, limit=5)
    assert history.lines == [
        "history: root-to-head lineage (n1)",
        "- n1 user: hot root",
    ]

    transcript = transcript_text(events_path=events_path)
    llm_input = llm_input_messages(events_path=events_path)
    assert "hot root" in transcript.text
    assert "cold root" not in transcript.text
    assert llm_input.messages == [{"role": "user", "content": "hot root"}]
    graph = graph_text(events_path=events_path)
    assert "hot root" in graph.text
    assert "cold root" not in graph.text


def test_independent_hot_root_projects_selected_lineage_without_stitching(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_independent_hot_root(events_path)

    heads = heads_lines(events_path=events_path)
    history = history_lines(events_path=events_path, limit=10)
    transcript = transcript_text(events_path=events_path)
    llm_input = llm_input_messages(events_path=events_path)
    graph = graph_text(events_path=events_path)

    assert not any("cold child" in line for line in heads.lines)
    assert any("n2 user: hot root" in line for line in heads.lines)
    assert history.lines == [
        "history: root-to-head lineage (n2)",
        "- n2 user: hot root",
    ]
    assert "hot root" in transcript.text
    assert "cold root" not in transcript.text
    assert llm_input.messages == [{"role": "user", "content": "hot root"}]
    assert "n0 u cold root" not in graph.text
    assert "n1 a cold child" not in graph.text
    assert "n2 u hot root" in graph.text


def test_transcript_rehydrated_hot_prefix_after_rotation_projects_hot_surfaces(
    tmp_path,
):
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_rotated_cold_history(events_path)

    transcript = _transcript_with_rotated_prefix_and_new_turn()
    append_set, stdout_set = step(
        transcript,
        read_log(str(events_path)),
        generate=lambda _working: [],
    )
    materialized = write_message_events(str(events_path), append_set)

    report = fsck_logical_history(str(events_path))
    first_id = materialized[0]["id"]
    candidates = find_logical_indexes_by_id(str(events_path), first_id)
    hot_transcript = project_transcript(read_log(str(events_path)))

    assert stdout_set == []
    assert [
        (event["id"].startswith("m_"), event["parent"], event["content"]) for event in materialized
    ] == [
        (True, "n0", "Plan the bridge"),
        (True, materialized[0]["id"], "Bridge plan noted"),
        (True, materialized[1]["id"], "Continue from that plan"),
    ]
    assert report.ok is True
    assert report.warning_issues == []
    assert [(candidate.source_path, candidate.message_id) for candidate in candidates] == [
        (str(events_path), first_id),
    ]
    assert [
        (candidate.source_path, candidate.message_id)
        for candidate in find_logical_indexes_by_id(str(events_path), "n1")
    ] == [
        (str(events_path.parent / "segments" / "000001-events.jsonl"), "n1"),
    ]
    assert "Continue from that plan" in hot_transcript
    assert "Plan the bridge" in hot_transcript

    heads = heads_lines(events_path=events_path)
    assert heads.lines == [
        "heads: selected history graph leaf set (1 head(s))",
        "scope: compact branch-tip view across hot history; use `--sources` to select broader history",
        f"  {materialized[2]['id']} user: Continue from that plan  [d=3 t=2 U:2 ?:1]",
    ]
    history = history_lines(events_path=events_path, limit=5)
    assert history.lines == [
        f"history: root-to-head lineage ({materialized[2]['id']})",
        f"- {materialized[0]['id']} user: Plan the bridge",
        f"- {materialized[1]['id']} assistant: Bridge plan noted",
        f"- {materialized[2]['id']} user: Continue from that plan",
    ]

    transcript = transcript_text(events_path=events_path)
    llm_input = llm_input_messages(events_path=events_path)
    assert "Plan the bridge" in transcript.text
    assert "Bridge plan noted" in transcript.text
    assert "Continue from that plan" in transcript.text
    assert llm_input.messages == [
        {"role": "user", "content": "Plan the bridge"},
        {"role": "assistant", "content": "Bridge plan noted"},
        {"role": "user", "content": "Continue from that plan"},
    ]
    graph = graph_text(events_path=events_path)
    assert "Continue from that plan" in graph.text
    assert "Plan the bridge" in graph.text

    from toas.graph import format_short_message_id

    known_hot = [event["id"] for event in materialized]
    selected_graph = graph_text(events_path=events_path, source_tokens=["segments", "hot"])
    assert "stitch:" not in selected_graph.text
    assert "000001:n1 u Plan the bridge" in selected_graph.text
    assert (
        f"hot:{format_short_message_id(first_id, known_hot)} u Plan the bridge"
        in selected_graph.text
    )
    assert (
        f"hot:{format_short_message_id(materialized[2]['id'], known_hot)} u Continue from that plan"
        in selected_graph.text
    )


def test_selected_source_lineage_projections_share_anchor_semantics(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"Shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"Cold branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"Shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"Hot branch","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"Hot follow-up","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    history = history_lines(
        events_path=events_path, head_id="hot:n3", source_tokens=["segments", "hot"], limit=10
    )
    transcript = transcript_text(
        events_path=events_path, head_id="hot:n3", source_tokens=["segments", "hot"]
    )
    llm_input = llm_input_messages(
        events_path=events_path, head_id="hot:n3", source_tokens=["segments", "hot"]
    )

    assert history.lines == [
        "history: root-to-head lineage (hot:n3)",
        "- hot:n1 user: Shared root",
        "- hot:n2 assistant: Hot branch",
        "- hot:n3 user: Hot follow-up",
    ]
    assert "Shared root" in transcript.text
    assert "Hot branch" in transcript.text
    assert "Hot follow-up" in transcript.text
    assert "Cold branch" not in transcript.text
    assert llm_input.messages == [
        {"role": "user", "content": "Shared root"},
        {"role": "assistant", "content": "Hot branch"},
        {"role": "user", "content": "Hot follow-up"},
    ]

    stitched_history = history_lines(
        events_path=events_path, head_id="hot:n1", source_tokens=["segments", "hot"], limit=10
    )
    stitched_transcript = transcript_text(
        events_path=events_path, head_id="hot:n1", source_tokens=["segments", "hot"]
    )
    stitched_llm_input = llm_input_messages(
        events_path=events_path, head_id="hot:n1", source_tokens=["segments", "hot"]
    )

    assert stitched_history.lines == [
        "history: root-to-head lineage (000001:n1)",
        "- 000001:n1 user: Shared root",
    ]
    assert "Shared root" in stitched_transcript.text
    assert "Hot branch" not in stitched_transcript.text
    assert "Cold branch" not in stitched_transcript.text
    assert stitched_llm_input.messages == [{"role": "user", "content": "Shared root"}]


def test_selected_source_projection_reports_missing_source_as_selector_diagnostic(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )

    with pytest.raises(
        SystemExit, match="projection source selector failed: source path does not exist"
    ):
        transcript_text(
            events_path=events_path, source_tokens=[str(tmp_path / "missing.jsonl"), "hot"]
        )


def test_selected_source_projection_reports_missing_anchor_as_target_diagnostic(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="projection anchor not found: hot:n9"):
        llm_input_messages(events_path=events_path, head_id="hot:n9", source_tokens=["hot"])


def test_selected_source_projection_names_corrupt_source_that_blocks_result(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    corrupt_path = tmp_path / "corrupt.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"healthy hot","metadata":{}}\n',
        encoding="utf-8",
    )
    corrupt_path.write_text(
        '{"id":"n2","parent":"missing","role":"assistant","content":"corrupt","metadata":{}}\n',
        encoding="utf-8",
    )

    with pytest.raises(
        SystemExit,
        match=re.escape(f"selected projection source {corrupt_path.resolve()} failed integrity"),
    ):
        history_lines(events_path=events_path, source_tokens=[str(corrupt_path), "hot"])


def test_selected_source_projection_refuses_divergent_same_local_id_without_lcp_proof(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"cold branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    with pytest.raises(
        SystemExit, match="projection anchor is ambiguous across selected sources: n2"
    ):
        transcript_text(events_path=events_path, head_id="n2", source_tokens=["segments", "hot"])


def test_selected_source_projection_omits_non_message_enrichment_from_transcript_and_llm_input(
    tmp_path,
):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"Shared root","metadata":{}}\n'
            '{"kind":"tool_result","related_to":"n1","payload":{"tool_name":"cold_probe","stdout":"cold enrichment"}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"Shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"Hot answer","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    history = history_lines(
        events_path=events_path, head_id="hot:n1", source_tokens=["segments", "hot"], limit=10
    )
    transcript = transcript_text(
        events_path=events_path, head_id="hot:n1", source_tokens=["segments", "hot"]
    )
    llm_input = llm_input_messages(
        events_path=events_path, head_id="hot:n1", source_tokens=["segments", "hot"]
    )

    assert history.lines == [
        "history: root-to-head lineage (000001:n1)",
        "- 000001:n1 user: Shared root",
    ]
    assert "Shared root" in transcript.text
    assert "cold enrichment" not in transcript.text
    assert llm_input.messages == [{"role": "user", "content": "Shared root"}]


def test_soft_rotation_pressure_is_reported_only_after_complete_turn(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    transcript = """\
## TOAS:USER
Start a turn

## TOAS:ASSISTANT
Continue the same turn

## TOAS:USER
Finish the durable turn
"""

    previous_size = 0
    soft_limit = 1
    before = evaluate_hot_log_rotation_pressure(
        str(events_path),
        soft_limit_bytes=soft_limit,
        previous_size_bytes=previous_size,
    )

    append_set, stdout_set = step(
        transcript,
        read_log(str(events_path)),
        generate=lambda _working: [],
    )
    materialized = write_message_events(str(events_path), append_set)
    after = evaluate_hot_log_rotation_pressure(
        str(events_path),
        soft_limit_bytes=soft_limit,
        previous_size_bytes=previous_size,
    )

    assert before.requested is False
    assert stdout_set == []
    assert [event["content"] for event in materialized] == [
        "Start a turn",
        "Continue the same turn",
        "Finish the durable turn",
    ]
    assert all(event["id"].startswith("m_") for event in materialized)
    assert [event["id"] for event in read_log(str(events_path))] == [
        event["id"] for event in materialized
    ]
    assert after.requested is True
    assert after.reason == "soft_limit_crossed_after_turn"
    assert after.crossed_during_turn is True
    assert after.previous_size_bytes == previous_size
    assert after.current_size_bytes == events_path.stat().st_size


def test_explicit_rotation_request_uses_same_post_turn_signal(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    write_message_events(
        str(events_path),
        [{"role": "user", "content": "operator wants rotation"}],
    )

    pressure = evaluate_hot_log_rotation_pressure(
        str(events_path),
        soft_limit_bytes=None,
        explicit_request=True,
    )

    assert pressure.requested is True
    assert pressure.reason == "operator_requested"
    assert pressure.crossed_during_turn is False


def test_soft_rotation_pressure_ignores_disabled_trigger(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    write_message_events(
        str(events_path),
        [{"role": "user", "content": "hot log exists"}],
    )

    pressure = evaluate_hot_log_rotation_pressure(
        str(events_path),
        soft_limit_bytes=0,
        previous_size_bytes=0,
    )

    assert pressure.requested is False
    assert pressure.reason is None
    assert pressure.soft_limit_bytes == 0


def test_soft_rotation_pressure_reports_preexisting_excess(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    write_message_events(
        str(events_path),
        [{"role": "user", "content": "already large"}],
    )
    current_size = events_path.stat().st_size

    pressure = evaluate_hot_log_rotation_pressure(
        str(events_path),
        soft_limit_bytes=1,
        previous_size_bytes=current_size,
    )

    assert pressure.requested is True
    assert pressure.reason == "soft_limit_exceeded"
    assert pressure.crossed_during_turn is False
    assert pressure.exceeded_before_turn is True


def _cold_bridge_lineage():
    return [
        {"id": "c1", "parent": "n0", "role": "user", "content": "A"},
        {"id": "c2", "parent": "c1", "role": "assistant", "content": "B"},
        {"id": "c3", "parent": "c2", "role": "user", "content": "C"},
    ]


def _hot_rehydrated_lineage():
    return [
        {"id": "h1", "parent": "n0", "role": "user", "content": "A"},
        {"id": "h2", "parent": "h1", "role": "assistant", "content": "B"},
        {"id": "h3", "parent": "h2", "role": "user", "content": "C"},
        {"id": "h4", "parent": "h3", "role": "assistant", "content": "D"},
    ]


def test_root_prefix_stitch_proof_aligns_cold_prefix_to_rehydrated_hot_lineage():
    proof = prove_root_prefix_stitch(_cold_bridge_lineage(), _hot_rehydrated_lineage())

    assert proof.ok is True
    assert proof.reason is None
    assert proof.matched_count == 3
    assert proof.pairs == (("c1", "h1"), ("c2", "h2"), ("c3", "h3"))


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("content", "changed", "content_mismatch"),
        ("role", "user", "role_mismatch"),
        ("parent", "h999", "topology_mismatch"),
    ],
)
def test_root_prefix_stitch_proof_rejects_mismatched_prefix(field, value, reason):
    hot = _hot_rehydrated_lineage()
    hot[1] = {**hot[1], field: value}

    proof = prove_root_prefix_stitch(_cold_bridge_lineage(), hot)

    assert proof.ok is False
    assert proof.reason == reason
    assert proof.matched_count == 1
    assert proof.pairs == (("c1", "h1"),)


def test_root_prefix_stitch_proof_rejects_empty_or_longer_cold_lineage():
    assert prove_root_prefix_stitch([], _hot_rehydrated_lineage()).reason == "empty_cold_lineage"

    proof = prove_root_prefix_stitch(_hot_rehydrated_lineage(), _cold_bridge_lineage())

    assert proof.ok is False
    assert proof.reason == "cold_longer_than_hot"
    assert proof.matched_count == 0


def test_root_prefix_proof_recovers_cold_side_enrichment_for_matched_hot_message():
    proof = prove_root_prefix_stitch(_cold_bridge_lineage(), _hot_rehydrated_lineage())
    cold_events = [
        *_cold_bridge_lineage(),
        {
            "kind": "tool_request",
            "related_to": "c2",
            "payload": [{"tool_name": "fake_tool", "args": {}}],
        },
        {
            "kind": "tool_result",
            "related_to": "c2",
            "payload": {"tool_name": "fake_tool", "ok": True},
        },
        {"kind": "llm_call", "payload": {"message_id": "c2", "requested_model": "fake-model"}},
        {"kind": "journal_note", "payload": ["not", "message-related"]},
        {"kind": "tool_result", "related_to": "c3", "payload": {"tool_name": "other", "ok": True}},
    ]

    enrichment = cold_enrichment_records_for_hot_message(cold_events, proof, "h2")

    assert [record["kind"] for record in enrichment] == ["tool_request", "tool_result", "llm_call"]
    assert enrichment[0]["related_to"] == "c2"
    assert enrichment[1]["related_to"] == "c2"
    assert enrichment[2]["payload"]["message_id"] == "c2"


def test_root_prefix_proof_does_not_guess_enrichment_for_unmatched_hot_message():
    proof = prove_root_prefix_stitch(_cold_bridge_lineage(), _hot_rehydrated_lineage())
    cold_events = [
        *_cold_bridge_lineage(),
        {"kind": "tool_result", "related_to": "c3", "payload": {"tool_name": "other", "ok": True}},
    ]

    assert cold_enrichment_records_for_hot_message(cold_events, proof, "h4") == []
    assert cold_enrichment_records_for_hot_message(cold_events, proof, "missing") == []


def test_root_prefix_proof_does_not_recover_enrichment_from_failed_proof():
    failed_proof = prove_root_prefix_stitch(_cold_bridge_lineage(), [])
    cold_events = [
        *_cold_bridge_lineage(),
        {
            "kind": "tool_result",
            "related_to": "c1",
            "payload": {"tool_name": "fake_tool", "ok": True},
        },
    ]

    assert cold_enrichment_records_for_hot_message(cold_events, failed_proof, "h1") == []


def _selected_history_a():
    return [
        {"id": "a1", "parent": "n0", "role": "user", "content": "root"},
        {"id": "a2", "parent": "a1", "role": "assistant", "content": "shared"},
        {"kind": "tool_result", "related_to": "a2", "payload": {"tool_name": "from_a", "ok": True}},
        {"id": "a3", "parent": "a2", "role": "user", "content": "left branch"},
    ]


def _selected_history_b():
    return [
        {"id": "b1", "parent": None, "role": "user", "content": "root"},
        {"id": "b2", "parent": "b1", "role": "assistant", "content": "shared"},
        {"kind": "llm_call", "payload": {"message_id": "b2", "requested_model": "fake-model"}},
        {"id": "b3", "parent": "b2", "role": "user", "content": "right branch"},
    ]


def _selected_history_c():
    return [
        {"id": "c1", "parent": "n0", "role": "user", "content": "root"},
        {"id": "c2", "parent": "c1", "role": "assistant", "content": "shared"},
        {"kind": "journal_note", "payload": ["not", "message-related"]},
        {"id": "c3", "parent": "c2", "role": "user", "content": "third branch"},
    ]


def test_selected_scope_lcp_stitch_single_source_scope_does_not_require_plan():
    stitch = selected_scope_lcp_stitch([("000001", _selected_history_a())])

    assert stitch.required is False
    assert stitch.reason == "single_source_scope"
    assert stitch.nodes == ()


def test_selected_scope_lcp_stitch_finds_equivalent_roots_and_common_prefix():
    stitch = selected_scope_lcp_stitch(
        [
            ("000001", _selected_history_a()),
            ("000002", _selected_history_b()),
            ("hot", _selected_history_c()),
        ]
    )

    assert stitch.required is True
    assert stitch.reason is None
    assert [node.canonical for node in stitch.nodes] == [
        ("000001", "a1"),
        ("000001", "a2"),
    ]
    assert stitch.nodes[0].pseudonyms == (("000001", "a1"), ("000002", "b1"), ("hot", "c1"))
    assert stitch.nodes[1].pseudonyms == (("000001", "a2"), ("000002", "b2"), ("hot", "c2"))


def test_selected_scope_lcp_stitch_treats_divergence_as_common_prefix_end():
    stitch = selected_scope_lcp_stitch(
        [
            ("000001", _selected_history_a()),
            ("000002", _selected_history_b()),
            ("hot", _selected_history_c()),
        ]
    )

    assert len(stitch.nodes) == 2
    assert all("branch" not in identity[1] for node in stitch.nodes for identity in node.pseudonyms)


def test_selected_scope_lcp_stitch_attaches_enrichment_from_matched_pseudonyms():
    stitch = selected_scope_lcp_stitch(
        [
            ("000001", _selected_history_a()),
            ("000002", _selected_history_b()),
            ("hot", _selected_history_c()),
        ]
    )

    enrichment = stitch.nodes[1].enrichment

    assert [record["kind"] for record in enrichment] == ["tool_result", "llm_call"]
    assert enrichment[0]["related_to"] == "a2"
    assert enrichment[1]["payload"]["message_id"] == "b2"


def test_selected_scope_lcp_stitch_requires_equivalent_roots():
    stitch = selected_scope_lcp_stitch(
        [
            ("000001", _selected_history_a()),
            ("empty", [{"kind": "journal_note", "payload": {"note": "no messages"}}]),
        ]
    )

    assert stitch.required is True
    assert stitch.reason == "missing_root"
    assert stitch.nodes == ()


def test_selected_scope_lcp_stitch_stops_when_a_selected_history_ends():
    stitch = selected_scope_lcp_stitch(
        [
            ("000001", _selected_history_a()),
            ("short", _selected_history_b()[:2]),
        ]
    )

    assert stitch.reason is None
    assert [node.canonical for node in stitch.nodes] == [("000001", "a1"), ("000001", "a2")]


def test_selected_scope_lcp_stitch_stops_on_role_mismatch_without_refusal():
    role_mismatch = [
        {**_selected_history_b()[0], "role": "assistant"},
        *_selected_history_b()[1:],
    ]

    stitch = selected_scope_lcp_stitch(
        [
            ("000001", _selected_history_a()),
            ("000002", role_mismatch),
        ]
    )

    assert stitch.required is True
    assert stitch.reason is None
    assert stitch.nodes == ()
