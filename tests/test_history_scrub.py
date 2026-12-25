from __future__ import annotations

import io
import json
import sys
from gzip import open as gzip_open
from pathlib import Path

import pytest

from toas import cli
from toas.cli_scrub_commands import run_cli_scrub
from toas.cli_usage import SCRUB_USAGE, get_subcommand_help
from toas.graph_index_edges import index_path_for, read_index, rebuild_index
from toas.graph_integrity_edges import JournalIntegrityError, fsck_logical_history
from toas.history_scrub import (
    NeedleInputSpec,
    ScrubOptions,
    contains_needle,
    load_needles,
    read_jsonl_strict,
    render_restep_export,
    scrub_events,
    scrub_events_file,
    strip_bracketed_paste,
)
from toas.history_stitch import write_jsonl_events_atomic


class _FakeStream(io.StringIO):
    def __init__(self, text: str, *, tty: bool) -> None:
        super().__init__(text)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def _write_raw_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def test_needle_inputs_bracketed_paste_and_argv_refusal(tmp_path: Path, monkeypatch):
    needle_file = tmp_path / "needles.txt"
    needle_file.write_text("\x1b[200~SECRET_ALPHA\x1b[201~\r\n\nSECRET_BETA\n", encoding="utf-8")
    monkeypatch.setenv("TEST_SCRUB_ENV", "\x1b[200~SECRET_GAMMA\x1b[201~")

    loaded = load_needles(
        NeedleInputSpec(needle_files=(needle_file,), needle_envs=("TEST_SCRUB_ENV",))
    )
    assert loaded == ("SECRET_ALPHA", "SECRET_BETA", "SECRET_GAMMA")
    assert strip_bracketed_paste("\x1b[200~abc\x1b[201~") == "abc"

    # Explicit --needle-stdin and implicit piped stdin
    assert load_needles(
        NeedleInputSpec(use_stdin=True),
        stdin=_FakeStream("SECRET_ALPHA\nSECRET_ALPHA\n", tty=False),
    ) == ("SECRET_ALPHA",)
    assert load_needles(stdin=_FakeStream("PIPE_SECRET\n", tty=False)) == ("PIPE_SECRET",)

    # Interactive getpass fallback with bracketed paste
    assert load_needles(
        stdin=_FakeStream("", tty=True),
        getpass_fn=lambda _p: "\x1b[200~TTY_SECRET\x1b[201~\n",
    ) == ("TTY_SECRET",)

    # Error cases (never echo secret)
    with pytest.raises(FileNotFoundError, match="needle file not found"):
        load_needles(NeedleInputSpec(needle_files=(tmp_path / "missing.txt",)))
    monkeypatch.delenv("MISSING_SCRUB_ENV", raising=False)
    with pytest.raises(ValueError, match="unset or empty"):
        load_needles(NeedleInputSpec(needle_envs=("MISSING_SCRUB_ENV",)))
    with pytest.raises(ValueError, match="no secret needles"):
        load_needles(stdin=_FakeStream("\n", tty=True), getpass_fn=lambda _p: "\x1b[200~\x1b[201~")

    # Raw --needle on CLI argv is rejected without echoing the value
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    for argv in (
        ["--needle", "DO_NOT_ECHO"],
        ["--needle=DO_NOT_ECHO"],
        ["--bogus=DO_NOT_ECHO"],
    ):
        with pytest.raises(SystemExit) as excinfo:
            run_cli_scrub(argv, default_events_path=events_path)
        assert "DO_NOT_ECHO" not in str(excinfo.value)


def test_scrub_m1_attached_tool_result_command_result_and_llm_call_full_trace():
    secret = "tok_super_secret_12345"
    events = [
        {"id": "n1", "parent": "n0", "role": "system", "content": "sys", "metadata": {}},
        {"id": "m1", "parent": "n1", "role": "user", "content": "run check", "metadata": {}},
        # m1-attached tool_result carries the secret while m1 itself is clean
        {
            "kind": "tool_result",
            "related_to": "m1",
            "payload": {"ok": True, "nested": ["clean", f"leaked={secret}"]},
        },
        # Tainted adopted branch off m1 + abandoned clean child
        {
            "id": "m_bad",
            "parent": "m1",
            "role": "assistant",
            "content": f"saw {secret}",
            "metadata": {},
        },
        {
            "id": "m_bad_child",
            "parent": "m_bad",
            "role": "user",
            "content": "followup",
            "metadata": {},
        },
        # Orphaned non-message records referencing m_bad / m_bad_child / c1
        {"kind": "anchor", "payload": {"offset": 5, "node_id": "m_bad"}},
        {"kind": "jump", "payload": {"head_id": "m_bad_child"}},
        {"kind": "head", "head_id": "m_bad"},
        {"kind": "surface_bind", "related_to": "m_bad", "payload": {"surface_id": "s1"}},
        {
            "kind": "compaction_projection",
            "payload": {
                "projection_message_id": "n1",
                "source_message_ids": ["n1", "m_bad"],
                "prompt_ref": "p",
            },
        },
        {
            "kind": "command_request",
            "related_to": "m_bad",
            "payload": {"id": "c_bad", "command": "/status", "args": []},
        },
        {"kind": "command_result", "related_to": "c_bad", "payload": {"ok": True, "content": "ok"}},
        # Direct taint on command_result attached to clean command_request on m1
        {
            "kind": "command_request",
            "related_to": "m1",
            "payload": {"id": "c_clean", "command": "/env", "args": []},
        },
        {
            "kind": "command_result",
            "related_to": "c_clean",
            "payload": {"ok": True, "content": f"SECRET={secret}"},
        },
        # Direct taint on llm_call full trace attached to a clean message
        {
            "id": "m_clean",
            "parent": "m1",
            "role": "assistant",
            "content": "clean elided output",
            "metadata": {},
        },
        {
            "kind": "llm_call",
            "payload": {
                "message_id": "m_clean",
                "trace_mode": "full",
                "messages": [{"role": "user", "content": f"trace {secret}"}],
            },
        },
        # Clean state transition vs tainted state transition cascade
        {"kind": "state_transition", "transition_id": "st_bad", "status": "done", secret: "k"},
        {"kind": "state_observation", "transition_id": "st_bad", "observation": {"ok": True}},
        # Clean sibling tip (active mainline tip)
        {
            "id": "m_clean_tip",
            "parent": "m_clean",
            "role": "user",
            "content": "next",
            "metadata": {},
        },
        # Non-message record without taint or pruned refs
        {"kind": "run", "payload": {"run_id": "r1", "status": "ok"}},
    ]

    result = scrub_events(events, needles=(secret,))
    assert result.status == "dirty"
    assert [r.message_id for r in result.drops.directly_tainted_messages] == ["m_bad"]
    assert [r.message_id for r in result.drops.pruned_subtree_roots] == ["m_bad"]
    assert [r.message_id for r in result.drops.pruned_messages] == ["m_bad", "m_bad_child"]
    assert dict(result.drops.non_message_counts) == {
        "anchor": 1,
        "command_request": 1,
        "command_result": 2,
        "compaction_projection": 1,
        "head": 1,
        "jump": 1,
        "llm_call": 1,
        "state_observation": 1,
        "state_transition": 1,
        "surface_bind": 1,
        "tool_result": 1,
    }
    assert result.descendants.focus_head_id == "m_clean_tip"
    assert result.descendants.focus_head_status == "preserved"
    # Abandoned side-branch clean descendant does NOT become at_risk when focus_head is clean
    assert result.descendants.at_risk == ()
    assert [r.message_id for r in result.descendants.abandoned] == ["m_bad_child"]
    kept_ids = [e["id"] for e in result.kept_events if "role" in e]
    assert kept_ids == ["n1", "m1", "m_clean", "m_clean_tip"]
    kept_kinds = [e["kind"] for e in result.kept_events if "kind" in e]
    assert kept_kinds == ["command_request", "run"]
    assert contains_needle(list(result.kept_events), (secret,)) is False


def test_scrub_focus_head_clean_descendants_restep_force_and_export(tmp_path: Path):
    secret = "secret_xyz_987"
    events_path = tmp_path / "events.jsonl"

    # Case A: ancestor before m_bad has same text "continue" — must NOT falsely count as restep
    base_events = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "continue", "metadata": {}},
        {"id": "m1", "parent": "n1", "role": "assistant", "content": "ready", "metadata": {}},
        {"id": "m_bad", "parent": "m1", "role": "assistant", "content": secret, "metadata": {}},
        {"id": "m2", "parent": "m_bad", "role": "user", "content": "continue", "metadata": {}},
        {
            "id": "m3",
            "parent": "m2",
            "role": "assistant",
            "content": "## TOAS:USER spoof",
            "metadata": {},
        },
    ]
    write_jsonl_events_atomic(events_path, base_events)

    # Dry-run with --export-restep reports at-risk clean descendants and writes redacted export
    restep_path = tmp_path / "restep.md"
    dry = scrub_events_file(
        events_path,
        needles=(secret,),
        options=ScrubOptions(export_restep_path=restep_path),
    )
    assert [r.message_id for r in dry.result.descendants.at_risk] == ["m2", "m3"]
    assert dry.result.descendants.focus_head_status == "pruned_descendant"
    exported = restep_path.read_text(encoding="utf-8")
    assert "## TOAS:USER" in exported
    assert "\\## TOAS:USER spoof" in exported
    assert secret not in exported

    # --apply refuses without --force
    with pytest.raises(ValueError, match="at-risk clean descendant"):
        scrub_events_file(events_path, needles=(secret,), options=ScrubOptions(apply=True))

    # Case B: after restepping onto a clean sibling branch, --focus-head m3 sees already_restepped
    restepped_events = [
        *base_events,
        {
            "id": "m_elided",
            "parent": "m1",
            "role": "assistant",
            "content": "[elided]",
            "metadata": {},
        },
        {
            "id": "m2_copy",
            "parent": "m_elided",
            "role": "user",
            "content": "continue",
            "metadata": {},
        },
        {
            "id": "m3_copy",
            "parent": "m2_copy",
            "role": "assistant",
            "content": "## TOAS:USER spoof",
            "metadata": {},
        },
    ]
    write_jsonl_events_atomic(events_path, restepped_events)
    applied_restep = scrub_events_file(
        events_path,
        needles=(secret,),
        options=ScrubOptions(focus_head="m3", apply=True, backup=False),
    )
    assert applied_restep.result.status == "scrubbed"
    assert applied_restep.result.descendants.at_risk == ()
    assert [r.message_id for r in applied_restep.result.descendants.already_restepped] == [
        "m2",
        "m3",
    ]
    assert fsck_logical_history(str(events_path)).ok

    # Case C: --force drops un-duplicated clean descendants on focused head
    write_jsonl_events_atomic(events_path, base_events)
    forced = scrub_events_file(
        events_path,
        needles=(secret,),
        options=ScrubOptions(apply=True, force=True, backup=False),
    )
    assert forced.result.status == "scrubbed"
    assert [e["id"] for e in forced.result.kept_events] == ["n1", "m1"]

    # Missing explicit --focus-head errors cleanly
    with pytest.raises(ValueError, match="focus head not found"):
        scrub_events(base_events, needles=(secret,), focus_head="does_not_exist")

    # Channel-only and empty-journal focus-head resolution + directly tainted focus head
    channel_events = [
        {
            "id": "c1",
            "parent": "n0",
            "role": "user",
            "content": secret,
            "metadata": {"channel": "sidebar"},
        }
    ]
    ch_res = scrub_events(channel_events, needles=(secret,))
    assert ch_res.descendants.focus_head_id == "c1"
    assert ch_res.descendants.focus_head_status == "pruned_tainted"
    empty_res = scrub_events([], needles=(secret,))
    assert empty_res.descendants.focus_head_id is None
    assert empty_res.descendants.focus_head_status == "none"

    # Root-tainted message with parent=None and clean child
    root_tainted = [
        {"id": "root_bad", "parent": None, "role": "user", "content": secret, "metadata": {}},
        {
            "id": "root_child",
            "parent": "root_bad",
            "role": "assistant",
            "content": "ok",
            "metadata": {},
        },
    ]
    root_res = scrub_events(root_tainted, needles=(secret,))
    assert [r.message_id for r in root_res.descendants.at_risk] == ["root_child"]


def test_strict_newline_parsing_unicode_separators_and_drop_malformed(tmp_path: Path):
    secret = "secret_line_sep"
    events_path = tmp_path / "events.jsonl"
    valid_unicode = json.dumps(
        {
            "id": "m1",
            "parent": "n0",
            "role": "user",
            "content": "alpha\u2028beta\u2029gamma\x85delta",
            "metadata": {},
        },
        ensure_ascii=False,
    )
    tainted_msg = json.dumps(
        {"id": "m_bad", "parent": "m1", "role": "assistant", "content": secret, "metadata": {}},
        ensure_ascii=False,
    )
    # Include blank lines, invalid JSON with secret, and non-dict JSON
    _write_raw_lines(
        events_path,
        [
            valid_unicode,
            "",
            f'{{"broken": "{secret}"',
            "[1, 2, 3]",
            tainted_msg,
        ],
    )

    events, malformed = read_jsonl_strict(events_path, needles=(secret,))
    assert len(events) == 2
    assert events[0]["content"] == "alpha\u2028beta\u2029gamma\x85delta"
    assert [(m.line_number, m.tainted) for m in malformed] == [(3, True), (4, False)]

    # Dry-run reports malformed lines without leaking raw line content
    dry = scrub_events_file(events_path, needles=(secret,))
    assert len(dry.result.drops.malformed_lines) == 2
    assert dry.result.drops.dropped_malformed_count == 0

    # --apply refuses without --drop-malformed
    with pytest.raises(ValueError, match="--drop-malformed"):
        scrub_events_file(events_path, needles=(secret,), options=ScrubOptions(apply=True))

    # --apply --drop-malformed drops malformed lines and preserves \u2028/\u2029/\x85
    applied = scrub_events_file(
        events_path,
        needles=(secret,),
        options=ScrubOptions(apply=True, drop_malformed=True, backup=False),
    )
    assert applied.result.drops.dropped_malformed_count == 2
    reloaded, reload_malformed = read_jsonl_strict(events_path)
    assert reload_malformed == ()
    assert len(reloaded) == 1
    assert reloaded[0]["content"] == "alpha\u2028beta\u2029gamma\x85delta"


def test_sealed_segments_warnings_and_no_op_and_index_rebuild(tmp_path: Path):
    secret = "sealed_secret_777"
    toas_dir = tmp_path / ".toas"
    segments_dir = toas_dir / "segments"
    segments_dir.mkdir(parents=True)
    events_path = toas_dir / "events.jsonl"

    seg_gz = segments_dir / "000001-events.jsonl.gz"
    seg_gz_bytes = (
        json.dumps({"id": "s1", "parent": "n0", "role": "user", "content": secret, "metadata": {}})
        + "\n"
    ).encode("utf-8")
    with gzip_open(str(seg_gz), "wb") as handle:
        handle.write(seg_gz_bytes)

    seg_plain = toas_dir / "000002-events.jsonl"
    _write_raw_lines(
        seg_plain,
        [
            "",
            "[1, 2]",
            f"raw malformed {secret}",
            json.dumps({"kind": "tool_result", "payload": {"out": secret}}),
        ],
    )
    # Non-segment file is ignored
    (segments_dir / "notes.txt").write_text(secret, encoding="utf-8")

    # Start with clean hot journal -> zero-hit no-op skip even with apply=True
    clean_events = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "clean", "metadata": {}}
    ]
    write_jsonl_events_atomic(events_path, clean_events)
    rebuild_index(str(events_path))
    idx_file = Path(index_path_for(str(events_path)))
    mtime_before = events_path.stat().st_mtime_ns

    noop = scrub_events_file(events_path, needles=(secret,), options=ScrubOptions(apply=True))
    assert noop.result.status == "clean"
    assert noop.output_path is None
    assert noop.backup_path is None
    assert noop.index_rebuilt is False
    assert events_path.stat().st_mtime_ns == mtime_before
    assert [(h.path.name, h.hit_count) for h in noop.result.sealed_segment_hits] == [
        ("000001-events.jsonl.gz", 1),
        ("000002-events.jsonl", 2),
    ]

    # Now add a tainted branch and verify --output and --apply with backup + index rebuild
    dirty_events = [
        *clean_events,
        {"id": "n2", "parent": "n1", "role": "assistant", "content": secret, "metadata": {}},
    ]
    write_jsonl_events_atomic(events_path, dirty_events)
    rebuild_index(str(events_path))

    out_path = tmp_path / "scrubbed_copy.jsonl"
    written = scrub_events_file(
        events_path, needles=(secret,), options=ScrubOptions(output_path=out_path)
    )
    assert written.output_path == out_path
    assert len(read_jsonl_strict(events_path)[0]) == 2
    assert len(read_jsonl_strict(out_path)[0]) == 1

    applied = scrub_events_file(events_path, needles=(secret,), options=ScrubOptions(apply=True))
    assert applied.backup_path is not None and applied.backup_path.exists()
    assert applied.index_rebuilt is True
    assert [mid for _, _, mid in read_index(str(idx_file))] == ["n1"]
    # Sealed segments remain untouched
    with gzip_open(str(seg_gz), "rb") as handle:
        assert handle.read() == seg_gz_bytes


def test_verification_guards_and_sanitization(tmp_path: Path):
    # JSON-syntax needle triggers post-scrub verification failure if present in serialized output
    events_path = tmp_path / "events.jsonl"
    write_jsonl_events_atomic(
        events_path,
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "hi", "metadata": {}},
            {"kind": "command_result", "related_to": "c1", "payload": {"ok": True}},
        ],
    )
    # Force a dirty status via a tainted record so --apply reaches _verify_candidate_output
    write_jsonl_events_atomic(
        events_path,
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "hi", "metadata": {}},
            {"id": "n2", "parent": "n1", "role": "user", "content": '"ok": true', "metadata": {}},
            {"kind": "command_result", "related_to": "c1", "payload": {"ok": True}},
        ],
    )
    with pytest.raises(RuntimeError, match="post-scrub verification failed"):
        scrub_events_file(events_path, needles=('"ok": true',), options=ScrubOptions(apply=True))

    # Broken surviving graph raises JournalIntegrityError before writing
    write_jsonl_events_atomic(
        events_path,
        [
            {
                "id": "n1",
                "parent": "missing_parent",
                "role": "user",
                "content": "ok",
                "metadata": {},
            },
            {"id": "n2", "parent": "n1", "role": "user", "content": "SECRET", "metadata": {}},
        ],
    )
    with pytest.raises(JournalIntegrityError, match="missing_parent"):
        scrub_events_file(events_path, needles=("SECRET",), options=ScrubOptions(apply=True))

    # Message without id that is directly tainted is still dropped, and unknown role renders safely
    no_id_tainted = [{"role": "custom_role", "content": "SECRET"}]
    res = scrub_events(no_id_tainted, needles=("SECRET",))
    assert res.status == "dirty"
    assert res.kept_events == ()
    rendered = render_restep_export(
        ({"role": "custom_role", "content": "text"},),
        focus_head_id=None,
        needles=("SECRET",),
    )
    assert "## TOAS:CUSTOM_ROLE" in rendered

    # File validation errors
    with pytest.raises(ValueError, match="only one"):
        scrub_events_file(
            events_path,
            needles=("SECRET",),
            options=ScrubOptions(apply=True, output_path=tmp_path / "out.jsonl"),
        )
    with pytest.raises(ValueError, match="no secret needles"):
        scrub_events_file(events_path, needles=())
    with pytest.raises(FileNotFoundError, match="events file not found"):
        scrub_events_file(tmp_path / "missing.jsonl", needles=("SECRET",))


def test_cli_scrub_dispatch_and_formatting(tmp_path: Path, monkeypatch, capsys):
    assert get_subcommand_help("scrub") == SCRUB_USAGE

    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    events_path = toas_dir / "events.jsonl"
    segments_dir = toas_dir / "segments"
    segments_dir.mkdir()
    secret = "cli_secret_value_42"
    (segments_dir / "000001-events.jsonl").write_text(
        json.dumps(
            {"id": "old1", "parent": "n0", "role": "user", "content": secret, "metadata": {}}
        )
        + "\n",
        encoding="utf-8",
    )
    needle_file = tmp_path / "needle.txt"
    needle_file.write_text(secret + "\n", encoding="utf-8")

    events = [
        {"id": "n1", "parent": "n0", "role": "system", "content": "sys", "metadata": {}},
        {"id": "n2", "parent": "n1", "role": "user", "content": "run", "metadata": {}},
        {"kind": "tool_result", "related_to": "n2", "payload": {"out": secret}},
        {"id": "n3_bad", "parent": "n2", "role": "assistant", "content": secret, "metadata": {}},
        {"id": "n4_abandoned", "parent": "n3_bad", "role": "user", "content": "ab", "metadata": {}},
        {
            "id": "n3_clean",
            "parent": "n2",
            "role": "assistant",
            "content": "elided",
            "metadata": {},
        },
        {"id": "n4_clean", "parent": "n3_clean", "role": "user", "content": "next", "metadata": {}},
    ]
    _write_raw_lines(
        events_path,
        [*(json.dumps(e) for e in events), "{bad json"],
    )
    rebuild_index(str(events_path))
    monkeypatch.chdir(tmp_path)

    # Dry-run via cli.main() using default resolved events path
    monkeypatch.setattr(sys, "argv", ["toas", "scrub", "--needle-file", str(needle_file)])
    cli.main()
    dry_out = capsys.readouterr().out
    assert "history scrub (dry-run):" in dry_out
    assert f"lengths=[{len(secret)}]" in dry_out
    assert "pruned subtree roots: n3_bad (role=assistant)" in dry_out
    assert "tainted messages: n3_bad (role=assistant)" in dry_out
    assert "dropped non-message records: tool_result=1" in dry_out
    assert "malformed lines: 1 (lines: 8; tainted=0)" in dry_out
    assert (
        "abandoned side-branch clean descendants (outside focus_head): n4_abandoned (role=user)"
        in dry_out
    )
    assert "WARNING: sealed segment" in dry_out
    assert secret not in dry_out

    # Dry-run targeting n4_abandoned shows at-risk + already-restepped check and --export-restep
    restep_out = tmp_path / "restep.md"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "toas",
            "scrub",
            "--needle-file",
            str(needle_file),
            "--focus-head",
            "n4_abandoned",
            "--export-restep",
            str(restep_out),
        ],
    )
    cli.main()
    focus_out = capsys.readouterr().out
    assert "at-risk clean descendants on focus_head: n4_abandoned (role=user)" in focus_out
    assert "restep export:" in focus_out
    assert secret not in focus_out

    # --output mode
    out_copy = tmp_path / "out.jsonl"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "toas",
            "scrub",
            str(events_path),
            "--needle-file",
            str(needle_file),
            "--drop-malformed",
            "-o",
            str(out_copy),
        ],
    )
    cli.main()
    write_out = capsys.readouterr().out
    assert "history scrub (written):" in write_out
    assert f"wrote: {out_copy}" in write_out

    # --apply mode with --needle-env and --drop-malformed
    monkeypatch.setenv("SCRUB_CLI_SECRET", secret)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "toas",
            "scrub",
            "--needle-env",
            "SCRUB_CLI_SECRET",
            "--drop-malformed",
            "--apply",
        ],
    )
    cli.main()
    apply_out = capsys.readouterr().out
    assert "history scrub (applied):" in apply_out
    assert "backup:" in apply_out
    assert "index: rebuilt" in apply_out
    assert secret not in apply_out

    # Second --apply is clean no-op (exercising --needle-stdin and --no-backup flags)
    run_cli_scrub(
        ["--needle-stdin", "--apply", "--no-backup", "--force"],
        default_events_path=events_path,
        stdin=_FakeStream(secret + "\n", tty=False),
    )
    clean_out = capsys.readouterr().out
    assert "history scrub (clean):" in clean_out

    # Also test already-restepped formatting branch
    events_restep = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "hi", "metadata": {}},
        {"id": "n2_bad", "parent": "n1", "role": "assistant", "content": secret, "metadata": {}},
        {"id": "n3_dup", "parent": "n2_bad", "role": "user", "content": "same", "metadata": {}},
        {"id": "n2_ok", "parent": "n1", "role": "assistant", "content": "ok", "metadata": {}},
        {"id": "n3_ok", "parent": "n2_ok", "role": "user", "content": "same", "metadata": {}},
    ]
    restep_events_path = tmp_path / "restep_events.jsonl"
    write_jsonl_events_atomic(restep_events_path, events_restep)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "toas",
            "scrub",
            str(restep_events_path),
            "--needle-env",
            "SCRUB_CLI_SECRET",
            "--focus-head",
            "n3_dup",
        ],
    )
    cli.main()
    assert (
        "already-restepped descendants (safe to prune): n3_dup (role=user)"
        in capsys.readouterr().out
    )

    # Bad CLI invocations
    for bad_argv in (
        ["toas", "scrub", "--needle-file"],
        ["toas", "scrub", "--unknown"],
        ["toas", "scrub", "a.jsonl", "b.jsonl"],
        ["toas", "scrub", "--apply", "--output", str(out_copy)],
        ["toas", "scrub", str(tmp_path / "missing.jsonl"), "--needle-env", "SCRUB_CLI_SECRET"],
    ):
        monkeypatch.setattr(sys, "argv", bad_argv)
        with pytest.raises(SystemExit):
            cli.main()
