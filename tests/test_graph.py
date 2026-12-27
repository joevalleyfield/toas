import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import toas.graph as graph_mod
from toas.graph import (
    INDEX_RECORD_SIZE,
    HistoryIntegrityIssue,
    HistoryIntegrityReport,
    active_command_context,
    active_compaction_projection,
    active_config_overrides,
    active_policy_state,
    active_shell_scope_grants,
    active_surface_id,
    active_target_selection,
    active_workspace_scope,
    alignment_anchor_index,
    append_nodes,
    bind_parent_id,
    branch_policy_provenance,
    branch_policy_records,
    coordination_state_records,
    ensure_anchor_record,
    extract_plan,
    extract_plan_with_status,
    extract_user_shell_plan,
    find_index_by_id,
    find_logical_index_by_id,
    find_logical_indexes_by_id,
    format_short_message_id,
    fsck_logical_history,
    latest_coordination_states,
    list_heads,
    message_id_for,
    message_lineage,
    message_view,
    normalize_tool_plan,
    project_llm_input,
    project_llm_input_from_messages,
    project_transcript,
    read_index,
    read_log,
    read_logical_history,
    read_logical_index,
    rebuild_index,
    rebuild_logical_index,
    seek_index_by_position,
    seek_logical_index_by_position,
    selected_history_sources,
    selected_scope_lcp_stitch,
    summarize_event,
    surface_bindings,
    toas_provenance_payload,
    write_anchor_record,
    write_command_context_record,
    write_command_request_record,
    write_command_result_record,
    write_config_load_resolution_record,
    write_config_override_record,
    write_coordination_state_record,
    write_execution_queue_record,
    write_lens_artifact_record,
    write_llm_call_record,
    write_message_events,
    write_policy_override_record,
    write_projected_channel_turns,
    write_run_record,
    write_surface_bind_record,
    write_surface_select_record,
    write_toas_provenance_record,
    write_tool_request_record,
    write_tool_result_record,
    write_workspace_scope_record,
)


def test_read_log_returns_empty_for_missing_file(tmp_path):
    path = tmp_path / "events.jsonl"

    assert read_log(str(path)) == []


def test_branch_policy_records_selects_one_lineage_and_labels_unlinked_fallback():
    events = [
        {"id": "n1", "role": "user", "content": "root"},
        {
            "id": "n2",
            "parent": "n1",
            "role": "control",
            "content": "/config set shell.assistant_timeout_s 9",
        },
        {
            "kind": "config_override",
            "related_to": "n2",
            "payload": {"shell": {"assistant_timeout_s": 9}},
        },
        {"id": "n3", "parent": "n1", "role": "control", "content": "/shell add sh"},
        {
            "kind": "shell_scope_grant",
            "related_to": "n3",
            "payload": {"scope": "session", "action": "add", "grant": "sh"},
        },
        {"kind": "target_selection", "payload": {"action": "set", "target_id": "legacy"}},
    ]

    records = branch_policy_records(events, head_id="n2")

    assert records["visible"] == [events[2]]
    assert records["legacy_fallback"] == [events[5]]


def test_branch_policy_provenance_groups_visible_records_by_domain():
    events = [
        {"id": "n1", "role": "user", "content": "root"},
        {"id": "n2", "parent": "n1", "role": "control", "content": "/config load config.toml"},
        {
            "kind": "config_load_resolution",
            "related_to": "n2",
            "payload": {"delta": {"shell": {"assistant_timeout_s": 9}}},
        },
        {
            "kind": "config_override",
            "related_to": "n2",
            "payload": {"shell": {"assistant_timeout_s": 9}},
        },
        {"id": "n3", "parent": "n2", "role": "control", "content": "/shell add sh"},
        {
            "kind": "shell_scope_grant",
            "related_to": "n3",
            "payload": {"scope": "session", "action": "add", "grant": "sh"},
        },
    ]

    provenance = branch_policy_provenance(events, head_id="n3")

    assert provenance["head_id"] == "n3"
    assert provenance["domains"]["config"][0]["source_message_id"] == "n2"
    assert provenance["domains"]["shell_grants"][0]["payload"]["grant"] == "sh"
    assert provenance["legacy_fallback"] == []


def test_branch_policy_provenance_groups_policy_overrides_by_domain():
    events = [
        {"id": "n1", "role": "user", "content": "root"},
        {"id": "n2", "parent": "n1", "role": "control", "content": "/model select sonnet"},
        {"kind": "policy_override", "related_to": "n2", "payload": "bad"},
        {"kind": "policy_override", "related_to": 123, "payload": {}},
        {
            "kind": "policy_override",
            "related_to": "n2",
            "payload": {
                "key": "llm.target",
                "scope": "session",
                "action": "set",
                "value": "sonnet",
            },
        },
        {"id": "n3", "parent": "n2", "role": "control", "content": "/shell add pytest"},
        {
            "kind": "policy_override",
            "related_to": "n3",
            "payload": {
                "key": "shell.allowed",
                "scope": "session",
                "action": "add",
                "value": "pytest",
            },
        },
        {
            "id": "n4",
            "parent": "n3",
            "role": "control",
            "content": "/config set shell.assistant_timeout_s 15",
        },
        {
            "kind": "policy_override",
            "related_to": "n4",
            "payload": {
                "key": "shell.assistant_timeout_s",
                "scope": "session",
                "action": "set",
                "value": 15,
            },
        },
    ]

    provenance = branch_policy_provenance(events, head_id="n4")

    assert provenance["head_id"] == "n4"
    assert provenance["domains"]["target"][0]["payload"]["value"] == "sonnet"
    assert provenance["domains"]["target"][0]["source_message_id"] == "n2"
    assert provenance["domains"]["shell_grants"][0]["payload"]["value"] == "pytest"
    assert provenance["domains"]["shell_grants"][0]["source_message_id"] == "n3"
    assert provenance["domains"]["config"][0]["payload"]["value"] == 15
    assert provenance["domains"]["config"][0]["source_message_id"] == "n4"
    assert len(provenance["legacy_fallback"]) == 1
    assert provenance["legacy_fallback"][0]["related_to"] == 123


def test_read_logical_history_stitches_segments_and_hot_file(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n0","parent":null,"role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )
    hot_path.write_text(
        '{"id":"n1","parent":"n0","role":"assistant","content":"hot","metadata":{}}\n',
        encoding="utf-8",
    )

    assert read_logical_history(str(hot_path)) == [
        {"id": "n0", "parent": None, "role": "user", "content": "cold", "metadata": {}},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "hot", "metadata": {}},
    ]


def test_read_logical_history_elides_only_the_carried_prefix(tmp_path):
    from toas.graph_rotation_edges import seal_hot_journal

    hot_path = tmp_path / "events.jsonl"
    segments_dir = tmp_path / "segments"
    segments_dir.mkdir()
    old_root = {"id": "n1", "parent": None, "role": "user", "content": "old"}
    active_root = {**old_root, "content": "active"}
    policy = {"kind": "policy_override", "related_to": "n1", "payload": {"key": "llm.target"}}
    (segments_dir / "000001-events.jsonl").write_text(
        json.dumps(old_root) + "\n",
        encoding="utf-8",
    )
    prior = [active_root, policy, policy]
    hot_path.write_text("".join(json.dumps(record) + "\n" for record in prior), encoding="utf-8")

    assert (
        seal_hot_journal(str(hot_path), effective_limit_bytes=1, carryover_records=prior)
        is not None
    )
    with hot_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(policy) + "\n")

    assert read_logical_history(str(hot_path)) == [old_root, *prior, policy]


def test_selected_history_sources_defaults_to_hot_history(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"id":"h1","parent":null,"role":"user","content":"hot","metadata":{}}\n',
        encoding="utf-8",
    )

    assert selected_history_sources(str(hot_path), None) == [
        ("hot", [{"id": "h1", "parent": None, "role": "user", "content": "hot", "metadata": {}}])
    ]


def test_selected_history_sources_expands_segments_in_ordinal_order(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"s1","parent":null,"role":"user","content":"first","metadata":{}}\n',
        encoding="utf-8",
    )
    (segments_dir / "000002-events.jsonl").write_text(
        '{"id":"s2","parent":null,"role":"user","content":"second","metadata":{}}\n',
        encoding="utf-8",
    )

    sources = selected_history_sources(str(hot_path), ["segments"])

    assert [(source_id, events[0]["id"]) for source_id, events in sources] == [
        ("000001", "s1"),
        ("000002", "s2"),
    ]


def test_selected_history_sources_preserves_explicit_path_order(tmp_path):
    hot_path = tmp_path / "project" / ".toas" / "events.jsonl"
    other_path = tmp_path / "other" / ".toas" / "events.jsonl"
    other_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    other_path.write_text(
        '{"id":"o1","parent":null,"role":"user","content":"shared","metadata":{}}\n',
        encoding="utf-8",
    )
    hot_path.write_text(
        '{"id":"h1","parent":null,"role":"user","content":"shared","metadata":{}}\n',
        encoding="utf-8",
    )

    sources = selected_history_sources(str(hot_path), [str(other_path), str(hot_path)])
    stitch = selected_scope_lcp_stitch(sources)

    assert [events[0]["id"] for _, events in sources] == ["o1", "h1"]
    assert stitch.nodes[0].canonical == (str(other_path.resolve()), "o1")


@pytest.mark.parametrize("reserved", ["all", "local", "cold", "workspace"])
def test_selected_history_sources_rejects_reserved_future_aliases(tmp_path, reserved):
    hot_path = tmp_path / ".toas" / "events.jsonl"

    with pytest.raises(ValueError, match=f"reserved source selector {reserved!r}"):
        selected_history_sources(str(hot_path), [reserved])


def test_selected_history_sources_rejects_duplicate_expanded_paths(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"id":"h1","parent":null,"role":"user","content":"hot","metadata":{}}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate source path"):
        selected_history_sources(str(hot_path), ["hot", str(hot_path)])


def test_read_logical_history_reads_gzip_segments(tmp_path):
    import gzip

    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    with gzip.open(segments_dir / "000001-events.jsonl.gz", "wt", encoding="utf-8") as f:
        f.write('{"id":"n0","parent":null,"role":"user","content":"cold","metadata":{}}\n')

    assert read_logical_history(str(hot_path)) == [
        {"id": "n0", "parent": None, "role": "user", "content": "cold", "metadata": {}}
    ]


def test_read_logical_history_rejects_segment_gaps(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000002-events.jsonl").write_text(
        '{"id":"n0","parent":null,"role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="missing sealed segment ordinal 000001"):
        read_logical_history(str(hot_path))


def test_read_logical_history_rejects_duplicate_segment_ordinals(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n0","parent":null,"role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )
    (segments_dir / "000001-events.jsonl.gz").write_bytes(
        b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00"
    )

    with pytest.raises(ValueError, match="duplicate sealed segment ordinal 000001"):
        read_logical_history(str(hot_path))


def test_fsck_logical_history_accepts_valid_logical_history(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )
    hot_path.write_text(
        '{"id":"n2","parent":null,"role":"assistant","content":"hot","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report == HistoryIntegrityReport(issues=[])
    assert report.ok is True
    assert report.fatal_issues == []
    assert report.warning_issues == []


def test_fsck_logical_history_accepts_same_local_ids_across_sources(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold root","metadata":{}}\n',
        encoding="utf-8",
    )
    hot_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is True
    assert report.fatal_issues == []
    assert report.warning_issues == []


def test_fsck_logical_history_ignores_missing_hot_file_when_segments_exist(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is True
    assert report.issues == []


def test_fsck_logical_history_ignores_non_message_records(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        (
            '{"kind":"anchor","payload":{"offset":1,"node_id":"n1"}}\n'
            '{"id":"n1","parent":null,"role":"user","content":"ok","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is True
    assert report.issues == []


def test_fsck_logical_history_reports_invalid_segment_layout(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000002-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is False
    assert report.fatal_issues == [
        HistoryIntegrityIssue(
            code="invalid_segment_layout",
            severity="fatal",
            message=f"invalid segment layout for {hot_path}: missing sealed segment ordinal 000001",
            path=str(segments_dir),
            line=None,
            event_id=None,
        )
    ]


def test_fsck_logical_history_reports_duplicate_message_ids(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"first","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"child","metadata":{}}\n'
            '{"id":"n1","parent":"n2","role":"user","content":"duplicate","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is False
    assert [issue.code for issue in report.fatal_issues] == ["duplicate_message_id"]
    assert report.fatal_issues[0].event_id == "n1"
    assert report.fatal_issues[0].line == 3


def test_fsck_logical_history_reports_duplicate_siblings_with_actionable_hint(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"same","metadata":{}}\n'
            '{"id":"n2","parent":"n0","role":"user","content":"same","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is False
    assert [issue.code for issue in report.fatal_issues] == ["duplicate_sibling"]
    issue = report.fatal_issues[0]
    assert issue.event_id == "n2"
    assert issue.line == 2
    assert "'n1' (line 1) and 'n2' (line 2)" in issue.message
    assert "rotate to a fresh journal or repair" in issue.message


def test_fsck_logical_history_allows_distinct_parents_channels_and_legacy_n0_chain(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        (
            '{"id":"n0","parent":null,"role":"user","content":"same","metadata":{}}\n'
            '{"id":"n1","parent":"n0","role":"user","content":"same","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"user","content":"same","metadata":{}}\n'
            '{"id":"n3","parent":"n0","role":"user","content":"same","metadata":{"channel":"inline:1:help"}}\n'
            '{"id":"n4","parent":"n0","role":"user","content":"same","metadata":{"channel":"inline:2:help"}}\n'
        ),
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is True
    assert report.issues == []


def test_ensure_message_graph_integrity_refuses_duplicate_siblings():
    from toas.graph import JournalIntegrityError, ensure_message_graph_integrity

    events = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "same"},
        {"id": "n2", "parent": "n0", "role": "user", "content": "same"},
    ]
    with pytest.raises(
        JournalIntegrityError, match=r"duplicate_sibling.*'n1' and 'n2'.*rotate.*repair"
    ):
        ensure_message_graph_integrity(events, source=".toas/events.jsonl")


def test_fsck_logical_history_reports_missing_parent(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"id":"n2","parent":"n1","role":"assistant","content":"orphan","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is False
    assert report.fatal_issues == [
        HistoryIntegrityIssue(
            code="missing_parent",
            severity="fatal",
            message="message id 'n2' references missing parent 'n1'",
            path=str(hot_path),
            line=1,
            event_id="n2",
        )
    ]


def test_fsck_logical_history_allows_virtual_root_sentinel_parent(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"id":"n1","parent":"n0","role":"user","content":"fresh root","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is True
    assert report.fatal_issues == []


def test_fsck_logical_history_reports_malformed_message_shape(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"id":"n1","parent":null,"role":"user","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.ok is False
    assert report.fatal_issues == [
        HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message="message id 'n1' is missing string content",
            path=str(hot_path),
            line=1,
            event_id="n1",
        )
    ]


def test_fsck_logical_history_reports_missing_message_id(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"parent":null,"role":"user","content":"missing id","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.fatal_issues == [
        HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message="message event is missing a non-empty string id",
            path=str(hot_path),
            line=1,
            event_id=None,
        )
    ]


def test_fsck_logical_history_reports_missing_role(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"id":"n1","parent":null,"content":"missing role","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.fatal_issues == [
        HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message="message id 'n1' is missing a non-empty string role",
            path=str(hot_path),
            line=1,
            event_id="n1",
        )
    ]


def test_fsck_logical_history_reports_non_string_parent(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"id":"n1","parent":7,"role":"user","content":"bad parent","metadata":{}}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.fatal_issues == [
        HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message="message id 'n1' has non-string parent",
            path=str(hot_path),
            line=1,
            event_id="n1",
        )
    ]


def test_fsck_logical_history_reports_non_mapping_metadata(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True, exist_ok=True)
    hot_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"bad metadata","metadata":[]}\n',
        encoding="utf-8",
    )

    report = fsck_logical_history(str(hot_path))

    assert report.fatal_issues == [
        HistoryIntegrityIssue(
            code="malformed_message_shape",
            severity="fatal",
            message="message id 'n1' has non-mapping metadata",
            path=str(hot_path),
            line=1,
            event_id="n1",
        )
    ]


def test_read_logical_history_ignores_non_segment_files(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "notes.txt").write_text("ignored\n", encoding="utf-8")

    assert read_logical_history(str(hot_path)) == []


def test_read_logical_history_returns_empty_when_segments_dir_has_no_matching_ordinals(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = hot_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "events.jsonl").write_text("ignored\n", encoding="utf-8")

    assert read_logical_history(str(hot_path)) == []


def test_graph_facade_exposes_logical_index_lookup_helpers(tmp_path):
    hot_path = tmp_path / ".toas" / "events.jsonl"
    hot_path.parent.mkdir(parents=True)
    hot_path.write_text(
        '{"id":"n1","parent":"n0","role":"user","content":"hot","metadata":{}}\n',
        encoding="utf-8",
    )

    records = read_logical_index(str(hot_path))
    by_position = seek_logical_index_by_position(str(hot_path), 0)
    by_id = find_logical_index_by_id(str(hot_path), "n1")
    by_id_matches = find_logical_indexes_by_id(str(hot_path), "n1")
    rebuilt_paths = rebuild_logical_index(str(hot_path))

    assert [record.message_id for record in records] == ["n1"]
    assert by_position is not None
    assert by_position.message_id == "n1"
    assert by_id is not None
    assert by_id.logical_position == 0
    assert by_id_matches == [by_id]
    assert rebuilt_paths == [str(hot_path.with_suffix(".idx"))]


def test_append_nodes_writes_jsonl_and_read_log_round_trips(tmp_path):
    path = tmp_path / "events.jsonl"
    nodes = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]

    append_nodes(str(path), nodes)

    assert read_log(str(path)) == nodes


def test_append_nodes_preserves_existing_history(tmp_path):
    path = tmp_path / "events.jsonl"

    append_nodes(str(path), [{"role": "user", "content": "hello"}])
    append_nodes(str(path), [{"role": "assistant", "content": "hi"}])

    assert read_log(str(path)) == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]


def test_append_nodes_preserves_graph_message_entries(tmp_path):
    path = tmp_path / "events.jsonl"
    events = [
        {
            "id": "n1",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n1",
            "role": "assistant",
            "content": "hi",
            "metadata": {},
        },
    ]

    append_nodes(str(path), events)

    assert read_log(str(path)) == events


def test_write_message_events_adds_utc_epoch_timestamp(tmp_path):
    path = tmp_path / "events.jsonl"

    materialized = write_message_events(
        str(path),
        [{"role": "user", "content": "hello"}],
        timestamp_fn=lambda: 1_782_345_600,
    )

    assert materialized[0]["timestamp"] == 1_782_345_600
    assert isinstance(materialized[0]["timestamp"], int)


def test_write_message_events_preserves_explicit_timestamp(tmp_path):
    path = tmp_path / "events.jsonl"

    materialized = write_message_events(
        str(path),
        [{"role": "user", "content": "hello", "timestamp": 123}],
        timestamp_fn=lambda: 456,
    )

    assert materialized[0]["timestamp"] == 123


def test_write_toas_provenance_record_appends_compact_writer_boundary(tmp_path):
    path = tmp_path / "events.jsonl"

    record = write_toas_provenance_record(str(path), timestamp=123, git_sha="abc123")

    assert record == {
        "kind": "toas_provenance",
        "payload": {
            "timestamp": 123,
            "writer": "toas",
            "event_schema": 1,
            "git_sha": "abc123",
        },
    }
    assert read_log(str(path)) == [record]


def test_toas_provenance_payload_omits_missing_git_sha():
    assert toas_provenance_payload(timestamp=123, git_sha=None) == {
        "timestamp": 123,
        "writer": "toas",
        "event_schema": 1,
    }


def test_toas_git_sha_returns_trimmed_short_sha(monkeypatch, tmp_path):
    seen = {}

    def fake_run(argv, *, cwd, check, capture_output, text):
        seen["argv"] = argv
        seen["cwd"] = cwd
        seen["check"] = check
        seen["capture_output"] = capture_output
        seen["text"] = text
        return subprocess.CompletedProcess(argv, 0, stdout="abc123\n")

    monkeypatch.setattr(graph_mod.subprocess, "run", fake_run)

    assert graph_mod._toas_git_sha(tmp_path) == "abc123"
    assert seen == {
        "argv": ["git", "rev-parse", "--short", "HEAD"],
        "cwd": tmp_path,
        "check": True,
        "capture_output": True,
        "text": True,
    }


def test_toas_git_sha_returns_none_on_subprocess_failure(monkeypatch):
    monkeypatch.setattr(
        graph_mod.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.CalledProcessError(1, ["git"])),
    )

    assert graph_mod._toas_git_sha() is None


def test_toas_git_sha_returns_none_for_blank_stdout(monkeypatch):
    monkeypatch.setattr(
        graph_mod.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, stdout=" \n"),
    )

    assert graph_mod._toas_git_sha() is None


def test_message_view_projects_message_events_to_step_shape():
    events = [
        {
            "id": "n1",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {"kind": "message"},
        },
        {"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}},
        {
            "id": "n2",
            "parent": "n1",
            "role": "assistant",
            "content": "hi",
            "metadata": {"kind": "message"},
        },
    ]

    assert message_view(events) == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]


def test_message_view_uses_selected_head_lineage():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "root",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "main",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n0",
            "role": "assistant",
            "content": "branch",
            "metadata": {},
        },
    ]

    assert message_view(events, head_id="n2") == [
        {"role": "user", "content": "root"},
        {"role": "assistant", "content": "branch"},
    ]


def test_write_message_events_defaults_to_message_event_space(tmp_path):
    path = tmp_path / "events.jsonl"

    write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ],
        timestamp_fn=lambda: 123,
    )

    first_id = message_id_for(parent="n0", role="user", content="hello")
    second_id = message_id_for(parent=first_id, role="assistant", content="hi")
    assert read_log(str(path)) == [
        {
            "id": first_id,
            "parent": "n0",
            "role": "user",
            "content": "hello",
            "metadata": {},
            "timestamp": 123,
        },
        {
            "id": second_id,
            "parent": first_id,
            "role": "assistant",
            "content": "hi",
            "metadata": {},
            "timestamp": 123,
        },
    ]


def test_write_message_events_ignores_non_message_records_for_default_parentage(tmp_path):
    path = tmp_path / "events.jsonl"
    append_nodes(
        str(path),
        [
            {
                "id": "n0",
                "parent": None,
                "role": "user",
                "content": "hello",
                "metadata": {},
            },
            {"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}},
        ],
    )

    write_message_events(
        str(path),
        [{"role": "assistant", "content": "hi"}],
        timestamp_fn=lambda: 123,
    )

    reply_id = message_id_for(parent="n0", role="assistant", content="hi")
    assert read_log(str(path)) == [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {},
        },
        {"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}},
        {
            "id": reply_id,
            "parent": "n0",
            "role": "assistant",
            "content": "hi",
            "metadata": {},
            "timestamp": 123,
        },
    ]


def test_write_message_events_allows_explicit_parent_override_for_branching(tmp_path):
    path = tmp_path / "events.jsonl"
    append_nodes(
        str(path),
        [
            {
                "id": "n0",
                "parent": None,
                "role": "user",
                "content": "hello",
                "metadata": {},
            },
            {
                "id": "n1",
                "parent": "n0",
                "role": "assistant",
                "content": "hi",
                "metadata": {},
            },
        ],
    )

    write_message_events(
        str(path),
        [
            {
                "role": "assistant",
                "content": "alternate",
                "parent": "n0",
            }
        ],
        timestamp_fn=lambda: 123,
    )

    assert read_log(str(path))[-1] == {
        "id": message_id_for(parent="n0", role="assistant", content="alternate"),
        "parent": "n0",
        "role": "assistant",
        "content": "alternate",
        "metadata": {},
        "timestamp": 123,
    }


def test_bind_parent_id_defaults_to_selected_head_lineage_tip():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "root",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "main",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n0",
            "role": "assistant",
            "content": "branch",
            "metadata": {},
        },
    ]

    assert bind_parent_id(events, None, head_id="n2") == "n2"


def test_bind_parent_id_uses_bind_index_within_selected_head_lineage():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "root",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "main",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n0",
            "role": "assistant",
            "content": "branch",
            "metadata": {},
        },
        {
            "id": "n3",
            "parent": "n2",
            "role": "user",
            "content": "followup",
            "metadata": {},
        },
    ]

    assert bind_parent_id(events, 1, head_id="n3") == "n0"


def test_bind_parent_id_returns_none_for_non_positive_or_out_of_range_bind_index():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "root",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "reply",
            "metadata": {},
        },
    ]

    assert bind_parent_id(events, 0) == "n0"
    assert bind_parent_id(events, -1) == "n0"
    assert bind_parent_id(events, 99) is None


def test_bind_parent_id_uses_virtual_root_sentinel_for_new_log_root():
    events = [
        {
            "id": "n1",
            "parent": "n0",
            "role": "user",
            "content": "root",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n1",
            "role": "assistant",
            "content": "reply",
            "metadata": {},
        },
    ]

    assert bind_parent_id([], None) is None
    assert bind_parent_id([], 0) is None
    assert bind_parent_id(events, 0) == "n0"
    assert bind_parent_id(events, None) == "n2"


def test_message_view_and_lineage_ignore_non_message_shaped_records():
    events = [
        {"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}},
        {"id": "n0", "role": "user", "content": "ok", "metadata": {}},
        {"id": "x0", "role": "assistant"},
    ]

    assert message_view(events) == [{"role": "user", "content": "ok"}]
    assert message_lineage(events) == [
        {"id": "n0", "role": "user", "content": "ok", "metadata": {}}
    ]


def test_write_policy_override_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_policy_override_record(
        str(path), key="shell.allowed", scope="session", action="add", value="cmd.run"
    )

    assert read_log(str(path)) == [
        {
            "kind": "policy_override",
            "payload": {
                "key": "shell.allowed",
                "scope": "session",
                "action": "add",
                "value": "cmd.run",
            },
        },
    ]


def test_active_shell_scope_grants_accumulates_add_remove_and_reset():
    events = [
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "add", "grant": "clear-me"},
        },
        {"kind": "shell_scope_grant", "payload": {"scope": "session", "action": "reset"}},
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "add", "grant": "a"},
        },
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "remove", "grant": "a"},
        },
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "add", "grant": "b"},
        },
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "unset", "grant": "c"},
        },
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "workspace", "action": "add", "grant": "w1"},
        },
        {"kind": "shell_scope_grant", "payload": {"scope": "workspace", "action": "reset"}},
    ]

    state = active_shell_scope_grants(events)
    assert state["session"]["added"] == {"b"}
    assert state["session"]["removed"] == {"a", "c"}
    assert state["workspace"]["added"] == set()
    assert state["workspace"]["removed"] == set()


def test_active_shell_scope_grants_ignores_invalid_payload_shape():
    events = [
        {"kind": "shell_scope_grant", "payload": None},
        {"kind": "shell_scope_grant", "payload": {"scope": "nope", "action": "add", "grant": "x"}},
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": None, "grant": "x"},
        },
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "add", "grant": ""},
        },
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "unknown", "grant": "x"},
        },
    ]

    state = active_shell_scope_grants(events)
    assert state["session"]["added"] == set()
    assert state["session"]["removed"] == set()


def test_write_command_context_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_command_context_record(str(path), cwd="/tmp/work", previous_cwd="/tmp/old")

    assert read_log(str(path)) == [
        {"kind": "command_context", "payload": {"cwd": "/tmp/work", "previous_cwd": "/tmp/old"}},
    ]


def test_active_command_context_uses_latest_record(tmp_path):
    path = tmp_path / "events.jsonl"
    append_nodes(
        str(path),
        [
            {"kind": "command_context", "payload": {"cwd": "/tmp/one"}},
            {"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}},
            {"kind": "command_context", "payload": {"cwd": "/tmp/two", "previous_cwd": "/tmp/one"}},
        ],
    )

    assert active_command_context(read_log(str(path))) == ("/tmp/two", "/tmp/one")


def test_write_workspace_scope_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_workspace_scope_record(str(path), mode="strict", roots=["/tmp/work"])

    assert read_log(str(path)) == [
        {"kind": "workspace_scope", "payload": {"mode": "strict", "roots": ["/tmp/work"]}},
    ]


def test_active_workspace_scope_uses_latest_record(tmp_path):
    path = tmp_path / "events.jsonl"
    append_nodes(
        str(path),
        [
            {"kind": "workspace_scope", "payload": {"mode": "strict", "roots": ["/tmp/one"]}},
            {"kind": "workspace_scope", "payload": {"mode": "unbounded", "roots": ["/tmp/two"]}},
        ],
    )

    assert active_workspace_scope(read_log(str(path))) == (
        "unbounded",
        [str(Path("/tmp/two").resolve())],
    )


def test_write_anchor_record_appends_non_message_control_entry(tmp_path):
    path = tmp_path / "events.jsonl"

    write_anchor_record(str(path), offset=12, node_id="n3")

    assert read_log(str(path)) == [
        {"kind": "anchor", "payload": {"offset": 12, "node_id": "n3"}},
    ]


def test_ensure_anchor_record_skips_duplicate_latest_anchor(tmp_path):
    path = tmp_path / "events.jsonl"
    append_nodes(
        str(path),
        [{"kind": "anchor", "payload": {"offset": 12, "node_id": "n3"}}],
    )

    assert ensure_anchor_record(str(path), offset=12, node_id="n3") is None
    assert read_log(str(path)) == [
        {"kind": "anchor", "payload": {"offset": 12, "node_id": "n3"}},
    ]


def test_ensure_anchor_record_appends_when_latest_anchor_differs(tmp_path):
    path = tmp_path / "events.jsonl"
    append_nodes(
        str(path),
        [{"kind": "anchor", "payload": {"offset": 5, "node_id": "n1"}}],
    )

    ensure_anchor_record(str(path), offset=12, node_id="n3")

    assert read_log(str(path)) == [
        {"kind": "anchor", "payload": {"offset": 5, "node_id": "n1"}},
        {"kind": "anchor", "payload": {"offset": 12, "node_id": "n3"}},
    ]


def test_ensure_anchor_record_skips_non_anchor_tail_before_finding_anchor(tmp_path):
    # When the newest events are non-anchor records, the scan must continue past
    # them to reach the latest anchor for the duplicate check.
    path = tmp_path / "events.jsonl"
    append_nodes(
        str(path),
        [
            {"kind": "anchor", "payload": {"offset": 12, "node_id": "n3"}},
            {"id": "n4", "parent": "n3", "role": "user", "content": "more", "metadata": {}},
        ],
    )

    assert ensure_anchor_record(str(path), offset=12, node_id="n3") is None
    assert read_log(str(path)) == [
        {"kind": "anchor", "payload": {"offset": 12, "node_id": "n3"}},
        {"id": "n4", "parent": "n3", "role": "user", "content": "more", "metadata": {}},
    ]


def test_alignment_anchor_index_uses_matching_anchor_prefix():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "hi",
            "metadata": {},
        },
        {"kind": "anchor", "payload": {"offset": 43, "node_id": "n1"}},
    ]

    transcript = "## TOAS:USER\n\nhello\n\n## TOAS:ASSISTANT\n\nhi\n\n## TOAS:USER\n\nnext\n"

    assert alignment_anchor_index(events, transcript) == 2


def test_alignment_anchor_index_ignores_stale_anchor_and_falls_back():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {},
        },
        {"kind": "anchor", "payload": {"offset": 999, "node_id": "n0"}},
    ]

    transcript = "## TOAS:USER\n\nhello\n"

    assert alignment_anchor_index(events, transcript) == 0


def test_write_tool_request_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_tool_request_record(
        str(path),
        message_id="n4",
        plan=[{"tool_name": "echo", "args": {"text": "hi"}}],
    )

    assert read_log(str(path)) == [
        {
            "kind": "tool_request",
            "related_to": "n4",
            "payload": [{"tool_name": "echo", "args": {"text": "hi"}}],
        }
    ]


def test_write_tool_result_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_tool_result_record(
        str(path),
        message_id="n4",
        payload={"tool_name": "echo", "ok": True, "summary": "hi", "text": "hi"},
    )

    assert read_log(str(path)) == [
        {
            "kind": "tool_result",
            "related_to": "n4",
            "payload": {"tool_name": "echo", "ok": True, "summary": "hi", "text": "hi"},
        }
    ]


def test_write_command_request_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_command_request_record(
        str(path),
        command="pwd",
        args=[],
        related_to="n4",
        target_head_id="n2",
    )

    assert read_log(str(path)) == [
        {
            "kind": "command_request",
            "related_to": "n4",
            "payload": {"id": "c0", "command": "pwd", "args": [], "target_head_id": "n2"},
        }
    ]


def test_write_command_result_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"
    spill_telemetry = [{"schema": "spill_observation.v0", "coverage": "complete", "outputs": []}]

    write_command_result_record(
        str(path),
        request_id="c4",
        ok=True,
        content="/tmp",
        context_update={"cwd": "/tmp"},
        spill_telemetry=spill_telemetry,
    )

    assert read_log(str(path)) == [
        {
            "kind": "command_result",
            "related_to": "c4",
            "payload": {"ok": True, "content": "/tmp", "context_update": {"cwd": "/tmp"}},
            "spill_telemetry": spill_telemetry,
        }
    ]


def test_write_execution_queue_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_execution_queue_record(
        str(path),
        queue_id="q1",
        status="blocked",
        payload={"next_index": 2, "plan": [{"tool_name": "echo", "args": {"text": "x"}}]},
    )

    assert read_log(str(path)) == [
        {
            "kind": "execution_queue",
            "payload": {
                "id": "q1",
                "status": "blocked",
                "next_index": 2,
                "plan": [{"tool_name": "echo", "args": {"text": "x"}}],
            },
        }
    ]


def test_write_lens_artifact_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_lens_artifact_record(
        str(path),
        action="set",
        title="repo-state",
        distillation="tests green",
        source_pointers=["n1"],
        use_when="planning",
    )

    assert read_log(str(path)) == [
        {
            "kind": "lens_artifact",
            "payload": {
                "action": "set",
                "title": "repo-state",
                "distillation": "tests green",
                "source_pointers": ["n1"],
                "use_when": "planning",
            },
        }
    ]


def test_write_llm_call_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_llm_call_record(
        str(path),
        request_messages=[{"role": "user", "content": "hello"}],
        requested_model="qwen3.5-35b-a3b",
        response_model="Qwen3.5-35B-A3B-UD-Q8_K_XL.gguf",
        response_content="hi",
        reasoning_content="hidden reasoning",
    )

    assert read_log(str(path)) == [
        {
            "kind": "llm_call",
            "payload": {
                "trace_mode": "minimal",
                "input_count": 1,
                "requested_model": "qwen3.5-35b-a3b",
                "response_model": "Qwen3.5-35B-A3B-UD-Q8_K_XL.gguf",
                "response": {"content": "hi", "has_reasoning_blocks": False},
                "response_has_reasoning_content": True,
            },
        }
    ]


def test_write_llm_call_record_records_nonstandard_content_origin(tmp_path):
    path = tmp_path / "events.jsonl"

    write_llm_call_record(
        str(path),
        request_messages=[{"role": "user", "content": "hello"}],
        requested_model="qwen3.5-35b-a3b",
        response_content="answer\n",
        content_origin="assistant_turn_overrun",
    )

    assert read_log(str(path))[0]["payload"]["response_content_origin"] == "assistant_turn_overrun"


def test_write_llm_call_record_in_full_mode_includes_messages_and_reasoning(tmp_path):
    path = tmp_path / "events.jsonl"

    write_llm_call_record(
        str(path),
        request_messages=[{"role": "user", "content": "hello"}],
        requested_model="qwen3.5-35b-a3b",
        response_model="Qwen3.5-35B-A3B-UD-Q8_K_XL.gguf",
        response_content="<think>private</think>\nhi",
        reasoning_content="hidden reasoning",
        trace_mode="full",
    )

    assert read_log(str(path)) == [
        {
            "kind": "llm_call",
            "payload": {
                "trace_mode": "full",
                "input_count": 1,
                "requested_model": "qwen3.5-35b-a3b",
                "response_model": "Qwen3.5-35B-A3B-UD-Q8_K_XL.gguf",
                "messages": [{"role": "user", "content": "hello"}],
                "response": {
                    "content": "<think>private</think>\nhi",
                    "reasoning_content": "hidden reasoning",
                    "has_reasoning_blocks": True,
                },
                "response_has_reasoning_content": True,
            },
        }
    ]


def test_project_transcript_rebuilds_message_blocks_from_tip_lineage():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {},
        },
        {"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}},
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "hi",
            "metadata": {},
        },
    ]

    assert project_transcript(events) == "## TOAS:USER\n\nhello\n\n## TOAS:ASSISTANT\n\nhi\n"


def test_project_transcript_resolves_selectors_by_handle_and_prefix():
    events = [
        {
            "id": "evt_01j7b2",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {"marker": "## TOAS:USER [alpha]"},
        },
        {
            "id": "evt_02k8c3",
            "parent": "evt_01j7b2",
            "role": "assistant",
            "content": "hi",
            "metadata": {"turn_id": "bravo"},
        },
        {
            "id": "evt_02k8_res",
            "parent": "evt_02k8c3",
            "role": "user",
            "content": "## RESULT [bravo.p1.o1]\noutput",
            "metadata": {},
        },
        {
            "id": "evt_03m9d4",
            "parent": "evt_02k8_res",
            "role": "user",
            "content": "more",
            "metadata": {},
        },
    ]

    # Resolve by metadata marker turn_id
    trans_alpha = project_transcript(events, head_id="alpha")
    assert trans_alpha == "## TOAS:USER [alpha]\n\nhello\n"

    # Resolve by metadata turn_id
    trans_bravo = project_transcript(events, head_id="bravo")
    assert "hello" in trans_bravo and "hi" in trans_bravo and "more" not in trans_bravo

    # Resolve by prefix match (unambiguous) and reject ambiguous prefix
    trans_prefix = project_transcript(events, head_id="evt_02k8c")
    assert "hello" in trans_prefix and "hi" in trans_prefix and "more" not in trans_prefix
    with pytest.raises(ValueError, match="ambiguous message id prefix"):
        project_transcript(events, head_id="evt_02k8")

    # Resolve by phonetic handle fallback (third turn is index 2 -> charlie)
    trans_charlie = project_transcript(events, head_id="charlie")
    assert "more" in trans_charlie

    # Non-existent head_id returns empty transcript
    assert project_transcript(events, head_id="nonexistent") == ""


def test_list_heads_returns_terminal_message_events():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "root",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "main",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n0",
            "role": "assistant",
            "content": "branch",
            "metadata": {},
        },
        {
            "id": "n3",
            "parent": "n2",
            "role": "user",
            "content": "followup",
            "metadata": {},
        },
        {"kind": "anchor", "payload": {"offset": 2, "node_id": "n1"}},
    ]

    assert list_heads(events) == [
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "main", "metadata": {}},
        {"id": "n3", "parent": "n2", "role": "user", "content": "followup", "metadata": {}},
    ]


def test_project_transcript_can_target_explicit_head():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "main",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n0",
            "role": "assistant",
            "content": "branch",
            "metadata": {},
        },
    ]

    assert project_transcript(events, head_id="n2") == (
        "## TOAS:USER\n\nhello\n\n## TOAS:ASSISTANT\n\nbranch\n"
    )


def test_project_transcript_ignores_non_message_records():
    events = [
        {"kind": "anchor", "payload": {"offset": 0, "node_id": "n0"}},
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "metadata": {},
        },
        {"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}},
    ]

    assert project_transcript(events) == "## TOAS:USER\n\nhello\n"


def test_project_llm_input_concatenates_adjacent_user_messages():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "part one",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "user",
            "content": "part two",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n1",
            "role": "assistant",
            "content": "answer",
            "metadata": {},
        },
    ]

    assert project_llm_input(events) == [
        {"role": "user", "content": "part one\n\npart two"},
        {"role": "assistant", "content": "answer"},
    ]


def test_project_llm_input_can_target_branch_head():
    events = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "root",
            "metadata": {},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "main",
            "metadata": {},
        },
        {
            "id": "n2",
            "parent": "n0",
            "role": "assistant",
            "content": "branch",
            "metadata": {},
        },
        {
            "id": "n3",
            "parent": "n2",
            "role": "user",
            "content": "followup",
            "metadata": {},
        },
    ]

    assert project_llm_input(events, head_id="n3") == [
        {"role": "user", "content": "root"},
        {"role": "assistant", "content": "branch"},
        {"role": "user", "content": "followup"},
    ]


def test_project_llm_input_from_messages_concatenates_adjacent_users():
    messages = [
        {"role": "user", "content": "part one"},
        {"role": "user", "content": "part two"},
        {"role": "assistant", "content": "answer"},
    ]

    assert project_llm_input_from_messages(messages) == [
        {"role": "user", "content": "part one\n\npart two"},
        {"role": "assistant", "content": "answer"},
    ]


def test_project_llm_input_from_messages_strips_assistant_reasoning_blocks():
    messages = [
        {"role": "user", "content": "question"},
        {"role": "assistant", "content": "<think>private</think>\nanswer"},
    ]

    assert project_llm_input_from_messages(messages) == [
        {"role": "user", "content": "question"},
        {"role": "assistant", "content": "answer"},
    ]


def test_project_llm_input_from_messages_drops_empty_reasoning_only_assistant_message():
    messages = [
        {"role": "user", "content": "question"},
        {"role": "assistant", "content": "<think>private</think>"},
    ]

    assert project_llm_input_from_messages(messages) == [
        {"role": "user", "content": "question"},
    ]


def test_project_llm_input_from_messages_excludes_control_lane():
    messages = [
        {"role": "user", "content": "part one"},
        {"role": "control", "content": "/help tools"},
        {"role": "user", "content": "part two"},
    ]

    assert project_llm_input_from_messages(messages) == [
        {"role": "user", "content": "part one\n\npart two"},
    ]


def test_summarize_event_formats_message_and_control_records():
    assert (
        summarize_event({"id": "n1", "role": "assistant", "content": "hello\nrest", "metadata": {}})
        == "n1 assistant: hello"
    )
    assert (
        summarize_event({"kind": "anchor", "payload": {"offset": 2, "node_id": "n1"}})
        == "anchor node_id=n1 offset=2"
    )
    assert (
        summarize_event({"kind": "tool_result", "related_to": "n1", "payload": {"ok": True}})
        == "tool_result related_to=n1 ok"
    )
    assert (
        summarize_event({"kind": "llm_call", "payload": {"model": "qwen", "error": "nope"}})
        == "llm_call model=qwen error"
    )
    assert (
        summarize_event({"kind": "run", "payload": {"run_id": "r123", "status": "started"}})
        == "run id=r123 status=started"
    )
    assert (
        summarize_event({"kind": "execution_queue", "payload": {"id": "q1", "status": "blocked"}})
        == "execution_queue id=q1 status=blocked"
    )
    assert (
        summarize_event(
            {"kind": "lens_artifact", "payload": {"action": "set", "title": "repo-state"}}
        )
        == "lens_artifact action=set title=repo-state"
    )
    assert (
        summarize_event(
            {
                "kind": "intent",
                "payload": {"intent_id": "i1", "status": "active", "title": "stabilize 462"},
            }
        )
        == "intent id=i1 status=active title=stabilize 462"
    )


def test_coordination_state_is_append_only_and_latest_per_subject(tmp_path):
    path = tmp_path / "events.jsonl"
    first = {
        "id": "cs-1",
        "procedure_id": "repair",
        "step_id": "verify",
        "subject_surface_id": "docs",
        "status": "in_progress",
        "summary": "checking",
    }
    write_coordination_state_record(str(path), payload=first)
    write_coordination_state_record(
        str(path),
        payload={
            **first,
            "id": "cs-2",
            "status": "reached_barrier",
            "summary": "green",
            "evidence_refs": ["n1"],
            "supersedes": "cs-1",
        },
    )
    events = read_log(str(path))
    assert [event["payload"]["id"] for event in events] == ["cs-1", "cs-2"]
    assert latest_coordination_states(events)[0]["payload"]["id"] == "cs-2"


@pytest.mark.parametrize(
    "payload",
    [
        {
            "id": "cs-1",
            "procedure_id": "p",
            "step_id": "s",
            "subject_surface_id": "x",
            "status": "reached_barrier",
            "summary": "done",
        },
        {
            "id": "cs-1",
            "procedure_id": "p",
            "step_id": "s",
            "subject_surface_id": "x",
            "status": "blocked",
            "summary": "wait",
        },
        {
            "id": "cs-1",
            "procedure_id": "p",
            "step_id": "s",
            "subject_surface_id": "x",
            "status": "off_track",
            "summary": "bad",
        },
        {
            "id": "cs-1",
            "procedure_id": "p",
            "step_id": "s",
            "subject_surface_id": "x",
            "status": "off_track",
            "summary": "bad",
            "exception_reason": "mismatch",
            "cohort_key": "clean",
        },
    ],
)
def test_coordination_state_rejects_invalid_status_evidence(tmp_path, payload):
    with pytest.raises(ValueError, match="invalid coordination state"):
        write_coordination_state_record(str(tmp_path / "events.jsonl"), payload=payload)


def test_coordination_state_filters_malformed_records_and_summarizes():
    valid = {
        "id": "cs-1",
        "procedure_id": "p",
        "step_id": "s",
        "subject_surface_id": "x",
        "status": "in_progress",
        "summary": "ok",
    }
    events = [
        {"kind": "anchor", "payload": {}},
        {"kind": "coordination_state", "payload": None},
        {"kind": "coordination_state", "payload": {}},
        {"kind": "coordination_state", "payload": {**valid, "status": "unknown"}},
        {"kind": "coordination_state", "payload": valid},
    ]
    assert coordination_state_records(events) == [events[-1]]
    assert summarize_event(events[-1]) == "coordination_state id=cs-1 p/s x [in_progress]"


def test_summarize_event_includes_message_intent_and_queue_handles_from_metadata():
    assert (
        summarize_event(
            {
                "id": "n9",
                "role": "result",
                "content": "replay queue blocked\nmore",
                "metadata": {
                    "intent_execution": {
                        "id": "d2",
                        "kind": "plan",
                        "order": 2,
                        "total": 3,
                        "arbitration": "in_order",
                    },
                    "queue_update": {"id": "q7", "status": "blocked"},
                },
            }
        )
        == "n9 result: replay queue blocked [intent:d2 queue:q7]"
    )


def test_write_config_override_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_config_override_record(str(path), {"extraction": {"yaml_position": "any"}})

    assert read_log(str(path)) == [
        {"kind": "config_override", "payload": {"extraction": {"yaml_position": "any"}}},
    ]


def test_write_config_load_resolution_record_links_its_source_message(tmp_path):
    path = tmp_path / "events.jsonl"
    payload = {
        "path": "/workspace/alt.toml",
        "input_digest": "a" * 64,
        "delta": {"generation": {"max_retries": 3}},
        "reconstitution_eligible": True,
    }

    write_config_load_resolution_record(str(path), payload, source_message_id="n1")

    assert read_log(str(path)) == [
        {"kind": "config_load_resolution", "payload": payload, "related_to": "n1"},
    ]


def test_active_config_overrides_empty(tmp_path):
    path = tmp_path / "events.jsonl"
    assert active_config_overrides(read_log(str(path))) == {}


def test_active_config_overrides_accumulates(tmp_path):
    path = tmp_path / "events.jsonl"
    write_config_override_record(str(path), {"extraction": {"yaml_position": "any"}})
    write_config_override_record(str(path), {"extraction": {"user_shell": False}})

    result = active_config_overrides(read_log(str(path)))

    assert result == {"extraction": {"yaml_position": "any", "user_shell": False}}


def test_active_config_overrides_later_record_wins(tmp_path):
    path = tmp_path / "events.jsonl"
    write_config_override_record(str(path), {"extraction": {"yaml_position": "any"}})
    write_config_override_record(str(path), {"extraction": {"yaml_position": "tail"}})

    result = active_config_overrides(read_log(str(path)))

    assert result == {"extraction": {"yaml_position": "tail"}}


def test_active_config_overrides_ignores_other_record_kinds(tmp_path):
    path = tmp_path / "events.jsonl"
    append_nodes(str(path), [{"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}}])
    write_config_override_record(str(path), {"extraction": {"user_shell": False}})

    result = active_config_overrides(read_log(str(path)))

    assert result == {"extraction": {"user_shell": False}}


def test_active_config_overrides_unset_removes_key(tmp_path):
    path = tmp_path / "events.jsonl"
    write_config_override_record(
        str(path), {"generation": {"thinking_mode": "enabled", "max_retries": 2}}
    )
    write_config_override_record(str(path), {"__op__": "unset", "key": "generation.max_retries"})
    result = active_config_overrides(read_log(str(path)))
    assert result == {"generation": {"thinking_mode": "enabled"}}


def test_active_config_overrides_restore_clears_all(tmp_path):
    path = tmp_path / "events.jsonl"
    write_config_override_record(str(path), {"generation": {"thinking_mode": "enabled"}})
    write_config_override_record(str(path), {"__op__": "restore"})
    result = active_config_overrides(read_log(str(path)))
    assert result == {}


def test_active_policy_state_facade_branch_isolation():
    events = [
        {"id": "n1", "role": "user", "content": "hi", "parent": None},
        {"id": "n2", "role": "user", "content": "branch 2", "parent": "n1"},
        {
            "kind": "policy_override",
            "related_to": "n2",
            "payload": {"key": "k", "scope": "session", "action": "set", "value": "v2"},
        },
        {"id": "n3", "role": "user", "content": "branch 3", "parent": "n1"},
        {
            "kind": "policy_override",
            "related_to": "n3",
            "payload": {"key": "k", "scope": "session", "action": "set", "value": "v3"},
        },
    ]
    assert active_policy_state(events, head_id="n2")["effective"]["k"] == "v2"
    assert active_policy_state(events, head_id="n3")["effective"]["k"] == "v3"
    assert active_config_overrides(events, head_id="n2") == {"k": "v2"}
    assert active_config_overrides(events, head_id="n3") == {"k": "v3"}


def test_write_surface_bind_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"
    write_surface_bind_record(
        str(path), surface_id="docs", transcript_path=".toas/session-docs.md", reason="seed"
    )
    assert read_log(str(path)) == [
        {
            "kind": "surface_bind",
            "payload": {
                "surface_id": "docs",
                "transcript_path": ".toas/session-docs.md",
                "reason": "seed",
            },
        },
    ]


def test_write_policy_override_record_uses_graph_facade(tmp_path):
    path = tmp_path / "events.jsonl"
    record = write_policy_override_record(
        str(path),
        key="llm.target",
        scope="session",
        action="set",
        value="local",
        source_message_id="n1",
    )
    assert record["related_to"] == "n1"
    persisted = read_log(str(path))
    assert active_target_selection(persisted) == "local"
    assert persisted[-1]["related_to"] == "n1"


def test_surface_bindings_latest_wins_and_ignores_invalid(tmp_path):
    path = tmp_path / "events.jsonl"
    append_nodes(
        str(path),
        [
            {
                "kind": "surface_bind",
                "payload": {"surface_id": "", "transcript_path": ".toas/invalid.md"},
            },
            {
                "kind": "surface_bind",
                "payload": {"surface_id": "docs", "transcript_path": ".toas/session-docs-v1.md"},
            },
            {"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}},
            {
                "kind": "surface_bind",
                "payload": {"surface_id": "docs", "transcript_path": ".toas/session-docs-v2.md"},
            },
            {
                "kind": "surface_bind",
                "payload": {"surface_id": "roadmap", "transcript_path": ".toas/session-roadmap.md"},
            },
        ],
    )
    assert surface_bindings(read_log(str(path))) == {
        "docs": ".toas/session-docs-v2.md",
        "roadmap": ".toas/session-roadmap.md",
    }


def test_write_surface_select_record_and_active_surface_id(tmp_path):
    path = tmp_path / "events.jsonl"
    write_surface_select_record(str(path), surface_id="docs")
    write_surface_select_record(str(path), surface_id="roadmap")
    events = read_log(str(path))
    assert events == [
        {"kind": "surface_select", "payload": {"surface_id": "docs"}},
        {"kind": "surface_select", "payload": {"surface_id": "roadmap"}},
    ]
    assert active_surface_id(events) == "roadmap"


def test_extract_plan_tail_first_any_positions():
    content = (
        "```yaml\n- tool_name: echo\n  args:\n    text: first\n```\n\n"
        "```yaml\n- tool_name: echo\n  args:\n    text: second\n```"
    )

    assert extract_plan(content, yaml_position="tail") == [
        {"tool_name": "echo", "args": {"text": "second"}}
    ]
    assert extract_plan(content, yaml_position="first") == [
        {"tool_name": "echo", "args": {"text": "first"}}
    ]
    assert extract_plan(content, yaml_position="any") is None
    assert extract_plan_with_status(content, yaml_position="any") == (None, True)


def test_extract_plan_any_selects_single_valid_block():
    content = (
        "```yaml\nnot_a_plan: true\n```\n\n"
        "```yaml\n- tool_name: echo\n  args:\n    text: picked\n```"
    )

    assert extract_plan(content, yaml_position="any") == [
        {"tool_name": "echo", "args": {"text": "picked"}}
    ]


def test_extract_plan_normalizes_operation_and_arguments_aliases():
    content = "```yaml\n- operation: echo\n  arguments:\n    text: hi\n```"

    assert extract_plan(content) == [{"tool_name": "echo", "args": {"text": "hi"}}]


def test_extract_plan_normalizes_params_alias():
    content = "```yaml\n- operation: echo\n  params:\n    text: hi\n```"

    assert extract_plan(content) == [{"tool_name": "echo", "args": {"text": "hi"}}]


def test_extract_plan_preserves_optional_intention():
    content = (
        "```yaml\n"
        "- operation: echo\n"
        "  intention: verify lane wiring\n"
        "  arguments:\n"
        "    text: hi\n"
        "```"
    )
    assert extract_plan(content) == [
        {"tool_name": "echo", "args": {"text": "hi"}, "intention": "verify lane wiring"}
    ]


def test_extract_plan_normalizes_optional_intent_alias():
    content = (
        "```yaml\n- operation: echo\n  intent: verify lane wiring\n  arguments:\n    text: hi\n```"
    )
    assert extract_plan(content) == [
        {"tool_name": "echo", "args": {"text": "hi"}, "intention": "verify lane wiring"}
    ]


@pytest.mark.parametrize("args_key", ["arguments", "args", "params"])
@pytest.mark.parametrize("argv", ["[pwd]", "\n      - pwd"])
@pytest.mark.parametrize("argv_indent", ["  ", "    "])
def test_extract_plan_accepts_argv_with_canonical_or_sibling_indentation(
    args_key, argv, argv_indent
):
    content = (
        "```yaml\n"
        "- operation: shell\n"
        f"  {args_key}:\n"
        f"{argv_indent}argv: {argv}\n"
        "- operation: echo\n"
        "  arguments: {text: next}\n"
        "```"
    )
    assert extract_plan(content) == [
        {"tool_name": "exec", "args": {"argv": ["pwd"]}},
        {"tool_name": "echo", "args": {"text": "next"}},
    ]


def test_extract_plan_preserves_empty_arguments_in_recovered_argv():
    content = '```yaml\noperation: shell\narguments:\nargv: [echo, ""]\n```'
    assert extract_plan(content) == [{"tool_name": "exec", "args": {"argv": ["echo", ""]}}]


@pytest.mark.parametrize("args_key,intent_key", [("arguments", "intent"), ("params", "intention")])
def test_extract_plan_recovers_nested_intent_in_retry(args_key, intent_key):
    content = (
        "Retry failed operation (edit directly, then step):\n\n"
        "```yaml\n"
        "- tool_name: read_file\n"
        f"  {args_key}:\n"
        "    path: sample.txt\n"
        f"    {intent_key}: inspect sample\n"
        "```\n\n"
        "Remaining forward plan (staged; not yet executable):\n\n"
        "```yaml staged\n"
        "- operation: echo\n"
        "  arguments: {text: next}\n"
        "```"
    )
    assert extract_plan(content) == [
        {"tool_name": "read_file", "args": {"path": "sample.txt"}, "intention": "inspect sample"}
    ]


def test_extract_plan_rejects_conflicting_nested_intent():
    content = "```yaml\noperation: read_file\nintent: first\nargs: {path: sample.txt, intention: second}\n```"
    assert extract_plan(content) is None


def test_extract_plan_rejects_non_string_nested_intent():
    content = "```yaml\noperation: read_file\nargs: {path: sample.txt, intent: [inspect]}\n```"
    assert extract_plan(content) is None


def test_extract_plan_does_not_recover_argv_in_provider_native_calls():
    content = (
        "```yaml\n"
        "tool_calls:\n"
        "- type: function\n"
        "  function:\n"
        "    name: shell\n"
        '    arguments: \'{"argv":["pwd"]}\'\n'
        "```"
    )
    assert extract_plan(content) is None


def test_extract_plan_normalizes_command_sugar_to_shell_call():
    content = "```yaml\ncommand: pwd\n```"

    assert extract_plan(content) == [
        {"tool_name": "exec", "args": {"argv": ["pwd"], "command": "pwd"}}
    ]


def test_extract_plan_normalizes_cmd_alias_to_shell_call():
    content = "```yaml\ncmd: pwd\n```"

    assert extract_plan(content) == [
        {"tool_name": "exec", "args": {"argv": ["pwd"], "command": "pwd"}}
    ]


def test_extract_plan_rejects_conflicting_command_and_cmd_keys():
    content = "```yaml\ncommand: pwd\ncmd: whoami\n```"

    assert extract_plan(content) is None


def test_extract_plan_rejects_conflicting_shell_and_tool_keys():
    content = "```yaml\ntool_name: echo\ncommand: pwd\n```"

    assert extract_plan(content) is None


def test_extract_plan_rejects_conflicting_argument_aliases_with_params():
    content = "```yaml\n- tool_name: echo\n  args:\n    text: hi\n  params:\n    text: bye\n```"

    assert extract_plan(content) is None


def test_extract_plan_rejects_conflicting_intent_aliases():
    content = (
        "```yaml\n- tool_name: echo\n  intent: one\n  intention: two\n  args:\n    text: hi\n```"
    )

    assert extract_plan(content) is None


def test_extract_plan_normalizes_shell_command_inside_args():
    content = "```yaml\n- tool_name: shell\n  args:\n    command: pwd\n```"

    assert extract_plan(content) == [
        {"tool_name": "exec", "args": {"argv": ["pwd"], "command": "pwd"}}
    ]


def test_extract_plan_rejects_conflicting_shell_argv_and_command():
    content = '```yaml\n- tool_name: shell\n  args:\n    argv: ["pwd"]\n    command: whoami\n```'

    assert extract_plan(content) is None


def test_normalize_tool_plan_is_idempotent_for_shell():
    plan, err = normalize_tool_plan({"tool_name": "shell", "args": {"command": "ls tasks/open"}})
    assert err is None
    assert plan is not None
    plan2, err2 = normalize_tool_plan(plan[0])
    assert err2 is None
    assert plan2 == plan


def test_extract_plan_rejects_conflicting_callable_keys():
    content = "```yaml\n- tool_name: echo\n  operation: search\n  args:\n    text: hi\n```"

    assert extract_plan(content) is None


def test_extract_user_shell_plan_supports_single_line_dollar_tail():
    content = "show cwd\n$ pwd"
    assert extract_user_shell_plan(content) == [
        {"tool_name": "shell_script", "args": {"script": "pwd"}}
    ]


def test_extract_user_shell_plan_preserves_original_tail_command_text_for_globs():
    content = '$ cat "foo-*.md"'
    assert extract_user_shell_plan(content) == [
        {"tool_name": "shell_script", "args": {"script": 'cat "foo-*.md"'}}
    ]


def test_extract_user_shell_plan_supports_multiline_block_after_dollar():
    content = "$ cat <<'EOF'\nalpha\nEOF"
    assert extract_user_shell_plan(content) == [
        {"tool_name": "shell_script", "args": {"script": "cat <<'EOF'\nalpha\nEOF"}}
    ]


def test_extract_user_shell_plan_preserves_multiline_quoted_argument_after_dollar():
    content = '$ jj commit -m"subject\n\n- bullet one\n- bullet two"'
    assert extract_user_shell_plan(content) == [
        {
            "tool_name": "shell_script",
            "args": {
                "script": 'jj commit -m"subject\n\n- bullet one\n- bullet two"',
            },
        }
    ]


def test_extract_user_shell_plan_supports_tail_yaml_command_multiline():
    content = "```yaml\ncommand: |\n  cat <<'EOF'\n  alpha\n  EOF\n```"
    assert extract_user_shell_plan(content) == [
        {
            "tool_name": "exec",
            "args": {
                "argv": ["sh", "-lc", "cat <<'EOF'\nalpha\nEOF"],
                "command": "cat <<'EOF'\nalpha\nEOF",
            },
        }
    ]


def test_extract_user_shell_plan_returns_none_when_complete_tail_command_cannot_split(monkeypatch):
    import toas.runtime.tool_plan_normalization as tool_plan_mod

    monkeypatch.setattr(
        tool_plan_mod,
        "extract_user_tail_shell_command_with_status",
        lambda _content: ("echo hi", True),
    )
    monkeypatch.setattr(tool_plan_mod, "shell_argv_from_command", lambda _command: None)
    assert extract_user_shell_plan("$ echo hi") is None


def test_write_message_events_preserves_provenance_field(tmp_path):
    path = tmp_path / "events.jsonl"

    write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello", "provenance": {"source": "user_authored"}},
            {"role": "assistant", "content": "hi", "provenance": {"source": "llm_generated"}},
        ],
    )

    events = read_log(str(path))
    assert events[0]["provenance"] == {"source": "user_authored"}
    assert events[1]["provenance"] == {"source": "llm_generated"}


def test_write_message_events_without_provenance_omits_field(tmp_path):
    path = tmp_path / "events.jsonl"

    write_message_events(
        str(path),
        [{"role": "user", "content": "hello"}],
    )

    events = read_log(str(path))
    assert "provenance" not in events[0]


def test_write_message_events_preserves_marker_telemetry_and_turn_id(tmp_path):
    path = tmp_path / "events.jsonl"
    write_message_events(
        str(path),
        [
            {
                "role": "user",
                "content": "hello",
                "marker": "## TOAS:USER [alpha 12:00:00]",
                "telemetry_comment": "<!-- toas: id=alpha -->",
                "duration_ms": 1500,
                "tokens": 420,
                "turn_id": "alpha",
            }
        ],
    )
    events = read_log(str(path))
    assert events[0]["turn_id"] == "alpha"
    assert events[0]["metadata"]["marker"] == "## TOAS:USER [alpha 12:00:00]"
    assert events[0]["metadata"]["telemetry_comment"] == "<!-- toas: id=alpha -->"
    assert events[0]["metadata"]["duration_ms"] == 1500
    assert events[0]["metadata"]["tokens"] == 420

    proj = project_transcript(events)
    assert "## TOAS:USER [alpha 12:00:00]" in proj
    assert "<!-- toas: id=alpha -->" in proj

    # Comment-only turn handle resolves via lineage even without marker or numeric fallback
    comment_only_path = tmp_path / "comment_only.jsonl"
    write_message_events(
        str(comment_only_path),
        [
            {
                "role": "user",
                "content": "first",
                "telemetry_comment": "<!-- toas: id=custom-one -->",
            },
            {
                "role": "assistant",
                "content": "reply",
                "telemetry_comment": "<!-- toas: id=custom-two -->",
            },
        ],
    )
    comment_events = read_log(str(comment_only_path))
    comment_proj = project_transcript(comment_events, head_id="custom-one")
    assert "first" in comment_proj
    assert "reply" not in comment_proj


def test_write_llm_call_record_includes_message_id_when_provided(tmp_path):
    path = tmp_path / "events.jsonl"

    write_llm_call_record(
        str(path),
        request_messages=[{"role": "user", "content": "hello"}],
        requested_model="local-model",
        response_content="hi",
        message_id="n3",
    )

    events = read_log(str(path))
    assert events[0]["payload"]["message_id"] == "n3"


def test_write_llm_call_record_omits_message_id_when_absent(tmp_path):
    path = tmp_path / "events.jsonl"

    write_llm_call_record(
        str(path),
        request_messages=[{"role": "user", "content": "hello"}],
        requested_model="local-model",
        response_content="hi",
    )

    events = read_log(str(path))
    assert "message_id" not in events[0]["payload"]


def test_write_run_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    write_run_record(
        str(path),
        run_id="r123",
        status="started",
        workdir=str(tmp_path),
        detail="booting",
    )

    assert read_log(str(path)) == [
        {
            "kind": "run",
            "payload": {
                "run_id": "r123",
                "status": "started",
                "workdir": str(tmp_path),
                "detail": "booting",
            },
        }
    ]


def test_write_backend_lifecycle_record_appends_non_message_record(tmp_path):
    path = tmp_path / "events.jsonl"

    from toas.graph import write_backend_lifecycle_record

    write_backend_lifecycle_record(
        str(path),
        action="start",
        status="accepted",
        mode="managed-local",
        pid=123,
        detail="booting",
    )

    assert read_log(str(path)) == [
        {
            "kind": "backend_lifecycle",
            "payload": {
                "action": "start",
                "status": "accepted",
                "mode": "managed-local",
                "pid": 123,
                "detail": "booting",
            },
        }
    ]


def test_message_view_ignores_provenance_gracefully():
    events = [
        {"id": "n0", "parent": None, "role": "user", "content": "hello", "metadata": {}},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "hi", "metadata": {}},
        {
            "id": "n2",
            "parent": "n1",
            "role": "user",
            "content": "next",
            "metadata": {},
            "provenance": {"source": "user_authored"},
        },
    ]

    view = message_view(events)
    assert view == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
        {"role": "user", "content": "next"},
    ]


def test_write_message_events_creates_index_file(tmp_path):
    path = tmp_path / "events.jsonl"
    index_path = tmp_path / "events.idx"

    write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ],
    )

    assert index_path.exists()
    assert index_path.stat().st_size == 2 * INDEX_RECORD_SIZE


def test_write_message_events_starts_new_logs_after_virtual_root_sentinel(tmp_path):
    path = tmp_path / "events.jsonl"

    materialized = write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ],
        timestamp_fn=lambda: 123,
    )

    first_id = message_id_for(parent="n0", role="user", content="hello")
    second_id = message_id_for(parent=first_id, role="assistant", content="hi")
    assert materialized == [
        {
            "id": first_id,
            "parent": "n0",
            "role": "user",
            "content": "hello",
            "metadata": {},
            "timestamp": 123,
        },
        {
            "id": second_id,
            "parent": first_id,
            "role": "assistant",
            "content": "hi",
            "metadata": {},
            "timestamp": 123,
        },
    ]
    assert (
        project_transcript(read_log(str(path)))
        == "## TOAS:USER\n\nhello\n\n## TOAS:ASSISTANT\n\nhi\n"
    )


def test_write_message_events_index_records_match_events(tmp_path):
    path = tmp_path / "events.jsonl"

    written = write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ],
    )

    records = read_index(str(tmp_path / "events.idx"))
    assert len(records) == 2

    line_number_0, byte_offset_0, message_id_0 = records[0]
    line_number_1, byte_offset_1, message_id_1 = records[1]

    assert message_id_0 == written[0]["id"]
    assert message_id_1 == written[1]["id"]
    assert line_number_0 == 0
    assert line_number_1 == 1
    assert byte_offset_0 == 0

    content = path.read_bytes()
    second_line_start = content.index(b"\n") + 1
    assert byte_offset_1 == second_line_start


def test_seek_index_by_position_returns_correct_record(tmp_path):
    path = tmp_path / "events.jsonl"
    index_path = str(tmp_path / "events.idx")

    written = write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
            {"role": "user", "content": "next"},
        ],
    )

    rec = seek_index_by_position(index_path, 1)
    assert rec is not None
    _, _, message_id = rec
    assert message_id == written[1]["id"]

    rec0 = seek_index_by_position(index_path, 0)
    assert rec0 is not None
    _, _, mid0 = rec0
    assert mid0 == written[0]["id"]


def test_find_index_by_id_returns_correct_position(tmp_path):
    path = tmp_path / "events.jsonl"
    index_path = str(tmp_path / "events.idx")

    written = write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
            {"role": "user", "content": "next"},
        ],
    )

    result = find_index_by_id(index_path, written[1]["id"])
    assert result is not None
    pos, line_number, _ = result
    assert pos == 1
    assert line_number == 1


def test_seek_index_by_position_returns_none_when_index_absent(tmp_path):
    index_path = str(tmp_path / "events.idx")
    assert seek_index_by_position(index_path, 0) is None


def test_find_index_by_id_returns_none_when_index_absent(tmp_path):
    index_path = str(tmp_path / "events.idx")
    assert find_index_by_id(index_path, "n0") is None


def test_read_index_returns_empty_when_absent(tmp_path):
    assert read_index(str(tmp_path / "events.idx")) == []


def test_read_index_rebuilds_after_events_file_is_replaced(tmp_path):
    path = tmp_path / "events.jsonl"
    index_path = str(tmp_path / "events.idx")

    write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ],
    )

    path.unlink()
    append_nodes(
        str(path),
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "replacement", "metadata": {}},
        ],
    )

    records = read_index(index_path)
    assert records == [(0, 0, "n1")]


def test_read_index_deletes_stale_artifacts_when_events_file_is_missing(tmp_path):
    path = tmp_path / "events.jsonl"
    index_path = str(tmp_path / "events.idx")

    write_message_events(str(path), [{"role": "user", "content": "hello"}])
    assert Path(index_path).exists()
    assert Path(f"{index_path}.meta").exists()

    path.unlink()

    assert read_index(index_path) == []
    assert not Path(index_path).exists()
    assert not Path(f"{index_path}.meta").exists()


def test_rebuild_index_matches_write_time_index(tmp_path):
    path = tmp_path / "events.jsonl"
    index_path = str(tmp_path / "events.idx")

    write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ],
    )

    original = read_index(index_path)

    # delete the index and rebuild
    Path(index_path).unlink()
    rebuild_index(str(path), index_path)

    rebuilt = read_index(index_path)
    assert rebuilt == original


def test_rebuild_index_handles_non_message_records(tmp_path):
    path = tmp_path / "events.jsonl"
    index_path = str(tmp_path / "events.idx")

    # write a mix: user message, then a non-message record, then assistant message
    (first,) = write_message_events(str(path), [{"role": "user", "content": "hello"}])
    append_nodes(str(path), [{"kind": "anchor", "payload": {"offset": 1, "node_id": "n0"}}])
    (second,) = write_message_events(str(path), [{"role": "assistant", "content": "hi"}])

    records = read_index(index_path)
    assert len(records) == 2
    assert records[0][2] == first["id"]
    assert records[1][2] == second["id"]

    # n1 at line 0, n2 at line 2 (non-message at line 1)
    assert records[0][0] == 0
    assert records[1][0] == 2

    # rebuild matches
    Path(index_path).unlink()
    rebuild_index(str(path), index_path)
    rebuilt = read_index(index_path)
    assert rebuilt == records


def test_index_byte_offsets_point_to_correct_file_positions(tmp_path):
    path = tmp_path / "events.jsonl"

    write_message_events(
        str(path),
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ],
    )

    records = read_index(str(tmp_path / "events.idx"))
    content = path.read_bytes()

    records = read_index(str(tmp_path / "events.idx"))
    content = path.read_bytes()

    for _line_number, byte_offset, message_id in records:
        import json as _json

        line = content[byte_offset:].split(b"\n")[0]
        event = _json.loads(line.decode("utf-8"))
        assert event["id"] == message_id


def test_graph_additional_coverage(tmp_path, monkeypatch):
    import pytest

    from toas.graph import (
        _normalize_shell_call_from_command,
        alignment_anchor_index,
        append_nodes,
        extract_plan_with_status,
        extract_user_shell_plan,
        has_reasoning_blocks,
        list_heads,
        message_lineage,
        normalize_tool_plan,
        strip_reasoning_blocks,
        summarize_event,
        write_llm_call_record,
    )

    # 1. strip/has reasoning blocks
    assert strip_reasoning_blocks("<think>foo</think>bar") == "bar"
    assert has_reasoning_blocks("<think>foo</think>bar") is True

    # 2. write_llm_call_record with duration and usage
    path = str(tmp_path / "events.jsonl")
    write_llm_call_record(
        path,
        request_messages=[],
        requested_model="model",
        response_content="hi",
        duration_ms=123,
        usage={"total_tokens": 456},
    )
    events = read_log(path)
    assert events[0]["payload"]["duration_ms"] == 123
    assert events[0]["payload"]["usage"] == {"total_tokens": 456}

    # 3. message_lineage & list_heads with empty/non-message events
    assert message_lineage([]) == []
    assert list_heads([]) == []
    assert list_heads([{"kind": "anchor"}]) == []

    # 4. summarize_event edge cases
    assert "command_context cwd=/tmp/a previous_cwd=/tmp/b" in summarize_event(
        {"kind": "command_context", "payload": {"cwd": "/tmp/a", "previous_cwd": "/tmp/b"}}
    )
    assert "command_context cwd=/tmp/a" in summarize_event(
        {"kind": "command_context", "payload": {"cwd": "/tmp/a"}}
    )
    assert "workspace_scope mode=strict roots=2" in summarize_event(
        {"kind": "workspace_scope", "payload": {"mode": "strict", "roots": ["a", "b"]}}
    )
    assert "command_request /pwd" in summarize_event(
        {"kind": "command_request", "payload": {"command": "pwd"}}
    )
    assert "command_result related_to=c1 ok" in summarize_event(
        {"kind": "command_result", "related_to": "c1", "payload": {"ok": True}}
    )
    assert "command_result related_to=c1 error" in summarize_event(
        {"kind": "command_result", "related_to": "c1", "payload": {"ok": False}}
    )
    assert "command_result related_to=- ok" in summarize_event(
        {"kind": "command_result", "payload": {}}
    )
    assert "lens_artifact action=set" in summarize_event(
        {"kind": "lens_artifact", "payload": {"action": "set"}}
    )
    assert "intent id=i1 status=active" in summarize_event(
        {"kind": "intent", "payload": {"intent_id": "i1", "status": "active"}}
    )
    assert "tool_request related_to=n1" in summarize_event(
        {"kind": "tool_request", "related_to": "n1"}
    )
    assert "llm_call model=model ok duration_ms=123 tokens=456" in summarize_event(
        {
            "kind": "llm_call",
            "payload": {
                "model": "model",
                "duration_ms": 123,
                "usage": {"total_tokens": 456},
            },
        }
    )
    assert "backend_lifecycle action=start status=running mode=daemon" in summarize_event(
        {
            "kind": "backend_lifecycle",
            "payload": {"action": "start", "status": "running", "mode": "daemon"},
        }
    )
    assert summarize_event({"kind": "mystery_record", "payload": {}}) == "mystery_record"

    # 5. alignment_anchor_index edge cases
    assert alignment_anchor_index([], "## TOAS:USER\n\nhello") == 0
    # continue path: node_id not in lineage_positions
    events_anchor = [
        {"id": "n1", "role": "user", "content": "hello", "parent": None},
        {"kind": "anchor", "payload": {"node_id": "other_id", "offset": 0}},
    ]
    assert alignment_anchor_index(events_anchor, "## TOAS:USER\n\nhello") == 0

    # 6. normalize_tool_plan / _normalize_tool_call errors
    # non-dict item
    plan, err = normalize_tool_plan("not-a-dict")
    assert plan is None
    assert err == "expected mapping or list of mappings"

    plan, err = normalize_tool_plan(["not-a-dict"])
    assert plan is None
    assert err == "expected mapping"

    # Mock shell command parser error
    import toas.runtime.tool_plan_normalization as tool_plan_mod

    monkeypatch.setattr(
        tool_plan_mod,
        "_normalize_shell_call_from_command",
        lambda cmd: (None, "mocked shell error"),
    )

    plan, err = normalize_tool_plan({"command": "echo 'unclosed quote"})
    assert plan is None
    assert err == "mocked shell error"

    # arguments not a mapping
    plan, err = normalize_tool_plan({"tool_name": "shell", "args": "not-a-dict"})
    assert plan is None
    assert "arguments must be a mapping" in err

    # conflicting command/cmd keys
    plan, err = normalize_tool_plan({"tool_name": "shell", "args": {"command": "a", "cmd": "b"}})
    assert plan is None
    assert "conflicting shell command keys" in err

    # invalid empty command
    plan, err = normalize_tool_plan({"tool_name": "shell", "args": {"command": "   "}})
    assert plan is None
    assert "invalid shell command" in err

    # shell tool args failing command parser
    plan, err = normalize_tool_plan(
        {"tool_name": "shell", "args": {"command": "echo 'unclosed quote"}}
    )
    assert plan is None
    assert err == "mocked shell error"

    monkeypatch.undo()

    # intent not a string
    plan, err = normalize_tool_plan({"tool_name": "test", "intent": 123})
    assert plan is None
    assert "intent must be a string" in err

    # label validation
    plan, err = normalize_tool_plan({"tool_name": "test", "label": 123})
    assert plan is None
    assert err == "label must be a non-empty string"
    plan, err = normalize_tool_plan({"tool_name": "test", "label": "   "})
    assert plan is None
    assert err == "label must be a non-empty string"

    # target validation
    plan, err = normalize_tool_plan({"tool_name": "test", "target": 123})
    assert plan is None
    assert err == "target must be a non-empty string"
    plan, err = normalize_tool_plan({"tool_name": "test", "target": "   "})
    assert plan is None
    assert err == "target must be a non-empty string"

    # continue_on_error validation
    plan, err = normalize_tool_plan({"tool_name": "test", "continue_on_error": "not-a-bool"})
    assert plan is None
    assert err == "continue_on_error must be a boolean"
    plan, err = normalize_tool_plan(
        {
            "pending_tools": [{"tool_name": "echo", "args": {"text": "a"}}],
            "continue_on_error": "bad",
        }
    )
    assert plan is None
    assert err == "continue_on_error must be a boolean"
    plan, err = normalize_tool_plan(
        {
            "continue_on_error": True,
            "pending_tools": [
                {"tool_name": "read_file", "args": {"path": "a"}},
                {"tool_name": "echo", "args": {"text": "b"}, "continue_on_error": False},
            ],
        }
    )
    assert err is None
    assert plan == [
        {"tool_name": "read_file", "args": {"path": "a"}, "continue_on_error": True},
        {"tool_name": "echo", "args": {"text": "b"}, "continue_on_error": False},
    ]

    # valid label, target, continue_on_error preservation
    plan, err = normalize_tool_plan(
        {
            "tool_name": "test",
            "label": " my_label ",
            "target": " notes.artifacts ",
            "continue_on_error": True,
        }
    )
    assert err is None
    assert plan == [
        {
            "tool_name": "test",
            "args": {},
            "label": "my_label",
            "target": "notes.artifacts",
            "continue_on_error": True,
        }
    ]

    # 7. extract_plan_with_status YAMLError
    # first position YAMLError
    content_first_bad = "```yaml\n{invalid: yaml: :\n```"
    plan, status = extract_plan_with_status(content_first_bad, yaml_position="first")
    assert plan is None and status is False

    # any position YAMLError
    plan, status = extract_plan_with_status(content_first_bad, yaml_position="any")
    assert plan is None and status is False

    # any position empty plans list
    content_first_no_plan = "```yaml\nfoo: bar\n```"
    plan, status = extract_plan_with_status(content_first_no_plan, yaml_position="any")
    assert plan is None and status is False

    # quoted fenced yaml should stay inert
    quoted_yaml = (
        '> ```yaml\n> - operation: shell\n>   arguments:\n>     argv: ["echo", "hi mom"]\n> ```'
    )
    plan, status = extract_plan_with_status(quoted_yaml, yaml_position="tail")
    assert plan is None and status is False

    # invalid yaml_position
    with pytest.raises(ValueError, match="invalid yaml_position"):
        extract_plan_with_status("```yaml\n- tool_name: echo\n```", yaml_position="invalid")

    # 8. extract_user_shell_plan edge cases
    # tail command not parseable (argv is None)
    assert extract_user_shell_plan("$ echo 'unclosed quote") is None
    assert extract_user_shell_plan("$ '") is None

    # structured command returning early because it matches a single shell tool plan
    assert extract_user_shell_plan("```yaml\ncommand: |\n  echo 1\n  echo 2\n```") == [
        {
            "tool_name": "exec",
            "args": {"argv": ["sh", "-lc", "echo 1\necho 2"], "command": "echo 1\necho 2"},
        }
    ]

    # structured command containing newline (not returning early via plan_with_status because of name conflict)
    assert extract_user_shell_plan(
        "```yaml\ntool_name: conflict\ncommand: |\n  echo 1\n  echo 2\n```"
    ) == [
        {
            "tool_name": "exec",
            "args": {"argv": ["sh", "-lc", "echo 1\necho 2"], "command": "echo 1\necho 2"},
        }
    ]

    # structured command with parse failure
    assert extract_user_shell_plan(
        "```yaml\ntool_name: conflict\ncommand: echo 'unclosed quote\n```"
    ) == [
        {
            "tool_name": "exec",
            "args": {
                "argv": ["sh", "-lc", "echo 'unclosed quote"],
                "command": "echo 'unclosed quote",
            },
        }
    ]

    # structured command with successful parser output
    assert extract_user_shell_plan("```yaml\ntool_name: conflict\ncommand: echo 1\n```") == [
        {"tool_name": "exec", "args": {"argv": ["echo", "1"], "command": "echo 1"}}
    ]

    # 9. append_nodes empty return
    assert append_nodes(path, []) is None

    # 11. _normalize_shell_call_from_command with empty command
    assert _normalize_shell_call_from_command("") == (None, "missing shell command")
    assert _normalize_shell_call_from_command("\n") == (None, "missing shell command")
    assert _normalize_shell_call_from_command("\n\n\n") == (None, "missing shell command")


def test_selected_history_sources_nonexistent_path(tmp_path):
    from toas.graph import selected_history_sources

    with pytest.raises(ValueError, match="source path does not exist"):
        selected_history_sources(str(tmp_path / "events.jsonl"), ["nonexistent.jsonl"])


def test_active_compaction_projection_ignores_malformed_or_unselected_records():
    events = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "x", "metadata": {}},
        {"kind": "compaction_projection", "payload": "bad"},
        {
            "kind": "compaction_projection",
            "payload": {"selected": False, "projection_message_id": "n1"},
        },
    ]
    assert active_compaction_projection(events) is None


def test_normalize_tool_call_rejects_ambiguous_alias_combinations():
    from toas.graph import _normalize_tool_call

    assert _normalize_tool_call({"tool_name": "one", "name": "two"})[1] == (
        "conflicting callable keys: tool_name, operation, name, tool"
    )
    assert _normalize_tool_call({"tool_name": "one", "args": {}, "parameters": {"x": 1}})[1] == (
        "conflicting argument keys: args, arguments, params, parameters"
    )


def test_normalize_tool_call_io_channels_validation():
    from toas.graph import _normalize_tool_call

    # Valid io channels top-level and nested in args
    call, err = _normalize_tool_call(
        {
            "tool_name": "shell_script",
            "args": {"script": "echo hi"},
            "out": "out.txt",
            "err": "err.txt",
            "stdin": "input.txt",
            "append_out": True,
            "append_err": False,
        }
    )
    assert err is None
    assert call["out"] == "out.txt"
    assert call["err"] == "err.txt"
    assert call["stdin"] == "input.txt"
    assert call["append_out"] is True
    assert call["append_err"] is False

    # Valid io channels from args fallback
    call2, err2 = _normalize_tool_call(
        {
            "tool_name": "shell_script",
            "args": {
                "script": "echo hi",
                "out": "out2.txt",
                "err": "err2.txt",
                "stdin": "in2.txt",
                "append_out": False,
                "append_err": True,
            },
        }
    )
    assert err2 is None
    assert call2["out"] == "out2.txt"
    assert call2["err"] == "err2.txt"
    assert call2["stdin"] == "in2.txt"
    assert call2["append_out"] is False
    assert call2["append_err"] is True

    # Invalid string channels
    for key in ("out", "err", "stdin"):
        _, err = _normalize_tool_call({"tool_name": "shell_script", "args": {}, key: ""})
        assert err == f"{key} must be a non-empty string"
        _, err = _normalize_tool_call({"tool_name": "shell_script", "args": {}, key: 123})
        assert err == f"{key} must be a non-empty string"

    # Invalid boolean append channels
    for key in ("append_out", "append_err"):
        _, err = _normalize_tool_call({"tool_name": "shell_script", "args": {}, key: "true"})
        assert err == f"{key} must be a boolean"


@pytest.mark.parametrize(("side_parent", "insert_at"), [("n2", 2), ("n2", 3), ("n0", 3)])
def test_side_messages_do_not_change_main_graph_selection(side_parent, insert_at):
    main = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "Question"},
        {"id": "n2", "parent": "n1", "role": "assistant", "content": "Answer"},
        {"id": "n3", "parent": "n1", "role": "assistant", "content": "Answer"},
    ]
    side = {
        **main[2],
        "id": "n4",
        "parent": side_parent,
        "metadata": {"channel": "beta", "handle": "charlie"},
    }
    mixed = [*main[:insert_at], side, *main[insert_at:]]

    assert list_heads(mixed) == list_heads(main)
    assert message_lineage(mixed) == message_lineage(main)
    assert message_lineage(mixed, head_id="charlie") == message_lineage(main, head_id="charlie")
    assert project_transcript(mixed) == project_transcript(main)
    assert project_llm_input(mixed) == project_llm_input(main)
    assert message_lineage(mixed, head_id="n4") == [
        *message_lineage(main, head_id=side_parent),
        side,
    ]


def test_write_projected_channel_turns_uses_matching_prefix_for_parent(tmp_path):
    path = str(tmp_path / "events.jsonl")
    main_turn = {"role": "user", "content": "Main question"}
    system_turn = {"role": "system", "content": "Channel instructions"}
    side_turn = {"role": "user", "content": "Side question"}
    (main,) = write_message_events(path, [main_turn])

    fresh = write_projected_channel_turns(
        path,
        channel="help",
        kind="help",
        main_head_id=main["id"],
        projected_turns=[system_turn, side_turn],
    )
    shared = write_projected_channel_turns(
        path,
        channel="sidebar",
        kind="sidebar",
        main_head_id=main["id"],
        projected_turns=[main_turn, side_turn],
    )
    assert [(turn["id"].startswith("m_"), turn["parent"]) for turn in fresh + shared] == [
        (True, "n0"),
        (True, fresh[0]["id"]),
        (True, main["id"]),
    ]
    assert [turn["metadata"]["channel"] for turn in fresh + shared] == ["help", "help", "sidebar"]

    events = read_log(path)
    assert project_llm_input(events, fresh[1]["id"]) == [system_turn, side_turn]
    assert project_llm_input(events, shared[0]["id"]) == project_llm_input_from_messages(
        [main_turn, side_turn]
    )
    assert (
        write_projected_channel_turns(
            path,
            channel="empty",
            kind="help",
            main_head_id=main["id"],
            projected_turns=[main_turn],
        )
        == []
    )

    (next_main,) = write_message_events(path, [{"role": "assistant", "content": "Main answer"}])
    assert (next_main["id"].startswith("m_"), next_main["parent"]) == (True, main["id"])


def test_channel_writer_rejects_invalid_scope_without_appending(tmp_path):
    journal = tmp_path / "events.jsonl"
    path = str(journal)
    turn = {"role": "user", "content": "Side question"}
    (side,) = write_projected_channel_turns(
        path, channel="help", kind="help", projected_turns=[turn]
    )
    before = journal.read_bytes()

    with pytest.raises(ValueError, match="nonempty"):
        write_projected_channel_turns(path, channel="", kind="help", projected_turns=[turn])
    with pytest.raises(ValueError, match="already exists"):
        write_projected_channel_turns(path, channel="help", kind="help", projected_turns=[turn])
    for invalid in (side["id"], "n999"):
        with pytest.raises(ValueError, match="main head not found"):
            write_projected_channel_turns(
                path, channel="other", kind="help", main_head_id=invalid, projected_turns=[turn]
            )
    with pytest.raises(ValueError, match="explicit parent"):
        write_message_events(path, [{**turn, "metadata": {"channel": "other"}}])
    assert journal.read_bytes() == before


def test_resume_channel_rechecks_selected_head_under_write_lock(tmp_path):
    journal = tmp_path / "events.jsonl"
    path = str(journal)
    original = {"role": "user", "content": "Question"}
    answer = {"role": "assistant", "content": "Answer"}
    (side,) = write_projected_channel_turns(
        path, channel="beta", kind="help", projected_turns=[original]
    )
    write_message_events(path, [{"role": "user", "content": "Intervening main turn"}])
    before = journal.read_bytes()

    def resume(*, channel="beta", kind="help", expected=side["id"], main_head_id=None):
        return write_projected_channel_turns(
            path,
            channel=channel,
            kind=kind,
            projected_turns=[original, answer],
            continue_from=expected,
            main_head_id=main_head_id,
        )

    with pytest.raises(ValueError, match="channel not found"):
        resume(channel="missing")
    with pytest.raises(ValueError, match="kind does not match"):
        resume(kind="meta")
    with pytest.raises(ValueError, match="cannot select a main head"):
        resume(main_head_id="n2")
    assert journal.read_bytes() == before

    def try_resume():
        try:
            return resume()
        except ValueError as error:
            assert str(error) == "channel head changed: beta"
            return []

    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(try_resume)
        second = workers.submit(try_resume)
        (appended,) = first.result() + second.result()

    assert appended["parent"] == side["id"]
    assert journal.read_bytes().startswith(before)
    assert read_log(path)[-1] == appended
    assert list_heads(read_log(path), channel="beta") == [appended]

    assert resume(expected=appended["id"]) == []
    assert len(read_log(path)) == 3


def test_resume_channel_branches_on_edit_and_rejects_ambiguous_selection(tmp_path):
    journal = tmp_path / "events.jsonl"
    path = str(journal)
    original = {"role": "user", "content": "Question"}
    old, old_answer = write_projected_channel_turns(
        path,
        channel="beta",
        kind="help",
        projected_turns=[original, {"role": "assistant", "content": "Old answer"}],
    )
    (edited,) = write_projected_channel_turns(
        path,
        channel="beta",
        kind="help",
        continue_from=old_answer["id"],
        projected_turns=[original, {"role": "assistant", "content": "New answer"}],
    )

    assert edited["parent"] == old["id"]
    assert {h["id"] for h in list_heads(read_log(path), channel="beta")} == {
        old_answer["id"],
        edited["id"],
    }
    before = journal.read_bytes()
    with pytest.raises(ValueError, match="multiple heads"):
        write_projected_channel_turns(
            path,
            channel="beta",
            kind="help",
            continue_from=edited["id"],
            projected_turns=[original],
        )
    assert journal.read_bytes() == before


def test_selected_source_stitch_ignores_same_text_side_records(tmp_path):
    import gzip

    from toas.operator_api import history_lines

    hot = tmp_path / "events.jsonl"
    segment = tmp_path / "segments" / "000001-events.jsonl.gz"
    segment.parent.mkdir()
    question = {"role": "user", "content": "Shared question"}
    answer = {"role": "assistant", "content": "Shared answer"}
    source = tmp_path / "cold.jsonl"
    (main_cold,) = write_message_events(str(source), [question])
    (cold_side,) = write_projected_channel_turns(
        str(source),
        channel="beta",
        kind="help",
        main_head_id=main_cold["id"],
        projected_turns=[question, answer],
    )
    (cold_answer,) = write_message_events(str(source), [answer])
    with gzip.open(segment, "wb") as archive:
        archive.write(source.read_bytes())
    hot_written = write_message_events(str(hot), [question, answer])

    selected = selected_history_sources(str(hot), ["segments", "hot"])
    assert [node.pseudonyms for node in selected_scope_lcp_stitch(selected).nodes] == [
        (("000001", main_cold["id"]), ("hot", hot_written[0]["id"])),
        (("000001", cold_answer["id"]), ("hot", hot_written[1]["id"])),
    ]
    lines = history_lines(
        events_path=hot, head_id=f"000001:{cold_side['id']}", source_tokens=["segments", "hot"]
    ).lines
    assert lines[0] == f"history: root-to-head lineage (000001:{cold_side['id']})"
    assert history_lines(events_path=hot, source_tokens=["segments", "hot"]).lines[0] == (
        f"history: root-to-head lineage (hot:{hot_written[1]['id']})"
    )


def test_message_id_for_is_deterministic_sha256_and_includes_channel():
    root_none = message_id_for(parent=None, role="user", content="hello")
    root_sentinel = message_id_for(parent="n0", role="user", content="hello")
    assert root_none == root_sentinel
    assert root_none.startswith("m_")
    assert len(root_none) == 54
    assert set(root_none[2:]).issubset(set("0123456789abcdefghjkmnpqrstvwxyz"))
    assert root_none != message_id_for(parent="n0", role="user", content="hello", channel="help")


def test_format_short_message_id_and_prefix_resolution(tmp_path):
    id_a = "m_ab3f91c200000000000000000000000000000000000000000000"
    id_b = "m_ab3g000000000000000000000000000000000000000000000000"
    id_c = "m_zz99999999999999999999999999999999999999999999999999"

    assert format_short_message_id(id_c, [id_a, id_b, id_c]) == "m_z*z99999"
    assert format_short_message_id(id_a, [id_a, id_b, id_c]) == "m_ab3f*91c"
    assert format_short_message_id("n1", [id_a, "n1"]) == "n1"

    from toas.graph import resolve_message_id_matches

    events = [
        {"id": id_a, "parent": "n0", "role": "user", "content": "A"},
        {"id": id_b, "parent": id_a, "role": "assistant", "content": "B"},
        {"id": id_c, "parent": id_b, "role": "user", "content": "C"},
    ]
    assert resolve_message_id_matches(events, "m_z*z999999") == [id_c]
    assert resolve_message_id_matches(events, "ab3f") == [id_a]
    assert resolve_message_id_matches(events, "ab3") == [id_a, id_b]
    assert resolve_message_id_matches(events, "") == []


def test_write_message_events_is_idempotent_for_existing_content_hash(tmp_path):
    path = tmp_path / "events.jsonl"
    first_batch = write_message_events(
        str(path),
        [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}],
        timestamp_fn=lambda: 100,
    )
    second_batch = write_message_events(
        str(path),
        [
            {"parent": "n0", "role": "user", "content": "hello"},
            {"role": "assistant", "content": "follow-up"},
        ],
        timestamp_fn=lambda: 200,
    )

    assert second_batch[0] == first_batch[0]
    assert second_batch[1]["parent"] == first_batch[0]["id"]
    log = read_log(str(path))
    assert len(log) == 3
    assert [entry["id"] for entry in log] == [
        first_batch[0]["id"],
        first_batch[1]["id"],
        second_batch[1]["id"],
    ]
