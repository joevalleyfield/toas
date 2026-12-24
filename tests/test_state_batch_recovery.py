import json
import re
import sys

import pytest

from toas.cli import main


@pytest.fixture
def state_batch(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")

    def cli(*args, error=None):
        monkeypatch.setattr(sys, "argv", ["toas", *args])
        if error is None:
            main()
        else:
            with pytest.raises(SystemExit, match=error):
                main()
        out = capsys.readouterr()
        if error is not None:
            assert out.out == ""
        return out.out

    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir()
    session.write_text(
        "## TOAS:STATE/1\n\nstate: {goal: verify}\n"
        "continue_on_error: true\npending_tools:\n"
        "  - tool_name: read_file\n    args: {path: sample.txt}\n    label: sample\n"
        "  - tool_name: read_file\n    args: {path: missing.txt}\n"
    )
    return cli, session, session.with_name("events.jsonl"), tmp_path / "sample.txt"


def test_transcript_recovers_original_attempt_for_adoption(state_batch):
    cli, session, journal, sample = state_batch
    authored = session.read_bytes()
    sample.write_text("First recorded body\n")
    first = cli("step")
    prefix = journal.read_bytes()
    sample.write_text("Second recorded body\n")
    second = cli("step")
    history = journal.read_bytes()
    assert history.startswith(prefix)
    sample.unlink()
    anchor = journal_rows(journal)[0]["id"]
    recovered = cli("transcript", anchor, "--attempt", "attempt1")
    assert recovered == first.lstrip("\n")
    assert cli("transcript", anchor, "--attempt=attempt2") == second.lstrip("\n")
    assert session.read_bytes() == authored
    assert journal.read_bytes() == history
    session.write_bytes(authored + b"\n" + recovered.encode())
    adopted = session.read_bytes()
    messages = json.loads(cli("step", "--preview-request"))["request_messages"]
    observation = json.loads(messages[0]["content"])["observation"]
    outcomes = observation["tool_outcomes"]
    assert [(item["index"], item["status"]) for item in outcomes] == [
        (0, "completed"),
        (1, "failed"),
    ]
    assert "First recorded body" in outcomes[0]["result"][0]["content"]
    assert "Second recorded body" not in json.dumps(observation)
    assert session.read_bytes() == adopted
    assert journal.read_bytes() == history


def test_infer_from_uses_adopted_branch_for_condensed_block(state_batch):
    cli, session, journal, sample = state_batch
    branch_a = session.read_text()
    sample.write_text("Original branch result\n")
    first = cli("step")
    block_id = re.search(r"block_id=(ib_\w+)", first).group(1)
    condensed = first.replace("Original branch result", f"(ref: {block_id})")

    # A sibling copies and edits an inert block with the same ID. Its new tool
    # output has a different ID, so the authored copy remains in the journal.
    sample.write_text("Different sibling file\n")
    session.write_text(
        f"## TOAS:USER\n\n```python block_id={block_id}\nSibling edited result\n```\n\n"
        + branch_a.replace("goal: verify", "goal: sibling")
    )
    cli("step")
    session.write_text(branch_a + condensed + "\n## TOAS:USER\n\n/infer-from 1\n")
    before = session.read_bytes(), journal.read_bytes()
    messages = json.loads(cli("step", "--preview-request"))["request_messages"]
    projected = json.dumps(messages)
    assert "Original branch result" in projected
    assert "Sibling edited result" not in projected
    assert (session.read_bytes(), journal.read_bytes()) == before


def journal_rows(journal):
    return [json.loads(line) for line in journal.read_text().splitlines()]


def write_journal_rows(journal, rows):
    journal.write_text("".join(f"{json.dumps(row)}\n" for row in rows))


def test_attempt_recovery_uses_first_running_order_and_reports_unsettled_attempt(state_batch):
    cli, _, journal, sample = state_batch
    sample.write_text("Recorded body\n")
    original = cli("step")
    rows = journal_rows(journal)
    planned = next(row for row in rows if row.get("status") == "pending")
    started = next(row for row in rows if row.get("status") == "running")
    insert_at = rows.index(planned)
    rows[insert_at:insert_at] = [
        {**planned, "transition_id": "st_pending_only"},
        {"kind": "state_transition", "transition_id": "st_pending_only", "status": "cancelled"},
        {**planned, "transition_id": "st_interrupted"},
        {**started, "transition_id": "st_interrupted"},
    ]
    write_journal_rows(journal, rows)
    before = journal.read_bytes()
    anchor = journal_rows(journal)[0]["id"]
    cli("transcript", anchor, "--attempt", "attempt1", error="no terminal record")
    assert cli("transcript", anchor, "--attempt", "attempt2") == original.lstrip("\n")
    cli("transcript", anchor, "--attempt", "attempt3", error="out of range")
    assert journal.read_bytes() == before


def test_attempt_recovery_keeps_source_qualification_when_state_prefix_is_shared(state_batch):
    cli, session, journal, sample = state_batch
    sample.write_text("Sealed attempt\n")
    sealed_output = cli("step")
    sealed = journal.parent / "segments" / "000001-events.jsonl"
    sealed.parent.mkdir()
    journal.rename(sealed)
    sample.write_text("Hot attempt\n")
    hot_output = cli("step")
    before = (session.read_bytes(), journal.read_bytes(), sealed.read_bytes())
    anchor = journal_rows(journal)[0]["id"]
    cli(
        "transcript",
        anchor,
        "--attempt",
        "attempt1",
        "--sources",
        "segments",
        "hot",
        error="ambiguous",
    )
    assert cli(
        "transcript", f"000001:{anchor}", "--attempt", "attempt1", "--sources", "segments", "hot"
    ) == sealed_output.lstrip("\n")
    assert cli(
        "transcript", f"hot:{anchor}", "--attempt", "attempt1", "--sources", "segments", "hot"
    ) == hot_output.lstrip("\n")
    assert cli(
        "transcript", anchor, "--attempt", "attempt1", "--sources", str(sealed)
    ) == sealed_output.lstrip("\n")
    cli("transcript", f"000001:{anchor}", "--attempt", "attempt1", error="source not selected")
    assert (session.read_bytes(), journal.read_bytes(), sealed.read_bytes()) == before


@pytest.mark.parametrize(
    ("options", "error"),
    [
        (["--attempt", "attempt1"], "explicit state anchor"),
        (["n1", "--attempt", "attempt01"], "requires an ordinal"),
        (["n1", "--attempt", "attempt0"], "requires an ordinal"),
        (["n1", "--attempt", "attempt-1"], "requires an ordinal"),
        (["n1", "--attempt", "attempt１"], "requires an ordinal"),
        (["n1", "--attempt", "attempt1", "--record"], "cannot be combined"),
        (["n1", "--attempt", "attempt1", "--diffs", "step"], "cannot be combined"),
        (["n1", "--attempt", "attempt1", "--snapshots", "all"], "cannot be combined"),
        (["n1", "--attempt", "attempt1", "--projection", "milestones"], "cannot be combined"),
        (["n1", "--attempt"], "usage: toas transcript"),
        (["n1", "--attempt", "--record"], "usage: toas transcript"),
        (["n1", "--attempt", "attempt1"], "anchor not found"),
        (["n1", "--attempt", "attempt1", "--sources", "hot"], "source unavailable"),
        (
            ["n1", "--attempt", "attempt1", "--sources", "missing.jsonl"],
            "source path does not exist",
        ),
        (["n1", "--attempt", "attempt1", "--sources", "segments"], "anchor not found"),
    ],
)
def test_invalid_attempt_recovery_leaves_missing_journal_absent(state_batch, options, error):
    cli, session, journal, _ = state_batch
    authored = session.read_bytes()
    cli("transcript", *options, error=error)
    assert session.read_bytes() == authored
    assert not journal.exists()


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        ("missing-start", "missing running record"),
        ("bad-handle", "invalid execution handle"),
        ("conflicting-plan", "conflicting or missing pending plan"),
        ("missing-plan", "conflicting or missing pending plan"),
        ("duplicate-outcome", "conflicting recorded outcomes"),
        ("legacy-outcomes", "missing or conflicting operation IDs"),
        ("no-outcomes", "no recorded outcomes"),
        ("terminal-conflict", "conflicting terminal records"),
        ("not-state", "anchor is not a state"),
        ("invalid-state", "cannot parse state"),
        ("empty-plan", "has no pending batch"),
    ],
)
def test_attempt_recovery_refuses_unverifiable_history(state_batch, fault, error):
    cli, session, journal, sample = state_batch
    sample.write_text("Recorded body\n")
    cli("step")
    rows = journal_rows(journal)
    first = next(row for row in rows if row.get("kind") == "state_tool_result")
    state = rows[0]
    pending = next(row for row in rows if row.get("status") == "pending")
    running = next(row for row in rows if row.get("status") == "running")
    terminal = next(
        row
        for row in rows
        if row.get("kind") == "state_transition" and row.get("status") == "failed"
    )
    if fault == "missing-start":
        rows.remove(running)
    if fault == "bad-handle":
        running.pop("transition_id")
    if fault == "conflicting-plan":
        pending["tool_calls"] = list(reversed(pending["tool_calls"]))
    if fault == "missing-plan":
        rows.remove(pending)
    if fault == "duplicate-outcome":
        rows.insert(rows.index(first) + 1, dict(first))
    if fault == "legacy-outcomes":
        first.pop("operation_id")
    if fault == "no-outcomes":
        rows = [row for row in rows if row.get("kind") != "state_tool_result"]
    if fault == "terminal-conflict":
        rows.append({**terminal, "status": "indeterminate"})
    if fault == "not-state":
        state["role"] = "user"
    if fault == "invalid-state":
        state["content"] = "state: {"
    if fault == "empty-plan":
        state["content"] = "state: {goal: verify}"
    write_journal_rows(journal, rows)
    before = (session.read_bytes(), journal.read_bytes())
    cli("transcript", state["id"], "--attempt", "attempt1", error=error)
    assert (session.read_bytes(), journal.read_bytes()) == before


@pytest.mark.parametrize("terminal_status", ["failed", "cancelled", "indeterminate"])
def test_attempt_recovery_emits_only_recorded_parts(state_batch, terminal_status):
    cli, session, journal, sample = state_batch
    sample.write_text("Recorded body\n")
    session.write_text(
        session.read_text()
        .replace("continue_on_error: true\n", "")
        .replace(
            "path: sample.txt",
            "path: absent.txt",
        )
    )
    stdout = cli("step")
    assert "### RESULT" in stdout
    assert "missing.txt" not in stdout
    rows = journal_rows(journal)
    outcome = next(row for row in rows if row.get("kind") == "state_tool_result")
    terminal = next(
        row
        for row in rows
        if row.get("kind") == "state_transition" and row.get("status") == "failed"
    )
    # A real failed batch supplies the outcome shape; vary its durable settlement.
    outcome["status"] = terminal_status
    terminal["status"] = terminal_status
    write_journal_rows(journal, rows)
    before = journal.read_bytes()
    expected = stdout.replace("[FAILED]", f"[{terminal_status.upper()}]")
    assert cli(
        "transcript", journal_rows(journal)[0]["id"], "--attempt", "attempt1"
    ) == expected.lstrip("\n")
    assert journal.read_bytes() == before


def test_attempt_recovery_preserves_model_authored_pending_transition(state_batch, capsys):
    from toas.cli_session_commands import run_step

    cli, session, journal, sample = state_batch
    session.write_text("## TOAS:STATE/1\n\nstate: {goal: verify}\n")
    run_step(
        session_path=str(session),
        generate_override=lambda _: {
            "content": "Inspection needed.\nSTATE_DIFF/2\n"
            '{"state_patch": {}, "tool_calls": [{"tool_name": "read_file", '
            '"args": {"path": "sample.txt"}}]}',
        },
    )
    inferred = capsys.readouterr().out
    session.write_text(session.read_text() + inferred)
    sample.write_text("Model batch body\n")
    output = cli("step")
    rows = journal_rows(journal)
    pending = next(row for row in rows if row.get("status") == "pending")
    running = next(row for row in rows if row.get("status") == "running")
    assert pending["source"] == "model"
    assert pending["transition_id"] == running["transition_id"]
    state = next(row for row in rows if row.get("id") == running["message_id"])
    assert state["role"] == "state"  # Inference projects an authored snapshot.
    assert cli("transcript", state["id"], "--attempt", "attempt1") == output.lstrip("\n")


def test_attempt_recovery_dispatches_through_rpc(state_batch, monkeypatch):
    from toas import cli as cli_module
    from toas.runtime.request_ops import capture_stdout, run_op_capture_stdout

    cli, _, journal, sample = state_batch
    sample.write_text("Recorded body\n")
    original = cli("step")
    before = journal.read_bytes()

    def dispatch(op, payload):
        assert op == "transcript_attempt"
        assert payload["attempt"] == "attempt1"
        monkeypatch.setenv("TOAS_RPC_MODE", "off")
        stdout = run_op_capture_stdout(
            op, payload, cli_module=cli_module, capture_stdout=capture_stdout
        )
        return {"stdout": stdout}

    monkeypatch.setenv("TOAS_RPC_MODE", "on")
    monkeypatch.setattr(cli_module, "rpc_request", dispatch)
    assert cli(
        "transcript", journal_rows(journal)[0]["id"], "--attempt", "attempt1"
    ) == original.lstrip("\n")
    assert journal.read_bytes() == before


def test_attempt_recovery_falls_back_when_daemon_does_not_support_it(state_batch, monkeypatch):
    from toas import cli as cli_module
    from toas.rpc_client import RpcClientError

    cli, _, journal, sample = state_batch
    sample.write_text("Recorded body\n")
    original = cli("step")
    before = journal.read_bytes()

    def unsupported(op, payload):
        assert op == "transcript_attempt"
        raise RpcClientError("unknown_op: unknown op: transcript_attempt")

    monkeypatch.setenv("TOAS_RPC_MODE", "on")
    monkeypatch.setattr(cli_module, "rpc_request", unsupported)
    assert cli(
        "transcript", journal_rows(journal)[0]["id"], "--attempt", "attempt1"
    ) == original.lstrip("\n")
    assert journal.read_bytes() == before


def test_attempt_recovery_excludes_attempts_on_another_state(state_batch):
    cli, session, journal, sample = state_batch
    plan = "pending_tools:\n  - tool_name: read_file\n    args: {path: sample.txt}\n"
    seed = "## TOAS:STATE/1\n\nstate: {goal: verify}\n" + plan
    session.write_text(seed)
    sample.write_text("Snapshot result\n")
    first = cli("step")
    session.write_text(seed + "\n## TOAS:STATE-DIFF/2\n\nstate_patch: {action: read}\n" + plan)
    sample.write_text("Diff result\n")
    second = cli("step")
    before = journal.read_bytes()
    msg_ids = [row["id"] for row in journal_rows(journal) if "role" in row]
    assert cli("transcript", msg_ids[1], "--attempt", "attempt1") == second.lstrip("\n")
    assert cli("transcript", msg_ids[0], "--attempt", "attempt1") == first.lstrip("\n")
    cli("transcript", msg_ids[1], "--attempt", "attempt2", error="out of range")
    assert journal.read_bytes() == before


def test_daemon_recovery_with_null_attempt_leaves_missing_journal_absent(state_batch):
    from toas import cli as cli_module
    from toas.runtime.request_ops import capture_stdout, run_op_capture_stdout

    _, _, journal, _ = state_batch
    with pytest.raises(SystemExit, match="requires an ordinal"):
        run_op_capture_stdout(
            "transcript_attempt",
            {"head_id": "n1", "attempt": None},
            cli_module=cli_module,
            capture_stdout=capture_stdout,
        )
    assert not journal.exists()
