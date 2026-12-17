from pathlib import Path

import toas.runtime.step_generation_runtime as generation
from toas import cli
from toas.graph import read_log
from toas.operator_api import llm_input_messages


def _workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = Path(".toas")
    state.mkdir()
    return state / "session.md", state / "events.jsonl"


def _step(session, capsys, transcript):
    session.write_text(transcript, encoding="utf-8")
    cli.run_step()
    return capsys.readouterr().out


def test_settled_claims_follow_adopted_lineage_in_live_and_preview(tmp_path, monkeypatch, capsys):
    session, journal = _workspace(tmp_path, monkeypatch)
    requests = []

    def generate(messages, **_kwargs):
        requests.append(messages)
        return {"role": "assistant", "content": '/claim set coords "Try the wrong convention."'}

    monkeypatch.setattr(generation, "generate_assistant_message", generate)
    pin = '## TOAS:CONTROL\n\n/claim set coords "A is (lon, lat)"\n\n'
    assert "Settled claim pinned: coords" in _step(session, capsys, pin)
    initial_journal = journal.read_bytes()

    historical_output = "Old result " + "data " * 1000
    request = pin + f"## TOAS:USER\n\n{historical_output}\n\n## TOAS:USER\n\nConvert these coordinates.\n\n"
    suggestion = _step(session, capsys, request)
    user_id = next(row["id"] for row in read_log(str(journal)) if row.get("content") == "Convert these coordinates.")
    inspected = llm_input_messages(events_path=journal, head_id=user_id, envelope=True).messages
    assert requests[-1] == inspected
    content = inspected[-1]["content"]
    assert content.index(historical_output.strip()) < content.index("Operator-confirmed claims")
    assert 'A is (lon, lat)' in content
    assert "Operator-confirmed claims" not in llm_input_messages(events_path=journal, head_id=user_id).messages[-1]["content"]

    followup = request + suggestion + "\n## TOAS:USER\n\nContinue after that suggestion.\n\n"
    _step(session, capsys, followup)
    assert 'A is (lon, lat)' in requests[-1][-1]["content"]
    assert "wrong convention" not in requests[-1][-1]["content"]

    correction = followup + '## TOAS:CONTROL\n\n/claim set coords "A is (lat, lon)"\n\n'
    assert "Settled claim pinned: coords" in _step(session, capsys, correction)
    _step(session, capsys, correction + "## TOAS:USER\n\nCheck the correction.\n\n")
    assert 'A is (lat, lon)' in requests[-1][-1]["content"]
    assert 'A is (lon, lat)' not in requests[-1][-1]["content"]

    retirement = correction + "## TOAS:CONTROL\n\n/claim retire coords\n\n"
    assert "Settled claim retired: coords" in _step(session, capsys, retirement)
    _step(session, capsys, retirement + "## TOAS:USER\n\nAny active convention?\n\n")
    assert "Operator-confirmed claims" not in requests[-1][-1]["content"]

    _step(session, capsys, pin + "## TOAS:USER\n\nBranch from the initial convention.\n\n")
    assert 'A is (lon, lat)' in requests[-1][-1]["content"]
    _step(session, capsys, "## TOAS:USER\n\nBranch without the control.\n\n")
    assert "Operator-confirmed claims" not in requests[-1][-1]["content"]
    assert journal.read_bytes().startswith(initial_journal)
    rows = read_log(str(journal))
    by_id = {row["id"]: row for row in rows if "id" in row}
    deltas = [row for row in rows if row.get("kind") == "claim_delta"]
    assert [delta["payload"] for delta in deltas] == [
        {"action": "set", "claim_id": "coords", "authority": "operator", "text": "A is (lon, lat)"},
        {"action": "set", "claim_id": "coords", "authority": "operator", "text": "A is (lat, lon)"},
        {"action": "retire", "claim_id": "coords", "authority": "operator", "text": None},
    ]
    assert all(by_id[delta["related_to"]]["role"] == "control" for delta in deltas)


def test_claim_rejects_non_control_mutation_and_invalid_syntax(tmp_path, monkeypatch, capsys):
    session, journal = _workspace(tmp_path, monkeypatch)
    assert "requires a TOAS:CONTROL turn" in _step(session, capsys, "## TOAS:USER\n\n/claim set coords invented\n")
    assert "usage:" in _step(session, capsys, "## TOAS:CONTROL\n\n/claim set\n")
    assert "usage:" in _step(session, capsys, '## TOAS:CONTROL\n\n/claim set "bad id" invented\n')
    assert "usage:" in _step(session, capsys, "## TOAS:CONTROL\n\n/claim retire coords extra\n")
    assert not any(row.get("kind") == "claim_delta" for row in read_log(str(journal)))
