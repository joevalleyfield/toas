from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

import pytest

from toas.cli import run_session_continue
from toas.graph import (
    list_heads,
    message_lineage,
    read_log,
    write_compaction_projection_record,
    write_config_override_record,
    write_message_events,
    write_surface_bind_record,
    write_surface_select_record,
)
from toas.prompts import load_prompt_ref
from toas.runtime.session_replay import render_successor_replay
from toas.runtime.session_rotation import (
    _leading_graph_start,
    _resolve_target_path,
    continuation_blocker,
    continue_session,
    restoration_commands,
    restoration_plan,
    rotation_blocker,
    suggested_continuation_name,
    suggested_rotation_name,
)
from toas.runtime.session_seed import ContinuationSeed, _seed_message
from toas.runtime.step_context_runtime import build_runtime_context
from toas.step import parse_transcript, step


def _handoff(*, files: str = "$ cat src/toas/step.py", commands: str = "$ jj status") -> str:
    return f"""# Handoff Summary

## Current Objective
Implement explicit transcript continuation without journal rotation.

## Working State
Compaction is complete.

## Plans
- active: continue

## Observations
History is durable.

## Actions Taken
- compacted

## Commits / Change History
No commit.

## Policy / Procedure Updates
Continuation is explicit.

## Open Questions
None.

## Next Best Step
Restore context.

## Context to Preserve Verbatim

### Files to Restore
{files}

### Commands to Run
{commands}"""


def _compacted_repo(
    tmp_path: Path,
    *,
    handoff: str | None = None,
    newline: str = "\n",
    user_prefix: str = "",
) -> tuple[Path, str]:
    content = _handoff() if handoff is None else handoff
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)
    write_message_events(
        str(events_path),
        [
            {"role": "user", "content": "old work"},
            {"role": "assistant", "content": "old answer"},
            {"role": "user", "content": f"{user_prefix}/compact"},
            {"role": "assistant", "content": content, "provenance": {"source": "llm_compaction"}},
        ],
        timestamp_fn=lambda: 1,
    )
    session_path = tmp_path / ".toas" / "session.md"
    normalized = (
        "## TOAS:USER\n\nold work\n\n"
        "## TOAS:ASSISTANT\n\nold answer\n\n"
        f"## TOAS:USER\n\n{user_prefix}/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{content}\n"
    )
    with session_path.open("w", encoding="utf-8", newline="") as stream:
        stream.write(normalized.replace("\n", newline))
    return session_path, content


def test_continuation_prunes_only_unshared_predecessor_spills_and_expired_orphans(tmp_path):
    predecessor, _handoff_text = _compacted_repo(
        tmp_path,
        handoff=_handoff(files="$ cat .toas/scratch/ib_handoff.txt"),
    )
    with predecessor.open("a") as stream:
        stream.write("\n## TOAS:USER\n\nstdin=ib_predecessor and ib_predecessor_longer\n")
    # This configured path and the inactive bound path both remain working surfaces.
    toas_dir = predecessor.parent
    (toas_dir / "config.toml").write_text('[session]\ntranscript_path = " notes.md "\n')
    (tmp_path / "notes.md").write_text("stdin=ib_configured")
    (tmp_path / "overlay.md").write_text("stdin=ib_overlay")
    (tmp_path / "bound.md").write_text("cat .toas/scratch/ib_bound.txt")
    (toas_dir / "session-other.md").write_text("ib_other and ib_predecessor_longer")
    (tmp_path / "unbound.md").write_text("cat .toas/scratch/ib_orphan.txt")
    events = toas_dir / "events.jsonl"
    write_config_override_record(str(events), {"session": {"transcript_path": "overlay.md"}})
    write_surface_bind_record(str(events), surface_id="missing", transcript_path="missing.md")
    write_surface_bind_record(str(events), surface_id="side", transcript_path=" bound.md ")
    write_surface_bind_record(
        str(events), surface_id="selected", transcript_path=".toas/session.md"
    )
    write_surface_select_record(str(events), surface_id="selected")
    authored = predecessor.read_bytes()
    journal = events.read_bytes()

    scratch = toas_dir / "scratch"
    scratch.mkdir()
    keep = {
        "ib_handoff.txt",
        "ib_configured.txt",
        "ib_bound.txt",
        "ib_other.txt",
        "ib_predecessor_longer.txt",
        "ib_recent.txt",
        "ib_overlay.txt",
        "sc_queue.txt",
        "ib_custom.bin",
    }
    drop = {"ib_predecessor.txt", "ib_orphan.txt"}
    aged = time.time() - 15 * 24 * 60 * 60
    for name in keep | drop:
        path = scratch / name
        path.write_text(name)
        if name not in {"ib_recent.txt", "ib_predecessor.txt"}:
            os.utime(path, (aged, aged))
    outside = tmp_path / "outside"
    outside.write_text("outside bytes")
    os.utime(outside, (aged, aged))
    symlink = scratch / "ib_symlink.txt"
    try:
        symlink.symlink_to(outside)
    except OSError:
        pass
    else:
        keep.add(symlink.name)

    assert continue_session(workdir=tmp_path)["status"] == "suggested"
    assert {path.name for path in scratch.iterdir()} == keep | drop
    assert events.read_bytes() == journal

    result = continue_session(workdir=tmp_path, accepted_name="next", exclude_tail=True)

    assert result["status"] == "continued"
    assert result["predecessor_path"] == ".toas/session.md"
    assert {path.name for path in scratch.iterdir()} == keep
    assert outside.read_text() == "outside bytes"
    assert predecessor.read_bytes() == authored
    assert events.read_bytes().startswith(journal)
    assert read_log(str(events))[-1]["kind"] == "session_successor"


@pytest.mark.parametrize("invalid_binding", [False, True])
def test_continuation_keeps_spill_if_working_transcript_cannot_be_read(tmp_path, invalid_binding):
    predecessor, _handoff_text = _compacted_repo(tmp_path)
    if invalid_binding:
        write_surface_bind_record(
            str(predecessor.parent / "events.jsonl"),
            surface_id="damaged",
            transcript_path="invalid\x00.md",
        )
    else:
        (predecessor.parent / "session-damaged.md").write_bytes(b"\xff")
    scratch = predecessor.parent / "scratch"
    scratch.mkdir()
    candidate = scratch / "ib_old.txt"
    candidate.write_text("old")
    os.utime(candidate, (1, 1))

    assert continue_session(workdir=tmp_path, accepted_name="next")["status"] == "continued"
    assert candidate.read_text() == "old"


def test_continuation_leaves_symlinked_scratch_directory_alone(tmp_path):
    predecessor, _handoff_text = _compacted_repo(tmp_path)
    outside = tmp_path / "external"
    outside.mkdir()
    candidate = outside / "ib_old.txt"
    candidate.write_text("old")
    os.utime(candidate, (1, 1))
    scratch = predecessor.parent / "scratch"
    try:
        scratch.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        if os.name != "nt" or exc.winerror != 1314:
            raise
        # A junction exercises the same resolved-directory boundary on Windows.
        subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(scratch), str(outside)],
            check=True,
            capture_output=True,
            timeout=5,
        )

    assert continue_session(workdir=tmp_path, accepted_name="next")["status"] == "continued"
    assert candidate.read_text() == "old"


@pytest.mark.parametrize("role", ["system", "user"])
def test_continue_preserves_edited_fence_seed_and_refreshes_grants(tmp_path, role):
    path, handoff = _compacted_repo(tmp_path)
    path.with_name("config.toml").write_text('[shell]\nallowed_commands = ["echo"]\n')
    seed = load_prompt_ref("code-fences").replace("Pragmatic Senior Engineer", "Local reviewer")
    seed += "\n\nKeep my edits."
    path.write_text(
        f"## TOAS:{role.upper()}\n\n{seed}\n\n## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n"
    )
    before = path.read_bytes()
    journal = path.with_name("events.jsonl")
    prefix = journal.read_bytes()
    out = continue_session(workdir=tmp_path, accepted_name="edited")
    opening = parse_transcript((tmp_path / out["successor_path"]).read_text())[0]
    assert opening["role"] == role
    assert "Local reviewer" in opening["content"] and opening["content"].endswith("Keep my edits.")
    assert "allowed commands (shell.allowed_commands): echo\n" in opening["content"]
    assert "python exec toolset=toas" in opening["content"]
    assert path.read_bytes() == before and journal.read_bytes().startswith(prefix)
    assert read_log(str(journal))[-1]["payload"]["seed_prompt_ref"] == (
        "session-start/templates/pragmatic-fence-read_v1"
    )


@pytest.mark.parametrize(
    "body",
    [
        "What is the next step?",
        "/prompt code-fences",
        "$ echo hello",
        "```bash exec\necho hello\n```",
        "### TOAS SEED\n\n/pwd",
        "### TOAS SEED\n\n$ echo hello",
        "### TOAS SEED\n\n```bash exec\necho hello\n```",
        "```inert\n### TOAS SEED\n\nAct as a reviewer.\n```",
        "### TOAS SEED\n\ncommand: echo hello",
        "### TOAS SEED\n\n<!-- TOAS:POLICY -->\n/shell add echo\n<!-- /TOAS:POLICY -->",
    ],
)
def test_continue_falls_back_for_questions_and_intents(tmp_path, body):
    path, _ = _compacted_repo(tmp_path)
    path.write_text(path.read_text().replace("old work", body))
    out = continue_session(workdir=tmp_path, accepted_name="fallback")
    opening = parse_transcript((tmp_path / out["successor_path"]).read_text())[0]
    assert opening["content"].startswith("### TOAS ROLE & WORKING STANCE")
    assert "TOAS-local YAML action blocks" in opening["content"]


@pytest.mark.parametrize(
    "role, body",
    [
        ("system", "Act as a reviewer."),
        ("user", "### TOAS SEED\n\nAct as a reviewer."),
        ("user", "### TOAS SEED\n\nExample\n\n````inert\n```bash exec\necho hello\n```\n````"),
    ],
)
def test_continue_preserves_literal_seed(tmp_path, role, body):
    path, _ = _compacted_repo(tmp_path)
    path.write_text(
        path.read_text().replace("## TOAS:USER\n\nold work", f"## TOAS:{role.upper()}\n\n{body}")
    )
    out = continue_session(workdir=tmp_path, accepted_name="literal")
    opening = parse_transcript((tmp_path / out["successor_path"]).read_text())[0]
    assert opening == {"role": role, "content": body}
    assert (
        read_log(str(path.with_name("events.jsonl")))[-1]["payload"]["seed_prompt_ref"]
        == f"transcript/{role}"
    )


def test_continue_keeps_system_but_discards_question(tmp_path):
    path, _ = _compacted_repo(tmp_path)
    path.write_text("## TOAS:SYSTEM\n\nKeep system.\n\n" + path.read_text())
    out = continue_session(workdir=tmp_path, accepted_name="system")
    turns = parse_transcript((tmp_path / out["successor_path"]).read_text())
    assert turns[:2] == [
        {"role": "system", "content": "Keep system."},
        {"role": "user", "content": "/compact"},
    ]


def test_later_prompt_selection_overrides_only_its_own_branch(tmp_path, monkeypatch, capsys):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    path, _ = _compacted_repo(tmp_path)
    manual = load_prompt_ref("code-fences") + "\n\nKeep my edit."
    body = path.read_text().replace("old work", manual)
    path.write_text(body.replace("old answer", "old answer\n\n## TOAS:USER\n\n/prompt default"))
    path.write_text(path.read_text().split("## TOAS:USER\n\n/compact")[0])
    cli.run_step(session_path=str(path))
    capsys.readouterr()
    path.write_text(path.read_text() + "\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\nDone.\n")
    chosen = continue_session(workdir=tmp_path, accepted_name="chosen")
    assert "TOAS-local YAML action blocks" in (tmp_path / chosen["successor_path"]).read_text()
    path.write_text(body)
    other = continue_session(workdir=tmp_path, accepted_name="other")
    assert "Keep my edit." in (tmp_path / other["successor_path"]).read_text()


@pytest.mark.parametrize("historical", [False, True])
def test_continue_repeats_system_and_selected_user_seed(tmp_path, monkeypatch, capsys, historical):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    folder = tmp_path / ".toas"
    folder.mkdir()
    journal = folder / "events.jsonl"
    path = folder / "session.md"
    path.write_text("## TOAS:SYSTEM\n\nKeep system.\n\n## TOAS:USER\n\n/prompt code-fences\n")
    cli.run_step(session_path=str(path))
    capsys.readouterr()

    def compact_and_continue(source, name):
        source.write_text(
            source.read_text() + "\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\nDone.\n"
        )
        cli.run_step(session_path=str(source))
        capsys.readouterr()
        lineage = message_lineage(read_log(str(journal)))
        parent = lineage[-1]["id"]
        write_compaction_projection_record(
            str(journal),
            projection_message_id=parent,
            source_message_ids=[node["id"] for node in lineage[:-2]],
            source_head_id=lineage[-3]["id"],
            prompt_ref="compaction/handoff_v2",
        )
        before = journal.read_bytes()
        original = source.read_bytes()
        result = continue_session(
            workdir=tmp_path,
            predecessor_path=str(source),
            handoff_id=parent if historical else None,
            accepted_name=name,
            exclude_tail=True,
        )
        assert source.read_bytes() == original and journal.read_bytes().startswith(before)
        record = read_log(str(journal))[-1]["payload"]
        assert record["seed_prompt_ref"] == "session-start/templates/pragmatic-fence-read_v1"
        assert record["continuation_parent_id"] == parent
        return tmp_path / result["successor_path"]

    first = compact_and_continue(path, "first")
    opening = parse_transcript(first.read_text())[:2]
    assert [node["role"] for node in opening] == ["system", "user"]
    assert "#### Running code" in opening[1]["content"]
    first.write_text(first.read_text().replace("Pragmatic Senior Engineer", "Local reviewer"))
    second = compact_and_continue(first, "second")
    assert "Local reviewer" in second.read_text()
    second.write_text(second.read_text() + "\n## TOAS:USER\n\nContinue.\n")
    cli.run_step(session_path=str(second), preview_request=True)
    messages = json.loads(capsys.readouterr().out)["messages"]
    assert [node["role"] for node in messages[:2]] == ["system", "user"]
    assert messages[0]["content"] == "Keep system."
    assert (
        "Local reviewer" in messages[1]["content"] and "#### Running code" in messages[1]["content"]
    )


def test_continue_session_accepts_verbose_compact_prompt_shape(tmp_path):
    session_path, handoff = _compacted_repo(tmp_path)
    prompt = load_prompt_ref("compaction/handoff_v1")
    session_path.write_text(
        f"## TOAS:USER\n\n/compact\n\n## TOAS:USER\n\n{prompt}\n\n## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    result = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="verbose"
    )

    assert result["status"] == "continued"


def test_continue_session_accepts_literal_verbose_compact_marker(tmp_path):
    session_path, handoff = _compacted_repo(tmp_path)
    prompt = load_prompt_ref("compaction/handoff_v1")
    session_path.write_text(
        f"## TOAS:USER\n\n/compact --verbose\n\n"
        f"## TOAS:USER\n\n{prompt}\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    result = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="literal-verbose"
    )

    assert result["status"] == "continued"
    nodes = parse_transcript((tmp_path / result["successor_path"]).read_text(encoding="utf-8"))
    assert nodes[1]["content"] == "/compact --verbose"
    assert nodes[2]["content"] == prompt


def test_leading_graph_accepts_direct_shape():
    nodes = [
        {"role": "user", "content": "/concept-graph"},
        {"role": "assistant", "content": "graph"},
        {"role": "user", "content": "/compact"},
        {"role": "assistant", "content": "handoff"},
    ]
    assert _leading_graph_start(nodes, command_index=2) == 0


def test_continue_session_rejects_unrecognized_visible_prompt(tmp_path):
    session_path, handoff = _compacted_repo(tmp_path)
    session_path.write_text(
        "## TOAS:USER\n\n/compact\n\n"
        "## TOAS:USER\n\nnot the compaction prompt\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="at the end of the last user turn"):
        continue_session(workdir=tmp_path, predecessor_path=str(session_path))


def test_continue_session_replays_graph_order_and_tail_controls(tmp_path):
    prompt = load_prompt_ref("concept-graph/projection_v1")
    seed = _seed_message(load_prompt_ref("session-start/templates/pragmatic-default_v2"))["content"]
    handoff = _handoff(files="$ cat AGENTS.md", commands="$ jj status")
    session_path = tmp_path / ".toas" / "session.md"
    session_path.parent.mkdir(parents=True)
    session_path.write_text(
        "## TOAS:USER\n\n/concept-graph\n\n"
        f"## TOAS:USER\n\n{prompt}\n\n"
        "## TOAS:ASSISTANT\n\n- Graph before\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n\n"
        "## TOAS:USER\n\n/later\n\n"
        "## TOAS:ASSISTANT\n\n- Graph after\n",
        encoding="utf-8",
    )

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="ordered"
    )
    nodes = parse_transcript((tmp_path / out["successor_path"]).read_text(encoding="utf-8"))
    assert [node["content"] for node in nodes] == [
        seed,
        "/concept-graph",
        prompt,
        "- Graph before",
        "/compact",
        handoff,
        "$ cat AGENTS.md\n$ jj status",
        "/later",
        "- Graph after",
    ]

    ignored = continue_session(
        workdir=tmp_path,
        predecessor_path=str(session_path),
        accepted_name="ignored",
        ignore_preceding_graph=True,
    )
    ignored_nodes = parse_transcript(
        (tmp_path / ignored["successor_path"]).read_text(encoding="utf-8")
    )
    assert [node["content"] for node in ignored_nodes[1:]] == [
        "/compact",
        handoff,
        "$ cat AGENTS.md\n$ jj status",
        "/later",
        "- Graph after",
    ]

    excluded = continue_session(
        workdir=tmp_path,
        predecessor_path=str(session_path),
        accepted_name="excluded",
        exclude_tail=True,
    )
    excluded_nodes = parse_transcript(
        (tmp_path / excluded["successor_path"]).read_text(encoding="utf-8")
    )
    assert [node["content"] for node in excluded_nodes[1:]] == [
        "/concept-graph",
        prompt,
        "- Graph before",
        "/compact",
        handoff,
    ]


def test_restoration_commands_preserve_user_shape_agents_first_and_order(tmp_path):
    (tmp_path / "AGENTS.md").write_text("rules", encoding="utf-8")
    handoff = _handoff(
        files="- $ cat src/toas/step.py\n- $ cat 'docs/my notes.md'\n- $ cat AGENTS.md\n- $ cat src/toas/step.py",
        commands="$ jj status\n$ uv run pytest -q",
    )

    assert restoration_commands(handoff, workdir=tmp_path) == [
        "cat AGENTS.md  # 1 lines, 1 words, 5 bytes",
        'rg -n -A3 "def |class |import" src/toas/step.py',
        "cat 'docs/my notes.md'",
        "jj status",
        "uv run pytest -q",
    ]


def test_restoration_commands_and_continuation_unwrap_single_backtick_fences(tmp_path):
    (tmp_path / "AGENTS.md").write_text("rules", encoding="utf-8")
    handoff = _handoff(
        files="\n".join(
            [
                "- `$ cat AGENTS.md`",
                "- `$ sed -n '1,20p' src/toas/step.py`",
                "* `$ cat 'docs/my notes.md'`",
                "`$ rg -n 'def main' src/toas/cli.py`",
                "- `$ cat a.py` or `$ cat b.py`",
                "- `cat skipped.txt`",
                "- `$ `",
            ]
        ),
        commands="\n".join(
            [
                "- `$ jj status`",
                "* `$ uv run pytest -q`",
                "`$ echo ok`",
                "- `$ echo one` and `$ echo two`",
            ]
        ),
    )

    assert restoration_commands(handoff, workdir=tmp_path) == [
        "cat AGENTS.md  # 1 lines, 1 words, 5 bytes",
        "sed -n '1,20p' src/toas/step.py",
        "cat 'docs/my notes.md'",
        "rg -n 'def main' src/toas/cli.py",
        "jj status",
        "uv run pytest -q",
        "echo ok",
    ]

    session_path, _ = _compacted_repo(tmp_path, handoff=handoff)
    result = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="backticks"
    )
    assert result["status"] == "continued"
    assert result["restoration_commands"] == 7
    nodes = parse_transcript((tmp_path / result["successor_path"]).read_text(encoding="utf-8"))
    assert nodes[-1] == {
        "role": "user",
        "content": "\n".join(
            [
                "$ cat AGENTS.md  # 1 lines, 1 words, 5 bytes",
                "$ sed -n '1,20p' src/toas/step.py",
                "$ cat 'docs/my notes.md'",
                "$ rg -n 'def main' src/toas/cli.py",
                "$ jj status",
                "$ uv run pytest -q",
                "$ echo ok",
            ]
        ),
    }


def test_restoration_commands_normalize_windows_paths_to_forward_slashes(tmp_path):
    handoff = _handoff(files=r"$ cat src\toas\graph.py", commands="$ jj status")

    assert restoration_commands(handoff, workdir=tmp_path) == [
        'rg -n -A3 "def |class |import" src/toas/graph.py',
        "jj status",
    ]


def test_restoration_commands_add_agents_and_skip_bad_entries(tmp_path):
    (tmp_path / "AGENTS.md").write_text("rules", encoding="utf-8")
    commands = restoration_commands(_handoff(), workdir=tmp_path)
    assert commands[0] == "cat AGENTS.md  # 1 lines, 1 words, 5 bytes"

    malformed = _handoff(
        files="\n".join(
            [
                "$ cat -n x",
                "$ cat 'unterminated",
                "cat skipped.txt",
                "$ cat kept.txt",
            ]
        ),
        commands="jj status\n$ \n$ uv run pytest -q",
    )
    assert restoration_commands(malformed, workdir=tmp_path) == [
        "cat AGENTS.md  # 1 lines, 1 words, 5 bytes",
        "cat kept.txt",
        "uv run pytest -q",
    ]
    missing = (
        _handoff()
        .replace("### Files to Restore", "### Missing")
        .replace("### Commands to Run", "### Also Missing")
    )
    assert restoration_commands(missing, workdir=tmp_path) == [
        "cat AGENTS.md  # 1 lines, 1 words, 5 bytes"
    ]

    assert restoration_plan(_handoff(), workdir=tmp_path) == restoration_commands(
        _handoff(), workdir=tmp_path
    )


def test_restoration_commands_compactors_toggle_per_filetype_and_wc_comments(tmp_path, monkeypatch):
    from pathlib import Path

    from toas.config import OperatorConfig, SessionPolicy

    (tmp_path / "AGENTS.md").write_text("# Rules\nBe concise.\n", encoding="utf-8", newline="\n")
    (tmp_path / "app.py").write_text(
        "import os\n\ndef main():\n    return 1\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / "index.ts").write_text("export function run() {}\n", encoding="utf-8", newline="\n")
    (tmp_path / "notes.md").write_text("# Notes\nhello world\n", encoding="utf-8", newline="\n")
    handoff = _handoff(
        files="$ cat app.py\n$ cat index.ts\n$ cat notes.md\n$ cat ../outside.py",
        commands="$ pytest -q",
    )

    # Custom compactors: template without {file}, disable py with "", md configured but AGENTS.md stays cat.
    custom_cfg = OperatorConfig(
        session=SessionPolicy(
            restoration_compaction=True,
            restoration_compactors={
                "py": "",
                "ts": 'rg -n "export |function "',
                "md": 'rg -n "^#" {file}',
            },
        )
    )
    assert restoration_commands(handoff, workdir=tmp_path, config=custom_cfg) == [
        "cat AGENTS.md  # 2 lines, 4 words, 20 bytes",
        "cat app.py  # 4 lines, 6 words, 36 bytes",
        'rg -n "export |function " index.ts  # 1 lines, 4 words, 25 bytes',
        'rg -n "^#" notes.md  # 2 lines, 4 words, 20 bytes',
        "cat ../outside.py",
        "pytest -q",
    ]

    # Global toggle off falls back to cat for all files while keeping wc comments.
    disabled_cfg = OperatorConfig(session=SessionPolicy(restoration_compaction=False))
    assert restoration_commands(handoff, workdir=tmp_path, config=disabled_cfg) == [
        "cat AGENTS.md  # 2 lines, 4 words, 20 bytes",
        "cat app.py  # 4 lines, 6 words, 36 bytes",
        "cat index.ts  # 1 lines, 4 words, 25 bytes",
        "cat notes.md  # 2 lines, 4 words, 20 bytes",
        "cat ../outside.py",
        "pytest -q",
    ]

    # OSError while reading file metadata gracefully omits wc comment.
    def boom(_self):
        raise OSError("unreadable")

    monkeypatch.setattr(Path, "read_bytes", boom)
    assert restoration_commands(handoff, workdir=tmp_path, config=disabled_cfg) == [
        "cat AGENTS.md",
        "cat app.py",
        "cat index.ts",
        "cat notes.md",
        "cat ../outside.py",
        "pytest -q",
    ]


def test_restoration_commands_preserve_deliberate_reads_and_stage_user_toas_md(
    tmp_path, monkeypatch
):
    from pathlib import Path

    from toas.config import OperatorConfig, SessionPolicy

    fake_home = tmp_path / "home"
    user_toas = fake_home / ".toas" / "TOAS.md"
    user_toas.parent.mkdir(parents=True)
    user_toas.write_text("# User Rules\nAlways be direct.\n", encoding="utf-8", newline="\n")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    (tmp_path / "AGENTS.md").write_text(
        "# Repo Rules\nBe concise.\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / "app.py").write_text(
        "import os\n\ndef main():\n    return 1\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / "notes.md").write_text("# Notes\nhello world\n", encoding="utf-8", newline="\n")

    handoff = _handoff(
        files="\n".join(
            [
                "$ cat ~/.toas/TOAS.md",
                "$ cat $HOME/.toas/TOAS.md",
                "$ sed -n '2,4p' app.py",
                "$ sed -n '2,4p' app.py",
                "$ head -n 1 notes.md",
                '$ rg -n "def main" app.py',
                "$ ls -la",
                "$ cat notes.md",
            ]
        ),
        commands="$ jj status",
    )
    cfg = OperatorConfig(
        session=SessionPolicy(
            restoration_compaction=True,
            restoration_compactors={"md": 'rg -n "^#" {file}'},
        )
    )
    assert restoration_commands(handoff, workdir=tmp_path, config=cfg) == [
        "cat ~/.toas/TOAS.md  # 2 lines, 6 words, 31 bytes",
        "cat AGENTS.md  # 2 lines, 5 words, 25 bytes",
        "sed -n '2,4p' app.py  # 4 lines, 6 words, 36 bytes",
        "head -n 1 notes.md  # 2 lines, 4 words, 20 bytes",
        'rg -n "def main" app.py  # 4 lines, 6 words, 36 bytes',
        'rg -n "^#" notes.md  # 2 lines, 4 words, 20 bytes',
        "jj status",
    ]

    # When ~/.toas/TOAS.md does not exist, it is omitted even if listed.
    user_toas.unlink()
    assert restoration_commands(_handoff(files="$ cat ~/.toas/TOAS.md"), workdir=tmp_path) == [
        "cat AGENTS.md  # 2 lines, 5 words, 25 bytes",
        "jj status",
    ]


@pytest.mark.skipif(sys.platform.startswith("win"), reason="exercises POSIX tilde expansion")
def test_explicit_successor_step_reads_staged_user_toas_md(tmp_path, monkeypatch, capsys):
    from toas import cli

    fake_home = tmp_path / "home with spaces"
    user_toas = fake_home / ".toas" / "TOAS.md"
    user_toas.parent.mkdir(parents=True)
    user_toas.write_text("User rules.\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session_path, _ = _compacted_repo(tmp_path, handoff=_handoff(files="", commands=""))

    result = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="user-rules"
    )

    journal = tmp_path / ".toas/events.jsonl"
    successor = tmp_path / result["successor_path"]
    before_step = journal.read_bytes()
    assert read_log(str(journal))[-1]["kind"] == "session_successor"
    startup = successor.read_text(encoding="utf-8").rsplit("## TOAS:USER", 1)[1]
    assert startup.strip() == "$ cat ~/.toas/TOAS.md  # 1 lines, 2 words, 12 bytes"

    cli.run_step(session_path=result["successor_path"])

    assert "User rules." in capsys.readouterr().out
    assert journal.read_bytes().startswith(before_step)
    request, outcome = read_log(str(journal))[-2:]
    assert request["kind"] == "tool_request"
    assert request["payload"][0]["args"]["script"] == startup.strip()[2:]
    assert outcome["kind"] == "tool_result"
    assert outcome["payload"]["ok"] is True
    assert outcome["payload"]["stdout"] == "User rules."


def test_suggested_continuation_name_is_deterministic_and_has_fallback():
    assert suggested_continuation_name(_handoff(), today=date(2026, 8, 4)) == (
        "260804-0000-implement-explicit-transcript-continuation-witho"
    )
    assert suggested_continuation_name(_handoff(), now=datetime(2026, 8, 4, 16, 25)) == (
        "260804-1625-implement-explicit-transcript-continuation-witho"
    )
    assert suggested_continuation_name(_handoff(), today=datetime(2026, 8, 4, 16, 25)) == (
        "260804-1625-implement-explicit-transcript-continuation-witho"
    )
    assert (
        suggested_continuation_name(
            _handoff(), now=datetime(2026, 8, 4, 16, 25), name_format="datetime"
        )
        == "260804-1625"
    )
    assert suggested_continuation_name(
        _handoff(), now=datetime(2026, 8, 4, 16, 25), name_format="date-slug"
    ) == ("260804-implement-explicit-transcript-continuation-witho")
    assert suggested_continuation_name(
        _handoff(), now=datetime(2026, 8, 4, 16, 25), name_format="slug"
    ) == ("implement-explicit-transcript-continuation-witho")
    assert suggested_continuation_name(
        _handoff(), now=datetime(2026, 8, 4, 16, 25), name_format="%Y%m%d_%H%M-{slug}"
    ) == ("20260804_1625-implement-explicit-transcript-continuation-witho")

    dynamic = suggested_continuation_name(_handoff())
    assert dynamic.endswith("-implement-explicit-transcript-continuation-witho")
    parts = dynamic.split("-")
    assert len(parts[0]) == 6
    assert len(parts[1]) == 4

    blank = _handoff().replace(
        "Implement explicit transcript continuation without journal rotation.",
        "***",
    )
    assert (
        suggested_continuation_name(blank, today=date(2026, 8, 4)) == "260804-0000-session-handoff"
    )
    assert suggested_rotation_name(blank, today=date(2026, 8, 4)) == "260804-0000-session-handoff"
    assert suggested_continuation_name("free-form handoff", today=date(2026, 8, 4)) == (
        "260804-0000-session-handoff"
    )


def test_suggested_continuation_name_prefers_successor_focus():
    handoff = _handoff().replace(
        "## Working State",
        "## Successor Focus\n\nStabilize graph-aware continuation naming.\n\n## Working State",
    )
    assert suggested_continuation_name(handoff, today=date(2026, 8, 4)) == (
        "260804-0000-stabilize-graph-aware-continuation-naming"
    )


def test_continuation_blocker_reports_active_runs_and_ignores_historical_queues():
    assert continuation_blocker([]) is None
    assert continuation_blocker(
        [{"kind": "run", "payload": {"run_id": "r2", "status": "running"}}]
    ) == ("active run prevents session continuation: r2")
    assert (
        continuation_blocker(
            [
                {"kind": "run", "payload": {"run_id": "r2", "status": "completed"}},
                {"kind": "execution_queue", "payload": {"id": "q1", "status": "blocked"}},
            ]
        )
        is None
    )
    assert continuation_blocker([{"kind": "run", "payload": "bad"}]) is None
    assert rotation_blocker([]) is None


def test_successor_seed_composition_accepts_plain_seed_and_rejects_multiple_messages():
    assert _seed_message("plain seed") == {"role": "user", "content": "plain seed"}
    assert _seed_message("## TOAS:USER\n\nenveloped seed\n") == {
        "role": "user",
        "content": "enveloped seed",
    }
    with pytest.raises(RuntimeError, match="one user message"):
        _seed_message("## TOAS:USER\n\none\n\n## TOAS:ASSISTANT\n\ntwo\n")


def test_continue_session_suggest_is_mutation_free_and_projection_independent(tmp_path):
    session_path, _ = _compacted_repo(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    with events_path.open("a", encoding="utf-8") as stream:
        stream.write(
            '{"kind":"compaction_projection","payload":{"projection_message_id":"stale","selected":true}}\n'
        )
    before_events = events_path.read_bytes()
    before_session = session_path.read_bytes()

    out = continue_session(
        workdir=tmp_path,
        predecessor_path=str(session_path),
        today=date(2026, 8, 4),
    )

    assert out["status"] == "suggested"
    assert out["suggested_name"].startswith("260804-0000-implement-explicit-transcript")
    assert out["suggested_path"].startswith(".toas/session-")
    assert events_path.read_bytes() == before_events
    assert session_path.read_bytes() == before_session
    assert not (tmp_path / out["suggested_path"]).exists()


def test_continue_session_appends_only_relationship_and_composes_messages(tmp_path):
    session_path, handoff = _compacted_repo(tmp_path, user_prefix="notes before the command\n")
    (tmp_path / "AGENTS.md").write_text("rules", encoding="utf-8")
    events_path = tmp_path / ".toas" / "events.jsonl"
    before = events_path.read_bytes()
    before_inode = events_path.stat().st_ino
    lineage_before = message_lineage(read_log(str(events_path)))

    out = continue_session(
        workdir=tmp_path,
        predecessor_path=str(session_path),
        accepted_name="vim-continuation",
        today=date(2026, 8, 4),
    )

    assert out == {
        "status": "continued",
        "accepted_name": "vim-continuation",
        "successor_path": ".toas/session-vim-continuation.md",
        "predecessor_path": ".toas/session.md",
        "restoration_commands": 3,
    }
    after = events_path.read_bytes()
    assert after.startswith(before)
    assert events_path.stat().st_ino == before_inode
    events = read_log(str(events_path))
    assert message_lineage(events) == lineage_before
    appended = events[len(read_log_bytes(before)) :]
    assert [event["kind"] for event in appended] == ["session_successor"]
    assert appended[0]["payload"] == {
        "predecessor_path": ".toas/session.md",
        "successor_path": out["successor_path"],
        "seed_prompt_ref": "session-start/templates/pragmatic-default_v2",
        "continuation_parent_id": lineage_before[-1]["id"],
    }
    nodes = parse_transcript((tmp_path / out["successor_path"]).read_text(encoding="utf-8"))
    assert [node["role"] for node in nodes] == ["user", "user", "assistant", "user"]
    assert nodes[1]["content"] == "notes before the command\n/compact"
    assert nodes[2]["content"] == handoff
    assert nodes[3]["content"] == (
        "$ cat AGENTS.md  # 1 lines, 1 words, 5 bytes\n"
        '$ rg -n -A3 "def |class |import" src/toas/step.py\n'
        "$ jj status"
    )
    assert "operation:" not in nodes[3]["content"]
    assert sum(1 for node in nodes if node["content"].startswith("# Handoff Summary")) == 1


def read_log_bytes(data: bytes) -> list[dict]:
    return [json.loads(line) for line in data.decode("utf-8").splitlines() if line]


def test_continue_session_does_not_rebind_unrelated_selected_surface(tmp_path):
    session_path, _ = _compacted_repo(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    write_surface_bind_record(
        str(events_path), surface_id="other", transcript_path=".toas/other.md", reason="fixture"
    )
    write_surface_select_record(str(events_path), surface_id="other")

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="explicit"
    )

    appended = read_log(str(events_path))[-1]
    assert appended["kind"] == "session_successor"
    assert appended["payload"]["successor_path"] == out["successor_path"]
    assert not any(
        event.get("kind") in {"config_override", "surface_bind"}
        for event in read_log(str(events_path))[-1:]
    )


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_continue_session_inherits_predecessor_newlines(tmp_path, newline):
    session_path, _ = _compacted_repo(tmp_path, newline=newline)

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="newline"
    )

    data = (tmp_path / out["successor_path"]).read_bytes()
    if newline == "\r\n":
        assert b"\r\n" in data
        assert b"\n" not in data.replace(b"\r\n", b"")
    else:
        assert b"\r\n" not in data


def test_continue_session_mixed_newlines_fall_back_to_lf(tmp_path):
    session_path, _ = _compacted_repo(tmp_path)
    data = session_path.read_bytes().replace(b"\n", b"\r\n", 1)
    session_path.write_bytes(data)

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="mixed"
    )

    assert b"\r\n" not in (tmp_path / out["successor_path"]).read_bytes()


def test_continue_session_resolves_collisions_without_overwrite(tmp_path):
    session_path, _ = _compacted_repo(tmp_path)
    existing = tmp_path / ".toas" / "session-next.md"
    existing.write_text("keep", encoding="utf-8")

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="next"
    )

    assert existing.read_text(encoding="utf-8") == "keep"
    assert out["successor_path"] == ".toas/session-next-2.md"


@pytest.mark.parametrize("name", ["", "bad name", "../escape"])
def test_continue_session_rejects_invalid_names_without_mutation(tmp_path, name):
    session_path, _ = _compacted_repo(tmp_path)
    before = (tmp_path / ".toas" / "events.jsonl").read_bytes()
    with pytest.raises(ValueError, match="must match"):
        continue_session(workdir=tmp_path, predecessor_path=str(session_path), accepted_name=name)
    assert (tmp_path / ".toas" / "events.jsonl").read_bytes() == before


@pytest.mark.parametrize(
    ("replacement", "message"),
    [
        ("/compact", "followed by an assistant handoff"),
        ("## TOAS:USER\n\nhello\n\n## TOAS:ASSISTANT\n\n# Handoff Summary\n", "at the end"),
    ],
)
def test_continue_session_requires_transcript_local_compact_and_assistant_turn(
    tmp_path, replacement, message
):
    session_path, _ = _compacted_repo(tmp_path)
    session_path.write_text(replacement, encoding="utf-8")

    with pytest.raises(RuntimeError, match=message):
        continue_session(workdir=tmp_path, predecessor_path=str(session_path))


def test_continue_session_input_validation_and_safe_boundary_failures(tmp_path):
    with pytest.raises(RuntimeError, match="does not exist"):
        continue_session(workdir=tmp_path)

    session_path, _ = _compacted_repo(tmp_path)
    with pytest.raises(RuntimeError, match="does not exist"):
        continue_session(workdir=tmp_path, predecessor_path=".toas/missing.md")

    outside = tmp_path.parent / "outside-session.md"
    outside.write_text(
        "## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n# Handoff Summary\n", encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="inside the workspace"):
        continue_session(workdir=tmp_path, predecessor_path=str(outside))

    events_path = tmp_path / ".toas" / "events.jsonl"
    with events_path.open("a", encoding="utf-8") as stream:
        stream.write('{"kind":"run","payload":{"run_id":"r1","status":"running"}}\n')
    with pytest.raises(RuntimeError, match="active run"):
        continue_session(workdir=tmp_path, predecessor_path=str(session_path))


@pytest.mark.parametrize("handoff", ["ordinary answer", ""])
def test_continue_session_preserves_arbitrary_handoff_with_empty_user_slot(tmp_path, handoff):
    session_path, _ = _compacted_repo(tmp_path, handoff=handoff)

    suggested = continue_session(
        workdir=tmp_path,
        predecessor_path=str(session_path),
        today=date(2026, 8, 4),
    )
    out = continue_session(
        workdir=tmp_path,
        predecessor_path=str(session_path),
        accepted_name="advisory",
    )

    assert suggested["suggested_name"] == "260804-0000-session-handoff"
    assert out["restoration_commands"] == 0
    nodes = parse_transcript((tmp_path / out["successor_path"]).read_text(encoding="utf-8"))
    assert [node["role"] for node in nodes] == ["user", "user", "assistant", "user"]
    assert nodes[1]["content"] == "/compact"
    assert nodes[2]["content"] == handoff
    assert nodes[3]["content"] == ""


def test_continue_session_cleans_successor_when_record_append_fails_without_bytes(
    tmp_path, monkeypatch
):
    session_path, _ = _compacted_repo(tmp_path)
    monkeypatch.setattr(
        "toas.runtime.session_rotation.write_session_successor_record",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("write failed")),
    )

    with pytest.raises(RuntimeError, match="write failed"):
        continue_session(
            workdir=tmp_path, predecessor_path=str(session_path), accepted_name="failed"
        )

    assert not (tmp_path / ".toas" / "session-failed.md").exists()


def test_continue_session_cleans_temporary_file_when_successor_replace_fails(tmp_path, monkeypatch):
    session_path, _ = _compacted_repo(tmp_path)
    monkeypatch.setattr(
        "toas.runtime.session_rotation.os.replace",
        lambda *_args: (_ for _ in ()).throw(OSError("replace failed")),
    )

    with pytest.raises(OSError, match="replace failed"):
        continue_session(
            workdir=tmp_path, predecessor_path=str(session_path), accepted_name="replace-failed"
        )

    assert not (tmp_path / ".toas" / "session-replace-failed.md").exists()
    assert not list((tmp_path / ".toas").glob(".session-replace-failed.md.tmp-*"))


def test_first_successor_step_synchronizes_messages_after_continuation_parent(
    tmp_path, python_command
):
    shell_command = python_command("__import__('pathlib').Path('missing.txt').read_text()")
    session_path, _ = _compacted_repo(
        tmp_path, handoff=_handoff(files="", commands=f"$ {shell_command}")
    )
    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="first-step"
    )
    successor = tmp_path / out["successor_path"]
    transcript = successor.read_text(encoding="utf-8")
    events = read_log(str(tmp_path / ".toas" / "events.jsonl"))
    runtime = build_runtime_context(
        events=events,
        normalized_transcript=transcript,
        session_path=successor,
        workdir=tmp_path,
    )

    new_nodes, consequences = step(
        transcript,
        runtime["log"],
        command_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path)],
        bind_index=runtime["bind_index"],
        events=events,
    )

    assert runtime["bind_index"] == len(message_lineage(events))
    assert [node["role"] for node in new_nodes[:4]] == ["user", "user", "assistant", "user"]
    assert consequences[0]["payload"]["ok"] is False
    assert "missing.txt" in consequences[0]["content"]


def test_repeated_continuations_remain_on_one_lineage(tmp_path):
    first_path, _ = _compacted_repo(tmp_path)
    first = continue_session(
        workdir=tmp_path, predecessor_path=str(first_path), accepted_name="first"
    )
    events_path = tmp_path / ".toas" / "events.jsonl"
    first_successor = tmp_path / first["successor_path"]
    write_message_events(
        str(events_path), parse_transcript(first_successor.read_text(encoding="utf-8"))
    )
    second_handoff = _handoff(files="$ cat src/toas/graph.py", commands="").replace(
        "Implement explicit transcript continuation without journal rotation.",
        "Verify repeated continuation stays bounded.",
    )
    write_message_events(
        str(events_path),
        [
            {"role": "user", "content": "/compact"},
            {"role": "assistant", "content": second_handoff},
        ],
    )
    with first_successor.open("a", encoding="utf-8", newline="") as stream:
        stream.write(f"\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n{second_handoff}\n")

    second = continue_session(
        workdir=tmp_path, predecessor_path=str(first_successor), accepted_name="second"
    )
    final_events = read_log(str(events_path))
    second_path = tmp_path / second["successor_path"]
    runtime = build_runtime_context(
        events=final_events,
        normalized_transcript=second_path.read_text(encoding="utf-8"),
        session_path=second_path,
        workdir=tmp_path,
    )

    assert len(list_heads(final_events)) == 1
    assert runtime["bind_index"] == len(message_lineage(final_events))
    assert len(second_path.read_text(encoding="utf-8")) < 20_000


def test_runtime_context_ignores_unmatched_records_and_reads_legacy_rotation(tmp_path):
    events = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "one", "metadata": {}},
        {"id": "n2", "parent": "n1", "role": "assistant", "content": "two", "metadata": {}},
        {"kind": "other", "payload": {"successor_path": ".toas/session-next.md"}},
        {"kind": "session_successor", "payload": "bad"},
        {
            "kind": "session_rotation",
            "payload": {
                "successor_path": ".toas/session-next.md",
                "boundary_message_ids": ["n2"],
            },
        },
    ]

    runtime = build_runtime_context(
        events=events,
        normalized_transcript="",
        session_path=tmp_path / ".toas" / "session-next.md",
        workdir=tmp_path,
    )
    outside = build_runtime_context(
        events=events,
        normalized_transcript="",
        session_path=tmp_path.parent / "outside.md",
        workdir=tmp_path,
    )

    assert runtime["bind_index"] == 1
    assert outside["bind_index"] == 0

    unrelated = build_runtime_context(
        events=[
            {"id": "n1", "parent": "n0", "role": "user", "content": "one", "metadata": {}},
            {"kind": "other", "payload": {"successor_path": ".toas/session-next.md"}},
        ],
        normalized_transcript="",
        session_path=tmp_path / ".toas" / "session-next.md",
        workdir=tmp_path,
    )
    assert unrelated["bind_index"] == 0


def test_run_session_continue_prints_canonical_result_json(tmp_path, monkeypatch, capsys):
    seen = {}

    def fake_continue(**kwargs):
        seen.update(kwargs)
        return {"status": "suggested", "suggested_name": "next"}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("toas.cli_commands.continue_runtime_session", fake_continue)
    run_session_continue(predecessor_path="session.md", accepted_name="next")

    assert seen == {
        "workdir": tmp_path,
        "predecessor_path": "session.md",
        "accepted_name": "next",
    }
    assert json.loads(capsys.readouterr().out) == {"status": "suggested", "suggested_name": "next"}


def test_run_session_continue_forwards_replay_controls(tmp_path, monkeypatch, capsys):
    seen = {}

    def fake_continue(**kwargs):
        seen.update(kwargs)
        return {"status": "suggested", "suggested_name": "next"}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("toas.cli_commands.continue_runtime_session", fake_continue)
    run_session_continue(
        predecessor_path="session.md",
        accepted_name="next",
        ignore_preceding_graph=True,
        exclude_tail=True,
    )

    assert seen == {
        "workdir": tmp_path,
        "predecessor_path": "session.md",
        "accepted_name": "next",
        "ignore_preceding_graph": True,
        "exclude_tail": True,
    }


def test_resolve_target_path_normalizes_prefixes_and_extensions(tmp_path):
    sessions_dir = tmp_path / ".toas"
    sessions_dir.mkdir()
    assert (
        _resolve_target_path("261029-1625", sessions_dir=sessions_dir)
        == sessions_dir / "session-261029-1625.md"
    )
    assert (
        _resolve_target_path("session-261029-1625", sessions_dir=sessions_dir)
        == sessions_dir / "session-261029-1625.md"
    )
    assert (
        _resolve_target_path("session-261029-1625.md", sessions_dir=sessions_dir)
        == sessions_dir / "session-261029-1625.md"
    )
    assert (
        _resolve_target_path("261029-1625.md", sessions_dir=sessions_dir)
        == sessions_dir / "session-261029-1625.md"
    )


def test_continue_session_respects_continuation_name_format_config(tmp_path):
    session_path, _ = _compacted_repo(tmp_path)
    (tmp_path / "toas.toml").write_text(
        '[session]\ncontinuation_name_format = "datetime"\n', encoding="utf-8"
    )

    out = continue_session(
        workdir=tmp_path,
        predecessor_path=str(session_path),
        today=datetime(2026, 10, 29, 16, 25),
    )
    assert out["status"] == "suggested"
    assert out["suggested_name"] == "261029-1625"
    assert out["suggested_path"] == ".toas/session-261029-1625.md"


def test_continue_session_serializes_custom_grants_into_restoration_turn(tmp_path):
    handoff = _handoff(commands="$ jj status")
    session_path = tmp_path / ".toas" / "session.md"
    session_path.parent.mkdir(parents=True)
    (tmp_path / "toas.toml").write_text(
        '[shell]\nallowed_commands = ["echo"]\n[prompt]\nconstraints = ["tools-guidance-core"]\n',
        encoding="utf-8",
    )
    session_path.write_text(
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:CONTROL\n\nShell policy: add pytest uv\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="granted"
    )
    successor_file = tmp_path / out["successor_path"]
    nodes = parse_transcript(successor_file.read_text(encoding="utf-8"))
    roles = [node["role"] for node in nodes]
    assert roles == ["user", "user", "assistant", "user"]
    assert "allowed commands (shell.allowed_commands): echo, pytest, uv" in nodes[0]["content"]
    assert "/shell add pytest uv" in nodes[3]["content"]
    from toas.graph import project_llm_input_from_messages

    assert project_llm_input_from_messages(nodes)[-1]["content"] == (
        '$ rg -n -A3 "def |class |import" src/toas/step.py\n$ jj status'
    )


def test_continue_session_respects_toas_toml_restoration_compaction_toggle(tmp_path):
    session_path, _handoff_text = _compacted_repo(tmp_path)
    (tmp_path / "src" / "toas").mkdir(parents=True)
    (tmp_path / "src" / "toas" / "step.py").write_text(
        "def step():\n    pass\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / "toas.toml").write_text(
        "[session]\nrestoration_compaction = false\n", encoding="utf-8"
    )

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="raw-restore"
    )
    nodes = parse_transcript((tmp_path / out["successor_path"]).read_text(encoding="utf-8"))
    assert (
        nodes[-1]["content"] == "$ cat src/toas/step.py  # 2 lines, 3 words, 21 bytes\n$ jj status"
    )


def test_continue_session_serializes_removed_grants_into_restoration_turn(tmp_path):
    handoff = _handoff(commands="$ jj status")
    session_path = tmp_path / ".toas" / "session.md"
    session_path.parent.mkdir(parents=True)
    session_path.write_text(
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:CONTROL\n\nShell policy: remove echo\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="denied"
    )
    successor_file = tmp_path / out["successor_path"]
    nodes = parse_transcript(successor_file.read_text(encoding="utf-8"))
    assert nodes[3]["role"] == "user"
    assert "/shell remove echo" in nodes[3]["content"]


def test_continue_session_does_not_serialize_when_grants_match_baseline(tmp_path):
    session_path, _ = _compacted_repo(tmp_path)
    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="clean"
    )
    successor_file = tmp_path / out["successor_path"]
    nodes = parse_transcript(successor_file.read_text(encoding="utf-8"))
    roles = [node["role"] for node in nodes]
    assert "control" not in roles


def test_continue_session_avoids_duplicate_grants_already_in_replay_nodes(tmp_path):
    handoff = _handoff(commands="$ jj status")
    session_path = tmp_path / ".toas" / "session.md"
    session_path.parent.mkdir(parents=True)
    session_path.write_text(
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:CONTROL\n\nShell policy: add pytest\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n\n"
        "## TOAS:CONTROL\n\nShell policy: add pytest\n",
        encoding="utf-8",
    )

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="no-dup"
    )
    successor_file = tmp_path / out["successor_path"]
    nodes = parse_transcript(successor_file.read_text(encoding="utf-8"))
    control_nodes = [node for node in nodes if node["role"] == "control"]
    assert len(control_nodes) == 1
    assert control_nodes[0]["content"] == "Shell policy: add pytest"


def test_continue_session_serializes_grants_when_exclude_tail_is_true(tmp_path):
    handoff = _handoff(commands="$ jj status")
    session_path = tmp_path / ".toas" / "session.md"
    session_path.parent.mkdir(parents=True)
    session_path.write_text(
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:CONTROL\n\nShell policy: add pytest\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n\n"
        "## TOAS:USER\n\nignore me later\n",
        encoding="utf-8",
    )

    out = continue_session(
        workdir=tmp_path,
        predecessor_path=str(session_path),
        accepted_name="excluded-tail-grants",
        exclude_tail=True,
    )
    successor_file = tmp_path / out["successor_path"]
    nodes = parse_transcript(successor_file.read_text(encoding="utf-8"))
    roles = [node["role"] for node in nodes]
    assert roles == ["user", "user", "assistant", "control"]
    assert nodes[3]["role"] == "control"
    assert nodes[3]["content"] == "Shell policy: add pytest"


def test_render_successor_replay_supports_custom_grant_commands():
    inputs = {
        "replay_nodes": [{"role": "assistant", "content": "handoff"}],
        "handoff_index": 0,
        "grant_commands": ["/shell reset"],
        "exclude_tail": True,
    }
    inputs["seed"] = ContinuationSeed([{"role": "user", "content": "seed"}], "transcript/user")
    rendered = render_successor_replay(inputs=inputs, newline="\n")
    nodes = parse_transcript(rendered)
    assert any(
        n.get("role") == "control" and n.get("content") == "Shell policy: reset" for n in nodes
    )


def test_render_successor_replay_preserves_windows_shell_grants(monkeypatch):
    import shlex

    from toas.runtime import operator_command_parse as parse_mod
    from toas.runtime.policy import shell_declaration_events

    monkeypatch.setattr(parse_mod, "_WINDOWS", True)
    win_grant = r"C:\Program Files (x86)\CMake\bin\cmake.exe"
    inputs = {
        "replay_nodes": [{"role": "assistant", "content": "handoff"}],
        "handoff_index": 0,
        "grant_commands": [shlex.join(["/shell", "add", win_grant])],
        "exclude_tail": True,
    }
    inputs["seed"] = ContinuationSeed([{"role": "user", "content": "seed"}], "transcript/user")
    rendered = render_successor_replay(inputs=inputs, newline="\n")
    nodes = parse_transcript(rendered)
    decl_nodes = [
        n for n in nodes if n.get("role") == "control" and "Shell policy:" in n.get("content", "")
    ]
    assert len(decl_nodes) == 1
    assert shell_declaration_events(decl_nodes[0])[0]["payload"]["value"] == (win_grant,)


def test_continue_session_end_to_end_allows_stepped_assistant_command(
    tmp_path, fake_shell_subprocess, monkeypatch
):
    from toas import cli

    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)
    session_path = tmp_path / ".toas" / "session.md"
    handoff = _handoff(commands="$ jj status")

    session_path.write_text(
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:CONTROL\n\nShell policy: add pytest\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="e2e-grant"
    )
    successor_file = tmp_path / out["successor_path"]

    # Reach the staged restoration before stepping an assistant plan.
    cli.run_step(session_path=str(successor_file))
    fake_shell_subprocess.reset_mock()

    # Add an assistant tool plan that runs pytest
    assistant_plan = (
        "\n## TOAS:ASSISTANT\n\n"
        "```yaml\n"
        "operation: shell\n"
        "arguments:\n"
        "  argv: [pytest, -q]\n"
        "intent: run tests\n"
        "```\n"
    )
    successor_file.write_text(
        successor_file.read_text(encoding="utf-8") + assistant_plan, encoding="utf-8"
    )

    cli.run_step(session_path=str(successor_file))

    # Verify pytest was executed and not disallowed
    assert fake_shell_subprocess.called
    assert fake_shell_subprocess.call_args.args[0] == ["pytest", "-q"]
    after_text = successor_file.read_text(encoding="utf-8")
    assert "disallows command: pytest" not in after_text


def test_continue_session_rolls_forward_model_selection(tmp_path, monkeypatch):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)
    session_path = tmp_path / ".toas" / "session.md"
    handoff = _handoff(commands="$ jj status")

    session_path.write_text(
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:CONTROL\n\n/model select qwen-local\n\n"
        "## TOAS:USER\n\n### RESULT\n\nselected model target: qwen-local\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="model-roll"
    )
    successor_file = tmp_path / out["successor_path"]
    content = successor_file.read_text(encoding="utf-8")
    assert "/model select qwen-local" in content


def test_continue_session_isolates_sibling_branches_and_serializes_config_overrides(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)
    session_path = tmp_path / ".toas" / "session.md"
    handoff = _handoff(commands="$ jj status")
    session_path.write_text(
        f"## TOAS:USER\n\nstart\n\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    events_lines = [
        {"kind": "message", "id": "m1", "role": "user", "content": "start", "parent": None},
        # Sibling branch (not active head)
        {"kind": "message", "id": "m_sib", "role": "user", "content": "sibling", "parent": "m1"},
        {
            "kind": "policy_override",
            "related_to": "m_sib",
            "payload": {
                "key": "shell.allowed",
                "scope": "session",
                "action": "add",
                "value": "cargo",
            },
        },
        {
            "kind": "policy_override",
            "related_to": "m_sib",
            "payload": {
                "key": "shell.assistant_timeout_s",
                "scope": "session",
                "action": "set",
                "value": 45,
            },
        },
        {
            "kind": "target_selection",
            "related_to": "m_sib",
            "payload": {"action": "set", "target_id": "sibling-model"},
        },
        # Active branch
        {
            "kind": "message",
            "id": "m_compact",
            "role": "user",
            "content": "/compact",
            "parent": "m1",
        },
        {
            "kind": "message",
            "id": "m_act",
            "role": "assistant",
            "content": handoff,
            "parent": "m_compact",
        },
        {
            "kind": "policy_override",
            "related_to": "m_act",
            "payload": {
                "key": "shell.allowed",
                "scope": "session",
                "action": "add",
                "value": "pytest",
            },
        },
        {
            "kind": "policy_override",
            "related_to": "m_act",
            "payload": {
                "key": "shell.assistant_timeout_s",
                "scope": "session",
                "action": "set",
                "value": 15,
            },
        },
        {
            "kind": "policy_override",
            "related_to": "m_act",
            "payload": {"key": "llm.targets", "scope": "session", "action": "set", "value": {}},
        },
        {
            "kind": "target_selection",
            "related_to": "m_act",
            "payload": {"action": "set", "target_id": "active-model"},
        },
        {"kind": "head", "head_id": "m_act"},
    ]
    import json

    events_path.write_text("\n".join(json.dumps(e) for e in events_lines) + "\n", encoding="utf-8")

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="branch-scoped"
    )
    successor_text = (tmp_path / out["successor_path"]).read_text(encoding="utf-8")
    assert "/model select active-model" in successor_text
    assert "/config set shell.assistant_timeout_s 15" in successor_text
    assert "/shell add pytest" in successor_text
    assert "sibling-model" not in successor_text
    assert "cargo" not in successor_text
    assert "45" not in successor_text


@pytest.mark.parametrize("sibling_last", [True, False])
@pytest.mark.parametrize("remove_from", ["predecessor", "successor", None])
def test_continuation_carries_only_config_from_the_submitted_predecessor(
    tmp_path,
    monkeypatch,
    capsys,
    sibling_last,
    remove_from,
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    predecessor = tmp_path / ".toas" / "session.md"
    predecessor.parent.mkdir()
    journal = predecessor.with_name("events.jsonl")
    config_key = "shell.assistant_timeout_s"
    earlier = f"## TOAS:USER\n\n/config set {config_key} 23\n"
    final = f"## TOAS:USER\n\n/config set {config_key} 31"
    predecessor.write_text(earlier, encoding="utf-8")
    cli.run_step(session_path=str(predecessor))
    handoff = _handoff(files="", commands="")
    prepared = earlier + f"\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n{handoff}\n\n"
    predecessor.write_text(prepared + final + "\n", encoding="utf-8")
    sibling = tmp_path / "sibling.md"
    sibling.write_text(f"## TOAS:USER\n\n/config set {config_key} 47\n", encoding="utf-8")
    paths = [predecessor, sibling] if sibling_last else [sibling, predecessor]
    for path in paths:
        cli.run_step(session_path=str(path))
    capsys.readouterr()

    if remove_from == "predecessor":
        predecessor.write_text(prepared, encoding="utf-8")
    before = journal.read_bytes()
    submitted = predecessor.read_bytes()
    result = continue_session(
        workdir=tmp_path, predecessor_path=str(predecessor), accepted_name="carry"
    )
    successor = tmp_path / result["successor_path"]
    staged = successor.read_text(encoding="utf-8").rstrip()
    declarations = [
        line for line in staged.splitlines() if line.startswith(f"/config set {config_key}")
    ]
    carry = 23 if remove_from == "predecessor" else 31
    assert declarations == [f"/config set {config_key} {carry}"]
    if remove_from == "successor":
        assert staged.endswith(final)
        staged = staged.removesuffix(final).rstrip()
    successor.write_text(
        staged + f"\n\n## TOAS:USER\n\n/config show {config_key} --flat\n", encoding="utf-8"
    )
    cli.run_step(session_path=str(successor))

    timeout = 5 if remove_from == "successor" else carry
    assert f"{config_key} = {timeout}\n" in capsys.readouterr().out
    assert predecessor.read_bytes() == submitted
    assert journal.read_bytes().startswith(before)


def test_continue_session_removing_control_grant_does_not_leak_predecessor_grant(
    tmp_path, fake_shell_subprocess, monkeypatch, capsys
):
    from toas import cli

    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)
    session_path = tmp_path / ".toas" / "session.md"
    handoff = _handoff(commands="$ jj status")

    session_path.write_text(
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:CONTROL\n\n/shell allow pytest\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")

    # Step predecessor so pytest grant is durably recorded in events.jsonl.
    cli.run_step(session_path=str(session_path))

    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="edited-control"
    )
    successor_file = tmp_path / out["successor_path"]
    # Operator explicitly removes the /shell add pytest control turn from the continuation.
    edited = successor_file.read_text(encoding="utf-8").replace(
        "<!-- TOAS:POLICY -->\n/shell add pytest\n<!-- /TOAS:POLICY -->\n\n", ""
    )
    assistant_plan = (
        "\n## TOAS:ASSISTANT\n\n"
        "```yaml\n"
        "operation: shell\n"
        "arguments:\n"
        "  argv: [pytest, -q]\n"
        "intent: run tests\n"
        "```\n"
    )
    successor_file.write_text(edited + assistant_plan, encoding="utf-8")

    cli.run_step(session_path=str(successor_file))
    assert not fake_shell_subprocess.called
    assert "disallows command: pytest" in capsys.readouterr().out


def test_format_config_set_value_variants():
    from toas.runtime.operator_config_endpoint_ops import format_config_set_value

    assert format_config_set_value("extraction.allow_bare_yaml", True) == "true"
    assert format_config_set_value("extraction.allow_bare_yaml", False) == "false"
    assert format_config_set_value("runtime.python_runtime", ("uv", "run")) == "uv run"
    assert format_config_set_value("runtime.shell_runtime", ("bash", "-lc")) == "bash -lc"
    assert format_config_set_value("generation.avoid_terms", ("foo", "bar")) == "foo,bar"
    assert format_config_set_value("shell.assistant_timeout_s", 15) == "15"


def test_continue_session_preserves_leading_h1_title(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True)
    session_path = tmp_path / ".toas" / "session.md"
    handoff = _handoff(commands="$ jj status")
    session_path.write_text(
        "# Declared Objective Lane\n\n"
        "## TOAS:USER\n\nstart\n\n"
        "## TOAS:USER\n\n/compact\n\n"
        f"## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )
    out = continue_session(
        workdir=tmp_path, predecessor_path=str(session_path), accepted_name="titled"
    )
    successor_text = (tmp_path / out["successor_path"]).read_text(encoding="utf-8")
    assert successor_text.startswith("# Declared Objective Lane\n\n## TOAS:USER\n\n")


@pytest.mark.parametrize(
    "grant,restoration", [("pytest", True), ("echo", True), (None, True), ("pytest", False)]
)
def test_continuation_policy_overlay_waits_for_user_step_and_stays_out_of_model_input(
    tmp_path,
    fake_shell_subprocess,
    monkeypatch,
    grant,
    restoration,
):
    from toas import cli
    from toas.operator_api import llm_input_messages

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir()
    handoff = _handoff(files="", commands="$ printf restored" if restoration else "")
    tail = "\n## TOAS:USER\n\n$ printf restored\n" if restoration else ""
    session.write_text(
        "## TOAS:USER\n\nstart\n\n"
        f"## TOAS:CONTROL\n\nShell policy: add {grant or 'pytest'}\n\n"
        f"## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n{handoff}\n{tail}",
        encoding="utf-8",
    )
    outcome = continue_session(
        workdir=tmp_path, predecessor_path=str(session), accepted_name="staged"
    )
    successor = tmp_path / outcome["successor_path"]
    assert not fake_shell_subprocess.called
    staged = successor.read_text(encoding="utf-8")
    if grant == "echo":
        assert "<!-- TOAS:POLICY -->" not in staged
    else:
        assert "/shell add pytest" in staged
    if grant is None:
        successor.write_text(staged.replace("/shell add pytest", "/shell add"), encoding="utf-8")

    cli.run_step(session_path=str(successor))
    assert fake_shell_subprocess.call_count == int(restoration and grant is not None)
    events_path = session.parent / "events.jsonl"
    from toas.graph import project_transcript

    rebuilt = project_transcript(read_log(str(events_path)))
    if grant == "pytest":
        assert "/shell add pytest" in rebuilt
        assert "shell grant updated" in rebuilt
    if grant is None:
        assert "[ERROR] /shell:" in rebuilt
        assert rebuilt.count("<!-- TOAS:POLICY -->") == 2
        assert rebuilt.rstrip().endswith("$ printf restored")
    envelope = llm_input_messages(events_path=events_path, envelope=True).messages
    capabilities = [
        message["content"]
        for message in envelope
        if message["content"].startswith("Effective assistant shell grants:")
    ]
    if grant == "pytest":
        assert len(capabilities) == 1 and "pytest" in capabilities[0]
    else:
        assert not capabilities
    assert not any(
        "/shell add" in message["content"] or "shell grant updated" in message["content"]
        for message in envelope
    )


def test_resuming_successor_uses_matched_prefix_after_sibling(tmp_path, monkeypatch, capsys):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    predecessor, _ = _compacted_repo(tmp_path, handoff=_handoff(files="", commands=""))
    events_path = str(predecessor.parent / "events.jsonl")
    outcome = continue_session(
        workdir=tmp_path, predecessor_path=str(predecessor), accepted_name="resume"
    )
    successor = tmp_path / outcome["successor_path"]
    successor_prefix = (
        successor.read_text(encoding="utf-8") + "\n## TOAS:USER\n\nFirst action.\n\n/pwd\n"
    )
    successor.write_text(successor_prefix, encoding="utf-8")
    cli.run_step(session_path=str(successor))
    projected = capsys.readouterr().out
    first = next(
        event for event in read_log(events_path) if event.get("content") == "First action.\n\n/pwd"
    )

    successor.write_text(successor_prefix + "\n## TOAS:USER\n\n/cd other\n", encoding="utf-8")
    (tmp_path / "other").mkdir()
    cli.run_step(session_path=str(successor))
    capsys.readouterr()

    sibling = predecessor.with_name("sibling.md")
    sibling.write_text("## TOAS:USER\n\nSibling action.\n\n/pwd\n", encoding="utf-8")
    cli.run_step(session_path=str(sibling))
    capsys.readouterr()
    before = Path(events_path).read_bytes()
    submitted = successor_prefix + "\n" + projected + "\n## TOAS:USER\n\nBack again.\n\n/pwd\n"
    successor.write_text(submitted, encoding="utf-8")

    cli.run_step(session_path=str(successor))

    stdout = capsys.readouterr().out
    assert f"\n{tmp_path}\n" in stdout
    assert str(tmp_path / "other") not in stdout
    assert successor.read_text(encoding="utf-8") == submitted
    assert Path(events_path).read_bytes().startswith(before)
    tail = read_log(events_path)[len(before.splitlines()) :]
    adopted, frontier, request, result = tail
    assert adopted["parent"] == first["id"]
    assert frontier["parent"] == adopted["id"]
    assert frontier["content"] == "Back again.\n\n/pwd"
    assert request["kind"] == "command_request"
    assert request["payload"]["target_head_id"] == first["id"]
    assert request["related_to"] == frontier["id"]
    assert result["kind"] == "command_result"
    assert result["related_to"] == request["payload"]["id"]


@pytest.mark.parametrize("same_boundary", [True, False])
def test_ordinary_step_uses_only_unambiguous_better_prefix(
    tmp_path,
    monkeypatch,
    capsys,
    same_boundary,
):
    from toas import cli
    from toas.graph import JournalIntegrityError

    monkeypatch.chdir(tmp_path)
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir()
    journal_path = session.parent / "events.jsonl"
    journal = str(journal_path)
    write_message_events(
        journal,
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "Returning prefix."},
            {"id": "n2", "parent": "n1", "role": "assistant", "content": "One later branch."},
            {
                "id": "n3",
                "parent": "n0",
                "role": "user",
                "content": "Second root." if same_boundary else "Returning prefix.",
            },
            {
                "id": "n4",
                "parent": "n1" if same_boundary else "n3",
                "role": "assistant",
                "content": "Another later branch.",
            },
            {"id": "n5", "parent": "n0", "role": "user", "content": "Incumbent sibling."},
        ],
    )
    if same_boundary:
        session.write_text(
            "## TOAS:USER\n\nReturning prefix.\n\n## TOAS:USER\n\n/pwd\n", encoding="utf-8"
        )
        cli.run_step(session_path=str(session))
        *_, frontier, request, result = read_log(journal)
        assert frontier["content"] == "/pwd"
        assert request["payload"]["target_head_id"] == "n1"
        assert frontier["parent"] == "n1"
        assert request["related_to"] == frontier["id"]
        assert result["related_to"] == request["payload"]["id"]
        return

    authored = "## TOAS:USER\n\nReturning prefix.\n\n## TOAS:USER\n\n$ printf 'ran\\n' >> tie-effects.txt\n"
    session.write_text(authored, encoding="utf-8")
    before_journal = journal_path.read_bytes()

    with pytest.raises(
        JournalIntegrityError, match=r"duplicate_sibling.*'n1'.*'n3'.*rotate.*repair"
    ):
        cli.run_step(session_path=str(session))

    assert capsys.readouterr().out == ""
    assert not (tmp_path / "tie-effects.txt").exists()
    assert session.read_text(encoding="utf-8") == authored
    assert journal_path.read_bytes() == before_journal


@pytest.mark.parametrize("step_sibling", [False, True])
def test_first_successor_step_without_match_uses_virtual_root(
    tmp_path, monkeypatch, capsys, step_sibling
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    (tmp_path / "source-dir").mkdir()
    (tmp_path / "sibling-dir").mkdir()
    predecessor, _ = _compacted_repo(tmp_path, handoff=_handoff(files="", commands=""))
    journal = predecessor.with_name("events.jsonl")
    predecessor.write_text(
        predecessor.read_text(encoding="utf-8") + "\n## TOAS:USER\n\n/cd source-dir\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(predecessor))
    assert str(tmp_path / "source-dir") in capsys.readouterr().out
    outcome = continue_session(
        workdir=tmp_path, predecessor_path=str(predecessor), accepted_name="fresh"
    )
    successor = tmp_path / outcome["successor_path"]
    carry = successor.read_text(encoding="utf-8")
    assert carry.rstrip().endswith("/cd source-dir")
    submitted = (
        carry.rstrip().removesuffix("/cd source-dir").rstrip() + "\n\n## TOAS:USER\n\n/pwd\n"
    )
    successor.write_text(submitted, encoding="utf-8")
    if step_sibling:
        sibling = predecessor.with_name("sibling.md")
        sibling.write_text("## TOAS:USER\n\n/cd sibling-dir\n", encoding="utf-8")
        cli.run_step(session_path=str(sibling))
        assert str(tmp_path / "sibling-dir") in capsys.readouterr().out
    before = journal.read_bytes()

    cli.run_step(session_path=str(successor))

    assert f"\n{tmp_path}\n" in capsys.readouterr().out
    assert successor.read_text(encoding="utf-8") == submitted
    assert journal.read_bytes().startswith(before)
    tail = read_log(str(journal))[len(before.splitlines()) :]
    *turns, request, result = tail
    assert turns[0]["parent"] == "n0"
    assert turns[-1]["content"] == "/pwd"
    assert request["kind"] == "command_request"
    assert request["payload"].get("target_head_id") is None
    assert request["related_to"] == turns[-1]["id"]
    assert result["kind"] == "command_result"
    assert result["related_to"] == request["payload"]["id"]


def test_cli_main_and_async_step_refuse_unresolved_tie_before_effects(
    tmp_path, monkeypatch, capsys
):
    from toas import cli
    from toas.runtime import async_activity_store_impl as drs_impl
    from toas.runtime.async_start_adapter import start_async_step

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir()
    journal = session.parent / "events.jsonl"
    write_message_events(
        str(journal),
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "Returning prefix."},
            {"id": "n2", "parent": "n1", "role": "assistant", "content": "One later branch."},
            {"id": "n3", "parent": "n0", "role": "user", "content": "Returning prefix."},
            {"id": "n4", "parent": "n3", "role": "assistant", "content": "Another later branch."},
            {"id": "n5", "parent": "n0", "role": "user", "content": "Incumbent sibling."},
        ],
    )
    authored = "## TOAS:USER\n\nReturning prefix.\n\n## TOAS:USER\n\n$ printf 'ran\\n' >> tie-effects.txt\n"
    session.write_text(authored, encoding="utf-8")
    before_journal = journal.read_bytes()

    monkeypatch.setattr(cli.sys, "argv", ["toas", "step"])
    with pytest.raises(SystemExit, match=r"duplicate_sibling.*'n1'.*'n3'.*rotate.*repair"):
        cli.main()

    assert capsys.readouterr().out == ""
    assert not (tmp_path / "tie-effects.txt").exists()
    assert session.read_text(encoding="utf-8") == authored
    assert journal.read_bytes() == before_journal

    response = start_async_step({"workdir": str(tmp_path)})
    run = drs_impl._RUNS[response["run_id"]]
    try:
        assert run.reader_thread is not None
        run.reader_thread.join(timeout=5.0)
        assert run.status == "failed"
        assert run.error is not None
        assert "duplicate_sibling" in run.error
        assert "'n1' and 'n3'" in run.error
        assert "rotate to a fresh journal or repair" in run.error
    finally:
        drs_impl._RUNS.pop(response["run_id"], None)
    assert not (tmp_path / "tie-effects.txt").exists()
    assert session.read_text(encoding="utf-8") == authored
    # Async run lifecycle writes run status records, never message or tool records.
    after_kinds = [
        event.get("kind") for event in read_log(str(journal))[len(before_journal.splitlines()) :]
    ]
    assert all(kind == "run" for kind in after_kinds)


@pytest.mark.parametrize("with_frontier", [True, False])
def test_tie_refusal_catches_incumbent_branch_even_on_full_transcript_match(
    tmp_path, monkeypatch, with_frontier
):
    from toas import cli
    from toas.graph import JournalIntegrityError

    monkeypatch.chdir(tmp_path)
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir()
    journal = session.parent / "events.jsonl"
    write_message_events(
        str(journal),
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "Returning prefix."},
            {"id": "n2", "parent": "n1", "role": "assistant", "content": "One later branch."},
            {"id": "n3", "parent": "n0", "role": "user", "content": "Returning prefix."},
            {"id": "n4", "parent": "n3", "role": "assistant", "content": "Another later branch."},
        ],
    )
    body = "## TOAS:USER\n\nReturning prefix.\n"
    if with_frontier:
        body += "\n## TOAS:USER\n\n$ printf 'ran\\n' >> tie-effects.txt\n"
    session.write_text(body, encoding="utf-8")
    before_journal = journal.read_bytes()

    with pytest.raises(
        JournalIntegrityError, match=r"duplicate_sibling.*'n1'.*'n3'.*rotate.*repair"
    ):
        cli.run_step(session_path=str(session))

    assert not (tmp_path / "tie-effects.txt").exists()
    assert journal.read_bytes() == before_journal


def test_successor_registration_breaks_equal_prefix_tie_without_overriding_content(
    tmp_path, monkeypatch, capsys
):
    from toas import cli
    from toas.graph import write_session_successor_record

    monkeypatch.chdir(tmp_path)
    session_dir = tmp_path / ".toas"
    session_dir.mkdir()
    journal = session_dir / "events.jsonl"
    write_message_events(
        str(journal),
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "Predecessor start."},
            {"id": "n2", "parent": "n1", "role": "assistant", "content": "Handoff."},
            {"id": "n3", "parent": "n2", "role": "user", "content": "Shared prefix."},
            {"id": "n4", "parent": "n3", "role": "assistant", "content": "Successor branch."},
            {"id": "n5", "parent": "n0", "role": "user", "content": "Shared prefix."},
            {"id": "n6", "parent": "n5", "role": "assistant", "content": "Longer content match."},
            {"id": "n7", "parent": "n6", "role": "assistant", "content": "Unrelated branch."},
        ],
    )
    write_session_successor_record(
        str(journal),
        predecessor_path=".toas/session.md",
        successor_path=".toas/session-carry.md",
        continuation_parent_id="n2",
        seed_prompt_ref="session/bootstrap_v1",
    )

    # 1. Equal-length prefix tie breaks in favor of registered successor path.
    successor = session_dir / "session-carry.md"
    successor.write_text(
        "## TOAS:USER\n\nShared prefix.\n\n## TOAS:USER\n\n/pwd\n", encoding="utf-8"
    )
    cli.run_step(session_path=str(successor))
    capsys.readouterr()
    *_, frontier, request, _result = read_log(str(journal))
    assert frontier["parent"] == "n3"
    assert request["payload"]["target_head_id"] == "n3"

    # 2. Unregistered copy matches the unique root branch rather than borrowing successor registration.
    copy_path = session_dir / "session-copy.md"
    copy_path.write_text(
        "## TOAS:USER\n\nShared prefix.\n\n## TOAS:USER\n\n/pwd\n", encoding="utf-8"
    )
    cli.run_step(session_path=str(copy_path))
    capsys.readouterr()
    *_, frontier_copy, request_copy, _result_copy = read_log(str(journal))
    assert frontier_copy["parent"] == "n5"
    assert request_copy["payload"]["target_head_id"] == "n5"

    # 3. Longer content alignment beats successor registration path.
    successor.write_text(
        "## TOAS:USER\n\nShared prefix.\n\n## TOAS:ASSISTANT\n\nLonger content match.\n\n## TOAS:USER\n\n/pwd\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(successor))
    capsys.readouterr()
    *_, frontier2, request2, _result2 = read_log(str(journal))
    assert frontier2["parent"] == "n6"
    assert request2["payload"]["target_head_id"] == "n6"


def test_duplicate_sibling_journal_refused_regardless_of_successor_records(tmp_path, monkeypatch):
    from toas import cli
    from toas.graph import JournalIntegrityError, write_session_successor_record

    monkeypatch.chdir(tmp_path)
    session_dir = tmp_path / ".toas"
    session_dir.mkdir()
    journal = session_dir / "events.jsonl"
    write_message_events(
        str(journal),
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "Returning prefix."},
            {"id": "n2", "parent": "n1", "role": "assistant", "content": "Predecessor branch."},
            {"id": "n3", "parent": "n0", "role": "user", "content": "Returning prefix."},
            {"id": "n4", "parent": "n3", "role": "assistant", "content": "Other branch."},
        ],
    )
    write_session_successor_record(
        str(journal),
        predecessor_path=".toas/session.md",
        successor_path=".toas/session-carry.md",
        continuation_parent_id="n2",
        seed_prompt_ref="session/bootstrap_v1",
    )
    before = journal.read_bytes()

    for path in (session_dir / "session.md", session_dir / "session-carry.md"):
        path.write_text(
            "## TOAS:USER\n\nReturning prefix.\n\n## TOAS:USER\n\n/pwd\n", encoding="utf-8"
        )
        with pytest.raises(
            JournalIntegrityError, match=r"duplicate_sibling.*'n1'.*'n3'.*rotate.*repair"
        ):
            cli.run_step(session_path=str(path))
    assert journal.read_bytes() == before


def test_editor_continuation_matches_saved_handoff_across_sibling_step(tmp_path, monkeypatch):
    from toas import cli
    from toas.runtime.request_ops import capture_stdout, run_op_capture_stdout

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    path, _ = _compacted_repo(tmp_path, handoff=_handoff(files="", commands=""), newline="\r\n")
    journal = path.with_name("events.jsonl")
    source = message_lineage(read_log(str(journal)))
    parent = source[-1]["id"]
    write_compaction_projection_record(
        str(journal),
        projection_message_id=parent,
        source_message_ids=[node["id"] for node in source[:-2]],
        source_head_id=source[1]["id"],
        prompt_ref="compaction/handoff_v2",
    )
    write_message_events(str(journal), [{"parent": "n0", "role": "user", "content": "Other tab"}])
    text = path.read_text() + "\n## TOAS:USER\n\n$ echo saved-tail\n"
    path.write_bytes(text.replace("\n", "\r\n").encode())
    original = path.read_bytes()
    before = journal.read_bytes()

    def rollover(**params):
        return json.loads(
            run_op_capture_stdout(
                "session_continue",
                {
                    "session": str(path),
                    "session_text": text,
                    **params,
                },
                cli_module=cli,
                capture_stdout=capture_stdout,
            )
        )

    assert rollover()["handoff_id"] == parent
    with pytest.raises(RuntimeError, match="save"):
        rollover(accepted_name="unsaved", session_text=text + "Unsaved", handoff_id=parent)
    with pytest.raises(RuntimeError, match="handoff"):
        rollover(accepted_name="wrong", handoff_id=source[0]["id"])
    assert journal.read_bytes() == before
    result = rollover(accepted_name="next", handoff_id=parent)
    successor = tmp_path / result["successor_path"]
    assert "$ echo saved-tail" in successor.read_text()
    assert path.read_bytes() == original
    assert journal.read_bytes().startswith(before)
    assert read_log(str(journal))[-1]["payload"]["continuation_parent_id"] == parent
    assert "saved-tail" in capture_stdout(cli.run_step, session_path=str(successor))
    lineage = message_lineage(read_log(str(journal)))
    assert lineage[len(source)]["parent"] == parent
    assert "Other tab" not in {row["content"] for row in lineage}

    path.write_text(text.replace("old work", "unrecorded edit"))
    with pytest.raises(RuntimeError, match="recorded handoff"):
        rollover(session_text=path.read_text(), accepted_name="unmatched", handoff_id=parent)
    assert not path.with_name("session-unmatched.md").exists()


def test_cli_historical_continuation_replays_selected_journal_and_isolates_successors(
    tmp_path, monkeypatch, capsys
):
    from toas.cli import main
    from toas.graph import write_compaction_projection_record, write_session_successor_record

    session, handoff = _compacted_repo(tmp_path, handoff=_handoff(files="", commands=""))
    events_path = str(session.with_name("events.jsonl"))
    source = message_lineage(read_log(events_path))
    parent = source[-1]["id"]
    write_compaction_projection_record(
        events_path,
        projection_message_id=parent,
        source_message_ids=[source[0]["id"]],
        source_head_id=source[0]["id"],
        prompt_ref="compaction/handoff_v2",
    )
    write_config_override_record(
        events_path, {"shell": {"assistant_timeout_s": 11}}, source_message_id=source[0]["id"]
    )
    write_session_successor_record(
        events_path,
        predecessor_path=".toas/session.md",
        successor_path=".toas/session-newer.md",
        continuation_parent_id=parent,
        seed_prompt_ref="session-start/templates/pragmatic-default_v2",
    )
    write_message_events(events_path, [{"parent": "n0", "role": "user", "content": "Sibling only"}])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    authored = b"# Hint title\r\n\r\n## TOAS:USER\r\n\r\nEdited presentation only.\r\n"
    session.write_bytes(authored)

    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["toas", *args])
        main()
        return capsys.readouterr().out

    before = Path(events_path).read_bytes()
    preview = json.loads(cli("session", "continue", "--handoff", parent))
    assert preview["handoff_id"] == parent and Path(events_path).read_bytes() == before
    with pytest.raises(SystemExit, match="exact recorded handoff ID"):
        cli("session", "continue", "--handoff", parent[:-1], "--name", "prefix-refused")
    assert not session.with_name("session-prefix-refused.md").exists()
    assert Path(events_path).read_bytes() == before
    successors = []
    for name in ("one", "two"):
        created = json.loads(cli("session", "continue", "--handoff", parent, "--name", name))
        assert created["handoff_id"] == parent
        path = Path(created["successor_path"])
        raw = path.read_bytes()
        assert raw.startswith(b"# Hint title\r\n") and b"\n" not in raw.replace(b"\r\n", b"")
        body = path.read_text()
        assert handoff in body and "Edited presentation only" not in body
        assert "/config set shell.assistant_timeout_s 11" in body
        path.write_text(body + "\n\n## TOAS:USER\n\n/config show shell.assistant_timeout_s\n")
        assert "11" in cli("step", "--session", str(path))
        successors.append(path)
    second = message_lineage(read_log(events_path))
    assert second[len(source)]["parent"] == parent
    assert "Sibling only" not in {node["content"] for node in second}
    assert Path(events_path).read_bytes().startswith(before) and session.read_bytes() == authored

    first, other = successors
    other.write_text(
        other.read_text() + "\n\n## TOAS:USER\n\n/config set shell.assistant_timeout_s 37\n"
    )
    assert "37" in cli("step", "--session", str(other))
    other_branch = message_lineage(read_log(events_path))
    assert other_branch[-1]["parent"] == second[-1]["id"]

    first.write_text(
        first.read_text() + "\n\n## TOAS:USER\n\n/config show shell.assistant_timeout_s --sources\n"
    )
    shown = cli("step", "--session", str(first))
    assert "11" in shown and "37" not in shown
    returned = message_lineage(read_log(events_path))
    assert returned[len(source)]["id"] == second[len(source)]["id"]
    assert returned[-1]["parent"] == second[-1]["id"]
    assert other_branch[-1]["id"] not in {event["id"] for event in returned}


@pytest.mark.parametrize(
    "case, message",
    [
        ("no-record", "exact recorded handoff ID"),
        ("invalid-source", "inconsistent source lineage"),
        ("invalid-source-head", "inconsistent source lineage"),
        ("no-command", "lacks its compaction command"),
    ],
)
def test_historical_continuation_requires_provenance_without_mutation(tmp_path, case, message):
    from toas.graph import write_compaction_projection_record

    session, _ = _compacted_repo(tmp_path)
    events_path = str(session.with_name("events.jsonl"))
    nodes = message_lineage(read_log(events_path))
    parent = nodes[-1]["id"]
    if case == "no-command":
        result = write_message_events(events_path, [{"role": "assistant", "content": "Lookalike"}])
        parent = result[0]["id"]
    if case != "no-record":
        ids = ["n999"] if case == "invalid-source" else [nodes[0]["id"]]
        source_head = "n999" if case == "invalid-source-head" else nodes[0]["id"]
        write_compaction_projection_record(
            events_path,
            projection_message_id=parent,
            source_message_ids=ids,
            source_head_id=source_head,
            prompt_ref="compaction/handoff_v2",
        )
    before = Path(events_path).read_bytes()
    with pytest.raises(RuntimeError, match=message):
        continue_session(workdir=tmp_path, handoff_id=parent, accepted_name="refused")
    assert Path(events_path).read_bytes() == before
    assert not session.with_name("session-refused.md").exists()


@pytest.mark.parametrize(
    "mode, frontier_cmd",
    [
        ("shell", "$ printf 'ran\\n' >> retry-effects.txt"),
        ("pwd", "/pwd"),
    ],
)
@pytest.mark.parametrize("sibling_before_first", [False, True])
def test_warm_successor_interleaved_unadopted_retry_audits_submitted_frontier(
    tmp_path,
    monkeypatch,
    capsys,
    mode,
    frontier_cmd,
    sibling_before_first,
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    predecessor, _ = _compacted_repo(tmp_path, handoff=_handoff(files="", commands=""))
    journal = predecessor.with_name("events.jsonl")
    predecessor_bytes = predecessor.read_bytes()
    outcome = continue_session(
        workdir=tmp_path, predecessor_path=str(predecessor), accepted_name="carry"
    )
    successor = tmp_path / outcome["successor_path"]
    sibling = tmp_path / "sibling.md"
    if sibling_before_first:
        sibling.write_text("## TOAS:USER\n\nSibling-before marker.\n\n/pwd\n", encoding="utf-8")
        cli.run_step(session_path=str(sibling))
        capsys.readouterr()

    successor.write_text(
        successor.read_text(encoding="utf-8")
        + f"\n\n## TOAS:USER\n\nSuccessor first marker.\n\n{frontier_cmd}\n",
        encoding="utf-8",
    )
    submitted_bytes = successor.read_bytes()

    cli.run_step(session_path=str(successor))
    first_out = capsys.readouterr().out
    assert ("[OK] exec: exit=0" if mode == "shell" else str(tmp_path)) in first_out
    after_first = read_log(str(journal))
    frontier_turn = [
        e for e in after_first if "Successor first marker." in (e.get("content") or "")
    ][-1]
    assert [
        e.get("parent")
        for e in after_first
        if "role" in e and e.get("content", "").startswith("### TOAS ROLE")
    ] == ["n0"]

    sibling.write_text("## TOAS:USER\n\nSibling-between marker.\n\n/pwd\n", encoding="utf-8")
    cli.run_step(session_path=str(sibling))
    capsys.readouterr()
    before_retry = journal.read_bytes()

    cli.run_step(session_path=str(successor))
    retry_out = capsys.readouterr().out
    assert ("[OK] exec: exit=0" if mode == "shell" else str(tmp_path)) in retry_out
    assert predecessor.read_bytes() == predecessor_bytes
    assert successor.read_bytes() == submitted_bytes
    after_retry_bytes = journal.read_bytes()
    assert after_retry_bytes.startswith(before_retry)
    retry_tail = read_log(str(journal))[len(before_retry.splitlines()) :]
    assert all("role" not in record for record in retry_tail)
    if mode == "shell":
        assert (tmp_path / "retry-effects.txt").read_text(encoding="utf-8").splitlines() == [
            "ran",
            "ran",
        ]
        reqs = [
            e
            for e in read_log(str(journal))
            if e.get("kind") == "tool_request" and e.get("related_to") == frontier_turn["id"]
        ]
        ress = [
            e
            for e in read_log(str(journal))
            if e.get("kind") == "tool_result" and e.get("related_to") == frontier_turn["id"]
        ]
        assert len(reqs) == len(ress) == 2
        assert all(
            req["payload"]
            == [
                {
                    "tool_name": "shell_script",
                    "args": {"script": "printf 'ran\\n' >> retry-effects.txt"},
                }
            ]
            for req in reqs
        )
    else:
        reqs = [
            e
            for e in read_log(str(journal))
            if e.get("kind") == "command_request" and e.get("related_to") == frontier_turn["id"]
        ]
        assert len(reqs) == 2
        assert reqs[1]["payload"]["target_head_id"] == frontier_turn["id"]
        ress = [
            e
            for e in read_log(str(journal))
            if e.get("kind") == "command_result"
            and e.get("related_to") in {r["payload"]["id"] for r in reqs}
        ]
        assert len(ress) == 2


@pytest.mark.parametrize(
    "mode, frontier_cmd",
    [
        ("shell", "$ printf 'ran\\n' >> retry-effects.txt"),
        ("pwd", "/pwd"),
    ],
)
def test_historical_handoff_interleaved_unadopted_retry_audits_submitted_frontier(
    tmp_path,
    monkeypatch,
    capsys,
    mode,
    frontier_cmd,
):
    from toas import cli
    from toas.graph import write_compaction_projection_record

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    predecessor, _ = _compacted_repo(tmp_path, handoff=_handoff(files="", commands=""))
    journal = predecessor.with_name("events.jsonl")
    source = message_lineage(read_log(str(journal)))
    handoff_id = source[-1]["id"]
    write_compaction_projection_record(
        str(journal),
        projection_message_id=handoff_id,
        source_message_ids=[source[0]["id"]],
        source_head_id=source[0]["id"],
        prompt_ref="compaction/handoff_v2",
    )
    predecessor_bytes = predecessor.read_bytes()
    outcome = continue_session(workdir=tmp_path, handoff_id=handoff_id, accepted_name="carry")
    successor = tmp_path / outcome["successor_path"]

    sibling = tmp_path / "sibling.md"
    sibling.write_text("## TOAS:USER\n\nSibling-before marker.\n\n/pwd\n", encoding="utf-8")
    cli.run_step(session_path=str(sibling))
    capsys.readouterr()

    successor.write_text(
        successor.read_text(encoding="utf-8")
        + f"\n\n## TOAS:USER\n\nSuccessor first marker.\n\n{frontier_cmd}\n",
        encoding="utf-8",
    )
    submitted_bytes = successor.read_bytes()

    cli.run_step(session_path=str(successor))
    capsys.readouterr()
    lineage_after_first = message_lineage(read_log(str(journal)))
    assert lineage_after_first[len(source)]["parent"] == handoff_id
    frontier_turn = lineage_after_first[-1]
    assert "Successor first marker." in frontier_turn["content"]

    sibling.write_text("## TOAS:USER\n\nSibling-between marker.\n\n/pwd\n", encoding="utf-8")
    cli.run_step(session_path=str(sibling))
    capsys.readouterr()
    before_retry = journal.read_bytes()

    cli.run_step(session_path=str(successor))
    capsys.readouterr()
    assert predecessor.read_bytes() == predecessor_bytes
    assert successor.read_bytes() == submitted_bytes
    after_retry_bytes = journal.read_bytes()
    assert after_retry_bytes.startswith(before_retry)
    retry_tail = read_log(str(journal))[len(before_retry.splitlines()) :]
    assert all("role" not in record for record in retry_tail)

    if mode == "shell":
        assert (tmp_path / "retry-effects.txt").read_text(encoding="utf-8").splitlines() == [
            "ran",
            "ran",
        ]
        reqs = [e for e in read_log(str(journal)) if e.get("kind") == "tool_request"]
        ress = [e for e in read_log(str(journal)) if e.get("kind") == "tool_result"]
        assert [r["related_to"] for r in reqs] == [frontier_turn["id"], frontier_turn["id"]]
        assert [r["related_to"] for r in ress] == [frontier_turn["id"], frontier_turn["id"]]
        assert all(
            req["payload"]
            == [
                {
                    "tool_name": "shell_script",
                    "args": {"script": "printf 'ran\\n' >> retry-effects.txt"},
                }
            ]
            for req in reqs
        )
    else:
        reqs = [
            e
            for e in read_log(str(journal))
            if e.get("kind") == "command_request" and e.get("related_to") == frontier_turn["id"]
        ]
        assert len(reqs) == 2
        assert reqs[1]["payload"]["target_head_id"] == frontier_turn["id"]
        ress = [
            e
            for e in read_log(str(journal))
            if e.get("kind") == "command_result"
            and e.get("related_to") in {r["payload"]["id"] for r in reqs}
        ]
        assert len(ress) == 2
        assert not any(e.get("kind") == "tool_request" for e in retry_tail)


def test_continuation_policy_skips_models_refresh_dump_and_round_trips_endpoint_model(
    tmp_path,
    monkeypatch,
    capsys,
):
    from toas import cli, llm_harness
    from toas.config import apply_overrides, config_from_discovered_paths
    from toas.graph import (
        active_config_overrides,
        active_target_selection,
        message_lineage,
        read_log,
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / "toas.toml").write_text(
        "[[llm.endpoints]]\n"
        'id = "gw"\n'
        'base_url = "https://gw.example/v1"\n'
        "[llm.endpoints.generation]\n"
        'effort = "high"\n'
        "[llm.endpoints.rate_limit]\n"
        "min_interval_s = 1.5\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        llm_harness,
        "fetch_models",
        lambda _settings, **_kw: {"data": [{"id": "org/alpha"}, {"id": "org/beta"}]},
    )

    predecessor = tmp_path / ".toas" / "session.md"
    predecessor.parent.mkdir()
    predecessor.write_text("## TOAS:USER\n\n/models refresh gw\n", encoding="utf-8")
    cli.run_step(session_path=str(predecessor))
    predecessor.write_text(
        predecessor.read_text(encoding="utf-8") + "\n## TOAS:USER\n\n/model select gw alpha\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(predecessor))
    handoff = _handoff(files="", commands="")
    predecessor.write_text(
        predecessor.read_text(encoding="utf-8")
        + f"\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )
    capsys.readouterr()

    result = continue_session(
        workdir=tmp_path, predecessor_path=str(predecessor), accepted_name="refresh-roll"
    )
    successor = tmp_path / result["successor_path"]
    staged = successor.read_text(encoding="utf-8")
    assert "/config set llm.endpoints" not in staged
    assert "/config endpoint" not in staged
    assert "/model select gw org/alpha" in staged

    cli.run_step(session_path=str(successor))
    out = capsys.readouterr().out
    assert "[ERROR]" not in out
    events = read_log(str(tmp_path / ".toas" / "events.jsonl"))
    lineage = message_lineage(events)
    head_id = lineage[-1]["id"]
    lineage_ids = {node["id"] for node in lineage}
    overrides = active_config_overrides(events, head_id=head_id, lineage_ids=lineage_ids)
    effective = apply_overrides(config_from_discovered_paths(workdir=tmp_path), overrides)
    selected_id = active_target_selection(events, head_id=head_id, lineage_ids=lineage_ids)
    selected = next(target for target in effective.llm.targets if target.id == selected_id)
    assert (selected.endpoint, selected.model) == ("gw", "org/alpha")
    gw = next(ep for ep in effective.llm.endpoints if ep.id == "gw")
    assert gw.generation.effort == "high"
    assert gw.rate_limit.min_interval_s == 1.5


def test_continuation_policy_round_trips_endpoint_edits_before_model_select(
    tmp_path,
    monkeypatch,
    capsys,
):
    from toas import cli
    from toas.config import apply_overrides, config_from_discovered_paths
    from toas.graph import (
        active_config_overrides,
        active_target_selection,
        message_lineage,
        read_log,
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / "toas.toml").write_text(
        "[[llm.endpoints]]\n"
        'id = "old_ep"\n'
        'base_url = "http://127.0.0.1:7000/v1"\n\n'
        "[[llm.endpoints]]\n"
        'id = "mod_ep"\n'
        'base_url = "http://127.0.0.1:7001/v1"\n'
        "[llm.endpoints.rate_limit]\n"
        "requests_per_minute = 30\n"
        '[[llm.endpoints]]\nid = "readd"\nbase_url = "http://127.0.0.1:7002/v1"\n'
        "[llm.endpoints.generation]\nmax_tokens = 200\n",
        encoding="utf-8",
    )

    predecessor = tmp_path / ".toas" / "session.md"
    predecessor.parent.mkdir()
    setup_steps = [
        "/config endpoint remove old_ep",
        "/config endpoint remove readd",
        "/config endpoint add readd http://127.0.0.1:9000/v1",
        "/config endpoint add live_ep http://127.0.0.1:9999/v1",
        "/config endpoint set live_ep.provider openai",
        "/config endpoint set live_ep.generation.cache_prompt true",
        "/config endpoint set live_ep.generation.avoid_terms foo,bar",
        '/config endpoint set mod_ep.notes "custom note"',
        "/config endpoint set mod_ep.rate_limit.requests_per_minute none",
        "/config set shell.assistant_timeout_s 19",
        "/model select live_ep my-model",
    ]
    transcript = ""
    for command in setup_steps:
        transcript += f"## TOAS:USER\n\n{command}\n\n"
        predecessor.write_text(transcript, encoding="utf-8")
        cli.run_step(session_path=str(predecessor))
        assert "[ERROR]" not in capsys.readouterr().out

    handoff = _handoff(files="", commands="")
    predecessor.write_text(
        predecessor.read_text(encoding="utf-8")
        + f"\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n{handoff}\n",
        encoding="utf-8",
    )
    result = continue_session(
        workdir=tmp_path, predecessor_path=str(predecessor), accepted_name="endpoint-roll"
    )
    successor = tmp_path / result["successor_path"]
    staged = successor.read_text(encoding="utf-8")
    assert "/config set llm.endpoints" not in staged
    assert staged.index("/config endpoint add live_ep http://127.0.0.1:9999/v1") < staged.index(
        "/model select live_ep my-model"
    )
    assert staged.index("/config set shell.assistant_timeout_s 19") < staged.index(
        "/model select live_ep my-model"
    )

    cli.run_step(session_path=str(successor))
    assert "[ERROR]" not in capsys.readouterr().out
    successor.write_text(
        staged + "\n## TOAS:USER\n\n/config show shell.assistant_timeout_s --flat\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(successor))
    out = capsys.readouterr().out
    assert "[ERROR]" not in out
    assert "shell.assistant_timeout_s = 19\n" in out

    events = read_log(str(tmp_path / ".toas" / "events.jsonl"))
    lineage = message_lineage(events)
    head_id = lineage[-1]["id"]
    lineage_ids = {node["id"] for node in lineage}
    overrides = active_config_overrides(events, head_id=head_id, lineage_ids=lineage_ids)
    effective = apply_overrides(config_from_discovered_paths(workdir=tmp_path), overrides)
    by_id = {ep.id: ep for ep in effective.llm.endpoints}
    assert "old_ep" not in by_id
    assert by_id["readd"].base_url == "http://127.0.0.1:9000/v1"
    assert by_id["readd"].generation.max_tokens is None
    assert by_id["live_ep"].provider == "openai"
    assert by_id["live_ep"].generation.cache_prompt is True
    assert by_id["live_ep"].generation.avoid_terms == ("foo", "bar")
    assert by_id["mod_ep"].notes == "custom note"
    assert by_id["mod_ep"].rate_limit.requests_per_minute is None
    selected_id = active_target_selection(events, head_id=head_id, lineage_ids=lineage_ids)
    selected = next(target for target in effective.llm.targets if target.id == selected_id)
    assert (selected.endpoint, selected.model) == ("live_ep", "my-model")


def test_policy_overlay_config_set_policy_update_visible_to_following_command(
    tmp_path, monkeypatch, capsys
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir()
    session.write_text(
        "## TOAS:USER\n\n<!-- TOAS:POLICY -->\n/config set shell.assistant_timeout_s 27\n/config show shell.assistant_timeout_s --flat\n<!-- /TOAS:POLICY -->\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(session))
    out = capsys.readouterr().out
    assert "[ERROR]" not in out
    assert "shell.assistant_timeout_s = 27\n" in out


@pytest.mark.parametrize("historical", [False, True])
@pytest.mark.parametrize("edit_overlay", [False, True])
def test_workspace_scope_carries_selected_handoff_and_remains_editable(
    tmp_path,
    monkeypatch,
    capsys,
    historical,
    edit_overlay,
):
    from toas import cli
    from toas.graph import active_compaction_projection, active_workspace_scope

    workdir = tmp_path / "work"
    workdir.mkdir()
    granted = tmp_path / "external root"
    granted.mkdir()
    removed = tmp_path / "removed"
    removed.mkdir()
    subsequent = tmp_path / "later root"
    subsequent.mkdir()
    monkeypatch.chdir(workdir)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    predecessor = workdir / ".toas" / "session.md"
    predecessor.parent.mkdir()
    journal = predecessor.with_name("events.jsonl")
    authored = ""

    def do(command):
        nonlocal authored
        authored += f"\n## TOAS:USER\n\n{command}\n"
        predecessor.write_text(authored, encoding="utf-8")
        cli.run_step(session_path=str(predecessor))
        emitted = capsys.readouterr().out
        assert "[ERROR]" not in emitted
        authored += "\n" + emitted
        predecessor.write_text(authored, encoding="utf-8")

    for command in (
        f'/workspace add "{granted}"',
        f'/workspace add "{removed}"',
        f'/workspace remove "{removed}"',
        f'/workspace remove "{workdir}"',
    ):
        do(command)
    handoff = _handoff(files="", commands="")
    # Use the actual compaction projection writer; no endpoint is needed for this fixture.
    from toas.graph import write_compaction_projection_record

    authored += f"\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n{handoff}\n"
    predecessor.write_text(authored, encoding="utf-8")
    cli.run_step(session_path=str(predecessor))
    capsys.readouterr()
    lineage = message_lineage(read_log(str(journal)))
    handoff_id = lineage[-1]["id"]
    write_compaction_projection_record(
        str(journal),
        projection_message_id=handoff_id,
        source_message_ids=[lineage[0]["id"]],
        source_head_id=lineage[0]["id"],
        prompt_ref="compaction/handoff_v2",
    )
    assert active_compaction_projection(read_log(str(journal)), head_id=handoff_id)
    assert active_workspace_scope(read_log(str(journal)), head_id=handoff_id) == (
        "strict",
        [str(granted.resolve())],
    )
    before = predecessor.read_bytes()
    if historical:
        # A later operator grant on the old surface must not widen the selected historical handoff.
        do(f'/workspace add "{subsequent}"')
    prefix = journal.read_bytes()
    outcome = continue_session(
        workdir=workdir,
        accepted_name="scope",
        handoff_id=handoff_id if historical else None,
    )
    successor = workdir / outcome["successor_path"]
    staged = successor.read_text(encoding="utf-8")
    lines = [line for line in staged.splitlines() if line.startswith("/workspace ")]
    assert [line.split()[1] for line in lines] == ["reset", "add", "remove"]
    assert str(granted.resolve().as_posix()) in lines[1]
    assert str(workdir.resolve().as_posix()) in lines[2]
    assert str(removed.resolve().as_posix()) not in staged
    assert str(subsequent.resolve().as_posix()) not in staged
    if edit_overlay:
        staged = staged.replace("\n".join(lines) + "\n", "")
    successor.write_text(staged + f'\n## TOAS:USER\n\n/cd "{granted}"\n', encoding="utf-8")
    cli.run_step(session_path=str(successor))
    result = capsys.readouterr().out
    assert ("cwd outside allowed workspace roots" in result) is edit_overlay
    assert journal.read_bytes().startswith(prefix)
    assert predecessor.read_bytes().startswith(before)
    # A second step with an intervening sibling still follows the submitted successor scope.
    sibling = workdir / "sibling.md"
    sibling.write_text(f'## TOAS:USER\n\n/workspace add "{subsequent}"\n', encoding="utf-8")
    cli.run_step(session_path=str(sibling))
    capsys.readouterr()
    with successor.open("a", encoding="utf-8") as stream:
        stream.write(f'\n## TOAS:USER\n\n/cd "{subsequent}"\n')
    cli.run_step(session_path=str(successor))
    assert "cwd outside allowed workspace roots" in capsys.readouterr().out
    with successor.open("a", encoding="utf-8") as stream:
        stream.write(f'\n## TOAS:CHANNEL help\n\n### TOAS:USER\n\n/cd "{granted}"\n')
    cli.run_step(session_path=str(successor))
    assert ("cwd outside allowed workspace roots" in capsys.readouterr().out) is edit_overlay


def test_compaction_captures_effective_unbounded_workspace_and_successor_can_reset_it(
    tmp_path,
    monkeypatch,
    capsys,
):
    from toas import cli_session_commands
    from toas.graph import active_compaction_projection

    workdir = tmp_path / "work"
    workdir.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    monkeypatch.chdir(workdir)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    predecessor = workdir / ".toas" / "session.md"
    predecessor.parent.mkdir()
    journal = predecessor.with_name("events.jsonl")
    predecessor.write_text(
        "## TOAS:CONTROL\n\n/workspace mode unbounded\n\n## TOAS:USER\n\n/compact\n",
        encoding="utf-8",
    )
    handoff = _handoff(files="", commands="")

    def compact(path):
        result = cli_session_commands.run_step(
            session_path=str(path),
            generate_override=lambda _messages: {"role": "assistant", "content": handoff},
        )
        capsys.readouterr()
        assert result.rendered_text and handoff in result.rendered_text
        with path.open("a", encoding="utf-8") as stream:
            stream.write("\n" + result.rendered_text)
        return active_compaction_projection(read_log(str(journal)))["payload"][
            "projection_message_id"
        ]

    handoff_id = compact(predecessor)
    outcome = continue_session(
        workdir=workdir, handoff_id=handoff_id, accepted_name="unbounded", exclude_tail=True
    )
    successor = workdir / outcome["successor_path"]
    staged = successor.read_text(encoding="utf-8")
    assert "/workspace reset\n/workspace mode unbounded" in staged
    with successor.open("a", encoding="utf-8") as stream:
        stream.write(f'\n## TOAS:USER\n\n/cd "{external}"\n')
    cli_session_commands.run_step(session_path=str(successor))
    assert "[ERROR]" not in capsys.readouterr().out

    successor.write_text(
        staged.replace("/workspace mode unbounded", "") + "\n## TOAS:USER\n\n/compact\n",
        encoding="utf-8",
    )
    later_handoff = compact(successor)
    result = continue_session(workdir=workdir, handoff_id=later_handoff, accepted_name="strict")
    strict_successor = workdir / result["successor_path"]
    assert "/workspace mode unbounded" not in strict_successor.read_text(encoding="utf-8")
    with strict_successor.open("a", encoding="utf-8") as stream:
        stream.write(f'\n## TOAS:USER\n\n/cd "{external}"\n')
    cli_session_commands.run_step(session_path=str(strict_successor))
    assert "cwd outside allowed workspace roots" in capsys.readouterr().out


def test_continue_session_refuses_workspace_path_that_cannot_be_one_declaration(
    tmp_path, monkeypatch
):
    from toas.graph import write_workspace_scope_record

    monkeypatch.chdir(tmp_path)
    predecessor, _ = _compacted_repo(tmp_path)
    journal = predecessor.with_name("events.jsonl")
    handoff_id = message_lineage(read_log(str(journal)))[-1]["id"]
    write_workspace_scope_record(
        str(journal),
        mode="strict",
        roots=[str(tmp_path / "a\n/workspace mode unbounded")],
        source_message_id=handoff_id,
    )
    before = journal.read_bytes()
    with pytest.raises(RuntimeError, match="workspace root contains a line break"):
        continue_session(workdir=tmp_path, accepted_name="invalid")
    assert journal.read_bytes() == before
    assert not predecessor.with_name("session-invalid.md").exists()


def test_current_successor_carries_absolute_resolved_scope_before_retained_tail(
    tmp_path, monkeypatch, capsys
):
    from toas import cli_session_commands

    workdir = tmp_path / "work"
    workdir.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    external_child = external / "child"
    external_child.mkdir()
    unrelated_child = workdir / "child"
    unrelated_child.mkdir()
    later = tmp_path / "later"
    later.mkdir()
    monkeypatch.chdir(workdir)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    predecessor = workdir / ".toas" / "session.md"
    predecessor.parent.mkdir()
    handoff = _handoff(files="", commands="")
    for command in (
        f'/workspace add "{external}"',
        f'/workspace remove "{workdir}"',
        f'/cd "{external}"',
        "/workspace add child",
        "/compact",
        f'/workspace add "{later}"',
        f'/workspace remove "{external_child}"',
    ):
        with predecessor.open("a", encoding="utf-8") as stream:
            stream.write(f"\n## TOAS:USER\n\n{command}\n")
        result = cli_session_commands.run_step(
            session_path=str(predecessor),
            generate_override=lambda _messages: {"role": "assistant", "content": handoff},
        )
        capsys.readouterr()
        assert result.rendered_text and "[ERROR]" not in result.rendered_text
        with predecessor.open("a", encoding="utf-8") as stream:
            stream.write("\n" + result.rendered_text)
    outcome = continue_session(workdir=workdir, accepted_name="scope-tail")
    successor = workdir / outcome["successor_path"]
    staged = successor.read_text(encoding="utf-8")
    overlay = staged.split("<!-- TOAS:POLICY -->", 1)[1].split("<!-- /TOAS:POLICY -->", 1)[0]
    assert str(external_child.resolve().as_posix()) in overlay
    assert str(unrelated_child.resolve().as_posix()) not in overlay
    assert str(later.resolve().as_posix()) not in overlay
    assert f'/workspace add "{later}"' in staged
    for target, denied in ((unrelated_child, True), (later, False)):
        with successor.open("a", encoding="utf-8") as stream:
            stream.write(f'\n## TOAS:USER\n\n/cd "{target}"\n')
        result = cli_session_commands.run_step(session_path=str(successor))
        capsys.readouterr()
        assert (
            result.rendered_text
            and ("cwd outside allowed workspace roots" in result.rendered_text) is denied
        )


def test_successor_restores_session_environment_before_running_commands(
    tmp_path, monkeypatch, capsys, python_command
):
    from toas import cli
    from toas.graph import project_llm_input

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("DROP_ME", "ambient")
    directory = tmp_path / "boost dlls"
    directory.mkdir()
    script = python_command(
        "import os; print(os.environ['PATH'].split(os.pathsep)[0], "
        "len(os.environ['TOKEN']), os.environ.get('DROP_ME'))"
    )
    session, _ = _compacted_repo(
        tmp_path,
        handoff=_handoff(files="", commands=f"$ {script}"),
        user_prefix=f'/env set TOKEN canary\n/env unset DROP_ME\n/env path prepend "{directory}"\n',
    )
    journal = tmp_path / ".toas/events.jsonl"
    assert "canary" not in str(project_llm_input(read_log(str(journal))))
    result = continue_session(
        workdir=tmp_path, predecessor_path=str(session), accepted_name="after"
    )
    successor = tmp_path / result["successor_path"]
    text = successor.read_text()
    assert "canary" not in text
    assert "/env unset DROP_ME" in text
    assert "/env path prepend" in text
    cli.run_step(session_path=str(successor))
    output = capsys.readouterr().out
    assert f"{directory} 6 None" in output
    assert "canary" not in output


def test_inherited_value_cannot_be_selected_by_copy_or_edit(tmp_path, monkeypatch, capsys):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session, _ = _compacted_repo(
        tmp_path,
        handoff=_handoff(files="", commands="$ echo launched"),
        user_prefix="/env set VALUE canary\n",
    )
    result = continue_session(workdir=tmp_path, predecessor_path=session, accepted_name="after")
    successor = tmp_path / result["successor_path"]
    text = successor.read_text()
    copy = tmp_path / ".toas/copy.md"
    copy.write_text(text)
    cli.run_step(session_path=str(copy))
    output = capsys.readouterr().out
    assert "cannot inherit VALUE" in output
    assert "launched" not in output
    successor.write_text(text.replace("/env inherit VALUE", "/env inherit OTHER"))
    cli.run_step(session_path=str(successor))
    output = capsys.readouterr().out
    assert "cannot inherit OTHER" in output
    assert "launched" not in output
    successor.write_text(text.replace("/env inherit VALUE", "/env set VALUE"))
    cli.run_step(session_path=str(successor))
    assert "launched" in capsys.readouterr().out


def test_trimmed_successor_keeps_environment_and_drops_later_edit(
    tmp_path, monkeypatch, capsys, python_command
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session, _ = _compacted_repo(tmp_path, user_prefix="/env set VALUE selected\n")
    session.write_text(session.read_text() + "\n## TOAS:USER\n/env set VALUE later\n")
    result = continue_session(
        workdir=tmp_path, predecessor_path=session, accepted_name="trimmed", exclude_tail=True
    )
    successor = tmp_path / result["successor_path"]
    text = successor.read_text()
    assert "/env inherit VALUE" in text
    assert "/env set VALUE later" not in text
    assert "$ jj status" not in parse_transcript(text)[-1]["content"]
    command = python_command("import os; print(os.environ['VALUE'])")
    successor.write_text(text + f"\n## TOAS:USER\n$ {command}\n")
    cli.run_step(session_path=str(successor))
    assert "selected" in capsys.readouterr().out


def test_repeated_recorded_environment_handoff_without_predecessor(
    tmp_path, monkeypatch, capsys, python_command
):
    from toas import cli_session_commands
    from toas.graph import active_compaction_projection

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    predecessor = tmp_path / ".toas/session.md"
    predecessor.parent.mkdir()
    journal = predecessor.with_name("events.jsonl")
    probe = python_command("import os; print(len(os.environ['TOKEN']))")
    handoff = _handoff(files="", commands=f"$ {probe}")

    def adopt(path, command=""):
        if command:
            path.write_text(path.read_text() + f"\n## TOAS:USER\n{command}\n")
        result = cli_session_commands.run_step(
            session_path=str(path),
            generate_override=lambda _messages: {"role": "assistant", "content": handoff},
        )
        capsys.readouterr()
        assert result.rendered_text and "[ERROR]" not in result.rendered_text
        path.write_text(path.read_text() + "\n" + result.rendered_text)
        return result.rendered_text

    predecessor.write_text("")
    adopt(predecessor, "/env set TOKEN private-value")
    adopt(predecessor, "/compact")
    first = continue_session(workdir=tmp_path, accepted_name="first", exclude_tail=True)
    successor = tmp_path / first["successor_path"]
    assert "private-value" not in successor.read_text()
    assert "13" in adopt(successor, f"$ {probe}")
    assert "TOKEN inherit" in adopt(successor, "/env show")
    adopt(successor, "review")
    adopt(successor, "/compact")
    events = read_log(str(journal))
    recorded = active_compaction_projection(events)["payload"]["projection_message_id"]
    assert len([event for event in events if "private-value" in str(event)]) == 1
    copy = tmp_path / ".toas/copy.md"
    copy.write_text(successor.read_text())
    predecessor.unlink()
    successor.unlink()
    second = continue_session(workdir=tmp_path, accepted_name="second", handoff_id=recorded)
    resumed = tmp_path / second["successor_path"]
    assert "private-value" not in resumed.read_text()
    assert "13" in adopt(resumed)
    assert "13" in adopt(resumed, f"$ {probe}")
    # A reference copied into a different session cannot gain authority by
    # re-rendering its predecessor into a new successor.
    outcome = continue_session(
        workdir=tmp_path, predecessor_path=copy, accepted_name="unbound", exclude_tail=True
    )
    unbound = tmp_path / outcome["successor_path"]
    assert "/env inherit TOKEN unrecorded" in unbound.read_text()
    assert "private-value" not in unbound.read_text()
    assert "env_sources" not in read_log(str(journal))[-1]["payload"]


def test_session_continue_carries_active_profiles_and_unuse_across_modes_and_recovers(
    tmp_path, monkeypatch, capsys, python_command
):
    from toas import cli_session_commands
    from toas.graph import active_compaction_projection

    home = tmp_path / "home"
    workdir = tmp_path / "repo"
    home.mkdir()
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")

    boost_root = (tmp_path / "ws" / "boost").as_posix()
    session_bin = (tmp_path / "sess" / "bin").as_posix()
    user_cfg = home / ".config" / "toas" / "config.toml"
    user_cfg.parent.mkdir(parents=True)
    user_cfg.write_text(
        """
[shell.environment]
active = ["uv-cache"]

[[shell.environment.profiles]]
name = "uv-cache"
variables = { UV_CACHE_DIR = "/user/uv", USER_ONLY = "keep-user" }
""",
        encoding="utf-8",
    )
    ws_cfg = workdir / ".toas" / "config.toml"
    ws_cfg.parent.mkdir(parents=True)
    ws_cfg.write_text(
        f"""
[[shell.environment.profiles]]
name = "boost"
variables = {{ BOOST_ROOT = "{boost_root}" }}
path_prepend = ["{boost_root}/bin"]

[[shell.environment.profiles]]
name = "opt"
variables = {{ OPT_VAR = "1" }}
""",
        encoding="utf-8",
    )

    probe = python_command(
        "import os; from pathlib import Path; print(os.environ.get('USER_ONLY'), Path(os.environ.get('BOOST_ROOT', 'None')).as_posix(), "
        "len(os.environ.get('SECRET', '')), Path(os.environ['PATH'].split(os.pathsep)[0]).as_posix())"
    )
    handoff = _handoff(files="", commands=f"$ {probe}")

    def adopt(path, command=""):
        if command:
            path.write_text(path.read_text() + f"\n## TOAS:USER\n{command}\n")
        result = cli_session_commands.run_step(
            session_path=str(path),
            generate_override=lambda _messages: {"role": "assistant", "content": handoff},
        )
        capsys.readouterr()
        path.write_text(path.read_text() + "\n" + (result.rendered_text or ""))
        return result.rendered_text or ""

    session = workdir / ".toas/session.md"
    session.write_text("")
    adopt(
        session,
        f"/env use boost\n/env unuse uv-cache\n/env set SECRET canary\n/env path prepend {session_bin}",
    )
    adopt(session, "/compact")
    # Post-compaction tail edit that --exclude-tail must drop while keeping compacted state.
    session.write_text(session.read_text() + "\n## TOAS:USER\n/env use opt\n")

    journal = workdir / ".toas/events.jsonl"
    recorded = active_compaction_projection(read_log(str(journal)))["payload"][
        "projection_message_id"
    ]

    # 1. Default continuation (trimmed by --exclude-tail=True so /env use opt is dropped).
    trimmed = continue_session(workdir=workdir, accepted_name="trimmed", exclude_tail=True)
    trimmed_path = workdir / trimmed["successor_path"]
    trimmed_text = trimmed_path.read_text()
    assert "/env unuse uv-cache" in trimmed_text
    assert "/env use boost" in trimmed_text
    assert "/env use opt" not in trimmed_text
    assert "/env inherit SECRET" in trimmed_text
    assert "canary" not in trimmed_text
    adopt(trimmed_path)
    trimmed_out = adopt(trimmed_path, f"$ {probe}")
    assert f"None {boost_root} 6 {session_bin}" in trimmed_out
    shown_trimmed = adopt(trimmed_path, "/env show")
    assert "boost (scope: session" in shown_trimmed
    assert "uv-cache unuse" in shown_trimmed
    assert "canary" not in shown_trimmed

    # 2. Recorded --handoff continuation preserves restoration command & repeats cleanly without predecessor.
    rec = continue_session(workdir=workdir, accepted_name="rec", handoff_id=recorded)
    rec_path = workdir / rec["successor_path"]
    assert f"None {boost_root} 6 {session_bin}" in adopt(rec_path)
    session.unlink()
    adopt(rec_path, "/compact")
    rep = continue_session(
        workdir=workdir, predecessor_path=rec_path, accepted_name="rep", exclude_tail=True
    )
    rep_path = workdir / rep["successor_path"]
    rep_text = rep_path.read_text()
    assert rep_text.count("/env use boost") == 1
    assert rep_text.count("/env unuse uv-cache") == 1
    adopt(rep_path)
    assert f"None {boost_root} 6 {session_bin}" in adopt(rep_path, f"$ {probe}")

    # 3. Missing profile recovery: removing boost from config produces clean error; fixing recovers.
    ws_cfg.write_text("", encoding="utf-8")
    err_out = adopt(rep_path, f"$ {probe}")
    assert "unknown environment profile 'boost'" in err_out
    assert "[[shell.environment.profiles]]" in err_out
    rep_path.write_text(rep_text.replace("/env use boost\n", "") + f"\n## TOAS:USER\n$ {probe}\n")
    recovered = cli_session_commands.run_step(
        session_path=str(rep_path),
        generate_override=lambda _messages: {"role": "assistant", "content": handoff},
    )
    capsys.readouterr()
    assert f"None None 6 {session_bin}" in (recovered.rendered_text or "")
