"""Exercise recovery through the real async step, journal, and CLI."""

import io
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from toas import cli
from toas.graph import read_log, write_run_record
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
