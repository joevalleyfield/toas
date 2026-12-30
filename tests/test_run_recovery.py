"""Exercise recovery through the real async step, journal, and CLI."""

import io
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from toas import cli, daemon
from toas.graph import (
    read_log,
    write_config_override_record,
    write_run_record,
    write_surface_bind_record,
    write_surface_select_record,
)
from toas.runtime.async_activity_store_api import stream_read_async_step_op, watch_async_step
from toas.runtime.async_start_adapter import start_async_step


def recover(monkeypatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["toas", "recover", *args])
    cli.main()


def complete(workdir: Path, **payload: object) -> str:
    run_id = start_async_step({"workdir": str(workdir), **payload})["run_id"]
    wait_for_success(run_id)
    return run_id


def wait_for_success(run_id: str) -> dict:
    from toas.runtime import async_activity_store_impl as store

    run_obj = store._RUNS.get(run_id)
    if run_obj is not None and run_obj.reader_thread is not None:
        run_obj.reader_thread.join(timeout=5)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        run = watch_async_step({"run_id": run_id})
        if run["status"] != "running":
            assert run["status"] == "succeeded", run
            return run
        time.sleep(0.001)
    pytest.fail("step did not complete")


@pytest.fixture
def delayed_model(monkeypatch):
    from toas.runtime import step_generation_runtime

    def hold(reply):
        entered, release = threading.Event(), threading.Event()

        def generate(messages, **kwargs):
            entered.set()
            assert release.wait(10)
            kwargs["on_delta"](reply)
            return {"role": "assistant", "content": reply, "response": {"content": reply}}

        monkeypatch.setattr(step_generation_runtime, "generate_assistant_message", generate)
        return entered, release

    return hold


@pytest.mark.parametrize("session_override", [False, True])
def test_idle_warning_is_pinned_at_async_start_for_both_readers(
    tmp_path, monkeypatch, capsys, session_override, delayed_model
):
    from toas.runtime import activity_health

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    config = tmp_path / ".toas/config.toml"
    config.parent.mkdir()
    journal = config.with_name("events.jsonl")
    patient = 'profile = "patient"'
    instant = patient + "\nidle_warning_ms = 0"
    prefix = ""
    if session_override:
        config.write_text(f"[health_timing]\n{patient}\n", encoding="utf-8")
        prefix = "## TOAS:USER\n\n/config set health_timing.idle_warning_ms 0\n\n"
        (tmp_path / "instant.md").write_text(prefix, encoding="utf-8")
        cli.run_step(session_path="instant.md")
        prefix += capsys.readouterr().out
        assert "/config unset health_timing.idle_warning_ms" in prefix
        # A newer sibling must not displace the original transcript's override.
        (tmp_path / "sibling.md").write_text("## TOAS:USER\n\n/config show\n", encoding="utf-8")
        cli.run_step(session_path="sibling.md")
        instant = patient

    submitted = {
        tmp_path / f"{name}.md": f"## TOAS:USER\n\n{name}\n"
        for name in ("instant", "patient", "default")
    }
    submitted[tmp_path / "instant.md"] = prefix + submitted[tmp_path / "instant.md"]

    for path, policy, severity in zip(
        submitted, (instant, patient, ""), ("warning", "info", "warning"), strict=True
    ):
        path.write_text(submitted[path], encoding="utf-8")
        config.write_text(f"[health_timing]\n{policy}\n", encoding="utf-8")
        entered, release = delayed_model("Done.")
        run = start_async_step({"workdir": str(tmp_path), "session_path": str(path)})
        run_id = run["run_id"]
        try:
            assert entered.wait(5)
            assert watch_async_step(run)["health"]["severity"] == (
                "warning" if path.name == "instant.md" else "info"
            )
            before = journal.read_bytes()
            # Change policy while this run is active. Both readers must use its pinned policy.
            config.write_text(
                f"[health_timing]\n{patient if severity == 'warning' else instant}\n",
                encoding="utf-8",
            )
            observed = time.time()
            with monkeypatch.context() as clock:
                clock.setattr(
                    activity_health,
                    "time",
                    SimpleNamespace(time=lambda observed=observed: observed + 6),
                )
                request = {"run_id": run_id, "mode": "follow", "timeout_s": 0.002}
                first = watch_async_step(request)
                cursor = first["next_seq"]
                request["since_seq"] = cursor
                for reader in (stream_read_async_step_op, watch_async_step):
                    view = reader(request)
                    assert view["next_seq"] == cursor and not view.get("events")
                    assert view["health"] == first["health"]
                health = first["health"]
                assert health["state"] == "idle" and health["severity"] == severity
                assert health["answer_bytes"] == 0 and health["event_seq"] == cursor
                assert journal.read_bytes() == before
        finally:
            release.set()
        terminal = wait_for_success(run_id)
        assert terminal["health"]["state"] == "terminal"
        assert terminal["health"]["severity"] == "info"
        assert [event["type"] for event in terminal["events"]].count("run_done") == 1
        assert journal.read_bytes().startswith(before)
    assert all(path.read_text(encoding="utf-8") == text for path, text in submitted.items())


@pytest.mark.parametrize(
    ("submitted", "reply"),
    [
        ("## TOAS:CHANNEL sidebar\nPing\n", "Done."),
        ("## TOAS:STATE/1\n\nstate: {goal: verify}\n", '{"state_patch":{},"tool_calls":[]}'),
    ],
)
def test_idle_warning_at_channel_and_state_model_waits(
    tmp_path, monkeypatch, submitted, reply, delayed_model
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "toas.toml").write_text("[health_timing]\nidle_warning_ms = 0\n", encoding="utf-8")
    entered, release = delayed_model(reply)
    run = start_async_step({"workdir": str(tmp_path), "session_text": submitted})
    try:
        assert entered.wait(5)
        for read in (watch_async_step, stream_read_async_step_op):
            health = read(run)["health"]
            assert health["state"] == "idle" and health["severity"] == "warning"
            assert health["answer_bytes"] == 0
    finally:
        release.set()
    assert wait_for_success(run["run_id"])["health"]["state"] == "terminal"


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


@pytest.mark.parametrize(
    ("budget", "reply", "expected"),
    [
        (2, "```bash exec\necho pending\n```", "turn_limit"),
        (2, "Done.", "succeeded"),
        (1, "Done.", "succeeded"),
        (None, "Done.", "succeeded"),
    ],
)
def test_async_budget_on_live_and_journal_boards(
    tmp_path, monkeypatch, capsys, budget, reply, expected
):
    from toas.runtime import async_activity_store_impl as store
    from toas.runtime import step_generation_runtime as generation
    from toas.runtime.control_plane import build_control_plane_snapshot

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = tmp_path / ".toas/session.md"
    session.parent.mkdir()
    submitted = "## TOAS:USER\n\n$ echo tested\n"
    session.write_text(submitted, encoding="utf-8")
    journal = session.with_name("events.jsonl")
    write_run_record(str(journal), run_id="old", status="succeeded")
    prefix = journal.read_bytes()

    def generate(messages, **kwargs):
        kwargs["on_delta"](reply)
        return {"role": "assistant", "content": reply, "response": {"content": reply}}

    monkeypatch.setattr(generation, "generate_assistant_message", generate)
    run_id = complete(tmp_path, max_turns=budget)
    assert session.read_text(encoding="utf-8") == submitted
    assert journal.read_bytes().startswith(prefix)
    events = read_log(str(journal))
    runs = [event["payload"] for event in events if event.get("kind") == "run"][1:]
    assert [(r["run_id"], r["status"]) for r in runs] == [
        (run_id, "started"),
        (run_id, "succeeded"),
    ]
    terminal = [
        event
        for event in watch_async_step({"run_id": run_id})["events"]
        if event["type"] == "run_done"
    ]
    assert [event["payload"]["status"] for event in terminal] == ["succeeded"]

    live = build_control_plane_snapshot(workdir=tmp_path)
    with store._RUNS_LOCK:
        saved_run = store._RUNS.pop(run_id, None)
    try:
        capsys.readouterr()
        monkeypatch.setattr(sys, "argv", ["toas", "board", "--local", "--json"])
        cli.main()
        local = json.loads(capsys.readouterr().out)
    finally:
        if saved_run is not None:
            with store._RUNS_LOCK:
                store._RUNS[run_id] = saved_run
    for board, source in [(live, "live"), (local, "journal")]:
        (row,) = board["surfaces"]
        assert row["run"]["source"] == source and row["run"]["run_id"] == run_id
        assert row["run"]["status"] == expected
        if expected == "turn_limit":
            assert row["tier"] == "attention" and row["detail"] == "turn_limit (2 turn(s))"
        else:
            assert row["tier"] == "ready"

    if expected == "turn_limit":
        capsys.readouterr()
        recover(monkeypatch, run_id)
        restored = capsys.readouterr().out
        assert restored.startswith(submitted)
        assert restored.strip().endswith(reply)
        assert restored.count("### RESULT") == 1
        prefix = journal.read_bytes()
        session.write_text(restored, encoding="utf-8")
        capsys.readouterr()
        monkeypatch.setattr(sys, "argv", ["toas", "step"])
        cli.main()
        assert "pending" in capsys.readouterr().out
        assert journal.read_bytes().startswith(prefix)
        results = [
            r["payload"]["stdout"] for r in read_log(str(journal)) if r.get("kind") == "tool_result"
        ]
        assert results == ["tested", "pending"]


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
    capsys.readouterr()
    recover(monkeypatch, run_a)
    restored = capsys.readouterr().out
    assert restored.startswith(a.read_text(encoding="utf-8"))
    assert "### RESULT" in restored and "output-a" in restored and "output-b" not in restored
    assert journal.read_bytes() == before and a.read_bytes() == original
    recover(monkeypatch, "--session", str(a), "--json")
    assert json.loads(capsys.readouterr().out)["state"] == "ready"
    recover(monkeypatch, run_a, "--json")
    assert json.loads(capsys.readouterr().out)["state"] == "available"
    with pytest.raises(
        SystemExit, match="No completed transcript.*toas board --local --json.*verify effects"
    ):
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
        data = json.loads(capsys.readouterr().out)
        assert data["state"] == state
        response = daemon.handle_request(
            {
                "protocol_version": 1,
                "request_id": "live",
                "op": "recovery_state",
                "payload": {
                    "workdir": str(tmp_path),
                    "session_path": str(path),
                    "run_id": run_id,
                    "text": text.replace("\n", "\r\n"),
                },
            }
        )
        assert response["payload"] == data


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


def test_async_abridge_recovery_preserves_submission_rewrite_channels_and_divergence(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    journal = tmp_path / ".toas/events.jsonl"
    journal.parent.mkdir()
    ordinary = tmp_path / ".toas/ordinary.md"
    sidebar = tmp_path / ".toas/sidebar.md"
    seed = "## TOAS:USER\n\n$ echo hello\n\n## TOAS:USER\n\n### RESULT\n\nverbose output\n\n"
    ordinary_submitted = seed + "## TOAS:USER\n\n/abridge --threshold 0\n"
    sidebar_submitted = (
        seed + "## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\n/abridge --threshold 0\n"
    )
    ordinary.write_text(ordinary_submitted, encoding="utf-8")
    sidebar.write_text(sidebar_submitted, encoding="utf-8")

    # 1. Ordinary async /abridge rewrites disk file and records both submitted and rewritten.
    run_ord = complete(tmp_path, session_path=str(ordinary))
    journal_after_ord = journal.read_bytes()
    ord_rewritten = ordinary.read_text(encoding="utf-8")
    assert "[RESULT: 14 chars, collapsed]" in ord_rewritten
    assert "verbose output" not in ord_rewritten
    assert "abridge: collapsed" not in ord_rewritten
    ord_record = read_log(str(journal))[-1]["payload"]["recovery"]
    assert ord_record["submitted"] == ordinary_submitted
    assert ord_record["rewritten"] == ord_rewritten
    assert "[RESULT: 14 chars, collapsed]" in ord_record["transcript"]
    assert "abridge: collapsed 1 RESULT block(s) above threshold=0" in ord_record["transcript"]

    # Both the exact saved rewrite on disk and unchanged submitted stdin are ready.
    recover(monkeypatch, "--session", str(ordinary), "--json")
    ord_disk_json = json.loads(capsys.readouterr().out)
    assert ord_disk_json["state"] == "ready"
    assert ord_disk_json["submitted"] == ordinary_submitted
    assert ord_disk_json["transcript"] == ord_record["transcript"]

    for candidate in (
        ordinary_submitted,
        ordinary_submitted
        + f"\n## TOAS:RUN {run_ord}\nstatus: running 0:00\n\n## /TOAS:RUN {run_ord}\n",
        ord_rewritten
        + f"\n## TOAS:RUN {run_ord}\nstatus: running 0:00\n\n## /TOAS:RUN {run_ord}\n",
    ):
        monkeypatch.setattr(sys, "stdin", io.StringIO(candidate))
        recover(monkeypatch, "--session", str(ordinary), "--json", "--stdin")
        assert json.loads(capsys.readouterr().out)["state"] == "ready"

    # Operator edits since submission/rewrite are refused as diverged.
    monkeypatch.setattr(sys, "stdin", io.StringIO(ord_rewritten + "\n# manual edit\n"))
    recover(monkeypatch, "--session", str(ordinary), "--json", "--stdin")
    assert json.loads(capsys.readouterr().out)["state"] == "diverged"

    # Adopt the recovered transcript, check state=adopted, then step next ordinary turn.
    ordinary.write_text(ord_record["transcript"], encoding="utf-8")
    recover(monkeypatch, "--session", str(ordinary), "--json")
    assert json.loads(capsys.readouterr().out)["state"] == "adopted"
    assert journal.read_bytes() == journal_after_ord

    ordinary.write_text(
        ord_record["transcript"] + "## TOAS:USER\n\n$ echo ord-next\n", encoding="utf-8"
    )
    complete(tmp_path, session_path=str(ordinary))
    assert journal.read_bytes().startswith(journal_after_ord)
    events = read_log(str(journal))
    ord_next = next(e for e in events if e.get("content") == "$ echo ord-next")
    ord_next_result = next(
        e
        for e in events
        if e.get("kind") == "tool_result" and e.get("related_to") == ord_next["id"]
    )
    assert ord_next_result["payload"]["stdout"] == "ord-next"

    # 2. Sidebar channel async /abridge preserves ## TOAS:CHANNEL sidebar and continues in-channel.
    run_side = complete(tmp_path, session_path=str(sidebar))
    side_rewritten = sidebar.read_text(encoding="utf-8")
    assert "## TOAS:CHANNEL sidebar" in side_rewritten
    assert "[RESULT: 14 chars, collapsed]" in side_rewritten
    recover(monkeypatch, "--session", str(sidebar), "--json")
    side_json = json.loads(capsys.readouterr().out)
    assert side_json["run_id"] == run_side and side_json["state"] == "ready"
    assert "## TOAS:CHANNEL sidebar" in side_json["transcript"]
    assert "abridge: collapsed 1 RESULT block(s) above threshold=0" in side_json["transcript"]

    sidebar.write_text(
        side_json["transcript"] + "\n### TOAS:USER\n\n$ echo side-next\n", encoding="utf-8"
    )
    complete(tmp_path, session_path=str(sidebar))
    events_after_side = read_log(str(journal))
    side_next = next(e for e in events_after_side if e.get("content") == "$ echo side-next")
    assert side_next["metadata"]["channel_kind"] == "sidebar"
    side_next_result = next(
        e
        for e in events_after_side
        if e.get("kind") == "tool_result" and e.get("related_to") == side_next["id"]
    )
    assert side_next_result["payload"]["stdout"] == "side-next"

    # 3. Unsaved buffer submission does not overwrite a distinct saved disk file on /abridge.
    saved = tmp_path / ".toas/unsaved_target.md"
    saved.write_text("saved disk draft\n", encoding="utf-8")
    unsaved_text = seed + "## TOAS:USER\n\n/abridge --threshold 0\n"
    run_unsaved = complete(tmp_path, session_path=str(saved), session_text=unsaved_text)
    assert saved.read_text(encoding="utf-8") == "saved disk draft\n"
    recover(monkeypatch, "--session", str(saved), "--json")
    assert json.loads(capsys.readouterr().out)["state"] == "diverged"
    monkeypatch.setattr(sys, "stdin", io.StringIO(unsaved_text))
    recover(monkeypatch, "--session", str(saved), "--json", "--stdin")
    unsaved_json = json.loads(capsys.readouterr().out)
    assert unsaved_json["run_id"] == run_unsaved and unsaved_json["state"] == "ready"
    assert "[RESULT: 14 chars, collapsed]" in unsaved_json["transcript"]


def test_cli_reconfigures_non_utf8_stdio_for_unicode_recovery(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = tmp_path / ".toas/session.md"
    session.parent.mkdir()
    session.write_text("## TOAS:USER\n\n\U0001f6a8 alert\n\n$ echo ok\n", encoding="utf-8")
    run_id = complete(tmp_path, session_path=str(session))

    raw = io.BytesIO()
    cp1252_stdout = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")
    monkeypatch.setattr(sys, "stdout", cp1252_stdout)
    recover(monkeypatch, run_id)
    cp1252_stdout.flush()

    assert cp1252_stdout.encoding.lower() == "utf-8"
    output = raw.getvalue().decode("utf-8")
    assert "\U0001f6a8 alert" in output and "### RESULT" in output

    # UTF-8 bytes for U+1F6A8 (F0 9F 9A A8) are all valid cp1252; without UTF-8 stdin
    # reconfiguration, --json --stdin silently mojibaked them and reported "diverged".
    cp1252_stdin = io.TextIOWrapper(io.BytesIO(output.encode("utf-8")), encoding="cp1252")
    raw_json = io.BytesIO()
    cp1252_json_stdout = io.TextIOWrapper(raw_json, encoding="cp1252", newline="\n")
    monkeypatch.setattr(sys, "stdin", cp1252_stdin)
    monkeypatch.setattr(sys, "stdout", cp1252_json_stdout)
    recover(monkeypatch, "--session", str(session), "--json", "--stdin")
    cp1252_json_stdout.flush()
    assert cp1252_stdin.encoding.lower() == "utf-8"
    assert json.loads(raw_json.getvalue().decode("utf-8"))["state"] == "adopted"


def test_recover_diff_shows_unified_diff_no_diff_stdin_and_missing_file(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = tmp_path / ".toas/session.md"
    session.parent.mkdir()
    submitted = "## TOAS:USER\n\n$ echo diff-check\n"
    session.write_text(submitted, encoding="utf-8")
    run_id = complete(tmp_path, session_path=str(session))

    capsys.readouterr()
    recover(monkeypatch, run_id, "--diff")
    diff_out = capsys.readouterr().out
    assert "--- .toas/session.md" in diff_out
    assert f"+++ recovered:{run_id}" in diff_out
    assert "+### RESULT" in diff_out

    recover(monkeypatch, run_id)
    recovered = capsys.readouterr().out

    # Missing trailing newline on disk is surfaced cleanly without gluing lines.
    session.write_text(recovered.rstrip("\n"), encoding="utf-8")
    recover(monkeypatch, run_id, "--session", str(session), "--diff")
    no_nl_out = capsys.readouterr().out
    assert "\\ No newline at end of file" in no_nl_out

    # Identical disk file reports a clear status line.
    session.write_text(recovered, encoding="utf-8")
    recover(monkeypatch, run_id, "--diff")
    assert (
        capsys.readouterr().out
        == f"No differences between .toas/session.md and recovered:{run_id} (state: adopted).\n"
    )

    # --diff --stdin compares stdin (including CRLF) against the recovered transcript.
    monkeypatch.setattr(sys, "stdin", io.StringIO(submitted.replace("\n", "\r\n")))
    recover(monkeypatch, run_id, "--diff", "--stdin")
    stdin_diff = capsys.readouterr().out
    assert "--- <stdin>" in stdin_diff and "+### RESULT" in stdin_diff

    # Missing session file raises a clear error, and --json --diff is rejected.
    session.unlink()
    with pytest.raises(SystemExit, match="Session file not found"):
        recover(monkeypatch, run_id, "--diff")
    with pytest.raises(SystemExit):
        recover(monkeypatch, run_id, "--json", "--diff")
