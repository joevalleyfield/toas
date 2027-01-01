from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from toas import cli
from toas.graph_index_edges import index_path_for, read_index, rebuild_index
from toas.graph_integrity_edges import JournalIntegrityError, fsck_logical_history
from toas.history_stitch import (
    read_jsonl_events,
    stitch_duplicate_siblings,
    stitch_events_file,
    write_jsonl_events_atomic,
)


def test_read_jsonl_events_missing_returns_empty(tmp_path: Path):
    assert read_jsonl_events(tmp_path / "missing.jsonl") == []


def test_stitch_legacy_duplicate_siblings_reparents_descendants_and_remaps_all_refs():
    events = [
        {"id": "n1", "parent": "n0", "role": "system", "content": "sys", "metadata": {}},
        {"id": "n348", "parent": "n1", "role": "user", "content": "window A", "metadata": {}},
        {
            "id": "n349",
            "parent": "n348",
            "role": "assistant",
            "content": "summary A1",
            "metadata": {},
        },
        {"id": "n504", "parent": "n1", "role": "user", "content": "window A", "metadata": {}},
        {
            "id": "n505",
            "parent": "n504",
            "role": "assistant",
            "content": "summary A2",
            "metadata": {},
        },
        {"kind": "llm_call", "payload": {"message_id": "n504", "response": "summary A2"}},
        {"kind": "anchor", "payload": {"offset": 10, "node_id": "n504"}},
        {"kind": "tool_request", "related_to": "n504", "payload": [{"name": "shell"}]},
        {"kind": "toas_provenance", "source_message_id": "n504", "payload": {}},
        {"kind": "legacy_ref", "message_id": "n504", "payload": {}},
        {
            "kind": "surface_rebind",
            "payload": {
                "surface_id": "s1",
                "from_head_id": "n504",
                "to_head_id": "n505",
                "reason": "r",
            },
        },
        {
            "kind": "surface_guardrail",
            "payload": {
                "surface_id": "s1",
                "candidate_parent_id": "n504",
                "decision": "allow",
                "reason": "r",
                "override": False,
            },
        },
        {
            "kind": "session_successor",
            "payload": {
                "predecessor_path": "a.md",
                "successor_path": "b.md",
                "continuation_parent_id": "n504",
                "seed_prompt_ref": "p",
            },
        },
        {
            "kind": "command_request",
            "related_to": "n504",
            "payload": {"id": "c1", "command": "/x", "args": [], "target_head_id": "n504"},
        },
        {
            "kind": "compaction_projection",
            "payload": {
                "projection_message_id": "n504",
                "source_head_id": "n504",
                "source_message_ids": ["n1", "n504", "n505"],
                "prompt_ref": "p",
                "selected": True,
            },
        },
        {
            "kind": "concept_graph_projection",
            "payload": {
                "projection_message_id": "n505",
                "source_head_id": "n505",
                "source_message_ids": ["n1", "n504"],
                "prompt_ref": "p",
                "selected": True,
            },
        },
        {"kind": "run", "payload": {"run_id": "r1", "status": "ok"}},
    ]

    result = stitch_duplicate_siblings(events, source="events.jsonl")

    assert result.status == "stitched"
    assert len(result.collapsed) == 1
    assert result.collapsed[0].duplicate_id == "n504"
    assert result.collapsed[0].canonical_id == "n348"
    assert len(result.reparented) == 1
    assert result.reparented[0].message_id == "n505"
    assert result.reparented[0].old_parent_id == "n504"
    assert result.reparented[0].new_parent_id == "n348"
    assert result.remapped_record_count == 11
    assert result.remapped_field_count == 14

    repaired_messages = {e["id"]: e for e in result.repaired_events if "role" in e}
    assert set(repaired_messages) == {"n1", "n348", "n349", "n505"}
    assert repaired_messages["n505"]["parent"] == "n348"

    by_kind = {e["kind"]: e for e in result.repaired_events if "kind" in e}
    assert by_kind["llm_call"]["payload"]["message_id"] == "n348"
    assert by_kind["anchor"]["payload"]["node_id"] == "n348"
    assert by_kind["tool_request"]["related_to"] == "n348"
    assert by_kind["toas_provenance"]["source_message_id"] == "n348"
    assert by_kind["legacy_ref"]["message_id"] == "n348"
    assert by_kind["surface_rebind"]["payload"]["from_head_id"] == "n348"
    assert by_kind["surface_rebind"]["payload"]["to_head_id"] == "n505"
    assert by_kind["surface_guardrail"]["payload"]["candidate_parent_id"] == "n348"
    assert by_kind["session_successor"]["payload"]["continuation_parent_id"] == "n348"
    assert by_kind["command_request"]["related_to"] == "n348"
    assert by_kind["command_request"]["payload"]["target_head_id"] == "n348"
    assert by_kind["compaction_projection"]["payload"]["projection_message_id"] == "n348"
    assert by_kind["compaction_projection"]["payload"]["source_head_id"] == "n348"
    assert by_kind["compaction_projection"]["payload"]["source_message_ids"] == [
        "n1",
        "n348",
        "n505",
    ]
    assert by_kind["concept_graph_projection"]["payload"]["source_message_ids"] == ["n1", "n348"]
    # Non-message records without message references are preserved verbatim.
    assert by_kind["run"] == {"kind": "run", "payload": {"run_id": "r1", "status": "ok"}}


def test_stitch_cascades_across_multi_level_duplicates_and_respects_channels_and_real_n0():
    events = [
        {"id": "n0", "parent": None, "role": "system", "content": "real root", "metadata": {}},
        {"id": "m_aaa", "parent": "n0", "role": "user", "content": "hi", "metadata": {}},
        {"id": "m_bbb", "parent": "m_aaa", "role": "assistant", "content": "hello", "metadata": {}},
        # Duplicate user + duplicate assistant cascade, then distinct user child
        {"id": "m_ccc", "parent": "n0", "role": "user", "content": "hi", "metadata": {}},
        {"id": "m_ddd", "parent": "m_ccc", "role": "assistant", "content": "hello", "metadata": {}},
        {"id": "m_eee", "parent": "m_ddd", "role": "user", "content": "next", "metadata": {}},
        # Same content on a distinct side channel must NOT collapse
        {
            "id": "m_side",
            "parent": "n0",
            "role": "user",
            "content": "hi",
            "metadata": {"channel": "side"},
        },
        # Duplicate on the same side channel MUST collapse
        {
            "id": "m_side_dup",
            "parent": "n0",
            "role": "user",
            "content": "hi",
            "metadata": {"channel": "side"},
        },
    ]

    result = stitch_duplicate_siblings(events)
    assert result.status == "stitched"
    assert [(c.duplicate_id, c.canonical_id, c.channel) for c in result.collapsed] == [
        ("m_ccc", "m_aaa", None),
        ("m_ddd", "m_bbb", None),
        ("m_side_dup", "m_side", "side"),
    ]
    assert [(r.message_id, r.old_parent_id, r.new_parent_id) for r in result.reparented] == [
        ("m_eee", "m_ddd", "m_bbb"),
    ]


def test_stitch_clean_journal_and_malformed_passthrough_failure():
    clean = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "hello", "metadata": {}},
        {"id": "n2", "parent": "n1", "role": "assistant", "content": "world", "metadata": {}},
    ]
    result = stitch_duplicate_siblings(clean)
    assert result.status == "clean"
    assert result.collapsed == ()
    assert result.reparented == ()
    assert list(result.repaired_events) == clean

    # Unrepairable missing-parent error still raises JournalIntegrityError
    broken = [
        {
            "id": "n2",
            "parent": "missing_parent",
            "role": "user",
            "content": "orphan",
            "metadata": {},
        },
        {"role": "user", "content": "missing id"},
    ]
    with pytest.raises(JournalIntegrityError, match="missing_parent"):
        stitch_duplicate_siblings(broken)


def test_stitch_events_file_modes_backup_and_index_rebuild(tmp_path: Path, monkeypatch):
    from datetime import datetime as real_datetime

    class _FixedDatetime:
        @staticmethod
        def now():
            return real_datetime(2026, 12, 31, 12, 0, 0)

    monkeypatch.setattr("toas.history_stitch.datetime", _FixedDatetime)
    events_path = tmp_path / "events.jsonl"
    events = [
        {"id": "n1", "parent": "n0", "role": "system", "content": "sys", "metadata": {}},
        {"id": "n2", "parent": "n1", "role": "user", "content": "dup", "metadata": {}},
        {"id": "n3", "parent": "n1", "role": "user", "content": "dup", "metadata": {}},
        {"id": "n4", "parent": "n3", "role": "assistant", "content": "reply", "metadata": {}},
        {"kind": "llm_call", "payload": {"message_id": "n3"}},
    ]
    write_jsonl_events_atomic(events_path, events)
    rebuild_index(str(events_path))

    # Validation errors
    with pytest.raises(ValueError, match="only one"):
        stitch_events_file(events_path, output_path=tmp_path / "out.jsonl", in_place=True)
    with pytest.raises(FileNotFoundError, match="not found"):
        stitch_events_file(tmp_path / "nope.jsonl")

    # Dry-run leaves file untouched
    dry = stitch_events_file(events_path)
    assert dry.result.status == "stitched"
    assert dry.output_path is None
    assert len(read_jsonl_events(events_path)) == 5

    # Output-only mode writes new file, leaves source untouched
    out_path = tmp_path / "repaired.jsonl"
    out_outcome = stitch_events_file(events_path, output_path=out_path)
    assert out_outcome.output_path == out_path
    assert fsck_logical_history(str(out_path)).ok
    assert len(read_jsonl_events(events_path)) == 5

    # In-place mode writes backup, repairs atomically, and rebuilds index
    applied = stitch_events_file(events_path, in_place=True, backup=True)
    assert applied.output_path == events_path
    assert applied.backup_path is not None and applied.backup_path.exists()
    assert applied.index_rebuilt is True
    assert fsck_logical_history(str(events_path)).ok
    indexed_ids = [mid for _, _, mid in read_index(index_path_for(str(events_path)))]
    assert indexed_ids == ["n1", "n2", "n4"]

    # Second in-place run on clean file is a no-op
    clean_again = stitch_events_file(events_path, in_place=True, backup=True)
    assert clean_again.result.status == "clean"
    assert clean_again.output_path is None
    assert clean_again.backup_path is None

    # Collision-safe backup naming and --no-backup path
    write_jsonl_events_atomic(events_path, events)
    Path(index_path_for(str(events_path))).unlink(missing_ok=True)
    Path(f"{index_path_for(str(events_path))}.meta").unlink(missing_ok=True)
    applied_no_idx = stitch_events_file(events_path, in_place=True, backup=True)
    assert applied_no_idx.backup_path is not None and applied_no_idx.backup_path.exists()
    assert applied_no_idx.backup_path.name == "events.jsonl.bak.20261231-120000.1"
    assert applied_no_idx.index_rebuilt is False

    write_jsonl_events_atomic(events_path, events)
    applied_no_bak = stitch_events_file(events_path, in_place=True, backup=False)
    assert applied_no_bak.backup_path is None


def test_cli_stitch_dispatch_dry_run_output_and_in_place(tmp_path: Path, monkeypatch, capsys):
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    events_path = toas_dir / "events.jsonl"
    events = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "root", "metadata": {}},
        {
            "id": "n2",
            "parent": "n1",
            "role": "user",
            "content": "same",
            "metadata": {"channel": "side"},
        },
        {
            "id": "n3",
            "parent": "n1",
            "role": "user",
            "content": "same",
            "metadata": {"channel": "side"},
        },
        {
            "id": "n4",
            "parent": "n3",
            "role": "assistant",
            "content": "ans",
            "metadata": {"channel": "side"},
        },
    ]
    events_path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    rebuild_index(str(events_path))
    monkeypatch.chdir(tmp_path)

    # Dry-run using default resolved events path
    monkeypatch.setattr(sys, "argv", ["toas", "stitch"])
    cli.main()
    out = capsys.readouterr().out
    assert "history stitch (dry-run):" in out
    assert "n3 -> n2 (parent=n1, role=user, channel=side)" in out
    assert "n4: n3 -> n2" in out
    assert "run with --in-place" in out

    # Explicit --output path
    out_file = tmp_path / "out.jsonl"
    monkeypatch.setattr(
        sys, "argv", ["toas", "stitch", str(events_path), "--output", str(out_file)]
    )
    cli.main()
    out = capsys.readouterr().out
    assert "history stitch (applied):" in out
    assert f"wrote: {out_file}" in out

    # Clean file with --output
    clean_out = tmp_path / "clean_out.jsonl"
    monkeypatch.setattr(sys, "argv", ["toas", "stitch", str(out_file), "-o", str(clean_out)])
    cli.main()
    out = capsys.readouterr().out
    assert "history stitch: clean" in out
    assert f"wrote: {clean_out}" in out

    # In-place repair with backup + index rebuild
    monkeypatch.setattr(sys, "argv", ["toas", "stitch", str(events_path), "--in-place"])
    cli.main()
    out = capsys.readouterr().out
    assert "history stitch (applied):" in out
    assert "backup:" in out
    assert "index: rebuilt" in out

    # In-place with --no-backup on already-clean file
    monkeypatch.setattr(
        sys, "argv", ["toas", "stitch", str(events_path), "--in-place", "--no-backup"]
    )
    cli.main()
    assert "history stitch: clean" in capsys.readouterr().out

    # Usage / error cases
    for bad_argv in (
        ["toas", "stitch", "--output"],
        ["toas", "stitch", "--bogus"],
        ["toas", "stitch", "a.jsonl", "b.jsonl"],
        ["toas", "stitch", str(events_path), "--in-place", "--output", str(out_file)],
        ["toas", "stitch", str(tmp_path / "missing.jsonl")],
    ):
        monkeypatch.setattr(sys, "argv", bad_argv)
        with pytest.raises(SystemExit):
            cli.main()
