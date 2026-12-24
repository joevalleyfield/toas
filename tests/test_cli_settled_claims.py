from pathlib import Path

import pytest

import toas.runtime.step_generation_runtime as generation
from toas import cli
from toas.capability_prompts import render_capability_repo_work, render_tool_definitions
from toas.config import (
    OperatorConfig,
    apply_dotted_override,
    apply_overrides,
    config_value_choices,
    parse_config_value,
)
from toas.graph import read_log
from toas.operator_api import llm_input_messages
from toas.runtime.settled_claims import fold_settled_claims
from toas.tools import execute_call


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


def _claim_yaml(action: str, claim_id: str, text: str | None = None) -> str:
    lines = [
        "```yaml",
        "operation: claim",
        "arguments:",
        f"  action: {action}",
        f"  claim_id: {claim_id}",
    ]
    if text is not None:
        lines.append(f'  text: "{text}"')
    lines.append("```")
    return "\n".join(lines)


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
    request = (
        pin
        + f"## TOAS:USER\n\n{historical_output}\n\n## TOAS:USER\n\nConvert these coordinates.\n\n"
    )
    suggestion = _step(session, capsys, request)
    user_id = next(
        row["id"]
        for row in read_log(str(journal))
        if row.get("content") == "Convert these coordinates."
    )
    inspected = llm_input_messages(events_path=journal, head_id=user_id, envelope=True).messages
    assert requests[-1] == inspected
    content = inspected[-1]["content"]
    assert content.index(historical_output.strip()) < content.index("Operator-confirmed claims")
    assert "A is (lon, lat)" in content
    assert (
        "Operator-confirmed claims"
        not in llm_input_messages(events_path=journal, head_id=user_id).messages[-1]["content"]
    )

    followup = request + suggestion + "\n## TOAS:USER\n\nContinue after that suggestion.\n\n"
    _step(session, capsys, followup)
    assert "A is (lon, lat)" in requests[-1][-1]["content"]
    assert "wrong convention" not in requests[-1][-1]["content"]

    correction = followup + '## TOAS:CONTROL\n\n/claim set coords "A is (lat, lon)"\n\n'
    assert "Settled claim pinned: coords" in _step(session, capsys, correction)
    _step(session, capsys, correction + "## TOAS:USER\n\nCheck the correction.\n\n")
    assert "A is (lat, lon)" in requests[-1][-1]["content"]
    assert "A is (lon, lat)" not in requests[-1][-1]["content"]

    retirement = correction + "## TOAS:CONTROL\n\n/claim retire coords\n\n"
    assert "Settled claim retired: coords" in _step(session, capsys, retirement)
    _step(session, capsys, retirement + "## TOAS:USER\n\nAny active convention?\n\n")
    assert "Operator-confirmed claims" not in requests[-1][-1]["content"]

    _step(session, capsys, pin + "## TOAS:USER\n\nBranch from the initial convention.\n\n")
    assert "A is (lon, lat)" in requests[-1][-1]["content"]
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
    assert "requires a TOAS:CONTROL turn" in _step(
        session, capsys, "## TOAS:USER\n\n/claim set coords invented\n"
    )
    assert "usage:" in _step(session, capsys, "## TOAS:CONTROL\n\n/claim set\n")
    assert "usage:" in _step(session, capsys, '## TOAS:CONTROL\n\n/claim set "bad id" invented\n')
    assert "usage:" in _step(session, capsys, "## TOAS:CONTROL\n\n/claim retire coords extra\n")
    assert "usage:" in _step(session, capsys, "## TOAS:CONTROL\n\n/claim unknown coords\n")
    assert "no active claim: missing" in _step(
        session, capsys, "## TOAS:CONTROL\n\n/claim retire missing\n"
    )
    assert "no active claim: missing" in _step(
        session, capsys, "## TOAS:CONTROL\n\n/claim promote missing\n"
    )
    assert not any(row.get("kind") == "claim_delta" for row in read_log(str(journal)))


def test_model_emitted_claims_authority_promotion_and_projection_modes(
    tmp_path, monkeypatch, capsys
):
    session, journal = _workspace(tmp_path, monkeypatch)
    requests = []
    replies = iter(
        [
            {"role": "assistant", "content": _claim_yaml("set", "datum", "Dataset B uses WGS84")},
            {"role": "assistant", "content": "Checking under default operator-only projection."},
            {"role": "assistant", "content": "Checking under all-claims projection."},
            {
                "role": "assistant",
                "content": _claim_yaml("set", "coords", "Try hijacking operator claim"),
            },
            {"role": "assistant", "content": _claim_yaml("retire", "coords")},
            {"role": "assistant", "content": _claim_yaml("set", "datum", "Dataset B uses NAD83")},
            {"role": "assistant", "content": _claim_yaml("set", "temp", "Temporary note")},
            {"role": "assistant", "content": _claim_yaml("retire", "temp")},
            {"role": "assistant", "content": "Checking after promotion."},
            {"role": "assistant", "content": "Checking with projection off."},
        ]
    )

    def generate(messages, **_kwargs):
        requests.append(messages)
        return next(replies)

    monkeypatch.setattr(generation, "generate_assistant_message", generate)

    # 1. Model emits a claim via the `claim` tool; stepping executes it and anchors to assistant message.
    t1 = "## TOAS:USER\n\nInspect dataset B datum.\n\n"
    asst1 = _step(session, capsys, t1)
    assert "operation: claim" in asst1
    t2 = t1 + asst1 + "\n"
    res1 = _step(session, capsys, t2)
    assert "[OK] claim: Model claim recorded: datum (authority=model)" in res1

    # Default session.settled_claims="operator": model claims are durable, not projected.
    t3 = t2 + res1 + "\n## TOAS:USER\n\nContinue with default projection.\n\n"
    asst2 = _step(session, capsys, t3)
    assert "Model-proposed claims" not in requests[-1][-1]["content"]
    assert "Operator-confirmed claims" not in requests[-1][-1]["content"]

    # 2. Switch to session.settled_claims=all: model claims appear in their own unconfirmed section.
    cfg_all = t3 + asst2 + "\n## TOAS:CONTROL\n\n/config set prompt.settled_claims all\n\n"
    assert "operator -> all" in _step(session, capsys, cfg_all)
    t4 = cfg_all + "## TOAS:USER\n\nNow what claims do you see?\n\n"
    asst3 = _step(session, capsys, t4)
    user4_id = next(
        row["id"]
        for row in read_log(str(journal))
        if row.get("content") == "Now what claims do you see?"
    )
    env4 = llm_input_messages(events_path=journal, head_id=user4_id, envelope=True).messages
    assert requests[-1] == env4
    assert "Model-proposed claims for this branch (unconfirmed)" in env4[-1]["content"]
    assert "Dataset B uses WGS84" in env4[-1]["content"]
    assert "Operator-confirmed claims" not in env4[-1]["content"]

    # 3. Operator pins coords; under `all`, both tiers appear distinctly.
    pin_coords = t4 + asst3 + '\n## TOAS:CONTROL\n\n/claim set coords "A is (lon, lat)"\n\n'
    assert "Settled claim pinned: coords" in _step(session, capsys, pin_coords)
    # Promoting an already-operator claim is informative and non-mutating.
    already_op = pin_coords + "## TOAS:CONTROL\n\n/claim promote coords\n\n"
    assert "Settled claim already operator-confirmed: coords" in _step(session, capsys, already_op)

    # 4. Model attempts to overwrite or retire operator claim -> rejected, no claim_delta written.
    delta_count_before_block = sum(
        1 for r in read_log(str(journal)) if r.get("kind") == "claim_delta"
    )
    t5 = already_op + "## TOAS:USER\n\nTry changing coords.\n\n"
    asst4 = _step(session, capsys, t5)
    assert "Operator-confirmed claims for this branch" in requests[-1][-1]["content"]
    assert "Model-proposed claims for this branch (unconfirmed)" in requests[-1][-1]["content"]
    res_block_set = _step(session, capsys, t5 + asst4 + "\n")
    assert "cannot overwrite operator-confirmed claim: coords" in res_block_set

    t6 = t5 + asst4 + "\n" + res_block_set + "\n## TOAS:USER\n\nTry retiring coords.\n\n"
    asst5 = _step(session, capsys, t6)
    res_block_retire = _step(session, capsys, t6 + asst5 + "\n")
    assert "cannot retire operator-confirmed claim: coords" in res_block_retire
    assert (
        sum(1 for r in read_log(str(journal)) if r.get("kind") == "claim_delta")
        == delta_count_before_block
    )

    # 5. Model updates its own claim and retires a temporary model claim.
    t7 = t6 + asst5 + "\n" + res_block_retire + "\n## TOAS:USER\n\nUpdate datum.\n\n"
    asst6 = _step(session, capsys, t7)
    res_update = _step(session, capsys, t7 + asst6 + "\n")
    assert "Model claim recorded: datum (authority=model)" in res_update

    t8 = t7 + asst6 + "\n" + res_update + "\n## TOAS:USER\n\nCreate temp.\n\n"
    asst7 = _step(session, capsys, t8)
    res_temp_set = _step(session, capsys, t8 + asst7 + "\n")
    assert "Model claim recorded: temp (authority=model)" in res_temp_set

    t9 = t8 + asst7 + "\n" + res_temp_set + "\n## TOAS:USER\n\nRetire temp.\n\n"
    asst8 = _step(session, capsys, t9)
    res_temp_retire = _step(session, capsys, t9 + asst8 + "\n")
    assert "Model claim retired: temp (authority=model)" in res_temp_retire

    # 6. Operator promotes datum to operator authority, then returns projection to `operator`.
    promote = t9 + asst8 + "\n" + res_temp_retire + "\n## TOAS:CONTROL\n\n/claim promote datum\n\n"
    assert "Settled claim promoted: datum" in _step(session, capsys, promote)
    back_to_op = promote + "## TOAS:CONTROL\n\n/config set prompt.settled_claims operator\n\n"
    assert "all -> operator" in _step(session, capsys, back_to_op)

    t10 = back_to_op + "## TOAS:USER\n\nVerify promoted datum.\n\n"
    asst9 = _step(session, capsys, t10)
    prompt9 = requests[-1][-1]["content"]
    assert "Operator-confirmed claims for this branch" in prompt9
    assert "Dataset B uses NAD83" in prompt9
    assert "Model-proposed claims" not in prompt9

    # 7. Projection `off` hides all claims from both live generation and llm-input --envelope.
    turn_off = t10 + asst9 + "\n## TOAS:CONTROL\n\n/config set prompt.settled_claims off\n\n"
    assert "operator -> off" in _step(session, capsys, turn_off)
    t11 = turn_off + "## TOAS:USER\n\nVerify projection off.\n\n"
    _step(session, capsys, t11)
    user11_id = next(
        row["id"]
        for row in read_log(str(journal))
        if row.get("content") == "Verify projection off."
    )
    assert (
        requests[-1]
        == llm_input_messages(events_path=journal, head_id=user11_id, envelope=True).messages
    )
    assert "Operator-confirmed claims" not in requests[-1][-1]["content"]
    assert "Model-proposed claims" not in requests[-1][-1]["content"]

    # 8. Sibling branch isolation: a branch before datum update sees WGS84 (and not NAD83 or coords).
    (tmp_path / ".toas" / "config.toml").write_text(
        '[prompt]\nsettled_claims = "all"\n', encoding="utf-8"
    )
    user4_branch = llm_input_messages(events_path=journal, head_id=user4_id, envelope=True).messages
    assert "Dataset B uses WGS84" in user4_branch[-1]["content"]
    assert "NAD83" not in user4_branch[-1]["content"]
    assert "coords" not in user4_branch[-1]["content"]

    # Verify durable attribution on all written claim_delta records.
    rows = read_log(str(journal))
    by_id = {row["id"]: row for row in rows if "id" in row}
    deltas = [row for row in rows if row.get("kind") == "claim_delta"]
    assert [
        (
            d["payload"]["action"],
            d["payload"]["claim_id"],
            d["payload"]["authority"],
            by_id[d["related_to"]]["role"],
        )
        for d in deltas
    ] == [
        ("set", "datum", "model", "assistant"),
        ("set", "coords", "operator", "control"),
        ("set", "datum", "model", "assistant"),
        ("set", "temp", "model", "assistant"),
        ("retire", "temp", "model", "assistant"),
        ("promote", "datum", "operator", "control"),
    ]


def test_claim_rollover_and_operator_retire_of_model_claim(tmp_path, monkeypatch, capsys):
    session, journal = _workspace(tmp_path, monkeypatch)
    (tmp_path / ".toas" / "config.toml").write_text(
        '[prompt]\nsettled_claims = "all"\n[storage]\nhot_journal_limit_mb = 1\n',
        encoding="utf-8",
    )
    requests = []
    replies = iter(
        [
            {"role": "assistant", "content": _claim_yaml("set", "m1", "Model fact 1")},
            {"role": "assistant", "content": _claim_yaml("set", "m2", "Model fact 2")},
            {"role": "assistant", "content": "Big filler " + "x" * 1_100_000},
            {"role": "assistant", "content": "After rollover."},
        ]
    )
    monkeypatch.setattr(
        generation,
        "generate_assistant_message",
        lambda msgs, **_kw: requests.append(msgs) or next(replies),
    )

    t = "## TOAS:USER\n\nRecord two model claims.\n\n"
    a1 = _step(session, capsys, t)
    r1 = _step(session, capsys, t + a1 + "\n")
    assert "Model claim recorded: m1" in r1
    t = t + a1 + "\n" + r1 + "\n## TOAS:USER\n\nRecord m2.\n\n"
    a2 = _step(session, capsys, t)
    r2 = _step(session, capsys, t + a2 + "\n")
    assert "Model claim recorded: m2" in r2

    # Operator can retire an unpromoted model claim (`m2`) and pin an operator claim (`op1`).
    t = (
        t
        + a2
        + "\n"
        + r2
        + '\n## TOAS:CONTROL\n\n/claim set op1 "Pinned fact"\n/claim retire m2\n\n'
    )
    out_ctrl = _step(session, capsys, t)
    assert "Settled claim pinned: op1" in out_ctrl
    assert "Settled claim retired: m2" in out_ctrl

    # Trigger 1 MB automatic rollover on the active branch.
    t = t + "## TOAS:USER\n\nEmit large response.\n\n"
    a3 = _step(session, capsys, t)
    assert (journal.parent / "segments" / "000001-events.jsonl").exists()

    # Subsequent step on the rolled-over hot journal still sees op1 and m1 (and not retired m2).
    _step(session, capsys, t + a3 + "\n## TOAS:USER\n\nWhat survived rollover?\n\n")
    prompt = requests[-1][-1]["content"]
    assert "Pinned fact" in prompt
    assert "Model fact 1" in prompt
    assert "Model fact 2" not in prompt


def test_claim_tool_validation_discovery_and_fold_defense():
    # Tool validation errors & spoofing prevention.
    with pytest.raises(RuntimeError, match="authority is fixed to model"):
        execute_call(
            {
                "tool_name": "claim",
                "args": {"action": "set", "claim_id": "x", "text": "y", "authority": "operator"},
            }
        )
    with pytest.raises(RuntimeError, match="action must be 'set' or 'retire'"):
        execute_call({"tool_name": "claim", "args": {"action": "promote", "claim_id": "x"}})
    with pytest.raises(RuntimeError, match="invalid claim_id"):
        execute_call(
            {"tool_name": "claim", "args": {"action": "set", "claim_id": "bad id", "text": "y"}}
        )
    with pytest.raises(RuntimeError, match="text must be a non-empty string"):
        execute_call(
            {"tool_name": "claim", "args": {"action": "set", "claim_id": "x", "text": "   "}}
        )
    with pytest.raises(RuntimeError, match="text is not allowed"):
        execute_call(
            {"tool_name": "claim", "args": {"action": "retire", "claim_id": "x", "text": "nope"}}
        )

    missing = execute_call(
        {"tool_name": "claim", "args": {"action": "retire", "claim_id": "missing"}}
    )
    assert missing["ok"] is False
    assert "no active model claim: missing" in missing["error"]

    # Defense-in-depth at fold time: a model delta cannot overwrite or retire an operator claim.
    working = [
        {"id": "m1", "role": "control", "content": "/claim set x op"},
        {"id": "m2", "role": "assistant", "content": "..."},
    ]
    events = [
        {
            "kind": "claim_delta",
            "related_to": "m1",
            "payload": {"action": "set", "claim_id": "x", "text": "op", "authority": "operator"},
        },
        {
            "kind": "claim_delta",
            "related_to": "m2",
            "payload": {"action": "set", "claim_id": "x", "text": "hijack", "authority": "model"},
        },
        {
            "kind": "claim_delta",
            "related_to": "m2",
            "payload": {"action": "retire", "claim_id": "x", "text": None, "authority": "model"},
        },
    ]
    folded = fold_settled_claims(working, events)
    assert folded["x"].text == "op" and folded["x"].authority == "operator"

    # Model discoverability across prompts & capability_help.
    assert "claim (args: action, claim_id, optional: text)" in render_tool_definitions(
        profile="core"
    )
    assert (
        "`claim` for proposing, updating, or retiring a model-attributed branch claim"
        in render_capability_repo_work(profile="core")
    )
    help_out = execute_call({"tool_name": "capability_help", "args": {"topic": "claim"}})
    assert help_out["ok"] is True
    assert "authority=model" in help_out["content"]


def test_settled_claims_config_choices_validation_and_help():
    assert OperatorConfig().prompt.settled_claims == "operator"
    assert config_value_choices("prompt.settled_claims") == ("off", "operator", "all")
    assert parse_config_value("prompt.settled_claims", "ALL") == "all"
    assert (
        apply_dotted_override(
            OperatorConfig(), "prompt.settled_claims", "off"
        ).prompt.settled_claims
        == "off"
    )
    with pytest.raises(ValueError, match="prompt.settled_claims"):
        apply_overrides(OperatorConfig(), {"prompt": {"settled_claims": "bogus"}})

    from toas.assets.help_catalog import render_plain_help

    plain_help = render_plain_help("claims")
    assert plain_help is not None
    assert "/claim promote <id>" in plain_help
    help_cfg = execute_call({"tool_name": "capability_help", "args": {"topic": "config.claims"}})
    assert help_cfg["ok"] is True
    assert "prompt.settled_claims" in help_cfg["content"]
    assert "/config values prompt.settled_claims" in help_cfg["content"]
