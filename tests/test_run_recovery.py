"""Exercise recovery through the real async step, journal, and CLI."""

import io
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from toas import cli
from toas.graph import (
    read_log,
    write_config_override_record,
    write_run_record,
    write_surface_bind_record,
    write_surface_select_record,
)
from toas.runtime.async_activity_store_api import watch_async_step
from toas.runtime.async_start_adapter import start_async_step


def recover(monkeypatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["toas", "recover", *args])
    cli.main()


def complete(workdir: Path, **payload: object) -> str:
    run_id = start_async_step({"workdir": str(workdir), **payload})["run_id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        run = watch_async_step({"run_id": run_id})
        if run["status"] != "running":
            assert run["status"] == "succeeded", run
            return run_id
        time.sleep(0.01)
    pytest.fail("step did not complete")


def test_implicit_recovery_uses_legacy_journal_override_in_requested_workspace(
    tmp_path, monkeypatch
):
    from toas.runtime.control_plane import build_control_plane_snapshot

    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / "repo"
    (workspace / ".toas").mkdir(parents=True)
    (workspace / ".toas/config.toml").write_text(
        '[session]\ntranscript_path = "file.md"\n', encoding="utf-8"
    )
    journal = workspace / "events.jsonl"
    write_config_override_record(str(journal), {"session": {"transcript_path": "override.md"}})
    prefix = journal.read_bytes()
    submitted = "## TOAS:USER\n\n$ echo A >> effects && echo output-A\n"
    run_id = complete(workspace, session_text=submitted)
    assert journal.read_bytes().startswith(prefix)
    assert (workspace / "effects").read_text(encoding="utf-8").split() == ["A"]
    record = read_log(str(journal))[-1]["payload"]["recovery"]
    assert record["session_path"] == "override.md"
    assert record["submitted"] == submitted and "output-A" in record["suffix"]
    (row,) = build_control_plane_snapshot(workdir=workspace)["surfaces"]
    assert row["session_path"] == "override.md" and row["tier"] == "ready"
    assert row["run"]["run_id"] == run_id


def test_bounded_unsaved_step_keeps_admitted_surface_after_selection_change(tmp_path, monkeypatch):
    from toas import cli_session_commands
    from toas.runtime import step_generation_runtime as generation

    monkeypatch.chdir(tmp_path)
    journal = str(tmp_path / ".toas/events.jsonl")
    for name in "ab":
        write_surface_bind_record(journal, surface_id=name, transcript_path=f".toas/{name}.md")
    write_surface_select_record(journal, surface_id="a")
    targets = []
    run_step = cli_session_commands.run_step

    def record_target(**kwargs):
        targets.append(kwargs["session_path"])
        return run_step(**kwargs)

    def generate(messages, **kwargs):
        write_surface_select_record(journal, surface_id="b")
        content = "```yaml\n- tool_name: echo\n  args: {text: second-turn}\n```"
        return {"role": "assistant", "content": content, "response": {"content": content}}

    monkeypatch.setattr(cli_session_commands, "run_step", record_target)
    monkeypatch.setattr(generation, "generate_assistant_message", generate)
    submitted = "## TOAS:USER\n\nUnsaved input\n"
    complete(tmp_path, session_text=submitted, max_turns=2)
    assert targets == [".toas/a.md", ".toas/a.md"]
    record = read_log(journal)[-1]["payload"]["recovery"]
    assert record["session_path"] == ".toas/a.md" and record["submitted"] == submitted
    assert "### RESULT" in record["suffix"] and "second-turn" in record["suffix"]


def test_recover_shell_after_other_surface_and_continue(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    paths = [tmp_path / ".toas" / f"{name}.md" for name in "ab"]
    paths[0].parent.mkdir()
    for path in paths:
        path.write_text(
            f"## TOAS:USER\n\n$ echo {path.stem} >> effects && echo output-{path.stem}\n",
            encoding="utf-8",
        )
    a, b = paths
    original = a.read_bytes()
    run_a = complete(tmp_path, session_path=str(a))
    run_b = complete(tmp_path, session_path=".toas/b.md")
    journal = a.with_name("events.jsonl")
    before = journal.read_bytes()
    restored = subprocess.check_output([sys.executable, "-m", "toas", "recover", run_a], text=True)
    assert restored.startswith(a.read_text(encoding="utf-8"))
    assert "### RESULT" in restored and "output-a" in restored and "output-b" not in restored
    assert journal.read_bytes() == before and a.read_bytes() == original
    recover(monkeypatch, "--session", str(a), "--json")
    assert json.loads(capsys.readouterr().out)["state"] == "ready"
    recover(monkeypatch, run_a, "--json")
    assert json.loads(capsys.readouterr().out)["state"] == "available"
    with pytest.raises(SystemExit, match="No completed transcript"):
        recover(monkeypatch, run_b, "--session", str(a))
    # Continuing on the recovered text must parent the next user turn on A.
    next_run = complete(
        tmp_path, session_path=str(a), session_text=restored + "## TOAS:USER\n\n$ echo next\n"
    )
    assert journal.read_bytes().startswith(before)
    assert a.read_bytes() == original
    assert (tmp_path / "effects").read_text().split() == ["a", "b"]
    events = read_log(str(journal))
    messages = {e["id"]: e for e in events if "role" in e}
    next_turn = next(e for e in messages.values() if e["content"] == "$ echo next")
    result = messages[next_turn["parent"]]
    assert "output-a" in result["content"]
    assert "echo a >> effects" in messages[result["parent"]]["content"]
    recover(monkeypatch, "--session", str(a), "--json")
    assert json.loads(capsys.readouterr().out)["run_id"] == next_run


def test_recover_unsaved_model_and_saved_markers(tmp_path, monkeypatch, capsys):
    from toas.runtime import step_generation_runtime as generation

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    path = tmp_path / ".toas/session.md"
    path.parent.mkdir()
    path.write_text("saved", encoding="utf-8")

    def generate(messages, **kwargs):
        kwargs["on_delta"]("answer")
        return {"role": "assistant", "content": "answer", "response": {"content": "answer"}}

    monkeypatch.setattr(generation, "generate_assistant_message", generate)
    (tmp_path / ".toas/config.toml").write_text(
        '[session]\ntelemetry_decorations = "compact"\n', encoding="utf-8"
    )
    submitted = "## TOAS:USER\n\nunsaved 💡\n"
    run_id = complete(tmp_path, session_text=submitted)
    recover(monkeypatch, "--json", "--session", str(path))
    data = json.loads(capsys.readouterr().out)
    assert data["state"] == "diverged"
    restored = data["transcript"]
    assert submitted in restored and "answer" in restored
    assert path.read_text(encoding="utf-8") == "saved"
    record = read_log(str(path.with_name("events.jsonl")))[-1]["payload"]["recovery"]
    decorated = restored.replace("## TOAS:USER", record["markers"][0])
    marker = f"## TOAS:RUN {run_id}\nstatus: running 0:00\ntool: shell\n\n## /TOAS:RUN {run_id}\n"
    for text, state in [
        (decorated, "adopted"),
        (submitted + marker, "ready"),
        (submitted + marker.replace("tool: shell", "edited"), "diverged"),
        (submitted + marker + "draft", "diverged"),
        (restored + "## TOAS:USER\n\nnext", "adopted"),
        (submitted.replace("unsaved", "edited"), "diverged"),
    ]:
        monkeypatch.setattr(sys, "stdin", io.StringIO(text.replace("\n", "\r\n")))
        recover(monkeypatch, "--session", str(path), "--json", "--stdin")
        assert json.loads(capsys.readouterr().out)["state"] == state


def test_legacy_cancelled_and_secret_recovery(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    journal = tmp_path / ".toas/events.jsonl"
    write_run_record(str(journal), run_id="old", status="succeeded")
    write_run_record(str(journal), run_id="stop", status="cancelled")
    for run_id in ["old", "stop"]:
        recover(monkeypatch, run_id, "--json")
        assert json.loads(capsys.readouterr().out) == {"state": "none"}
    with pytest.raises(SystemExit):
        recover(monkeypatch)
    assert "supply a run ID" in capsys.readouterr().err
    source = "## TOAS:USER\n\n/config secret set llm_api_key hidden\n"
    run_id = complete(tmp_path, session_path="unsaved.md", session_text=source)
    recover(monkeypatch, run_id)
    assert "hidden" not in capsys.readouterr().out
    assert "hidden" not in journal.read_text(encoding="utf-8")


def test_recovery_consumed_step_directive(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    source = "## TOAS:USER\n\n$ echo ok\n/step\n"
    run_id = complete(tmp_path, session_path="unsaved.md", session_text=source)
    recover(monkeypatch, run_id)
    restored = capsys.readouterr().out
    assert "### RESULT" in restored and "/step" not in restored
    recover(monkeypatch, "--session", "unsaved.md", "--json")
    assert json.loads(capsys.readouterr().out)["state"] == "available"


def test_lsp_inspection_after_prompt_edit(tmp_path, monkeypatch):
    from toas.lsp.documents import DocumentState
    from toas.lsp.inspection import document_request
    from toas.runtime import step_generation_runtime as generation

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    work = tmp_path / ".toas"
    work.mkdir()
    a, b = work / "a.md", work / "b.md"
    prompt = "## TOAS:USER\n\noriginal A\n"

    def generate(messages, **kwargs):
        response = {"content": "same", "reasoning_content": "reason for " + messages[-1]["content"]}
        return {"role": "assistant", "content": "same", "response": response}

    monkeypatch.setattr(generation, "generate_assistant_message", generate)
    run = complete(tmp_path, session_path=str(a), session_text=prompt)
    complete(tmp_path, session_path=str(b), session_text=prompt.replace("A\n", "B\n"))
    journal = work / "events.jsonl"
    before = journal.read_bytes()
    events = read_log(str(journal))
    answer = next(e for e in events if e.get("role") == "assistant")
    text = prompt.replace("original A", "edited") + "\n## TOAS:ASSISTANT\n\nsame\n\n"

    def inspect(path, body):
        doc = DocumentState(path.as_uri(), body, 1)
        span = {"start": {"line": 0, "character": 0}, "end": {"line": 30, "character": 0}}
        hints = document_request("textDocument/inlayHint", doc, {"range": span}, None)
        hover = document_request("textDocument/hover", doc, {"position": {"line": 6}}, None)
        return hints, hover["contents"]["value"] if hover else ""

    hints, hover = inspect(a, text)
    assert [h["position"]["line"] for h in hints] == [4]
    assert "candidate" in hints[0]["label"] and "earlier submission" in hints[0]["label"]
    assert f"toas recover {run}" in hover and "candidate" in hover
    assert answer["id"] in hover and answer["parent"] in hover
    assert "reason for original A" in hover and "original B" not in hover
    assert inspect(a, text.replace("\n", "\r\n")) == (hints, hover)
    assert "reason for original B" in inspect(b, text)[1]
    assert inspect(a, text + "## TOAS:USER\n\nold tail\n") == (hints, hover)
    for changed in [
        text.replace("same", "edited answer"),
        text.replace("same", "same "),
        "## TOAS:USER\n\nextra\n\n" + text,
        text.replace("## TOAS:USER", "## TOAS:ASSISTANT"),
    ]:
        assert inspect(a, changed) == ([], "")
    assert inspect(work / "c.md", text) == ([], "")
    copied, ambiguous = inspect(a, text + "## TOAS:ASSISTANT\n\nsame\n")
    assert copied == [] and f"toas recover {run}" in ambiguous and "Reasoning" not in ambiguous
    aligned, info = inspect(a, text.replace("edited", "original A"))
    assert len(aligned) == 2 and "candidate" not in info
    assert journal.read_bytes() == before

    # A second call for the same message cannot supply unique reasoning.
    call = next(e for e in events if e.get("kind") == "llm_call")
    with journal.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(call) + "\n")
    _, info = inspect(a, text)
    assert answer["id"] in info and "Reasoning" not in info
    journal.write_bytes(before)

    # A recovery without an unambiguous generated lineage is inspectable by run ID alone.
    for identity, source in [
        ("missing", "## TOAS:USER\n\nmissing\n"),
        ("bad", "## TOAS:SYSTEM\n\n## TOAS:SYSTEM\n"),
    ]:
        block = f"## TOAS:ASSISTANT\n\n{identity}\n"
        write_run_record(
            str(journal),
            run_id=identity,
            status="succeeded",
            recovery={"session_path": ".toas/a.md", "submitted": source, "suffix": block},
        )
        labels, info = inspect(a, text.replace("same", identity))
        assert labels == [] and f"toas recover {identity}" in info and answer["id"] not in info

    replaced, info = inspect(a, text.replace("edited", "original A").replace("same", "missing"))
    assert len(replaced) == 1 and not info

    repeat = complete(
        tmp_path, session_path=str(a), session_text=prompt.replace("original", "repeat")
    )
    hints, ambiguous = inspect(a, text)
    assert hints == [] and "Ambiguous" in ambiguous and answer["id"] not in ambiguous
    assert "Reasoning" not in ambiguous and f"toas recover {run}" in ambiguous
    assert f"toas recover {repeat}" in ambiguous
